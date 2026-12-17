"""Animated covers: a short looping video in place of an album's still cover.

Where an album's animated cover comes from, first that works:

1. **Apple Music's motion cover**, only while the "Apple Music animated covers" connection is on.
   The album is found with the iTunes search (the exact title, by the same artist: a wrong
   animated cover is worse than none), its music.apple.com page names the motion cover, and
   its H.264 version is saved (every browser plays it; Firefox and most Android browsers
   can't play HEVC) once, to ``motion-covers/`` in the config folder. It's never streamed from
   Apple. An album Apple has none for is remembered for a month, so it isn't asked again every
   time it plays. Removing one for an album (a wrong match) is remembered for good. They're kept
   up to 2 GB; past that, the ones played longest ago go (and come back if their album does).
2. **Your own video** in the album folder: ``cover.mp4`` (or .webm/.m4v/.mov, or named
   folder/front), offline too.

With neither, the page shows the still cover as always: the picture inside the files, then the
one in the folder (``/api/art``). Apple has no official way to get these, so a change on their
side only means step 1 finds nothing until Codetta follows; nothing else depends on it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterable
from pathlib import Path

from codetta.core.catalogs import same_album
from codetta.core.index import sfold

VIDEO_NAMES = ("cover", "folder", "front")
VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
MAX_VIDEO_BYTES = 40 * 1024 * 1024  # Apple's run ~2-8 MB; a cap on what is kept
MAX_SECONDS = 60
MISS_SECONDS = 30 * 24 * 3600  # "Apple has no motion cover for this album" is believed this long
FAIL_SECONDS = 3600  # Apple couldn't be reached, or the download failed: try again after this
DISC_FOLDER = re.compile(r"^(cd|disc|disk)[\s_.-]*\d+\b", re.IGNORECASE)
PAGE_HOST = "music.apple.com"
VIDEO_HOST = "mvod.itunes.apple.com"
WANT_PIXELS = 700  # the smallest square at least this big: sharp in the player, a few MB to keep
MAX_CACHE_BYTES = 2 * 1024 ** 3  # Apple's kept videos, at most (~300 albums): the least played go first
FIND_PAUSE = 8.0  # s between albums while the whole library is looked through (gentle on Apple)
FIND_FILL = 0.8  # looking through the library stops with the kept videos at this share of their cap


def _https_on(url: str, host: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.hostname == host


def motion_url(page: str) -> str | None:
    """The square motion cover's stream (an HLS playlist) named in a music.apple.com album page."""
    at = page.find('"motionDetailSquare"')
    if at < 0:
        return None
    found = re.search(r'"video"\s*:\s*"(https://[^"\\]+?\.m3u8)"', page[at:at + 4000])
    if not found:
        return None
    url = found.group(1)
    return url if _https_on(url, VIDEO_HOST) else None


def pick_stream(playlist: str, base: str) -> str | None:
    """From the motion cover's master playlist: the H.264 version to keep. The smallest square at
    least WANT_PIXELS wide (the biggest there is if none are), the lightest of equals."""
    lines = playlist.splitlines()
    found: list[tuple[int, int, str]] = []
    for i, line in enumerate(lines[:-1]):
        if not line.startswith("#EXT-X-STREAM-INF:") or "avc1" not in line:
            continue
        size = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
        rate = re.search(r"BANDWIDTH=(\d+)", line)
        uri = lines[i + 1].strip()
        if not size or not uri or uri.startswith("#"):
            continue
        url = urllib.parse.urljoin(base, uri)
        if _https_on(url, VIDEO_HOST):
            found.append((int(size.group(1)), int(rate.group(1)) if rate else 0, url))
    if not found:
        return None
    big = [f for f in found if f[0] >= WANT_PIXELS]
    return min(big, key=lambda f: (f[0], f[1]))[2] if big else max(found, key=lambda f: (f[0], -f[1]))[2]


def is_video(path: Path) -> bool:
    """A real MP4/MOV (an ``ftyp`` box) or WebM (EBML) file, not something named like one."""
    try:
        with path.open("rb") as f:
            head = f.read(12)
    except OSError:
        return False
    return head[4:8] == b"ftyp" or head[:4] == b"\x1a\x45\xdf\xa3"


def whole_file(playlist: str, base: str) -> str | None:
    """Apple's video playlists cut one fragmented MP4 into byte ranges. That one file, downloaded
    whole, plays in every browser as it is, so neither ffmpeg nor an HLS player is needed. None if
    the playlist names more than one file (then ``ffmpeg_save``)."""
    uris = set(re.findall(r'#EXT-X-MAP:.*?URI="([^"]+)"', playlist))
    uris |= {ln.strip() for ln in playlist.splitlines() if ln.strip() and not ln.startswith("#")}
    if len(uris) != 1:
        return None
    url = urllib.parse.urljoin(base, uris.pop())
    return url if _https_on(url, VIDEO_HOST) else None


