"""Bandcamp: search, album pages, direct links and matching, against captured public fixtures (never the internet)."""

from __future__ import annotations

import copy
import html as html_mod
import io
import json
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mutagen import File as MutagenFile
from mutagen.flac import FLAC, Picture

from codetta.core import bandcamp as bc
from codetta.core.bandcamp import (
    AlbumLink,
    Bandcamp,
    album_link,
    is_album_url,
    is_art_url,
    parse_album_page,
    parse_credits,
    parse_credits_detail,
    parse_date,
    summary_from_item,
    trusted_url,
    valid_release_id,
)
from codetta.core.catalogs import (
    SOURCES,
    Catalogs,
    catalog_link_id,
    catalog_raw_ok,
    is_catalog_id,
)
from codetta.core.connections import ConnectionStore
from codetta.core.musicbrainz import (
    FileInfo,
    album_tags,
    pair_files,
    release_tracks,
    summarize,
    track_tags,
)
from codetta.core.providers import ProviderError, _CheckedRedirects, http_send_json
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR
from tests.test_musicbrainz import PASSWORD, FakeMB, png  # noqa: F401

ALBUM_URL = "https://nargate.bandcamp.com/album/void"
RELEASE_ID = "bandcamp:2698611330"
FOLDER = "NarGate/VOID"
TRACKS = ["Crucified-Earth", "Delirium-of-Oceans", "Aether Temples"]


def _search_item(item_id, name, artist, url, art_id, band_id=0):
    return {"type": "a", "id": item_id, "art_id": art_id, "img_id": None, "name": name,
            "band_id": band_id, "band_name": artist, "item_url_root": "https://bandcamp.com",
            "item_url_path": url, "img": f"https://f4.bcbits.com/img/a{art_id}_3.jpg",
            "tag_names": None}


def search_response(*items):
    """A Bandcamp search answer built from album item dicts."""
    rows = []
    for item in items:
        row = {"type": "a", "id": 0, "art_id": None, "img_id": None, "name": "", "band_id": 0,
               "band_name": "", "item_url_root": "", "item_url_path": "", "img": "", "tag_names": None}
        row.update(item)
        rows.append(row)
    return {"auto": {"results": rows}, "tag": {"matches": []}, "genre": {}}


SEARCH_VOID = search_response(
    _search_item(2698611330, "VOID", "NarGate", ALBUM_URL, 3170852420, band_id=3514238805)
)
SEARCH_ARTIST = search_response(
    _search_item(2698611330, "VOID", "NarGate", ALBUM_URL, 3170852420, band_id=3514238805),
    _search_item(4127935744, "Timesplitters 2 OST", "Graeme Norgate",
                 "https://graemenorgate.bandcamp.com/album/timesplitters-2-ost", 1905918136),
    _search_item(1000246563, "Second Sight", "Graeme Norgate",
                 "https://graemenorgate.bandcamp.com/album/second-sight", 2277615053),
)


def page_html(tralbum: dict, ld: dict | None = None, meta: dict | None = None, tags=()) -> str:
    """A minimal album page carrying the same data-tralbum / JSON-LD structures as Bandcamp's."""
    head = []
    for prop, content in (meta or {}).items():
        attr = "name" if prop == "description" else "property"
        head.append(f'<meta {attr}="{prop}" content="{html_mod.escape(content, quote=True)}">')
    if ld:
        head.append(f'<script type="application/ld+json">{json.dumps(ld)}</script>')
    data = html_mod.escape(json.dumps(tralbum), quote=True)
    tag_html = "".join(f'<a class="tag" href="https://bandcamp.com/discover/x">{html_mod.escape(t)}</a>' for t in tags)
    body = f'<div class="tralbum-tags">{tag_html}</div>' if tag_html else ""
    return f'<html><head>{"".join(head)}</head><body><div data-tralbum="{data}">{body}</div></body></html>'


NARGATE_TRALBUM = {
    "id": 2698611330,
    "artist": "NarGate",
    "album_release_date": "15 Mar 2023 00:00:00 GMT",
    "art_id": 3170852420,
    "url": ALBUM_URL,
    "item_type": "album",
    "current": {
        "id": 2698611330,
        "title": "VOID",
        "type": "album",
        "art_id": 3170852420,
        "release_date": "15 Mar 2023 00:00:00 GMT",
        "publish_date": "12 Mar 2023 22:44:24 GMT",
        "mod_date": "12 Mar 2023 22:44:24 GMT",
        "new_date": "12 Mar 2023 22:36:02 GMT",
        "credits": "Music by: Nargate\r\nmixed by: Isam Al-Maarri\r\n"
                   "mastered by: Patrick W. Engel at TEMPLE OF DISHARMONY August 2020",
        "about": None,
        "upc": None,
    },
    "trackinfo": [
        {"id": 3384897596, "title": "Crucified-Earth", "track_num": 1, "duration": 288.293, "artist": None},
        {"id": 1372981405, "title": "Delirium-of-Oceans", "track_num": 2, "duration": 275.28, "artist": None},
        {"id": 3256402105, "title": "Aether Temples", "track_num": 3, "duration": 295.03, "artist": None},
        {"id": 1271942221, "title": "Benighted Flames", "track_num": 4, "duration": 414.96, "artist": None},
    ],
}
NARGATE_LD = {
    "@type": "MusicAlbum",
    "@id": ALBUM_URL,
    "mainEntityOfPage": ALBUM_URL,
    "name": "VOID",
    "albumReleaseType": "AlbumRelease",
    "datePublished": "15 Mar 2023 00:00:00 GMT",
    "dateModified": "12 Mar 2023 22:44:24 GMT",
    "albumRelease": [
        {"@type": ["MusicRelease", "Product"], "@id": ALBUM_URL, "name": "VOID",
         "additionalProperty": [{"@type": "PropertyValue", "name": "item_id", "value": 2698611330},
                                {"@type": "PropertyValue", "name": "art_id", "value": 3170852420}],
         "image": ["https://f4.bcbits.com/img/a3170852420_10.jpg"]},
        {"@type": "MusicRelease", "@id": ALBUM_URL.replace("/album/void", "/track/crucified-earth")},
        {"@type": "MusicRelease", "@id": ALBUM_URL.replace("/album/void", "/track/delirium-of-oceans")},
        {"@type": "MusicRelease", "@id": ALBUM_URL.replace("/album/void", "/track/aether-temples")},
        {"@type": "MusicRelease", "@id": ALBUM_URL.replace("/album/void", "/track/benighted-flames")},
    ],
    "byArtist": {"@type": "MusicGroup", "name": "NarGate", "@id": "https://nargate.bandcamp.com"},
    "keywords": ["Black Metal", "Death Metal", "Metal", "oriental", "Germany"],
    "creditText": NARGATE_TRALBUM["current"]["credits"],
    "image": "https://f4.bcbits.com/img/a3170852420_10.jpg",
    "track": {"@type": "ItemList", "numberOfItems": 4, "itemListElement": [
        {"@type": "ListItem", "position": 1, "item": {
            "@type": "MusicRecording", "@id": "https://nargate.bandcamp.com/track/crucified-earth",
            "name": "Crucified-Earth", "duration": "P00H04M48S",
            "additionalProperty": [{"@type": "PropertyValue", "name": "track_id", "value": 3384897596}]}},
        {"@type": "ListItem", "position": 2, "item": {
            "@type": "MusicRecording", "@id": "https://nargate.bandcamp.com/track/delirium-of-oceans",
            "name": "Delirium-of-Oceans", "duration": "P00H04M35S",
            "additionalProperty": [{"@type": "PropertyValue", "name": "track_id", "value": 1372981405}]}},
        {"@type": "ListItem", "position": 3, "item": {
            "@type": "MusicRecording", "@id": "https://nargate.bandcamp.com/track/aether-temples",
            "name": "Aether Temples", "duration": "P00H04M55S",
            "additionalProperty": [{"@type": "PropertyValue", "name": "track_id", "value": 3256402105}]}},
        {"@type": "ListItem", "position": 4, "item": {
            "@type": "MusicRecording", "@id": "https://nargate.bandcamp.com/track/benighted-flames",
            "name": "Benighted Flames", "duration": "P00H06M54S",
            "additionalProperty": [{"@type": "PropertyValue", "name": "track_id", "value": 1271942221}]}},
    ]},
}
PAGE = page_html(
    NARGATE_TRALBUM,
    NARGATE_LD,
    meta={"og:title": "VOID, by NarGate", "og:description": "4 track album",
          "og:image": "https://f4.bcbits.com/img/a3170852420_5.jpg", "og:url": ALBUM_URL,
          "description": "VOID by NarGate, released 15 March 2023\n\n1. Crucified-Earth\n2. Delirium-of-Oceans\n"
                         "3. Aether Temples\n4. Benighted Flames"},
    tags=("black metal", "death metal", "metal", "oriental", "Germany"),
)
EMBED = ('<html><body><div data-player-data="' + html_mod.escape(json.dumps({
    "band_url": "https://nargate.bandcamp.com", "album_title": "VOID", "album_art_id": 3170852420,
    "artist": "NarGate", "subdomain": "nargate", "album_id": 2698611330, "linkback": ALBUM_URL,
}), quote=True) + '"></div></body></html>')


