"""Which artists a credit names: "Justice & Michael McDonald", "Yung Lean, Metro Boomin & Future".

Tapping an artist name in the page lands on that artist. A credit can name several, so
it's split at the usual separators. Names the library has (an artist folder at the top of
the music folder, or a whole artist/album-artist tag value) lead there; the rest of a
collaboration's names lead to a search for their songs.
That keeps "Tyler, The Creator" and "Simon & Garfunkel" whole (the library has them under
those names, and not "Tyler" or "Garfunkel" alone) and never offers a stray piece like
"The Creator". A collaboration's own credit is a tag value too, so a run of several names counts as
one artist only with its own folder, or when its tag spans albums and none of its names is
an artist on its own (a duo); otherwise every name in it is offered.

The longest run of pieces that the library knows wins, left to right, so "Earth, Wind &
Fire feat. X" finds "Earth, Wind & Fire" before trying "Earth" or "Wind".
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

from codetta.core.index import sfold
from codetta.core.library import is_library_folder, is_skipped, is_special

# Separators between artists in one credit. Words need spaces around them ("x" in
# "Metro Boomin x Future", never the x in "Xzibit").
SEPARATORS = re.compile(
    r"\s*(?:,|;|/|\s&\s|\s\+\s|\s(?:feat\.?|ft\.?|featuring|with|x|vs\.?|and)\s)\s*", re.IGNORECASE)
MAX_PIECES = 12  # a credit longer than this is cut (nobody needs 40 names in a menu)


def pieces(credit: str) -> list[tuple[int, int]]:
    """(start, end) of each name between separators in ``credit``."""
    out, pos = [], 0
    for m in SEPARATORS.finditer(credit):
        if m.start() > pos:
            out.append((pos, m.start()))
        pos = m.end()
    if pos < len(credit):
        out.append((pos, len(credit)))
    return [(a, b) for a, b in out if credit[a:b].strip()][:MAX_PIECES]


_top_folders_lock = threading.Lock()
_top_folders_cache: dict[str, tuple[int, tuple[tuple[str, int], ...], dict[str, str]]] = {}


def top_folders(music_dir: Path) -> dict[str, str]:
    """Artist folder paths by their search form.

    In a single library these are top-level folders ("Radiohead"). When libraries of their own
    are mounted or linked inside the music folder (e.g. ``/music/Library One``), their direct
    subfolders are the artist folders ("Library One/Radiohead") rather than the mount itself.
    """
    key = os.fspath(music_dir)
    try:
        root_st = os.stat(music_dir)
        mtime = root_st.st_mtime_ns
        root_dev = root_st.st_dev
    except OSError:
        return {}
    with _top_folders_lock:
        hit = _top_folders_cache.get(key)
    if hit is not None and hit[0] == mtime:
        try:
            if all(os.stat(music_dir / name).st_mtime_ns == mt for name, mt in hit[1]):
                return dict(hit[2])
        except OSError:
            pass
    found: dict[str, str] = {}
    lib_mtimes: list[tuple[str, int]] = []
    try:
        with os.scandir(music_dir) as it:
            entries = sorted(
                (e for e in it if not is_skipped(e.name) and not is_special(e.name)),
                key=lambda e: e.name.casefold(),
            )
    except OSError:
        return {}
    nested: list[tuple[str, str]] = []
    for e in entries:
        if is_library_folder(e.path, root_dev):
            try:
                lib_mtimes.append((e.name, os.stat(e.path).st_mtime_ns))
                with os.scandir(e.path) as sub_it:
                    for sub in sorted(sub_it, key=lambda x: x.name.casefold()):
                        if not is_skipped(sub.name) and not is_special(sub.name) and sub.is_dir(follow_symlinks=False):
                            nested.append((sfold(sub.name), f"{e.name}/{sub.name}"))
            except OSError:
                continue
        else:
            try:
                if e.is_dir(follow_symlinks=False):
                    found[sfold(e.name)] = e.name
            except OSError:
                continue
    for k, rel in nested:
        if k:
            found.setdefault(k, rel)
    with _top_folders_lock:
        if len(_top_folders_cache) > 64:
            _top_folders_cache.clear()
        _top_folders_cache[key] = (mtime, tuple(lib_mtimes), found)
    return dict(found)


def resolve(credits: Iterable[str], known: Callable[[str], int], folders: dict[str, str]) -> list[dict]:
    """The artists the credits name: [{"name", "folder", "own"}] in credit order (``together``: a
    folder of several artists filed as one, followed by each of them the library has on their own,
    ``with`` naming it). ``own``: the
    library has them under their own name (a folder or a tag of their own), not only credited
    alongside others; every name is listed either way.

    ``known(name)``: in how many folders ``name`` is a whole artist or album-artist value (0: none).
    ``folder`` is the top-level folder named after the artist, or None (then the page searches).

    A run of several names is one artist when it has its own folder, or when its tag is used
    across albums and none of its names is an artist on its own: a duo or band ("Simon &
    Garfunkel"). Otherwise it's a collaboration, and each name in it is offered: the ones the
    library knows lead to them, the others to a search of their songs."""
    found: dict[str, dict] = {}

    def has(name: str) -> dict | None:
        key = sfold(name)
        if not key:
            return None
        folder = folders.get(key)
        if folder is not None or known(name):
            label = folder.rsplit("/", 1)[-1] if folder else name
            return {"name": label, "folder": folder, "own": True}
        return None

    def band(credit: str, parts: list[tuple[int, int]], i: int, j: int) -> dict | None:
        name = credit[parts[i][0]:parts[j][1]].strip()
        folder = folders.get(sfold(name))
        if folder is not None:
            # "Jeezy & Metro Boomin" filed in a folder of their own: that folder, and (below) each of
            # them the library also has on their own. A band's members usually aren't, so it stays one.
            return {"name": folder.rsplit("/", 1)[-1], "folder": folder, "own": True, "together": True}
        if known(name) >= 2 and not any(has(credit[a:b].strip()) for a, b in parts[i:j + 1]):
            return {"name": name, "folder": None, "own": True}
        return None

    for credit in credits:
        credit = (credit or "").strip()[:500]
        parts = pieces(credit)
        i = 0
        while i < len(parts):
            for j in range(len(parts) - 1, i, -1):  # the longest run of several names first
                hit = band(credit, parts, i, j)
                if hit:
                    found.setdefault(sfold(hit["name"]), hit)
                    if hit.get("together"):
                        for a, b in parts[i:j + 1]:
                            one = has(credit[a:b].strip())
                            if one:
                                found.setdefault(sfold(one["name"]), {**one, "with": hit["name"]})
                    i = j + 1
                    break
            else:
                name = credit[parts[i][0]:parts[i][1]].strip()
                hit = has(name) or {"name": name, "folder": None, "own": False}
                if sfold(hit["name"]):
                    found.setdefault(sfold(hit["name"]), hit)
                i += 1
    return list(found.values())
