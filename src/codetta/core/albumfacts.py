"""The small facts an album page shows beside the title: its record label, what kind of release it
is, the edition, whether it's explicit, how many discs. All read from the tags already in the files."""

from __future__ import annotations

import re

# MusicBrainz's release types, as Picard writes them to the "releasetype" tag. "album" itself says
# nothing on an album's page, so it's left out.
TYPES = ("single", "ep", "soundtrack", "compilation", "live", "remix", "dj-mix", "mixtape/street", "demo",
         "spokenword", "audiobook", "audio drama", "interview", "broadcast", "field recording")
_EDITION = re.compile(
    r"[(\[]([^()\[\]]*\b(?:edition|deluxe|remaster(?:ed)?|anniversary|expanded|bonus|version|reissue|mono|stereo|"
    r"collector'?s|special|limited|complete|super)\b[^()\[\]]*)[)\]]\s*$", re.I)
_SEP = re.compile(r"[;,|]")


def _values(tags: dict, key: str, split: bool = True) -> list[str]:
    v = tags.get(key)
    vals = v if isinstance(v, list) else ([v] if v else [])
    out, seen = [], set()
    for raw in vals:
        for part in (_SEP.split(str(raw)) if split else [str(raw)]):
            part = part.strip()
            if part and part.casefold() not in seen:
                seen.add(part.casefold())
                out.append(part)
    return out


def _first(tags: dict, key: str) -> str:
    v = _values(tags, key, split=False)
    return v[0] if v else ""


def edition(name: str) -> str:
    """ "Deluxe edition" from "Rumours (deluxe edition)": the bracket at the end of an album's name,
    when it names an edition."""
    m = _EDITION.search(name or "")
    if not m:
        return ""
    text = m.group(1).strip()
    return text[:1].upper() + text[1:]


def album_facts(name: str, songs: list[dict]) -> dict:
    """``songs``: each song's tags, in album order. The first song speaks for the album's own details."""
    first = songs[0] if songs else {}
    types = [t.lower() for t in _values(first, "releasetype")]
    kinds = [t for t in TYPES if t in types]
    if _first(first, "compilation") == "1" and "compilation" not in kinds:
        kinds.append("compilation")
    advisories = [_first(t, "itunesadvisory") for t in songs]
    explicit = "explicit" if any(a in ("1", "4") for a in advisories) else "clean" if advisories and all(a == "2" for a in advisories) else ""
    discs = {_first(t, "discnumber").split("/")[0] for t in songs} - {""}
    date = _first(first, "date")
    original = _first(first, "originaldate")[:4]
    return {
        "labels": _values(first, "label", split=False)[:3],
        "types": kinds,
        "edition": edition(name),
        "explicit": explicit,
        "discs": len(discs) if len(discs) > 1 else 0,
        "media": _first(first, "media"),
        "date": date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else "",
        "original": original if original.isdigit() and date[:4].isdigit() and original < date[:4] else "",
    }