class FakeBandcamp:
    """Stands in for Bandcamp's network: records every call and answers with inline fake data."""

    def __init__(self, search=None, page=PAGE, embed=EMBED, search_error=None, page_error=None):
        self.calls: list[tuple[str, str, object]] = []
        self.search = SEARCH_VOID if search is None else search
        self.page = page
        self.embed = embed
        self.search_error = search_error
        self.page_error = page_error

    def __call__(self, method, url, body):
        self.calls.append((method, url, copy.deepcopy(body)))
        if method == "POST" and url == bc.SEARCH_URL:
            if self.search_error is not None:
                raise self.search_error
            if callable(self.search):
                return self.search(body)
            if isinstance(self.search, Exception):
                raise self.search
            return copy.deepcopy(self.search)
        if method == "GET":
            if self.page_error is not None:
                raise self.page_error
            if url == ALBUM_URL:
                if isinstance(self.page, Exception):
                    raise self.page
                return self.page
            if url == bc.EMBED_URL.format(album_id="2698611330"):
                return self.embed
            return None
        return None

    def urls(self, method=None):
        return [u for m, u, _ in self.calls if method is None or m == method]


def make_bandcamp(transport, **kwargs):
    return Bandcamp(transport, min_interval=0, retry_waits=(), **kwargs)


def make_catalogs(transport, enabled=True):
    return Catalogs(lambda url: None, lambda s: enabled and s == "bandcamp",
                    bandcamp=make_bandcamp(transport))


# --- URL tests -----------------------------------------------------------------------------


def test_album_urls_parse_and_normalize():
    link = album_link("https://nargate.bandcamp.com/album/void")
    assert link == AlbumLink("nargate", "void") and link.url == ALBUM_URL
    assert link.raw_id == "nargate/void"
    for variation in (
        "http://nargate.bandcamp.com/album/void",  # http is rewritten to https
        "https://NARGATE.bandcamp.com/album/void",
        "https://nargate.bandcamp.com/album/void/",
        "https://nargate.bandcamp.com/album/void?from=tralbum#a2698611330-buy",
        "  https://nargate.bandcamp.com/album/void  ",
    ):
        parsed = album_link(variation)
        assert parsed is not None and parsed.url == ALBUM_URL, variation
    assert album_link("https://artist-2.bandcamp.com/album/My_Album.2024") == AlbumLink("artist-2", "My_Album.2024")
    assert is_album_url(ALBUM_URL)


def test_invalid_and_unrelated_urls_are_refused():
    for bad in (
        None, "", "Kala", "https://nargate.bandcamp.com", "https://nargate.bandcamp.com/music",
        "https://nargate.bandcamp.com/track/void", "https://bandcamp.com/album/void",
        "https://www.bandcamp.com/album/void", "https://daily.bandcamp.com/album/void",
        "https://nargate.bandcamp.com.evil.com/album/void", "https://evil.com/album/void",
        "https://nargate.bandcamp.com@evil.com/album/void", "https://evil.com/nargate.bandcamp.com/album/void",
        "javascript:alert(1)", "file:///etc/passwd", "http://127.0.0.1/album/void",
        "http://[::1]/album/void", "https://nargate.bandcamp.com:8443/album/void",
        "https://nargate.bandcamp.com/album/", "https://nargate.bandcamp.com/album/a/b",
        "https://nargate.bandcamp.com/album/..", "https://nargate.bandcamp.com/album/.hidden",
        "https://nargate.bandcamp.com/album/void extra", "https://nargate.bandcamp.com\\@evil.com/album/void",
    ):
        assert album_link(bad) is None, bad
        assert not is_album_url(bad), bad


def test_redirect_hosts_and_art_hosts_are_allowlisted():
    assert trusted_url("https://nargate.bandcamp.com/album/void")
    assert trusted_url("https://bandcamp.com/EmbeddedPlayer/album=1/")
    for bad in ("http://nargate.bandcamp.com/album/void", "https://evil.com/album/void",
                "https://nargate.bandcamp.com@evil.com/album/void", "https://nargate.bandcamp.com:444/x",
                "https://www.bandcamp.com/x", "https://nargate.bandcamp.com.evil.com/x"):
        assert not trusted_url(bad), bad
    assert is_art_url("https://f4.bcbits.com/img/a3170852420_10.jpg")
    assert not is_art_url("https://evil.com/img/a3170852420_10.jpg")
    assert not is_art_url("http://f4.bcbits.com/img/a3170852420_10.jpg")
    assert not is_art_url("https://f4.bcbits.com/other/a.jpg")


def test_redirect_handler_refuses_other_hosts_and_insecure_hops():
    handler = _CheckedRedirects(trusted_url)
    req = urllib.request.Request(ALBUM_URL)
    for target in ("https://evil.example/album/x", "http://nargate.bandcamp.com/album/void"):
        with pytest.raises(ProviderError, match="redirect"):
            handler.redirect_request(req, None, 302, "Found", {}, target)
    allowed = handler.redirect_request(req, None, 302, "Found", {},
                                       "https://nargate.bandcamp.com/album/void?from=old")
    assert allowed.full_url.startswith("https://nargate.bandcamp.com/album/void")


def test_catalog_ids_for_bandcamp_are_stable_and_provider_specific():
    assert "bandcamp" in SOURCES
    assert is_catalog_id(RELEASE_ID) and is_catalog_id("bandcamp:nargate/void")
    assert catalog_raw_ok(RELEASE_ID) and catalog_raw_ok("bandcamp:nargate/void")
    assert not catalog_raw_ok("bandcamp:") and not catalog_raw_ok("bandcamp:../void")
    assert not catalog_raw_ok("bandcamp:nargate/../void")
    assert catalog_link_id(ALBUM_URL) == "bandcamp:nargate/void"
    assert catalog_link_id("https://evil.com/album/void") is None
    assert valid_release_id("2698611330") and valid_release_id("nargate/void") and not valid_release_id("x")


# --- Search tests --------------------------------------------------------------------------


def test_search_finds_the_nargate_void_release():
    transport = FakeBandcamp()
    found = make_bandcamp(transport).search("NarGate VOID")
    assert len(found) == 1
    r = found[0]
    assert r["id"] == RELEASE_ID and r["title"] == "VOID" and r["_artist"] == "NarGate"
    assert r["_source"] == "bandcamp" and r["_url"] == ALBUM_URL
    assert r["_cover"] == "https://f4.bcbits.com/img/a3170852420_10.jpg"
    assert r["release-group"]["primary-type"] == "Album"
    method, url, body = transport.calls[0]
    assert method == "POST" and url == bc.SEARCH_URL
    assert body == {"search_text": "NarGate VOID", "search_filter": "a", "full_page": False, "fan_id": None}


