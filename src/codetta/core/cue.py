"""Albums kept as one audio file plus a .cue sheet (common for CD rips), and splitting them.

A cue sheet lists where each track starts in the big file ("INDEX 01 04:12:35", minutes,
seconds and CD frames, 75 to a second), with titles and performers. Players other than a few
desktop ones show such an album as one 70-minute track, so Codetta offers to split it:

- Lossless sources (FLAC, WAV, AIFF, Monkey's Audio, WavPack, TTA, ALAC) become FLAC tracks, cut
  at the exact sample (``atrim``); FLAC is lossless, so nothing is lost and the gaps between
  tracks stay gapless.
- Lossy sources (MP3, AAC, Ogg) are cut without re-encoding (``-c copy``), at the nearest frame.

Each track gets the cue's tags (and the big file's album tags and cover where the cue has none).
The routes stage the tracks in Recently deleted and move them into the album, and move the
original file and its cue to Recently deleted, so the whole split is one undoable set of moves.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

FRAMES = 75  # CD frames per second
MAX_CUE_BYTES = 256 * 1024
LOSSLESS_EXT = {".flac", ".wav", ".aif", ".aiff", ".aifc", ".ape", ".wv", ".tta"}
LOSSY_EXT = {".mp3": "mp3", ".m4a": "mp4", ".ogg": "ogg", ".oga": "ogg", ".opus": "ogg"}
LONG_SECONDS = 15 * 60  # a single "track" this long, next to a .cue, is an album in one file


@dataclass
class CueTrack:
    number: int
    title: str = ""
    performer: str = ""
    songwriter: str = ""
    isrc: str = ""
    start: int | None = None  # INDEX 01, in CD frames


@dataclass
class CueSheet:
    title: str = ""
    performer: str = ""
    songwriter: str = ""
    date: str = ""
    genre: str = ""
    catalog: str = ""
    disc: str = ""
    discs: str = ""
    files: list[str] = field(default_factory=list)
    tracks: list[CueTrack] = field(default_factory=list)

    @property
    def file(self) -> str:
        return self.files[0] if len(self.files) == 1 else ""

    def splittable(self) -> bool:
        """One audio file for the whole album, at least two tracks, each with a start in order."""
        starts = [t.start for t in self.tracks]
        return (len(self.files) == 1 and len(self.tracks) >= 2 and None not in starts
                and all(a < b for a, b in zip(starts, starts[1:])))


def decode(data: bytes) -> str:
    """Cue sheets are often in an old Windows code page rather than UTF-8."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


_TIME = re.compile(r"^(\d+):(\d{1,2}):(\d{1,2})$")


def frames(text: str) -> int | None:
    m = _TIME.match(text.strip())
    if not m:
        return None
    mm, ss, ff = (int(x) for x in m.groups())
    return (mm * 60 + ss) * FRAMES + ff if ss < 60 and ff < FRAMES else None


def _words(line: str) -> list[str]:
    try:
        return shlex.split(line, posix=True)
    except ValueError:  # an unbalanced quote: split on spaces instead
        return line.replace('"', " ").split()


def parse(text: str) -> CueSheet:
    sheet = CueSheet()
    track: CueTrack | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        words = _words(line)
        if not words:
            continue
        cmd, args = words[0].upper(), words[1:]
        value = " ".join(args).strip()
        if cmd == "FILE" and args:
            sheet.files.append(args[0] if len(args) < 3 else " ".join(args[:-1]))
        elif cmd == "TRACK" and args:
            try:
                number = int(args[0])
            except ValueError:
                continue
            if len(args) > 1 and args[1].upper() != "AUDIO":
                track = None  # a data track (enhanced CDs): not music
                continue
            track = CueTrack(number)
            sheet.tracks.append(track)
        elif cmd == "INDEX" and len(args) >= 2 and track is not None:
            if args[0] in ("01", "1") and track.start is None:
                track.start = frames(args[1])
        elif cmd in ("TITLE", "PERFORMER", "SONGWRITER"):
            target = track if track is not None else sheet
            setattr(target, cmd.lower(), value)
        elif cmd == "ISRC" and track is not None:
            track.isrc = value
        elif cmd == "CATALOG" and track is None:
            sheet.catalog = value
        elif cmd == "REM" and args and track is None:
            key, rest = args[0].upper(), " ".join(args[1:]).strip()
            if key == "DATE":
                sheet.date = rest
            elif key == "GENRE":
                sheet.genre = rest
            elif key == "DISCNUMBER":
                sheet.disc = rest
            elif key == "TOTALDISCS":
                sheet.discs = rest
    return sheet


