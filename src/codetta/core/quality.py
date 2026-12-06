"""Audio quality badges (Your music's album page): Hi-Res, Lossless, or a lossy format and its bitrate.

- **Hi-Res:** lossless above CD quality: more than 16 bits, or more than 48 kHz (and DSD).
- **Lossless:** CD quality FLAC, ALAC, WAV, AIFF, WavPack, Monkey's Audio, TrueAudio, WMA Lossless.
- **Lossy:** the format and its bitrate, like "MP3 320" or "AAC 256".

An album shows its lowest tier: an album with one MP3 in it isn't Lossless.
"""

from __future__ import annotations

LOSSLESS = {"flac", "oggflac", "wav", "aiff", "tta", "wavpack", "ape"}
DSD = {"dsf", "dff"}
NAMES = {"flac": "FLAC", "oggflac": "FLAC", "wav": "WAV", "aiff": "AIFF", "tta": "TTA", "wavpack": "WavPack", "ape": "APE",
         "mp3": "MP3", "mp2": "MP2", "ogg": "OGG", "opus": "Opus", "speex": "Speex", "mpc": "MPC", "wma": "WMA",
         "dsf": "DSD", "dff": "DSD"}
RANK = {"lossy": 1, "lossless": 2, "hires": 3}


def _khz(rate: int | None) -> str:
    return f"{rate / 1000:g} kHz" if rate else ""


def quality(track: dict) -> dict | None:
    """A song's badge: {"tier": "hires"|"lossless"|"lossy", "label", "detail", "kbps"}; None if unknown."""
    if not track or track.get("error"):
        return None
    fmt = (track.get("format") or "").lower()
    if not fmt:
        return None
    codec = (track.get("codec") or "").lower()
    bits, rate, bitrate = track.get("bits"), track.get("sample_rate"), track.get("bitrate")
    kbps = round(bitrate / 1000) if bitrate else 0
    if fmt == "m4a":
        name = "ALAC" if codec.startswith("alac") else "AAC"
    elif fmt == "wma" and "lossless" in codec:
        name = "WMA Lossless"
    else:
        name = NAMES.get(fmt, fmt.upper())
    lossless = fmt in LOSSLESS or name in ("ALAC", "WMA Lossless")
    if fmt in DSD:
        rate_txt = f"{rate / 1_000_000:g} MHz" if rate else ""
        return {"tier": "hires", "label": "Hi-Res", "detail": " · ".join(x for x in ("DSD", rate_txt) if x), "kbps": kbps}
    if lossless:
        hires = bool((bits and bits > 16) or (rate and rate > 48000))
        detail = " · ".join(x for x in (name, f"{bits}-bit" if bits else "", _khz(rate)) if x)
        return {"tier": "hires" if hires else "lossless", "label": "Hi-Res" if hires else "Lossless", "detail": detail, "kbps": kbps}
    label = f"{name} {kbps}" if kbps else name
    detail = " · ".join(x for x in (name, f"{kbps} kbps" if kbps else "", _khz(rate)) if x)
    return {"tier": "lossy", "label": label, "detail": detail, "kbps": kbps}


def album_quality(badges: list[dict | None]) -> dict | None:
    """An album's badge: its lowest song (the lowest bitrate, among lossy ones). ``mixed`` when songs differ."""
    known = [b for b in badges if b]
    if not known:
        return None
    low = min(known, key=lambda b: (RANK[b["tier"]], b["kbps"]))
    mixed = len({b["label"] for b in known}) > 1
    return {**low, "mixed": mixed}