def test_artist_only_search_avoids_namesakes():
    transport = FakeBandcamp(search=SEARCH_ARTIST)
    found = make_bandcamp(transport).search("NarGate")
    assert [r["title"] for r in found] == ["VOID"]
    assert all(r["_artist"] == "NarGate" for r in found)  # Graeme Norgate's albums are not NarGate's


def test_album_only_search_returns_albums_and_drops_tracks():
    transport = FakeBandcamp(search=search_response(
        {"id": 11, "name": "Void", "band_name": "Savant", "item_url_path": "https://savantofficial.bandcamp.com/album/void", "art_id": 5},
        {"type": "t", "id": 12, "name": "Void Song", "band_name": "Savant", "item_url_path": "https://savantofficial.bandcamp.com/track/void-song"},
        {"id": 13, "name": "Void Mother", "band_name": "Obscure Sphinx", "item_url_path": "https://obscuresphinx.bandcamp.com/album/void-mother", "art_id": 6},
        {"id": 14, "name": "Kala", "band_name": "M.I.A.", "item_url_path": "https://mia.bandcamp.com/album/kala", "art_id": 7},
    ))
    found = make_bandcamp(transport).search("VOID")
    assert [r["title"] for r in found] == ["Void", "Void Mother"]
    assert all(r["id"].startswith("bandcamp:") for r in found)


def test_similar_artist_and_album_names_are_supported_without_false_matches():
    transport = FakeBandcamp(search=SEARCH_ARTIST)
    found = make_bandcamp(transport).search("Nargatee")  # a typo: fuzzy still finds NarGate
    assert any(r["title"] == "VOID" and r["_artist"] == "NarGate" for r in found)
    transport2 = FakeBandcamp(search=search_response(
        {"id": 21, "name": "Voide", "band_name": "Somebody", "item_url_path": "https://somebody.bandcamp.com/album/voide", "art_id": 1},
        {"id": 22, "name": "Kala", "band_name": "M.I.A.", "item_url_path": "https://mia.bandcamp.com/album/kala", "art_id": 2},
    ))
    found2 = make_bandcamp(transport2).search("Void")
    assert [r["title"] for r in found2] == ["Voide"]


def test_search_with_no_results_is_empty():
    transport = FakeBandcamp(search={"auto": {"results": []}, "tag": {"matches": []}, "genre": {}})
    assert make_bandcamp(transport).search("nothing at all") == []
    assert make_bandcamp(FakeBandcamp(search=search_response(
        {"id": 1, "name": "Kala", "band_name": "Other", "item_url_path": "https://other.bandcamp.com/album/kala", "art_id": 1}
    ))).search("zzzzzz") == []


def test_malformed_search_answers_are_reported_gracefully():
    for bad in ("not a dict", {"auto": {"results": "not a list"}}, {"error": True, "error_message": "bad"}):
        with pytest.raises(ProviderError):
            make_bandcamp(FakeBandcamp(search=bad)).search("NarGate")
    assert make_bandcamp(FakeBandcamp(search={"auto": {"results": [None, {"type": "t"}]}})).search("x") == []


def test_search_http_errors_and_retry_after():
    sleeps = []
    calls = []

    def busy(method, url, body):
        calls.append((method, url, body))
        raise ProviderError("Bandcamp is busy right now. Try again in a moment.", transient=True, retry_after=4.0)

    with pytest.raises(ProviderError):
        Bandcamp(busy, min_interval=0, retry_waits=(1.0, 2.0), sleep=sleeps.append).search("NarGate")
    assert len(calls) == 3 and sleeps == [4.0, 4.0]  # respects Retry-After, bounded

    calls.clear()

    def gone(method, url, body):
        calls.append((method, url, body))
        raise ProviderError("Bandcamp answered with an error (429)", transient=True, retry_after=None)

    sleeps.clear()
    with pytest.raises(ProviderError):
        Bandcamp(gone, min_interval=0, retry_waits=(1.0,), sleep=sleeps.append).search("NarGate")
    assert len(calls) == 2 and sleeps == [1.0]

    calls.clear()

    def refused(method, url, body):
        calls.append((method, url, body))
        raise ProviderError("Bandcamp answered with an error (403)")

    with pytest.raises(ProviderError):
        Bandcamp(refused, min_interval=0, retry_waits=(1.0,), sleep=sleeps.append).search("NarGate")
    assert len(calls) == 1  # not worth retrying


def test_http_send_json_handles_429_and_malformed_json(monkeypatch):
    from codetta.core import providers
    import email.message

    def busy(req, timeout):
        headers = email.message.Message()
        headers["Retry-After"] = "7"
        raise urllib.error.HTTPError(req.full_url, 429, "busy", headers, None)

    monkeypatch.setattr(providers._opener, "open", busy)
    with pytest.raises(ProviderError) as err:
        http_send_json(bc.SEARCH_URL, "UA", {}, service="Bandcamp")
    assert err.value.transient and err.value.retry_after == 7.0

    monkeypatch.setattr(providers._opener, "open", lambda req, timeout: io.BytesIO(b"{not json"))
    with pytest.raises(ProviderError, match="isn't JSON"):
        http_send_json(bc.SEARCH_URL, "UA", {}, service="Bandcamp")


def test_search_results_are_cached():
    transport = FakeBandcamp()
    client = make_bandcamp(transport)
    client.search("NarGate VOID")
    client.search("NarGate VOID")
    assert len(transport.calls) == 1


# --- Album parsing tests -------------------------------------------------------------------


def test_album_page_extracts_all_nargate_metadata():
    rel = parse_album_page(PAGE, ALBUM_URL)
    assert rel["id"] == RELEASE_ID and rel["title"] == "VOID" and rel["_artist"] == "NarGate"
    assert rel["_source"] == "bandcamp" and rel["_url"] == ALBUM_URL
    assert rel["date"] == "2023-03-15"  # release_date, never the 12 Mar publish/upload date
    assert rel["release-group"]["primary-type"] == "Album"
    assert rel["_cover"] == "https://f4.bcbits.com/img/a3170852420_10.jpg"
    assert is_art_url(rel["_cover"])
    assert rel["country"] == "" and rel["label-info"] == []

    tracks = release_tracks(rel)
    assert [(t.disc, t.position, t.title) for t in tracks] == [
        (1, 1, "Crucified-Earth"), (1, 2, "Delirium-of-Oceans"),
        (1, 3, "Aether Temples"), (1, 4, "Benighted Flames")]
    assert tracks[0].id == "bandcamp-track-3384897596"
    assert [round(t.length) for t in tracks] == [288, 275, 295, 415]
    assert all(t.id and t.id.startswith("bandcamp-") for t in tracks)

    album = album_tags(rel)
    assert album["album"] == ["VOID"] and album["albumartist"] == ["NarGate"]
    assert album["date"] == ["2023-03-15"]
    assert album["originaldate"] == [""]  # Bandcamp gives no explicit original release date
    assert album["releasecountry"] == [""]  # tags like "Germany" are never used as release country
    assert album["label"] == [] and album["catalognumber"] == []
    assert album["releasetype"] == ["album"] and album["releasestatus"] == [""]  # status is not exposed
    assert album["genre"] == ["Black Metal", "Death Metal", "Metal"]  # the top three Bandcamp tags

    tags = track_tags(rel, tracks[0], album)
    assert tags["title"] == ["Crucified-Earth"] and tags["artist"] == ["NarGate"]
    assert tags["tracknumber"] == ["1/4"] and tags["discnumber"] == ["1/1"]
    assert tags["composer"] == ["Nargate"] and tags["mixer"] == ["Isam Al-Maarri"]
    assert tags["engineer"] == ["Patrick W. Engel"]
    assert not [k for k in {**tags, **album} if k.startswith("musicbrainz_")]
    assert "isrc" not in tags and "label" not in tags and "catalognumber" not in tags
    assert summarize(rel)["source"] == "bandcamp" and summarize(rel)["has_cover"] is True