def read(path: Path) -> CueSheet:
    if path.stat().st_size > MAX_CUE_BYTES:
        raise ValueError("too big to be a cue sheet")
    return parse(decode(path.read_bytes()))


def audio_for(sheet: CueSheet, names: list[str]) -> str | None:
    """The folder's file the cue is about: its FILE line, or a file with the same name and another
    extension (the cue says "album.wav", the file was converted to "album.flac" since)."""
    wanted = sheet.file.replace("\\", "/").rsplit("/", 1)[-1]
    if not wanted:
        return None
    by_name = {n.casefold(): n for n in names}
    if wanted.casefold() in by_name:
        return by_name[wanted.casefold()]
    stem = wanted.rsplit(".", 1)[0].casefold()
    same = [n for n in names if n.rsplit(".", 1)[0].casefold() == stem]
    return same[0] if len(same) == 1 else None


def is_lossless(name: str, codec: str = "") -> bool:
    ext = Path(name).suffix.lower()
    return ext in LOSSLESS_EXT or (ext == ".m4a" and codec == "alac")


def can_split(name: str, codec: str = "") -> bool:
    return is_lossless(name, codec) or Path(name).suffix.lower() in LOSSY_EXT


@dataclass
class Piece:
    number: int
    name: str  # the new file's name
    start: int  # CD frames
    end: int | None  # CD frames (None: to the end of the file)
    tags: dict[str, list[str]]


def track_tags(sheet: CueSheet, t: CueTrack, album: dict[str, list[str]]) -> dict[str, list[str]]:
    """The cue's tags for one track; the big file's album tags (``album``) where the cue has none."""
    total = len(sheet.tracks)
    tags = {k: list(v) for k, v in album.items() if v}
    pairs = {
        "title": t.title, "artist": t.performer or sheet.performer, "album": sheet.title,
        "albumartist": sheet.performer, "composer": t.songwriter or "", "isrc": t.isrc,
        "date": sheet.date, "genre": sheet.genre, "barcode": sheet.catalog if sheet.catalog.strip("0") else "",
        "tracknumber": f"{t.number}/{total}",
        "discnumber": f"{sheet.disc}/{sheet.discs}" if sheet.disc and sheet.discs else sheet.disc,
    }
    for key, value in pairs.items():
        if value.strip():
            tags[key] = [value.strip()]
    tags.setdefault("title", [f"Track {t.number}"])
    return tags


def pieces(sheet: CueSheet, out_ext: str, album: dict[str, list[str]], safe_name) -> list[Piece]:
    out = []
    for i, t in enumerate(sheet.tracks):
        end = sheet.tracks[i + 1].start if i + 1 < len(sheet.tracks) else None
        tags = track_tags(sheet, t, album)
        name = f"{t.number:02d} {safe_name(tags['title'][0])}"[:180] + out_ext
        out.append(Piece(t.number, name, t.start or 0, end, tags))
    return out


def ffmpeg_args(ffmpeg: str, src: Path, piece: Piece, out: Path, lossless: bool, sample_rate: int, bits: int) -> list[str]:
    """One track out of the big file. Lossless: decoded and cut at the exact sample, saved as FLAC
    with the source's bit depth. Lossy: the stream copied as it is, cut at the nearest frame."""
    base = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    if lossless:
        start = round(piece.start * sample_rate / FRAMES)
        trim = f"atrim=start_sample={start}" + (f":end_sample={round(piece.end * sample_rate / FRAMES)}" if piece.end else "")
        fmt = ["-sample_fmt", "s16"] if bits <= 16 else ["-sample_fmt", "s32", "-bits_per_raw_sample", str(min(bits, 24))]
        return [*base, "-i", str(src), "-map", "0:a:0", "-af", f"{trim},asetpts=PTS-STARTPTS",
                "-c:a", "flac", *fmt, "-map_metadata", "-1", "-f", "flac", str(out)]
    seconds = lambda f: f"{f / FRAMES:.6f}"
    span = ["-ss", seconds(piece.start)] + (["-to", seconds(piece.end)] if piece.end else [])
    muxer = LOSSY_EXT[src.suffix.lower()]
    return [*base, "-i", str(src), *span, "-map", "0:a:0", "-c", "copy", "-map_metadata", "-1", "-f", muxer, str(out)]
