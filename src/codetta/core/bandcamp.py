"""Bandcamp: album details, tags and covers from Bandcamp artist pages.

Bandcamp has no official public catalogue API. This module reads the same public pages a
visitor sees: the autocomplete search behind bandcamp.com's search box (``bcsearch_public_api``)
and the album pages themselves, whose ``data-tralbum`` and JSON-LD carry the release, its
tracklist, credits, tags and artwork. The embedded player's public data is only a fallback
to find an album's page from its numeric ID.

What a release gives: title, artist, tracks (number, title, length, artist), release date,
label? no, catalog number? no, UPC when Bandcamp has one, Bandcamp's own tags, artwork,
album-wide credits that name a known role (producer, mixer, engineer, composer, lyricist,
arranger, remixer, conductor), and the album's page URL. Other credit lines are kept as raw
text for the review to show (never invented into tag roles). Bandcamp is not MusicBrainz:
nothing from it is ever written as a MusicBrainz ID.

Everything here is opt-in: Codetta only calls Bandcamp when the user searches or asks for an
album, and only through the ``bandcamp`` connection (core/connections.py).
"""

from __future__ import annotations

import difflib
import email.utils
import html
import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit

from codetta.core.providers import ProviderError

SEARCH_URL = "https://bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic"
EMBED_URL = "https://bandcamp.com/EmbeddedPlayer/album={album_id}/size=large/"
MAX_SEARCH_BYTES = 2 * 1024 * 1024
MAX_PAGE_BYTES = 4 * 1024 * 1024
TIMEOUT = 15
RETRY_WAITS = (1.0, 2.0)  # seconds before the 2nd and 3rd try when Bandcamp is busy or slow
MAX_RETRY_WAIT = 15.0
SEARCH_CACHE = 100  # recent free-text searches
URL_CACHE = 256  # album ID -> page URL seen in this session

# A Bandcamp artist's page is on their subdomain: https://<artist>.bandcamp.com/album/<slug>.
_SUBDOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
_RESERVED_SUBDOMAINS = frozenset({"www", "daily", "bandcamp"})
_ART_ID = re.compile(r"a?(\d{1,20})_(\d+)\.(?:jpe?g|png|webp)", re.I)
_DIGITS = re.compile(r"^\d{1,20}$")


@dataclass(frozen=True)
class AlbumLink:
    """A validated Bandcamp album link: the artist's subdomain and the album's slug."""

    subdomain: str
    slug: str

    @property
    def url(self) -> str:
        return f"https://{self.subdomain}.bandcamp.com/album/{self.slug}"

    @property
    def raw_id(self) -> str:
        return f"{self.subdomain}/{self.slug}"


def album_link(text: str) -> AlbumLink | None:
    """``AlbumLink`` for a Bandcamp album URL, else None. Accepts only https/http links on
    artist subdomains of bandcamp.com with an /album/<slug> path; query and fragment are ignored."""
    text = (text or "").strip()
    if not text or len(text) > 2000 or any(ch.isspace() for ch in text) or "\\" in text:
        return None
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("https", "http"):
        return None
    if parts.username is not None or parts.password is not None or port not in (None, 443):
        return None
    host = (parts.hostname or "").lower()
    if not host.endswith(".bandcamp.com"):
        return None
    sub = host[: -len(".bandcamp.com")]
    if not _SUBDOMAIN.fullmatch(sub) or sub in _RESERVED_SUBDOMAINS:
        return None
    path = parts.path.rstrip("/")
    if not path.startswith("/album/"):
        return None
    slug = path[len("/album/") :]
    if not _SLUG.fullmatch(slug) or ".." in slug or slug.endswith("."):
        return None
    return AlbumLink(sub, slug)


def is_album_url(text: str) -> bool:
    return album_link(text) is not None


def trusted_url(url: str) -> bool:
    """Only https on bandcamp.com (the artists' subdomains, or bandcamp.com itself) may be fetched
    or redirected to: no other host, port, user info, or plain http."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme.lower() != "https" or parts.username is not None or parts.password is not None:
        return False
    if port not in (None, 443):
        return False
    host = (parts.hostname or "").lower()
    if host == "bandcamp.com":
        return True
    if not host.endswith(".bandcamp.com"):
        return False
    sub = host[: -len(".bandcamp.com")]
    return bool(_SUBDOMAIN.fullmatch(sub)) and sub not in _RESERVED_SUBDOMAINS


def is_art_url(url: str) -> bool:
    """A Bandcamp image on its own image host (bcbits.com), over https."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme.lower() != "https" or parts.username is not None or parts.password is not None:
        return False
    if port not in (None, 443):
        return False
    host = (parts.hostname or "").lower()
    return (host == "bcbits.com" or host.endswith(".bcbits.com")) and parts.path.startswith("/img/")