def download_save(fetch_text: Callable[[str], str | None], fetch_bytes: Callable[[str], bytes | None],
                  url: str, dest: Path) -> bool:
    """Save the stream at ``url`` as one MP4 file over plain https (see ``whole_file``). Written
    beside it first, so a failure leaves nothing."""
    whole = whole_file(fetch_text(url) or "", url)
    if not whole:
        return False
    data = fetch_bytes(whole)
    if not data or len(data) > MAX_VIDEO_BYTES:
        return False
    part = dest.with_name(dest.name + ".part")
    try:
        part.write_bytes(data)
        if not is_video(part):
            return False
        os.replace(part, dest)
        return True
    except OSError:
        return False
    finally:
        part.unlink(missing_ok=True)


def ffmpeg_save(ffmpeg: str, url: str, dest: Path, user_agent: str) -> bool:
    """Save an HLS stream's video to ``dest`` as MP4 (copied, not re-encoded: cheap on a Raspberry Pi).
    Only https, at most a minute and MAX_VIDEO_BYTES; written beside it first, so a failure leaves nothing."""
    part = dest.with_name(dest.name + ".part")
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-protocol_whitelist", "https,tls,tcp,crypto", "-user_agent", user_agent,
           "-i", url, "-map", "0:v:0", "-an", "-c", "copy", "-t", str(MAX_SECONDS), "-fs", str(MAX_VIDEO_BYTES),
           "-movflags", "+faststart", "-f", "mp4", str(part)]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=180, check=False)  # noqa: S603 - fixed arguments, checked https URL
        if done.returncode != 0 or not is_video(part) or part.stat().st_size < 1000:
            return False
        os.replace(part, dest)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        part.unlink(missing_ok=True)