def test_json_ld_is_used_when_embedded_data_is_missing_or_broken():
    no_tralbum = re.sub(r'\sdata-tralbum="[^"]+"', "", PAGE)
    assert "data-tralbum" not in no_tralbum
    rel = parse_album_page(no_tralbum, ALBUM_URL)
    assert rel["id"] == RELEASE_ID and rel["title"] == "VOID" and rel["_artist"] == "NarGate"
    assert rel["date"] == "2023-03-15"  # JSON-LD datePublished is Bandcamp's release date, not dateModified
    assert [t.title for t in release_tracks(rel)] == [
        "Crucified-Earth", "Delirium-of-Oceans", "Aether Temples", "Benighted Flames"]
    assert [round(t.length) for t in release_tracks(rel)] == [288, 275, 295, 414]
    tags = track_tags(rel, release_tracks(rel)[0], album_tags(rel))
    assert tags["composer"] == ["Nargate"] and tags["mixer"] == ["Isam Al-Maarri"]
    assert album_tags(rel)["genre"] == ["Black Metal", "Death Metal", "Metal"]

    broken_tralbum = re.sub(r'data-tralbum="[^"]+"', 'data-tralbum="{not valid json"', PAGE)
    rel2 = parse_album_page(broken_tralbum, ALBUM_URL)
    assert rel2["title"] == "VOID" and len(release_tracks(rel2)) == 4


def test_embedded_data_is_used_when_json_ld_is_broken_or_missing():
    broken_ld = re.sub(r'<script type="application/ld\+json">.*?</script>',
                       '<script type="application/ld+json">{not json</script>', PAGE, flags=re.S)
    rel = parse_album_page(broken_ld, ALBUM_URL)
    assert rel["title"] == "VOID" and rel["date"] == "2023-03-15"
    assert len(release_tracks(rel)) == 4
    assert album_tags(rel)["genre"] == ["Black Metal", "Death Metal", "Metal"]  # HTML tag anchors fallback
    assert rel["_cover"].endswith("a3170852420_10.jpg")

    no_ld = re.sub(r'<script type="application/ld\+json">.*?</script>', "", PAGE, flags=re.S)
    rel2 = parse_album_page(no_ld, ALBUM_URL)
    assert rel2["title"] == "VOID" and len(release_tracks(rel2)) == 4


def test_broken_or_invalid_pages_raise():
    for bad in ("", "<html><body>nothing here</body></html>", "<not html at all",
                '<div data-tralbum="{bad"></div>'):
        with pytest.raises(ProviderError):
            parse_album_page(bad, ALBUM_URL)


def test_missing_optional_metadata_is_not_invented():
    html = '<div data-tralbum="{&quot;id&quot;:42,&quot;artist&quot;:&quot;Someone&quot;,&quot;current&quot;:{&quot;title&quot;:&quot;Minimal&quot;}}"></div>'
    rel = parse_album_page(html)
    assert rel["id"] == "bandcamp:42" and rel["title"] == "Minimal" and rel["_artist"] == "Someone"
    assert rel["date"] == "" and rel["status"] == ""
    assert rel["release-group"]["primary-type"] == ""  # Album / EP / Single wasn't stated
    assert rel["_cover"] == "" and rel["media"] == [] and rel["track-count"] is None
    assert rel["genres"] == [] and rel["relations"] == [] and rel["barcode"] == ""
    assert album_tags(rel)["originaldate"] == [""] and album_tags(rel)["releasecountry"] == [""]
    assert album_tags(rel)["releasetype"] == [] and album_tags(rel)["releasestatus"] == [""]


def test_dates_only_use_release_dates_and_do_not_confuse_upload_dates():
    assert parse_date("15 Mar 2023 00:00:00 GMT") == "2023-03-15"
    assert parse_date("2023-03-15") == "2023-03-15" and parse_date("2023") == "2023"
    assert parse_date("2023-03") == "2023-03" and parse_date("not a date") == ""
    html = ('<div data-tralbum="{&quot;id&quot;:7,&quot;artist&quot;:&quot;A&quot;,&quot;current&quot;:'
            '{&quot;title&quot;:&quot;T&quot;,&quot;publish_date&quot;:&quot;12 Mar 2023 22:00:00 GMT&quot;,'
            '&quot;mod_date&quot;:&quot;13 Mar 2023 22:00:00 GMT&quot;,&quot;new_date&quot;:&quot;11 Mar 2023 22:00:00 GMT&quot;}}"></div>')
    assert parse_album_page(html)["date"] == ""  # upload/publish/modification dates are never used
    ld_only_modified = page_html(
        {"id": 7, "artist": "A", "current": {"title": "T", "publish_date": "12 Mar 2023 22:00:00 GMT"}},
        {"@type": "MusicAlbum", "name": "T", "dateModified": "12 Mar 2023 22:00:00 GMT"})
    assert parse_album_page(ld_only_modified)["date"] == ""
    html2 = ('<div data-tralbum="{&quot;id&quot;:7,&quot;artist&quot;:&quot;A&quot;,&quot;current&quot;:'
             '{&quot;title&quot;:&quot;T&quot;,&quot;release_date&quot;:&quot;15 Mar 2023 00:00:00 GMT&quot;,'
             '&quot;publish_date&quot;:&quot;12 Mar 2023 22:00:00 GMT&quot;}}"></div>')
    assert parse_album_page(html2)["date"] == "2023-03-15"
    html3 = ('<div data-tralbum="{&quot;id&quot;:7,&quot;artist&quot;:&quot;A&quot;,&quot;current&quot;:'
             '{&quot;title&quot;:&quot;T&quot;,&quot;release_date&quot;:&quot;15 Mar 2023 00:00:00 GMT&quot;,'
             '&quot;original_release_date&quot;:&quot;1 Jan 2001 00:00:00 GMT&quot;}}"></div>')
    assert parse_album_page(html3)["release-group"]["first-release-date"] == "2001-01-01"


def test_credits_are_parsed_into_supported_roles_only():
    relations = parse_credits("Music by: Nargate\r\nmixed by: Isam Al-Maarri\nmastered by: Patrick W. Engel at STUDIO August 2020\nrandom: Ignored\nProduced by: A; B")
    assert [(r["type"], r["artist"]["name"]) for r in relations] == [
        ("composer", "Nargate"), ("mix", "Isam Al-Maarri"), ("engineer", "Patrick W. Engel"),
        ("producer", "A"), ("producer", "B")]
    assert parse_credits(None) == [] and parse_credits("no colon line") == []
    assert all(r["target-type"] == "artist" for r in relations)


def test_unrecognized_credits_are_retained_but_never_assigned_to_other_roles():
    text = "Music by: Nargate\nartwork by: Jane Doe\nThanks to: Everyone\nno colon note\nproducer:"
    relations, unmapped = parse_credits_detail(text)
    assert [(r["type"], r["artist"]["name"]) for r in relations] == [("composer", "Nargate")]
    assert unmapped == ["artwork by: Jane Doe", "Thanks to: Everyone", "no colon note", "producer:"]

    rel = parse_album_page(page_html({
        "id": 71, "artist": "Artist", "current": {"title": "Album", "credits": text},
        "trackinfo": [{"id": 1, "title": "Song", "track_num": 1, "duration": 60}],
    }))
    assert rel["_unmapped_credits"] == unmapped
    assert summarize(rel)["unmapped_credits"] == unmapped
    tags = track_tags(rel, release_tracks(rel)[0], album_tags(rel))
    assert tags["composer"] == ["Nargate"]
    assert not any("Jane Doe" in v for values in tags.values() for v in values)
    assert "comment" not in tags and "grouping" not in tags  # not shoved into unrelated tag fields


def test_artwork_falls_back_to_the_page_meta_image():
    html = ('<html><head><meta property="og:image" content="https://f4.bcbits.com/img/a123_10.jpg">'
            '<meta property="og:title" content="Album, by Artist"></head>'
            '<body><div data-tralbum="{&quot;id&quot;:9,&quot;artist&quot;:&quot;Artist&quot;,'
            '&quot;current&quot;:{&quot;title&quot;:&quot;Album&quot;},&quot;trackinfo&quot;:[]}"></div></body></html>')
    rel = parse_album_page(html)
    assert rel["_cover"] == "https://f4.bcbits.com/img/a123_10.jpg"
    bad = html.replace("https://f4.bcbits.com/img/a123_10.jpg", "https://evil.example/a.jpg")
    assert parse_album_page(bad)["_cover"] == ""  # untrusted image hosts are never used