def valid_release_id(raw: str) -> bool:
    """A catalog ID's part after "bandcamp:": the numeric album ID, or "artist/slug" when a
    page exposed no numeric ID."""
    raw = raw or ""
    if _DIGITS.fullmatch(raw):
        return True
    sub, sep, slug = raw.partition("/")
    return bool(sep) and bool(_SUBDOMAIN.fullmatch(sub)) and sub not in _RESERVED_SUBDOMAINS \
        and bool(_SLUG.fullmatch(slug)) and ".." not in slug and not slug.endswith(".")


# --- Parsing ---------------------------------------------------------------------------


def _clip(value: object, limit: int = 2000) -> str:
    text = html.unescape(str(value or "")).strip() if isinstance(value, str) else ""
    return text[:limit]


def _digits(value: object) -> str:
    text = str(value).strip() if value is not None else ""
    return text if _DIGITS.fullmatch(text) else ""


def parse_date(raw: object) -> str:
    """Bandcamp's dates ("15 Mar 2023 00:00:00 GMT") as ISO "2023-03-15"; year or year-month stay short."""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    text = raw.strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return m.group(0)
    try:
        parsed = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        parsed = None
    if parsed is not None:
        return parsed.date().isoformat()
    for fmt in ("%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    if re.fullmatch(r"\d{4}-\d{2}", text) or re.fullmatch(r"\d{4}", text):
        return text
    return ""


def _duration_iso(raw: object) -> float | None:
    """JSON-LD duration ("P00H04M48S") in seconds."""
    if not isinstance(raw, str):
        return None
    m = re.fullmatch(r"P(?:(?P<d>\d+)D)?T?(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+(?:\.\d+)?)S)?",
                     raw.strip().upper())
    if not m or not any(m.groupdict().values()):
        return None
    seconds = (int(m.group("d") or 0) * 86400 + int(m.group("h") or 0) * 3600
               + int(m.group("m") or 0) * 60 + float(m.group("s") or 0))
    return seconds or None


def image_url(art_id: object) -> str:
    """The biggest artwork Bandcamp serves for an art ID (a 1200 px JPEG)."""
    clean = _digits(art_id)
    return f"https://f4.bcbits.com/img/a{clean}_10.jpg" if clean else ""


class _PageParser(HTMLParser):
    """One pass over an album page: structured data (data-tralbum, JSON-LD), meta tags and tags."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tralbums: list[str] = []
        self.ld_json: list[str] = []
        self.player_data: list[str] = []
        self.meta: dict[str, str] = {}
        self.tag_texts: list[str] = []
        self._ld_buf: list[str] | None = None
        self._in_tag = False
        self._tag_depth = 0
        self._tag_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_d = {k.lower(): (v or "") for k, v in attrs}
        tag = tag.lower()
        if "data-tralbum" in attrs_d and attrs_d["data-tralbum"]:
            self.tralbums.append(attrs_d["data-tralbum"])
        if "data-player-data" in attrs_d and attrs_d["data-player-data"]:
            self.player_data.append(attrs_d["data-player-data"])
        if tag == "script" and attrs_d.get("type", "").strip().lower() == "application/ld+json":
            self._ld_buf = []
        if tag == "meta":
            key = (attrs_d.get("property") or attrs_d.get("name") or "").strip().lower()
            content = attrs_d.get("content") or ""
            if key and content and key not in self.meta:
                self.meta[key] = content
        if self._in_tag:
            self._tag_depth += 1
        elif tag == "a" and "tag" in attrs_d.get("class", "").split():
            self._in_tag = True
            self._tag_depth = 1
            self._tag_buf = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() == "script" and self._ld_buf is not None:
            self.ld_json.append("")
            self._ld_buf = None
        elif tag.lower() == "meta" or self._in_tag:
            pass

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "script" and self._ld_buf is not None:
            self.ld_json.append("".join(self._ld_buf))
            self._ld_buf = None
        if self._in_tag:
            self._tag_depth -= 1
            if self._tag_depth <= 0:
                text = " ".join("".join(self._tag_buf).split())
                if text:
                    self.tag_texts.append(text)
                self._in_tag = False

    def handle_data(self, data: str) -> None:
        if self._ld_buf is not None:
            self._ld_buf.append(data)
        if self._in_tag:
            self._tag_buf.append(data)


def _load_json(raw: object) -> object | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    for candidate in (raw, html.unescape(raw)):
        try:
            return json.loads(candidate)
        except (ValueError, TypeError):
            continue
    return None


def _extract_tralbum(parser: _PageParser) -> dict | None:
    for raw in parser.tralbums:
        data = _load_json(raw)
        if isinstance(data, dict) and (isinstance(data.get("trackinfo"), list) or isinstance(data.get("current"), dict)):
            return data
    return None


def _extract_jsonld(parser: _PageParser) -> dict | None:
    for raw in parser.ld_json:
        data = _load_json(raw)
        items = data if isinstance(data, list) else [data]
        for obj in items:
            if not isinstance(obj, dict):
                continue
            types = obj.get("@type")
            names = types if isinstance(types, list) else [types]
            if any(t in ("MusicAlbum", "MusicPlaylist") for t in names) or (
                    isinstance(obj.get("track"), (dict, list)) and obj.get("byArtist")):
                return obj
    return None


def _props(obj: object) -> dict[str, object]:
    """A JSON-LD schema.org ``additionalProperty`` list as a name -> value dict."""
    out: dict[str, object] = {}
    if isinstance(obj, dict):
        for p in obj.get("additionalProperty") or []:
            if isinstance(p, dict) and p.get("name") is not None:
                out[str(p["name"])] = p.get("value")
    return out


def _ld_artist(ld: dict) -> str:
    by = ld.get("byArtist")
    if isinstance(by, list):
        by = by[0] if by else {}
    if isinstance(by, dict):
        return _clip(by.get("name"))
    return ""


def _ld_images(ld: dict) -> list[str]:
    raw = ld.get("image")
    items = raw if isinstance(raw, list) else [raw]
    out = []
    for i in items:
        if isinstance(i, str):
            out.append(i)
        elif isinstance(i, dict):
            url = i.get("url") or i.get("contentUrl")
            if isinstance(url, str):
                out.append(url)
    return out


def _ld_tracks(ld: dict) -> list[dict]:
    """JSON-LD track list -> [{position, title, length (ms), track_id}]."""
    track = ld.get("track")
    elems = track.get("itemListElement") if isinstance(track, dict) else track if isinstance(track, list) else []
    out = []
    for i, elem in enumerate(elems or [], 1):
        if not isinstance(elem, dict):
            continue
        item = elem.get("item") if isinstance(elem.get("item"), dict) else elem
        title = _clip(item.get("name"))
        if not title:
            continue
        pos = elem.get("position")
        position = int(pos) if isinstance(pos, (int, str)) and str(pos).isdigit() else i
        secs = _duration_iso(item.get("duration"))
        props = _props(item)
        out.append({"position": position, "title": title,
                    "length": int(round(secs * 1000)) if secs else None,
                    "track_id": _digits(props.get("track_id"))})
    return out


def _tracks_from_tralbum(tr: dict) -> list[dict]:
    items = tr.get("trackinfo")
    out = []
    for i, track in enumerate(items if isinstance(items, list) else [], 1):
        if not isinstance(track, dict):
            continue
        title = _clip(track.get("title"))
        if not title:
            continue
        pos = track.get("track_num")
        position = int(pos) if isinstance(pos, (int, str)) and str(pos).isdigit() else i
        disc = track.get("disc_num") if track.get("disc_num") is not None else track.get("disc_number")
        try:
            disc_no = int(disc) if disc is not None else 1
        except (TypeError, ValueError):
            disc_no = 1
        dur = track.get("duration")
        try:
            seconds = float(dur) if dur is not None else 0.0
        except (TypeError, ValueError):
            seconds = 0.0
        out.append({"position": position, "disc": max(1, disc_no), "title": title,
                    "length": int(round(seconds * 1000)) if seconds > 0 else None,
                    "artist": _clip(track.get("artist")),
                    "track_id": _digits(track.get("id"))})
    return out


# Bandcamp credits are free text lines ("mixed by: Name"). Map roles to the MusicBrainz
# relationship types Codetta already reads (core/musicbrainz.py CREDIT_TYPES -> tag names).
_CREDIT_ROLES = {
    "producer": "producer", "produced by": "producer", "co-produced by": "producer", "co produced by": "producer",
    "mixed by": "mix", "mixing": "mix", "mixed": "mix",
    "mastered by": "engineer", "mastering": "engineer", "engineered by": "engineer", "engineered": "engineer",
    "recorded by": "recording", "recording": "recording",
    "written by": "composer", "music by": "composer", "composed by": "composer", "composer": "composer",
    "lyrics by": "lyricist", "lyricist": "lyricist",
    "arranged by": "arranger", "arranger": "arranger", "orchestrated by": "orchestrator",
    "remixed by": "remixer", "remixer": "remixer",
    "conducted by": "conductor", "conductor": "conductor",
}


def _credit_name(raw: str) -> str:
    name = " ".join(raw.split()).strip(" \t,;-")
    name = re.sub(r"\s+(?:at|@)\s+.*$", "", name, flags=re.I)  # "Name at Studio, date" -> "Name"
    return name.strip(" \t,;-")[:300]


MAX_CREDITS_LINES = 20
MAX_CREDIT_LINE_CHARS = 500


def _credit_lines(text: object) -> list[str]:
    if not isinstance(text, str) or not text.strip():
        return []
    clean = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    clean = html.unescape(re.sub(r"<[^>]+>", "", clean))
    return [" ".join(line.split()) for line in clean.replace("\r", "\n").split("\n") if line.strip()]


def parse_credits_detail(text: object) -> tuple[list[dict], list[str]]:
    """Bandcamp's credits text as (artist relations, unmapped lines). Recognized role labels become
    MusicBrainz-style artist relations; every other line is kept as written so the review can show it."""
    relations: list[dict] = []
    unmapped: list[str] = []
    for line in _credit_lines(text):
        mapped: list[dict] = []
        if ":" in line:
            role, names = line.split(":", 1)
            key = " ".join(re.sub(r"[^a-z& ]", " ", role.lower()).split())
            mb_type = _CREDIT_ROLES.get(key)
            if mb_type:
                for raw_name in names.split(";"):
                    name = _credit_name(raw_name)
                    if name:
                        mapped.append({"type": mb_type, "target-type": "artist", "artist": {"name": name}})
        if mapped:
            relations.extend(mapped)
            continue
        kept = line[:MAX_CREDIT_LINE_CHARS]
        if kept and kept not in unmapped and len(unmapped) < MAX_CREDITS_LINES:
            unmapped.append(kept)
    return relations, unmapped


def parse_credits(text: object) -> list[dict]:
    """Bandcamp's credits text as artist relations the release's tracks can inherit."""
    return parse_credits_detail(text)[0]


def _unique(values) -> list[str]:
    out = []
    seen = set()
    for v in values:
        text = _clip(v)
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            out.append(text)
    return out


def _kind(cur: dict, tr: dict, ld: dict) -> str:
    """Album / Single / EP when the page says so; "" when it doesn't say (never guesses)."""
    ld_type = str(ld.get("albumReleaseType") or "").strip().lower()
    for prefix, kind in (("albumrelease", "album"), ("singlerelease", "single"), ("eprelease", "ep")):
        if ld_type.startswith(prefix):
            return kind
    raw = str(cur.get("type") or tr.get("item_type") or "").strip().lower()
    return {"album": "album", "a": "album", "ep": "ep", "single": "single", "track": "single", "t": "single"}.get(raw, "")


def summary_from_item(item: object) -> dict | None:
    """A Bandcamp search result (type "a" = album) as a release-shaped summary, or None."""
    from codetta.core.catalogs import _base

    if not isinstance(item, dict) or item.get("type") not in ("a", "album"):
        return None
    album_id = _digits(item.get("id"))
    link = album_link(str(item.get("item_url_path") or ""))
    if not album_id or link is None:
        return None
    cover = image_url(item.get("art_id"))
    if not cover:
        img = str(item.get("img") or "")
        cover = img if is_art_url(img) else ""
    rel = _base("bandcamp", album_id, _clip(item.get("name")), _clip(item.get("band_name")),
                "", cover, link.url, "album", "", "", None)
    rel["status"] = ""  # Bandcamp's search result has no release status
    return rel


def _pick_link(source_url: str | None, *candidates: object) -> AlbumLink | None:
    if isinstance(source_url, str):
        link = album_link(source_url)
        if link:
            return link
    for c in candidates:
        if isinstance(c, str):
            link = album_link(c)
            if link:
                return link
    return None


def parse_album_page(html_text: str, source_url: str | None = None) -> dict:
    """A public Bandcamp album page as a release-shaped dict (the same shape catalogs.py makes
    for Deezer / iTunes). Raises ProviderError when the page has neither tralbum nor JSON-LD."""
    from codetta.core.catalogs import _base, _credit, _media

    if not isinstance(html_text, str) or not html_text.strip():
        raise ProviderError("Bandcamp sent an empty album page.")
    parser = _PageParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception as exc:  # noqa: BLE001 - html.parser can fail on truly broken markup
        if not (parser.tralbums or parser.ld_json):
            raise ProviderError("Bandcamp sent an album page Codetta couldn't read.") from exc
    tr = _extract_tralbum(parser) or {}
    ld = _extract_jsonld(parser) or {}
    if not tr and not ld:
        raise ProviderError("Bandcamp sent an album page Codetta couldn't read.")

    cur = tr.get("current") if isinstance(tr.get("current"), dict) else {}
    album_releases = ld.get("albumRelease")
    release_obj = next((r for r in album_releases if isinstance(r, dict)), {}) if isinstance(album_releases, list) else {}
    ld_props = _props(ld)
    release_props = _props(release_obj)
    ld_track = ld.get("track") if isinstance(ld.get("track"), dict) else {}

    link = _pick_link(source_url, tr.get("url"), ld.get("@id"), ld.get("mainEntityOfPage"),
                      parser.meta.get("og:url"))
    album_id = _digits(tr.get("id")) or _digits(cur.get("id")) or _digits(release_props.get("item_id")) \
        or _digits(ld_props.get("item_id"))
    raw_id = album_id or (link.raw_id if link else "")
    if not raw_id:
        raise ProviderError("Bandcamp sent an album page Codetta couldn't read.")

    title = _clip(cur.get("title") or tr.get("title") or ld.get("name"))
    artist = _clip(cur.get("artist") or tr.get("artist") or _ld_artist(ld))
    og_title = parser.meta.get("og:title") or ""
    if not title or not artist:
        if ", by " in og_title:
            t, a = og_title.rsplit(", by ", 1)
            title = title or _clip(t)
            artist = artist or _clip(a)
    if not title:
        title = _clip(parser.meta.get("og:title"))

    date = parse_date(cur.get("release_date") or tr.get("album_release_date") or ld.get("datePublished"))
    if not date:
        m = re.search(r"\breleased\s+(\d{1,2}\s+\w+\s+\d{4}|\d{4}-\d{2}-\d{2}|\d{4})", parser.meta.get("description") or "", re.I)
        if m:
            date = parse_date(m.group(1))
    original = parse_date(cur.get("original_release_date") or tr.get("original_release_date")
                          or cur.get("originaldate") or tr.get("originaldate"))

    art_id = _digits(tr.get("art_id")) or _digits(cur.get("art_id")) or _digits(ld_props.get("art_id"))
    cover = image_url(art_id)
    if not cover:
        for image in _ld_images(ld):
            if is_art_url(image):
                cover = image
                break
    if not cover:
        for key in ("og:image", "twitter:image"):
            image = parser.meta.get(key) or ""
            if is_art_url(image):
                cover = image
                break
        m = _ART_ID.search(image) if not cover else None
        if m and not cover:
            cover = image_url(m.group(1))

    tags = []
    keywords = ld.get("keywords")
    if isinstance(keywords, str):
        tags = [t.strip() for t in keywords.split(",")]
    elif isinstance(keywords, list):
        tags = [t for t in keywords if isinstance(t, str)]
    if not tags:
        tags = parser.tag_texts
    tags = _unique(tags)[:30]

    credits_text = cur.get("credits") or ld.get("creditText")
    relations, unmapped_credits = parse_credits_detail(credits_text)

    upc = cur.get("upc") or tr.get("upc") or ""
    barcode = "".join(ch for ch in str(upc or "") if ch.isdigit())
    if not 8 <= len(barcode) <= 14:
        barcode = ""

    kind = _kind(cur, tr, ld)
    url = link.url if link else ""
    rel = _base("bandcamp", raw_id, title, artist, date, cover, url, kind or "album", "", barcode, None)
    rel["status"] = ""  # Bandcamp doesn't expose a release status; don't invent "Official"
    if not kind:
        rel["release-group"]["primary-type"] = ""  # nor guess Album / EP / Single
    if original:
        rel["release-group"]["first-release-date"] = original

    track_items = _tracks_from_tralbum(tr)
    if not track_items:
        track_items = [{"disc": 1, **t} for t in _ld_tracks(ld)]

    discs: dict[int, list[dict]] = {}
    for t in sorted(track_items, key=lambda x: (x.get("disc", 1), x["position"])):
        artist_credit = _credit(t.get("artist") or artist)
        entry = {"position": t["position"], "title": t["title"], "length": t.get("length"),
                 "artist-credit": artist_credit, "isrc": ""}
        if t.get("track_id"):
            entry["id"] = f"bandcamp-track-{t['track_id']}"
            entry["recording_id"] = f"bandcamp-rec-{t['track_id']}"
        discs.setdefault(int(t.get("disc") or 1), []).append(entry)
    rel["media"] = _media(discs, "Digital Media", "bandcamp") if discs else []
    rel["track-count"] = sum(len(m["tracks"]) for m in rel["media"]) or None
    rel["genres"] = [{"name": name, "count": len(tags) - i} for i, name in enumerate(tags)]
    rel["relations"] = relations
    if unmapped_credits:
        rel["_unmapped_credits"] = unmapped_credits
    return rel


# --- The client -------------------------------------------------------------------------

Fetch = Callable[[str, str, object], object]  # (method, url, body) -> parsed JSON / HTML text / None


def _alnum_words(text: str) -> list[str]:
    return ["".join(ch for ch in word.casefold() if ch.isalnum())
            for word in re.findall(r"[^\W_]+", text or "", re.UNICODE)]


def _matches_query(title: str, artist: str, query: str, *, fuzzy: bool = True) -> bool:
    """Whether a Bandcamp search result has something to do with the words typed.
    All words must appear in the album's title or artist; with ``fuzzy``, near-miss words
    (typos, similar names) count too when no result matched exactly."""
    want = [w for w in _alnum_words(query) if w]
    if not want:
        return False
    have = [w for w in _alnum_words(f"{title} {artist}") if w]
    joined = "".join(have)
    for word in want:
        if word in joined:
            continue
        if not fuzzy:
            return False
        if len(word) >= 3 and any(
                w == word or (len(w) >= 3 and difflib.SequenceMatcher(None, w, word).ratio() >= 0.8)
                for w in have):
            continue
        return False
    return True


class Bandcamp:
    """Bandcamp's public search and album pages, with a small bounded cache and polite pacing."""

    def __init__(self, fetch: Fetch, min_interval: float = 0.5, retry_waits: tuple[float, ...] = RETRY_WAITS,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> None:
        self.fetch = fetch
        self.min_interval = min_interval
        self.retry_waits = retry_waits
        self._clock, self._sleep = clock, sleep
        self._rate_lock = threading.Lock()
        self._last = -1e9
        self._lock = threading.Lock()
        self._search_cache: OrderedDict[tuple[str, int], list[dict]] = OrderedDict()
        self._urls: OrderedDict[str, str] = OrderedDict()

    def _call(self, method: str, url: str, body: object = None) -> object:
        with self._rate_lock:
            for attempt in range(len(self.retry_waits) + 1):
                wait = self._last + self.min_interval - self._clock()
                if wait > 0:
                    self._sleep(wait)
                try:
                    result = self.fetch(method, url, body)
                    self._last = self._clock()
                    return result
                except ProviderError as exc:
                    self._last = self._clock()
                    if not getattr(exc, "transient", False) or attempt >= len(self.retry_waits):
                        raise
                    asked = getattr(exc, "retry_after", None)
                    self._sleep(min(MAX_RETRY_WAIT, asked) if asked else self.retry_waits[attempt])
        raise ProviderError("Bandcamp didn't answer.")

    def _remember_url(self, release_id: str, url: str) -> None:
        raw = (release_id or "").partition(":")[2]
        link = album_link(url)
        if not raw or link is None:
            return
        with self._lock:
            self._urls[raw] = link.url
            self._urls.move_to_end(raw)
            while len(self._urls) > URL_CACHE:
                self._urls.popitem(last=False)

    def search(self, text: str, limit: int = 24) -> list[dict]:
        """Albums on Bandcamp matching ``text`` (free text: artist, album or both), release-shaped."""
        text = " ".join((text or "").split())
        if not text:
            return []
        limit = max(1, min(int(limit), 50))
        key = (text.casefold(), limit)
        with self._lock:
            kept = self._search_cache.get(key)
            if kept is not None:
                self._search_cache.move_to_end(key)
                return [dict(r) for r in kept]
        payload = {"search_text": text, "search_filter": "a", "full_page": False, "fan_id": None}
        data = self._call("POST", SEARCH_URL, payload)
        if data is None:
            raise ProviderError("Bandcamp didn't answer the search.")
        if not isinstance(data, dict):
            raise ProviderError("Bandcamp sent a search answer Codetta couldn't read.")
        if data.get("error"):
            raise ProviderError(f"Bandcamp answered with an error ({_clip(data.get('error_message') or 'unknown')}).")
        auto = data.get("auto")
        if auto is None:
            results: object = []
        elif not isinstance(auto, dict) or not isinstance(auto.get("results", []), list):
            raise ProviderError("Bandcamp sent a search answer Codetta couldn't read.")
        else:
            results = auto.get("results") or []
        out: list[dict] = []
        seen: set[str] = set()
        parsed: list[dict] = []
        for item in results:
            rel = summary_from_item(item)
            if rel is None or rel["id"] in seen:
                continue
            seen.add(rel["id"])
            parsed.append(rel)
        picked = [r for r in parsed if _matches_query(r.get("title") or "", r.get("_artist") or "", text, fuzzy=False)]
        if not picked:  # no exact word match: similar spellings / names still count
            picked = [r for r in parsed if _matches_query(r.get("title") or "", r.get("_artist") or "", text)]
        for rel in picked:
            self._remember_url(rel["id"], rel.get("_url") or "")
            out.append(rel)
            if len(out) >= limit:
                break
        with self._lock:
            self._search_cache[key] = out
            self._search_cache.move_to_end(key)
            while len(self._search_cache) > SEARCH_CACHE:
                self._search_cache.popitem(last=False)
        return [dict(r) for r in out]

    def album(self, url: str) -> dict:
        """The release at a Bandcamp album URL (validated; only bandcamp.com album pages are fetched)."""
        link = album_link(url)
        if link is None:
            raise ProviderError("That isn't a Bandcamp album link.")
        data = self._call("GET", link.url, None)
        if data is None:
            raise ProviderError("Bandcamp doesn't have that album (it may have been removed).")
        if isinstance(data, bytes):
            data = data.decode("utf-8", "replace")
        if not isinstance(data, str):
            raise ProviderError("Bandcamp sent an album page Codetta couldn't read.")
        rel = parse_album_page(data, link.url)
        canonical = rel.get("_url") or link.url
        self._remember_url(rel["id"], canonical)
        if rel.get("_url"):
            self._remember_url(rel["id"], rel["_url"])
        return rel

    def _link_from_embed(self, album_id: str) -> AlbumLink:
        """The album's page URL from Bandcamp's public embedded player, when the ID was seen before
        this session and no URL is remembered."""
        data = self._call("GET", EMBED_URL.format(album_id=album_id), None)
        if data is None:
            raise ProviderError("Bandcamp doesn't have that album.")
        if isinstance(data, bytes):
            data = data.decode("utf-8", "replace")
        if not isinstance(data, str):
            raise ProviderError("Bandcamp doesn't have that album.")
        parser = _PageParser()
        try:
            parser.feed(data)
            parser.close()
        except Exception:  # noqa: BLE001 - a damaged player page is just "not found"
            pass
        for raw in parser.player_data:
            obj = _load_json(raw)
            if not isinstance(obj, dict):
                continue
            found_id = _digits(obj.get("album_id"))
            if found_id and found_id != album_id:
                continue
            link = album_link(str(obj.get("linkback") or ""))
            if link is not None:
                return link
        raise ProviderError("Bandcamp doesn't have that album.")

    def release(self, raw_id: str) -> dict:
        """A full release by its catalog ID part: numeric album ID, or "artist/slug"."""
        if not valid_release_id(raw_id):
            raise ProviderError("That isn't a Bandcamp release ID.")
        if "/" in raw_id:
            sub, slug = raw_id.split("/", 1)
            link = album_link(f"https://{sub}.bandcamp.com/album/{slug}")
            if link is None:
                raise ProviderError("That isn't a Bandcamp release ID.")
            return self.album(link.url)
        with self._lock:
            url = self._urls.get(raw_id)
        if url:
            return self.album(url)
        return self.album(self._link_from_embed(raw_id).url)