class MotionCovers:
    def __init__(self, cache_dir: Path, apple_on: Callable[[], bool],
                 find_albums: Callable[[str, str], list[dict]], fetch_text: Callable[[str], str | None],
                 save: Callable[[str, Path], bool]) -> None:
        self.cache_dir = cache_dir
        self.apple_on = apple_on
        self.find_albums = find_albums  # (album, artist) -> iTunes albums, best first ({"title", "artist", "url"})
        self.fetch_text = fetch_text  # url -> the page or playlist, None if it isn't there
        self.save = save  # (stream url, file) -> saved?
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        self._one_at_a_time = threading.Semaphore(1)  # a grid of new albums asks Apple one by one

    # --- Your own --------------------------------------------------------------------------------

    @staticmethod
    def own(folder: Path) -> Path | None:
        """``cover.mp4`` and friends in the album folder (or the one above a disc folder)."""
        folders = [folder]
        if DISC_FOLDER.match(folder.name):
            folders.append(folder.parent)
        for base in folders:
            try:
                names = {e.name.lower(): e.name for e in os.scandir(base) if e.is_file(follow_symlinks=False)}
            except OSError:
                continue
            for stem in VIDEO_NAMES:
                for ext in VIDEO_TYPES:
                    real = names.get(stem + ext)
                    if real and is_video(base / real):
                        return base / real
        return None

    # --- Apple Music -----------------------------------------------------------------------------

    @staticmethod
    def key(artist: str, album: str) -> str:
        return hashlib.sha1(f"{sfold(artist)}\x1f{sfold(album)}".encode()).hexdigest()[:24]

    def _files(self, artist: str, album: str) -> tuple[Path, Path, Path]:
        k = self.key(artist, album)
        return self.cache_dir / f"{k}.mp4", self.cache_dir / f"{k}.none", self.cache_dir / f"{k}.off"

    def apple(self, artist: str, album: str, fetch: bool = False) -> Path | None:
        """Apple's motion cover for the album, if kept already; with ``fetch``, looked for now when it
        isn't (seconds: the page, then the video). None while the connection is off."""
        if not self.apple_on() or not sfold(album) or not sfold(artist):
            return None
        hit, miss, off = self._files(artist, album)
        if off.exists():
            return None
        if hit.exists():
            self._used(hit)
            return hit
        if not fetch or self._believed(miss):
            return None
        with self._guard:
            lock = self._locks.setdefault(hit.name, threading.Lock())
        with lock, self._one_at_a_time:  # the same album asked twice is fetched once
            if hit.exists():
                return hit
            if self._believed(miss):
                return None
            found = self._find(artist, album, hit)
            if found is None:
                return None
            if found:
                miss.unlink(missing_ok=True)
                self._prune(keep=hit)
                return hit
            self._remember(miss, MISS_SECONDS)
            return None

    @staticmethod
    def _used(hit: Path) -> None:
        """Mark a kept video as played (once a day at most): the cap removes the longest unplayed first."""
        try:
            if time.time() - hit.stat().st_mtime > 24 * 3600:
                os.utime(hit)
        except OSError:
            pass

    def _prune(self, keep: Path) -> None:
        try:
            videos = [(p.stat().st_mtime, p.stat().st_size, p) for p in self.cache_dir.glob("*.mp4")]
        except OSError:
            return
        total = sum(size for _, size, _ in videos)
        for _, size, p in sorted(videos):
            if total <= MAX_CACHE_BYTES:
                break
            if p != keep:
                p.unlink(missing_ok=True)
                total -= size

    def _believed(self, miss: Path) -> bool:
        try:
            until = json.loads(miss.read_text("utf-8")).get("until", 0)
        except (OSError, ValueError, AttributeError):
            return False
        return time.time() < until

    def _remember(self, miss: Path, seconds: int) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            miss.write_text(json.dumps({"until": time.time() + seconds}), "utf-8")
        except OSError:
            pass  # asked again next time: nothing breaks

    def _find(self, artist: str, album: str, dest: Path) -> bool | None:
        """True: saved. False: Apple has no motion cover for it. None: couldn't tell (try later)."""
        miss = dest.with_suffix(".none")
        try:
            albums = self.find_albums(album, artist)
        except Exception:  # noqa: BLE001 - the iTunes search failing is "try later", never an error page
            self._remember(miss, FAIL_SECONDS)
            return None
        same = [a for a in albums if same_album(a.get("title") or "", a.get("artist") or "", album, artist)
                and _https_on(a.get("url") or "", PAGE_HOST)]
        if not same:
            return False
        page_url = urllib.parse.urlsplit(same[0]["url"])._replace(query="", fragment="").geturl()
        try:
            page = self.fetch_text(page_url)
            stream = motion_url(page or "")
            if not stream:
                return False
            playlist = self.fetch_text(stream)
            pick = pick_stream(playlist or "", stream)
            if not pick:
                return False
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            if self.save(pick, dest) and is_video(dest):
                return True
        except Exception:  # noqa: BLE001 - Apple changing its pages mustn't break the player
            pass
        self._remember(miss, FAIL_SECONDS)
        return None

    # --- Looking through the whole library ---------------------------------------------------------

    def unknown(self, artist: str, album: str) -> bool:
        """Never looked for (or a "none" that's due to be asked again), and not taken away."""
        if not sfold(album) or not sfold(artist):
            return False
        hit, miss, off = self._files(artist, album)
        return not (hit.exists() or off.exists() or self._believed(miss))

    def kept_bytes(self) -> int:
        try:
            return sum(p.stat().st_size for p in self.cache_dir.glob("*.mp4"))
        except OSError:
            return 0

    def look_through(self, albums: Iterable[tuple[str, str]], stop: threading.Event, pause: float = FIND_PAUSE) -> int:
        """Look for Apple's animated cover for each (artist, album) not looked for yet, one every ``pause``
        seconds, so a grid shows them without each album being opened first. Stops when ``stop`` is set,
        the connection goes off, or the kept videos near their cap (then the ones you play keep their room).
        Returns how many were found."""
        found = 0
        room = FIND_FILL * MAX_CACHE_BYTES - self.kept_bytes()
        for artist, album in albums:
            if stop.is_set() or not self.apple_on() or room <= 0:
                break
            if not self.unknown(artist, album):
                continue
            hit = self.apple(artist, album, fetch=True)
            if hit:
                found += 1
                try:
                    room -= hit.stat().st_size
                except OSError:
                    pass
            if stop.wait(pause):
                break
        return found

    def remove(self, artist: str, album: str) -> None:
        """A wrong match: Apple's video for this album goes, and isn't looked for again."""
        hit, miss, off = self._files(artist, album)
        hit.unlink(missing_ok=True)
        miss.unlink(missing_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        off.write_text("{}", "utf-8")

    def allow(self, artist: str, album: str) -> None:
        """Undo ``remove``: Apple's video may be looked for again."""
        _hit, miss, off = self._files(artist, album)
        off.unlink(missing_ok=True)
        miss.unlink(missing_ok=True)

    def removed(self, artist: str, album: str) -> bool:
        return self._files(artist, album)[2].exists()

    # --- Both ------------------------------------------------------------------------------------

    def find(self, folder: Path, artist: str, album: str, fetch: bool = False) -> tuple[Path, str] | None:
        """The album's animated cover as (file, "apple" | "own"), Apple's first."""
        hit = self.apple(artist, album, fetch)
        if hit:
            return hit, "apple"
        mine = self.own(folder)
        return (mine, "own") if mine else None