def test_summary_from_item_ignores_non_albums_and_bad_links():
    good = SEARCH_VOID["auto"]["results"][0]
    assert summary_from_item(good)["id"] == RELEASE_ID
    assert summary_from_item({**good, "type": "t"}) is None
    assert summary_from_item({**good, "id": "x"}) is None
    assert summary_from_item({**good, "item_url_path": "https://evil.com/album/void"}) is None
    assert summary_from_item(None) is None


# --- Track matching tests (existing engine) -------------------------------------------------


def test_existing_track_pairing_handles_bandcamp_tracks():
    tracks = release_tracks(parse_album_page(PAGE, ALBUM_URL))
    files = [
        FileInfo(path="01.flac", title="Crucified-Earth", duration=288.3, tracknumber=1, discnumber=1),
        FileInfo(path="02.mp3", title="delirium of oceans", duration=275.3),  # normalized, no number
        FileInfo(path="03.m4a", title="Aether Temples", duration=295.0, tracknumber=4, discnumber=1),  # wrong number
        FileInfo(path="04.ogg", title="Random Local Song", tracknumber=99, discnumber=1),
    ]
    pairs = pair_files(files, tracks)
    assert pairs["01.flac"].track.title == "Crucified-Earth" and pairs["01.flac"].confidence == "high"
    assert pairs["02.mp3"].track.title == "Delirium-of-Oceans" and pairs["02.mp3"].confidence == "high"
    assert pairs["03.m4a"].track.title == "Aether Temples"  # title wins over the off number
    assert pairs["04.ogg"].track is None and pairs["04.ogg"].confidence == "none"
    used = {p.track.title for p in pairs.values() if p.track}
    assert "Benighted Flames" not in used  # the unmatched Bandcamp track is left spare

    missing_lengths = [FileInfo(path="a.flac", title="Crucified Earth")]
    assert pair_files(missing_lengths, tracks)["a.flac"].track.title == "Crucified-Earth"


def test_multi_disc_bandcamp_tracks_use_existing_disc_handling():
    html = ('<div data-tralbum="{&quot;id&quot;:50,&quot;artist&quot;:&quot;A&quot;,&quot;current&quot;:'
            '{&quot;title&quot;:&quot;Two Discs&quot;},&quot;trackinfo&quot;:['
            '{&quot;id&quot;:1,&quot;title&quot;:&quot;One&quot;,&quot;track_num&quot;:1,&quot;disc_num&quot;:1,&quot;duration&quot;:60},'
            '{&quot;id&quot;:2,&quot;title&quot;:&quot;Two&quot;,&quot;track_num&quot;:1,&quot;disc_num&quot;:2,&quot;duration&quot;:61}]}"></div>')
    rel = parse_album_page(html)
    tracks = release_tracks(rel)
    assert [(t.disc, t.position, t.title) for t in tracks] == [(1, 1, "One"), (2, 1, "Two")]
    pairs = pair_files([FileInfo(path="b.flac", title="Two", tracknumber=1, discnumber=2, duration=61)], tracks)
    assert pairs["b.flac"].track.title == "Two" and pairs["b.flac"].track.disc == 2


# --- Catalog tests --------------------------------------------------------------------------


def test_catalog_search_and_release_normalization():
    transport = FakeBandcamp()
    cat = make_catalogs(transport)
    found = cat.search("VOID", "NarGate", only="bandcamp")
    assert len(found) == 1 and found[0]["id"] == RELEASE_ID and found[0]["_source"] == "bandcamp"
    rel = cat.release(RELEASE_ID)
    assert rel["title"] == "VOID" and rel["_artist"] == "NarGate"
    assert [t.title for t in release_tracks(rel)] == [
        "Crucified-Earth", "Delirium-of-Oceans", "Aether Temples", "Benighted Flames"]
    # Search remembered the page URL: opening the release did not need the embedded player fallback.
    gets = transport.urls("GET")
    assert gets == [ALBUM_URL]
    assert not [u for u in transport.urls("POST") if "autocomplete" not in u]


def test_release_resolves_numeric_ids_through_the_embedded_player_and_caches():
    transport = FakeBandcamp()
    client = make_bandcamp(transport)
    cat = Catalogs(lambda url: None, lambda s: True, bandcamp=client)
    rel = cat.release(RELEASE_ID)
    assert rel["title"] == "VOID" and rel["id"] == RELEASE_ID
    assert transport.urls("GET") == [bc.EMBED_URL.format(album_id="2698611330"), ALBUM_URL]
    assert cat.release(RELEASE_ID) is rel and len(transport.calls) == 2  # cached, no second request
    assert client.release("2698611330")["title"] == "VOID"  # URL remembered now
    assert len([u for u in transport.urls("GET") if u == ALBUM_URL]) == 2


def test_release_by_slug_id_and_pasted_url_work_without_search():
    transport = FakeBandcamp(search_error=ProviderError("search is down"))
    cat = make_catalogs(transport)
    rel = cat.release("bandcamp:nargate/void")
    assert rel["id"] == RELEASE_ID and rel["title"] == "VOID"
    direct = cat.release_from_url("https://nargate.bandcamp.com/album/void?from=tralbum#a1")
    assert direct["id"] == RELEASE_ID
    assert cat.release(RELEASE_ID) is direct  # cached under the numeric ID
    assert transport.urls("POST") == [] and transport.urls("GET") == [ALBUM_URL, ALBUM_URL]


def test_catalog_cover_is_remembered_from_search_and_validated():
    transport = FakeBandcamp()
    cat = make_catalogs(transport)
    assert cat.cover(RELEASE_ID) == "https://f4.bcbits.com/img/a3170852420_10.jpg"  # release lookup
    calls = len(transport.calls)
    cat2 = make_catalogs(FakeBandcamp())
    found = cat2.search_text("bandcamp", "NarGate VOID")
    assert found[0]["_cover"].startswith("https://f4.bcbits.com/")
    assert cat2.cover(RELEASE_ID) == found[0]["_cover"]
    assert len(transport.calls) == calls


def test_catalog_missing_metadata_and_errors():
    transport = FakeBandcamp(page=None)
    cat = make_catalogs(transport)
    with pytest.raises(ProviderError, match="doesn't have that album"):
        cat.release(RELEASE_ID)
    with pytest.raises(ProviderError):
        make_catalogs(FakeBandcamp(page_error=ProviderError("Couldn't reach Bandcamp.", transient=True))).release(RELEASE_ID)
    off = make_catalogs(FakeBandcamp(), enabled=False)
    assert off.search("VOID", "NarGate") == []
    with pytest.raises(LookupError):
        off.release(RELEASE_ID)
    with pytest.raises(LookupError):
        off.release_from_url(ALBUM_URL)
    minimal = FakeBandcamp(page='<div data-tralbum="{&quot;id&quot;:42,&quot;artist&quot;:&quot;A&quot;,&quot;current&quot;:{&quot;title&quot;:&quot;T&quot;}}"></div>')
    cat_min = make_catalogs(minimal)
    rel = cat_min.release_from_url(ALBUM_URL)
    assert rel["id"] == "bandcamp:42" and rel["_cover"] == ""
    assert cat_min.cover("bandcamp:42") is None


def test_bandcamp_never_writes_musicbrainz_ids():
    rel = parse_album_page(PAGE, ALBUM_URL)
    album = album_tags(rel)
    for t in release_tracks(rel):
        assert not [k for k in track_tags(rel, t, album) if k.startswith("musicbrainz_")]
    assert not [k for k in album if k.startswith("musicbrainz_")]
    assert rel["id"].startswith("bandcamp:") and not re.match(r"^[0-9a-f-]{36}$", rel["id"].split(":", 1)[1])


# --- Connection tests -----------------------------------------------------------------------


