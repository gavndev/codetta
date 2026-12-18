"""How sure Codetta must be before it files or tags an album on its own (the Inbox's automatic
filing and Auto-match), saved in ``matching.json`` in the config folder.

Whatever the level, every track must pair with the release for certain (and a whole album must
have the same number of tracks): that's what stops a song's tags landing on another song. The
level only sets how close the album's overall match score must be. Anything below waits for a
review, and everything Codetta does can be undone in Activity.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from codetta.core.atomicwrite import atomic_write

# level -> (lowest score for an album, lowest score for one loose song)
LEVELS = {"strict": (85, 90), "balanced": (75, 85), "relaxed": (65, 80)}
DEFAULT = "strict"


def confident(best: dict, files: list[dict], level: str = DEFAULT) -> bool:
    """Sure enough to write without asking: every track paired for certain, and the release fits
    (a whole album: same number of tracks; one loose song: the song itself) at the level's score."""
    album_min, single_min = LEVELS.get(level, LEVELS[DEFAULT])
    if not files or not all(f.get("track") and f.get("confidence") == "high" for f in files):
        return False
    if best.get("single"):
        return best.get("score", 0) >= single_min
    return best.get("track_count") == len(files) and best.get("score", 0) >= album_min


class MatchingStore:
    def __init__(self, file: Path) -> None:
        self.file = file
        self.lock = threading.Lock()
        self.level = DEFAULT
        try:
            data = json.loads(file.read_text("utf-8"))
            if isinstance(data, dict) and data.get("confidence") in LEVELS:
                self.level = data["confidence"]
        except (OSError, ValueError):
            pass

    def set(self, level: str) -> None:
        if level not in LEVELS:
            raise ValueError(level)
        with self.lock:
            self.level = level
            atomic_write(self.file, json.dumps({"confidence": level}))


def why_unsure(best: dict, files: list[dict], own_album: str = "") -> str:
    """Why an album wasn't sure enough to file on its own, in words the Inbox shows on its card: the
    songs' own tags name another album (a few songs from a compilation, found on a studio album);
    only some of the album's songs are there (a download that stopped halfway); or the match
    itself is in doubt."""
    from codetta.core.catalogs import same_album

    n, total = len(files), best.get("track_count") or 0
    title, artist = best.get("title") or "", best.get("artist") or ""
    if own_album and title and not best.get("single") and not same_album(title, artist, own_album, artist):
        songs = "This song is" if n == 1 else f"These {n} songs are"
        return (f"{songs} on “{title}”, but {'its' if n == 1 else 'their'} own tags say “{own_album}”. "
                "Tap Review to check which album you want.")
    if not best.get("single") and total > n > 0:
        here = "Only 1 of this album's" if n == 1 else f"Only {n} of this album's"
        return (f"{here} {total} songs {'is' if n == 1 else 'are'} here. "
                "Find the rest, or tap Use this match to file just these.")
    return "Codetta isn't sure this is the right album. Tap Review to check."
