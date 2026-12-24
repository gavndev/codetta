"""One copy of an album taking the place of another (the Inbox's Replace, and Soulseek upgrades).

Which songs are the same in both copies, and which copy sounds better. A track here is what the
library index keeps for a file: its format, length and tags.
"""

from __future__ import annotations

from codetta.core import quality as audio_quality
from codetta.core.index import sfold
from codetta.core.musicbrainz import number

CLOSE = 30  # seconds: the same title further apart than this is another version (live, extended)
KBPS = 32  # a smaller difference than this isn't worth mentioning


def as_track(meta) -> dict:
    """A file's TrackMetadata the way the index keeps it."""
    return {"format": meta.format, "codec": meta.codec, "bits": meta.bits_per_sample, "sample_rate": meta.sample_rate,
            "bitrate": meta.bitrate, "duration": meta.duration, "tags": meta.tags}


def _one(track: dict, key: str) -> str:
    v = (track.get("tags") or {}).get(key) or ""
    return str(v if isinstance(v, str) else v[0] if v else "").strip()


def _title(track: dict) -> str:
    text = sfold(_one(track, "title"))
    return "".join(c for c in text if c.isalnum()) or text


def _place(track: dict) -> tuple[int, int] | None:
    n = number(_one(track, "tracknumber"))
    return (number(_one(track, "discnumber")) or 1, n) if n else None


def _apart(a: dict, b: dict) -> float:
    return abs(a["duration"] - b["duration"]) if a.get("duration") and b.get("duration") else 0.0


def pair_songs(old: dict[str, dict], new: dict[str, dict]) -> dict[str, str]:
    """Which song of ``new`` is which of ``old`` (path -> track, both): old path -> new path. By title
    first; by place on the album only when the lengths agree too (a title spelled another way)."""
    pairs: dict[str, str] = {}
    left = dict(new)

    def go(same) -> None:
        for path, track in old.items():
            if path in pairs:
                continue
            fits = [(_apart(track, t), p) for p, t in left.items() if same(track, t)]
            if fits:
                pairs[path] = min(fits)[1]
                del left[pairs[path]]

    def titled(a: dict, b: dict) -> bool:
        return bool(_title(a)) and _title(a) == _title(b) and _apart(a, b) <= CLOSE

    def placed(a: dict, b: dict) -> bool:
        return _place(a) is not None and _place(a) == _place(b)

    go(lambda a, b: titled(a, b) and placed(a, b))
    go(titled)
    go(lambda a, b: placed(a, b) and a.get("duration") and b.get("duration") and _apart(a, b) <= 2)
    return pairs


def sounds_like(track: dict) -> str:
    """One song's quality in a word or two: "MP3 320", "FLAC", "Hi-Res FLAC" ("" when it can't be told)."""
    q = audio_quality.quality(track)
    return _label(q) if q else ""


def _label(q: dict) -> str:
    """"MP3 320", "FLAC", "Hi-Res FLAC"."""
    if q["tier"] == "lossy":
        return q["label"]
    name = q["detail"].split(" · ")[0]
    return f"Hi-Res {name}" if q["tier"] == "hires" else name


def compare(old: list[dict], new: list[dict]) -> dict | None:
    """How the new copy sounds next to the old: {"old": "MP3 192", "new": "FLAC", "verdict": "better"}.
    Verdicts: better, worse, same, or "other" (two lossy formats, which bitrates can't compare)."""
    a = audio_quality.album_quality([audio_quality.quality(t) for t in old])
    b = audio_quality.album_quality([audio_quality.quality(t) for t in new])
    if not a or not b:
        return None
    by = audio_quality.RANK[b["tier"]] - audio_quality.RANK[a["tier"]]
    if not by and a["tier"] == "lossy":
        if a["label"].split(" ")[0] != b["label"].split(" ")[0]:
            return {"old": _label(a), "new": _label(b), "verdict": "other"}
        by = b["kbps"] - a["kbps"] if abs(b["kbps"] - a["kbps"]) >= KBPS else 0
    return {"old": _label(a), "new": _label(b), "verdict": "better" if by > 0 else "worse" if by < 0 else "same"}