def test_bandcamp_connection_is_off_by_default(tmp_path):
    store = ConnectionStore(tmp_path / "connections.json")
    entry = next(c for c in store.status()["connections"] if c["id"] == "bandcamp")
    assert not store.enabled("bandcamp") and not entry["enabled"]
    assert entry["hosts"] and entry["sends"] and "Unofficial public pages" in entry["summary"]
    assert store.locked_by("bandcamp") is None


def test_bandcamp_env_var_settings(monkeypatch):
    for name in ("OFFLINE", "BANDCAMP"):
        monkeypatch.delenv(f"CODETTA_{name}", raising=False)
    assert Settings.from_env().bandcamp is None
    monkeypatch.setenv("CODETTA_BANDCAMP", "on")
    assert Settings.from_env().bandcamp is True
    monkeypatch.setenv("CODETTA_OFFLINE", "on")
    monkeypatch.setenv("CODETTA_BANDCAMP", "off")
    s = Settings.from_env()
    assert s.offline is True and s.bandcamp is False


# --- API / integration tests -----------------------------------------------------------------


def _tag(path: Path, tags: dict[str, str]) -> None:
    audio = MutagenFile(str(path), easy=True)
    for key, value in tags.items():
        audio[key] = [value]
    audio.save()


def _embed_art(path: Path, data: bytes) -> None:
    audio = FLAC(str(path))
    pic = Picture()
    pic.data = data
    pic.mime = "image/png"
    pic.type = 3
    audio.clear_pictures()
    audio.add_picture(pic)
    audio.save()


@pytest.fixture
def nargate_dir(tmp_path):
    music = tmp_path / "music"
    album = music / "NarGate" / "VOID"
    album.mkdir(parents=True)
    for n, (src, title) in enumerate([("sample.flac", "Crucified-Earth"), ("sample.mp3", "Delirium-of-Oceans"),
                                      ("sample.m4a", "Aether Temples")], 1):
        dest = album / f"0{n}.{src.split('.')[1]}"
        shutil.copy2(FIXTURES_DIR / src, dest)
        _tag(dest, {"title": title, "tracknumber": str(n), "discnumber": "1", "album": "VOID", "albumartist": "NarGate"})
    return music


@pytest.fixture
def bandcamp_client(nargate_dir, tmp_path):  # noqa: F811
    opened = []

    def make(transport=None, enabled=None, art=None, **settings):
        transport = transport or FakeBandcamp()
        arts: list[str] = []

        def fetch_art(url):
            arts.append(url)
            if isinstance(art, Exception):
                raise art
            return art(url) if callable(art) else art

        app = create_app(Settings(music_dir=nargate_dir, config_dir=tmp_path / f"config-{len(opened)}", **settings),
                         fetch_mb=FakeMB(), fetch_art=fetch_art, fetch_bandcamp=transport)
        c = TestClient(app)
        c.__enter__()
        opened.append(c)
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        if enabled is None:
            enabled = {"bandcamp": True}
        c.put("/api/connections", json={"enabled": enabled})
        c.fake, c.art_calls = transport, arts
        return c

    yield make
    for c in opened:
        c.__exit__(None, None, None)


def test_direct_album_url_matching_uses_the_page_without_search(bandcamp_client):
    # Search is unavailable, yet pasting the album link still resolves it.
    transport = FakeBandcamp(search_error=ProviderError("Bandcamp search is down", transient=True))
    c = bandcamp_client(transport)
    res = c.post("/api/musicbrainz/search",
                 json={"folder": FOLDER, "release": "https://nargate.bandcamp.com/album/void?from=share#buy"})
    assert res.status_code == 200, res.text
    candidates = res.json()["candidates"]
    assert len(candidates) == 1
    cand = candidates[0]
    assert cand["id"] == RELEASE_ID and cand["source"] == "bandcamp"
    assert (cand["title"], cand["artist"]) == ("VOID", "NarGate")
    assert cand["date"] == "2023-03-15" and cand["track_count"] == 4
    assert cand["has_cover"] is True and cand["url"] == ALBUM_URL
    assert ("GET", ALBUM_URL) in {(m, u) for m, u, _ in transport.calls}
    assert not transport.urls("POST")  # no search request was made


def test_search_based_matching_and_candidate_scoring(bandcamp_client):
    transport = FakeBandcamp()
    c = bandcamp_client(transport)
    res = c.post("/api/musicbrainz/search",
                 json={"folder": FOLDER, "source": "bandcamp", "album": "VOID", "artist": "NarGate"})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["query"]["source"] == "bandcamp"
    assert [x["id"] for x in data["candidates"]] == [RELEASE_ID]
    assert data["candidates"][0]["score"] >= 70 and data["candidates"][0]["source"] == "bandcamp"
    assert transport.urls("POST") == [bc.SEARCH_URL]
    assert transport.urls("GET") == []  # search summaries don't fetch album pages


def test_auto_matching_falls_back_to_bandcamp_when_musicbrainz_is_off(bandcamp_client):
    transport = FakeBandcamp()
    c = bandcamp_client(transport, enabled={"bandcamp": True})
    data = c.post("/api/musicbrainz/search", json={"folder": FOLDER}).json()
    assert [x["id"] for x in data["candidates"]] == [RELEASE_ID]
    assert data["candidates"][0]["source"] == "bandcamp"
    assert c.get("/api/status").json()["matching"] is True


def test_the_bc_bang_searches_albums(bandcamp_client):
    transport = FakeBandcamp()
    c = bandcamp_client(transport)
    d = c.get("/api/catalog/search", params={"source": "bandcamp", "q": "NarGate VOID"}).json()
    a = d["albums"][0]
    assert a["id"] == RELEASE_ID and a["title"] == "VOID" and a["artist"] == "NarGate"
    assert a["url"] == ALBUM_URL and a["year"] == "" and a["type"] == "Album"
    assert a["id"].startswith("bandcamp:") and "in_library" in a
    assert c.get("/api/catalog/search", params={"source": "bandcamp", "q": "zzzzzz"}).json()["albums"] == []


def test_preview_pairs_tracks_and_selects_fields(bandcamp_client):
    transport = FakeBandcamp()
    c = bandcamp_client(transport)
    before = c.get("/api/track", params={"path": f"{FOLDER}/01.flac"}).json()["tags"]
    p = c.post("/api/musicbrainz/preview", json={
        "folder": FOLDER, "release": RELEASE_ID, "cover": "none",
        "fields": ["title", "artist", "album", "albumartist", "tracknumber", "date"],
    }).json()
    assert p["release"]["id"] == RELEASE_ID and p["release"]["source"] == "bandcamp"
    assert [t["title"] for t in p["tracks"]] == [
        "Crucified-Earth", "Delirium-of-Oceans", "Aether Temples", "Benighted Flames"]
    files = {f["path"].rsplit("/", 1)[1]: f for f in p["files"]}
    assert files["01.flac"]["track"]["title"] == "Crucified-Earth"
    assert files["02.mp3"]["track"]["title"] == "Delirium-of-Oceans"
    assert files["03.m4a"]["track"]["title"] == "Aether Temples"
    assert files["01.flac"]["changes"]["tracknumber"]["new"] == ["1/4"]
    assert set(files["01.flac"]["changes"]) <= {"title", "artist", "album", "albumartist", "tracknumber", "date"}
    assert "genre" not in p["fields"] and "genre" not in files["01.flac"]["changes"]
    assert any(g["id"] == "genre" and g["default"] is False for g in p["groups"])
    assert c.get("/api/track", params={"path": f"{FOLDER}/01.flac"}).json()["tags"] == before  # preview writes nothing


def test_preview_shows_genre_only_when_chosen(bandcamp_client):
    c = bandcamp_client()
    p = c.post("/api/musicbrainz/preview", json={
        "folder": FOLDER, "release": RELEASE_ID, "cover": "none", "genres": True,
        "fields": ["title", "genre"],
    }).json()
    changes = {f["path"].rsplit("/", 1)[1]: f["changes"] for f in p["files"]}
    assert changes["01.flac"]["genre"]["new"] == ["Black Metal", "Death Metal", "Metal"]


