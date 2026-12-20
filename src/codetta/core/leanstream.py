"""Songs for the in-browser player without the pictures inside them, so the sound starts sooner.

A FLAC keeps its embedded cover before the first bit of audio, and an MP3 its ID3 tag (with the
cover) the same way: a 3 MB picture means a phone downloads 3 MB before it can play a note. The
player already shows the cover from /api/art, so it doesn't need that copy. This hands out the same
song without it: a FLAC with its PICTURE blocks left out of the header (everything else, and every
byte of audio, as it is), or an MP3 from its first audio frame. Nothing on disk changes, and byte
ranges (seeking) work on the lean version as on any file.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

LEAN_FROM = 256 * 1024  # leave a small header alone: not worth the trouble


@dataclass(frozen=True)
class Lean:
    head: bytes  # the new start of the file (b"" when the file simply starts later)
    skip: int  # where the original's bytes take over after ``head``
    size: int  # the whole lean file's length

    def ranges(self, start: int, end: int):
        """(source, offset, length) pieces for bytes ``start``..``end`` (inclusive) of the lean file:
        source "head" (from ``head``) or "file" (from the original, at its own offset)."""
        out = []
        if start < len(self.head):
            stop = min(end + 1, len(self.head))
            out.append(("head", start, stop - start))
            start = stop
        if start <= end:
            out.append(("file", self.skip + start - len(self.head), end + 1 - start))
        return out


def _flac(f, size: int) -> Lean | None:
    if f.read(4) != b"fLaC":
        return None
    blocks: list[tuple[int, bytes]] = []  # (type, body)
    dropped = 0
    while True:
        h = f.read(4)
        if len(h) < 4:
            return None
        last, kind, length = h[0] & 0x80, h[0] & 0x7F, int.from_bytes(h[1:4], "big")
        if kind == 6:  # PICTURE
            f.seek(length, os.SEEK_CUR)
            dropped += 4 + length
        else:
            body = f.read(length)
            if len(body) < length:
                return None
            blocks.append((kind, body))
        if last:
            break
        if len(blocks) > 1000:
            return None
    audio = f.tell()
    if dropped < LEAN_FROM or not blocks or blocks[0][0] != 0:  # STREAMINFO must lead
        return None
    head = bytearray(b"fLaC")
    for i, (kind, body) in enumerate(blocks):
        head += bytes([kind | (0x80 if i == len(blocks) - 1 else 0)]) + len(body).to_bytes(3, "big") + body
    return Lean(bytes(head), audio, len(head) + size - audio)


def _mp3(f, size: int) -> Lean | None:
    h = f.read(10)
    if len(h) < 10 or h[:3] != b"ID3":
        return None
    length = (h[6] & 0x7F) << 21 | (h[7] & 0x7F) << 14 | (h[8] & 0x7F) << 7 | (h[9] & 0x7F)
    skip = 10 + length + (10 if h[5] & 0x10 else 0)  # a footer follows when the flag says so
    if skip < LEAN_FROM or skip >= size:
        return None
    return Lean(b"", skip, size - skip)


def lean(path: Path) -> Lean | None:
    """How to hand out ``path`` without its embedded pictures, or None (nothing worth leaving out)."""
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            ext = path.suffix.lower()
            if ext == ".flac":
                return _flac(f, size)
            if ext == ".mp3":
                return _mp3(f, size)
    except OSError:
        return None
    return None