def test_apply_writes_tags_cover_and_undo_through_activity(bandcamp_client):
    c = bandcamp_client(art=png())
    res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": RELEASE_ID}).json()
    assert res["updated"] == 3 and res["failed"] == 0 and res["cover_error"] is None
    assert c.art_calls == ["https://f4.bcbits.com/img/a3170852420_10.jpg"]
    for name, title in [("01.flac", "Crucified-Earth"), ("02.mp3", "Delirium-of-Oceans"), ("03.m4a", "Aether Temples")]:
        t = c.get("/api/track", params={"path": f"{FOLDER}/{name}"}).json()["tags"]
        assert t["title"] == [title] and t["album"] == ["VOID"] and t["albumartist"] == ["NarGate"]
        assert t["tracknumber"][0].startswith(("1/", "2/", "3/")) and t["date"] == ["2023-03-15"]
        assert t["mixer"] == ["Isam Al-Maarri"] and t["composer"] == ["Nargate"]
        assert not [k for k in t if k.startswith("musicbrainz_")]
        assert c.get("/api/art", params={"path": f"{FOLDER}/{name}"}).status_code == 200
    entry = c.get("/api/activity").json()[0]
    assert entry["kind"] == "musicbrainz" and "VOID" in entry["message"] and entry["can_undo"]
    undo = c.post(f"/api/activity/{entry['id']}/undo").json()
    assert undo["undone"] == 3
    assert c.get("/api/track", params={"path": f"{FOLDER}/01.flac"}).json()["tags"]["title"] == ["Crucified-Earth"]


def test_bad_artwork_is_not_written(bandcamp_client):
    c = bandcamp_client(art=b"<svg></svg>")
    res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": RELEASE_ID}).json()
    assert res["cover_error"] and c.art_calls == ["https://f4.bcbits.com/img/a3170852420_10.jpg"]
    assert c.get("/api/art", params={"path": f"{FOLDER}/01.flac"}).status_code in (404, 200)


def test_preview_shows_unrecognized_credits_without_writing_them(bandcamp_client):
    tr = {"id": 77, "artist": "Artist",
          "current": {"title": "Album", "credits": "Music by: Composer\nartwork by: Jane Doe\nThanks to: Everyone"},
          "trackinfo": [{"id": 1, "title": "Crucified-Earth", "track_num": 1, "duration": 288.3}]}
    c = bandcamp_client(FakeBandcamp(page=page_html(tr)), art=png())
    p = c.post("/api/musicbrainz/preview", json={
        "folder": FOLDER, "release": "bandcamp:nargate/void", "cover": "none",
    }).json()
    assert p["release"]["unmapped_credits"] == ["artwork by: Jane Doe", "Thanks to: Everyone"]
    files = {f["path"].rsplit("/", 1)[1]: f for f in p["files"]}
    assert files["01.flac"]["changes"]["composer"]["new"] == ["Composer"]
    assert not {"comment", "grouping"} & set(files["01.flac"]["changes"])
    assert "comment" not in p["fields"] and "grouping" not in p["fields"]


def test_missing_bandcamp_fields_preserve_existing_tags_and_artwork(nargate_dir, tmp_path, bandcamp_client):  # noqa: F811
    path = tmp_path / "music" / FOLDER / "01.flac"
    _tag(path, {"title": "Crucified-Earth", "tracknumber": "1", "discnumber": "1", "album": "Old Album",
                "albumartist": "Old Artist", "artist": "Old Artist", "date": "1999", "genre": "Jazz",
                "comment": "Keep me", "composer": "Old Composer", "label": "Old Label",
                "releasestatus": "promo", "releasetype": "ep"})
    _embed_art(path, png())
    tr = {"id": 88, "artist": "New Artist", "current": {"title": "Partial Album"},
          "trackinfo": [{"id": 1, "title": "Crucified-Earth", "track_num": 1, "duration": 288.3}]}
    c = bandcamp_client(FakeBandcamp(page=page_html(tr)), art=png())
    before_art = c.get("/api/art", params={"path": f"{FOLDER}/01.flac"})
    assert before_art.status_code == 200
    body = {"folder": FOLDER, "release": "bandcamp:nargate/void", "cover": "all"}
    p = c.post("/api/musicbrainz/preview", json=body).json()
    assert p["release"]["date"] == "" and p["release"]["labels"] == []
    assert p["release"]["has_cover"] is False
    assert "unmapped_credits" not in p["release"]
    files = {f["path"].rsplit("/", 1)[1]: f for f in p["files"]}
    assert files["01.flac"]["cover"] is False and files["01.flac"]["has_art"] is True
    assert not {"date", "genre", "comment", "composer", "label", "originaldate", "releasetype", "releasestatus"} & set(
        files["01.flac"]["changes"])

    res = c.post("/api/musicbrainz/apply", json=body).json()
    assert res["cover_error"] is None and c.art_calls == []
    tags = c.get("/api/track", params={"path": f"{FOLDER}/01.flac"}).json()["tags"]
    assert tags["date"] == ["1999"] and tags["genre"] == ["Jazz"] and tags["comment"] == ["Keep me"]
    assert tags["composer"] == ["Old Composer"] and tags["label"] == ["Old Label"]
    assert tags["releasestatus"] == ["promo"] and tags["releasetype"] == ["ep"]
    assert tags["album"] == ["Partial Album"] and tags["artist"] == ["New Artist"]
    assert c.get("/api/art", params={"path": f"{FOLDER}/01.flac"}).content == before_art.content


def test_partially_populated_release_only_proposes_fields_it_has(nargate_dir, tmp_path, bandcamp_client):  # noqa: F811
    path = tmp_path / "music" / FOLDER / "01.flac"
    _tag(path, {"title": "Crucified-Earth", "tracknumber": "1", "discnumber": "1", "album": "Old Album",
                "albumartist": "Old Artist", "artist": "Old Artist", "date": "1999", "genre": "Jazz",
                "comment": "Keep me"})
    tr = {"id": 89, "artist": "New Artist",
          "current": {"title": "Dated Album", "release_date": "2 Feb 2020 00:00:00 GMT"},
          "trackinfo": [{"id": 1, "title": "Crucified-Earth", "track_num": 1, "duration": 288.3}]}
    c = bandcamp_client(FakeBandcamp(page=page_html(tr)), art=png())
    p = c.post("/api/musicbrainz/preview", json={
        "folder": FOLDER, "release": "bandcamp:nargate/void", "cover": "none",
    }).json()
    files = {f["path"].rsplit("/", 1)[1]: f for f in p["files"]}
    assert files["01.flac"]["changes"]["date"]["new"] == ["2020-02-02"]
    assert "genre" not in files["01.flac"]["changes"] and "comment" not in files["01.flac"]["changes"]
    assert p["release"]["date"] == "2020-02-02" and p["release"]["has_cover"] is False


def test_preview_and_apply_use_the_same_metadata(bandcamp_client):
    c = bandcamp_client(FakeBandcamp(), art=png())
    fields = ["title", "artist", "album", "albumartist", "tracknumber", "discnumber", "date",
              "genre", "composer", "mixer", "engineer"]
    body = {"folder": FOLDER, "release": RELEASE_ID, "fields": fields, "cover": "missing"}
    p = c.post("/api/musicbrainz/preview", json=body).json()
    assert p["release"]["date"] == "2023-03-15" and p["release"]["track_count"] == 4
    assert "unmapped_credits" not in p["release"]  # NarGate's credits all map to known roles
    expected = {f["path"]: {k: v["new"] for k, v in f["changes"].items()}
                for f in p["files"] if f.get("track") and f["changes"]}
    res = c.post("/api/musicbrainz/apply", json=body).json()
    assert res["updated"] == len(expected)
    for path, changes in expected.items():
        tags = c.get("/api/track", params={"path": path}).json()["tags"]
        for key, new in changes.items():
            assert tags.get(key) == new
    after = c.post("/api/musicbrainz/preview", json=body).json()
    changed_again = {f["path"]: f["changes"] for f in after["files"] if f["path"] in expected and f["changes"]}
    assert changed_again == {}


def test_cover_route_serves_bandcamp_artwork_from_the_server(bandcamp_client):
    transport = FakeBandcamp()
    c = bandcamp_client(transport, art=png())
    c.get("/api/catalog/search", params={"source": "bandcamp", "q": "NarGate"})
    calls = len(transport.calls)
    res = c.get(f"/api/musicbrainz/cover/{RELEASE_ID}?size=250")
    assert res.status_code == 200 and res.headers["content-type"].startswith("image/")
    assert c.art_calls == ["https://f4.bcbits.com/img/a3170852420_10.jpg"]
    assert len(transport.calls) == calls  # the remembered cover needed no extra page request


def test_invalid_artwork_from_bandcamp_is_not_served(bandcamp_client):
    c = bandcamp_client(art=b"not an image")
    res = c.get(f"/api/musicbrainz/cover/{RELEASE_ID}?size=250")
    assert res.status_code == 404


def test_direct_url_rejects_unrelated_and_private_addresses_without_fetching(bandcamp_client):
    transport = FakeBandcamp()
    c = bandcamp_client(transport)
    for bad in ("https://evil.com/album/void", "https://nargate.bandcamp.com@evil.com/album/void",
                "http://127.0.0.1/album/void", "https://nargate.bandcamp.com/track/void", "not a link"):
        res = c.post("/api/musicbrainz/search", json={"folder": FOLDER, "release": bad})
        assert res.status_code == 422, bad
    assert transport.calls == []


def test_disabled_bandcamp_is_never_called(bandcamp_client):
    transport = FakeBandcamp()
    c = bandcamp_client(transport, enabled={"musicbrainz": True})
    assert c.get("/api/connections").json()["connections"]
    bc_entry = next(x for x in c.get("/api/connections").json()["connections"] if x["id"] == "bandcamp")
    assert bc_entry["enabled"] is False
    assert c.post("/api/musicbrainz/search", json={"folder": FOLDER, "source": "bandcamp"}).status_code == 403
    assert c.get("/api/catalog/search", params={"source": "bandcamp", "q": "NarGate"}).status_code == 403
    assert c.post("/api/musicbrainz/search", json={"folder": FOLDER, "release": ALBUM_URL}).status_code == 403
    assert c.get(f"/api/musicbrainz/cover/{RELEASE_ID}?size=250").status_code == 403
    assert transport.calls == []


def test_explicit_enablement_and_env_lock(bandcamp_client):
    c = bandcamp_client(FakeBandcamp(), enabled={"bandcamp": True})
    entry = next(x for x in c.get("/api/connections").json()["connections"] if x["id"] == "bandcamp")
    assert entry["enabled"] is True and c.get("/api/status").json()["matching"] is True

    c2 = bandcamp_client(FakeBandcamp(), enabled={"bandcamp": False}, bandcamp=True)
    entry2 = next(x for x in c2.get("/api/connections").json()["connections"] if x["id"] == "bandcamp")
    assert entry2["enabled"] is True and entry2["locked_by"] == "CODETTA_BANDCAMP"
    c2.put("/api/connections", json={"enabled": {"bandcamp": False}})
    entry2 = next(x for x in c2.get("/api/connections").json()["connections"] if x["id"] == "bandcamp")
    assert entry2["enabled"] is True  # the env var wins and locks the switch


def test_offline_blocks_bandcamp_even_when_env_asks_for_it(bandcamp_client):
    transport = FakeBandcamp()
    c = bandcamp_client(transport, enabled={"bandcamp": True}, offline=True, bandcamp=True)
    data = c.get("/api/connections").json()
    entry = next(x for x in data["connections"] if x["id"] == "bandcamp")
    assert data["offline_locked"] and entry["enabled"] is False and entry["locked_by"] == "CODETTA_OFFLINE"
    res = c.get("/api/catalog/search", params={"source": "bandcamp", "q": "NarGate"})
    assert res.status_code == 403 and "CODETTA_OFFLINE" in res.json()["detail"]
    assert c.post("/api/musicbrainz/search", json={"folder": FOLDER, "release": ALBUM_URL}).status_code == 403
    assert transport.calls == []


def test_bandcamp_provider_error_answers_502_gracefully(bandcamp_client):
    transport = FakeBandcamp(search_error=ProviderError("Bandcamp is busy right now. Try again in a moment.", transient=True))
    c = bandcamp_client(transport)
    res = c.get("/api/catalog/search", params={"source": "bandcamp", "q": "NarGate"})
    assert res.status_code == 502 and "Bandcamp is busy" in res.json()["detail"]
    res = c.post("/api/musicbrainz/search", json={"folder": FOLDER, "source": "bandcamp", "album": "VOID", "artist": "NarGate"})
    assert res.status_code == 502 and "Bandcamp is busy" in res.json()["detail"]


# --- Regression tests -----------------------------------------------------------------------


def test_bandcamp_failure_keeps_other_catalog_results_and_parsing_failure_is_isolated():
    calls = []

    def deezer(url):
        calls.append(url)
        u = urllib.parse.urlparse(url)
        if u.netloc == "api.deezer.com" and u.path == "/search/album":
            return {"data": [{"id": 1, "title": "Kala", "artist": {"name": "M.I.A."},
                              "cover_xl": "https://cdn-images.dzcdn.net/c.jpg"}]}
        return None

    broken = FakeBandcamp(search_error=ProviderError("Bandcamp is down.", transient=True))
    cat = Catalogs(deezer, lambda s: s in ("deezer", "bandcamp"), bandcamp=make_bandcamp(broken))
    assert [r["id"] for r in cat.search("Kala", "M.I.A.")] == ["deezer:1"]  # Deezer survives
    assert any("api.deezer.com" in u for u in calls)
    with pytest.raises(ProviderError, match="Bandcamp is down"):
        cat.search("Kala", "M.I.A.", only="bandcamp")

    malformed_page = make_catalogs(FakeBandcamp(page="<html><body>changed structure</body></html>"))
    assert [r["id"] for r in malformed_page.search("VOID", "NarGate")] == [RELEASE_ID]
    with pytest.raises(ProviderError):
        malformed_page.release_from_url(ALBUM_URL)
    assert [r["id"] for r in malformed_page.search("VOID", "NarGate")] == [RELEASE_ID]


def test_bandcamp_search_works_with_discogs_disabled(bandcamp_client):
    c = bandcamp_client(FakeBandcamp(), enabled={"bandcamp": True})
    connections = {x["id"]: x for x in c.get("/api/connections").json()["connections"]}
    assert connections["bandcamp"]["enabled"] and not connections["discogs"]["enabled"]
    albums = c.get("/api/catalog/search", params={"source": "bandcamp", "q": "NarGate"}).json()["albums"]
    assert albums and albums[0]["id"] == RELEASE_ID


def test_deezer_and_itunes_behaviour_is_untouched_by_bandcamp():
    calls = []

    def fake(url):
        calls.append(url)
        u = urllib.parse.urlparse(url)
        if u.netloc == "api.deezer.com" and u.path == "/search/album":
            return {"data": [{"id": 302127, "title": "Kala", "artist": {"name": "M.I.A."}, "nb_tracks": 10,
                              "cover_xl": "https://cdn-images.dzcdn.net/c.jpg"}]}
        if u.netloc == "itunes.apple.com" and u.path == "/search":
            return {"results": [{"wrapperType": "collection", "collectionId": 1440857781, "collectionName": "Kala",
                                 "artistName": "M.I.A.", "trackCount": 10}]}
        return None

    cat = Catalogs(fake, lambda s: s in ("deezer", "itunes"), bandcamp=None)
    found = cat.search("Kala", "M.I.A.")
    assert {r["_source"] for r in found} == {"deezer", "itunes"}
    assert any("api.deezer.com" in u for u in calls) and any("itunes.apple.com" in u for u in calls)
    assert cat.search_text("deezer", "Kala")[0]["id"] == "deezer:302127"
    assert "bandcamp" not in {r["_source"] for r in found}
