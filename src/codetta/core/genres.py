"""Renaming a genre across the library: every song tagged with it gets the new name instead.

A song's genre tag may hold several genres as separate values or in one value with ";", "," or
"|" between them ("Hip-Hop; Trap"), the way Your music reads them (``subsonic._split``). Only the
genre being renamed changes: the others, their order and the separators between them stay as they
are. Renaming to a genre the song already has (merging "Hip-Hop" into "Hip Hop") leaves it there once.
"""

from __future__ import annotations

from functools import lru_cache
import re

SEPARATOR = re.compile(r"([;,|])")  # kept when splitting, so a value is put back together exactly
MAX_NAME = 200

# One genre, spelled several ways. Files tagged by different tools and stores rarely agree: "Hip-Hop",
# "Hip Hop" and "hiphop"; "R&B", "RnB" and "Rhythm & Blues"; "Rock & Roll" and "Rock 'n' Roll".
# ``genre_key`` gives them one key, so Your music shows one genre (named the way most songs spell it).
# Nothing is changed in the files: renaming the genre is what writes one spelling to all of them.
# Only spellings are joined, never neighbours: Hip-Hop and Rap, or R&B and Contemporary R&B, stay apart.
_WORDS = {"rnb": "rb", "dnb": "drumbass", "hiphop": "hiphop", "alt": "alternative"}
_WHOLE = {"db": "drumbass"}  # "D&B" (only the whole name: "db" inside a word is something else)
_INSIDE = (("rhythmblues", "rb"), ("rocknroll", "rockroll"), ("drumnbass", "drumbass"))


@lru_cache(maxsize=16384)
def genre_key(name: str) -> str:
    """The key spellings of one genre share: no case, accents, spaces or punctuation, "&" and "'n'"
    as "and" (then left out), and the few names with a short form ("RnB", "Rhythm & Blues")."""
    from codetta.core.index import sfold

    text = sfold((name or "").replace("&", " and ").replace("+", " and "))
    words = [_WORDS.get(w, w) for w in text.split() if w not in ("and", "n")]
    key = "".join(words) or text.replace(" ", "")
    for long, short in _INSIDE:
        key = key.replace(long, short)
    key = _WHOLE.get(key, key)
    return key or (name or "").strip().casefold()


def check_name(name: str) -> str:
    """The new name, tidied; ValueError (for people) when it can't be a genre."""
    name = " ".join(name.split())
    if not name:
        raise ValueError("Give the genre a name.")
    if len(name) > MAX_NAME:
        raise ValueError(f"That name is too long (at most {MAX_NAME} characters).")
    if SEPARATOR.search(name):
        raise ValueError("A genre's name can't have ; , or | in it: those separate one genre from the next.")
    return name


def rename_in(values: list[str], old: str, new: str) -> list[str] | None:
    """``values`` (a genre tag) with the genre ``old`` (in any of its spellings, see ``genre_key``)
    called ``new``; None when ``old`` isn't there. A second ``new`` that the rename would make (the
    song had both) is left out."""
    old_key, new_key = genre_key(old), genre_key(new)
    seen_new = False
    changed = False
    out = []
    for value in values:
        pieces = SEPARATOR.split(value)  # text, separator, text, ...
        kept: list[str] = []
        for i in range(0, len(pieces), 2):
            text = pieces[i]
            key = genre_key(text) if text.strip() else ""
            if key == old_key or (key == new_key and text.strip() != new):  # the genre, or the new name spelled another way
                lead, trail = text[: len(text) - len(text.lstrip())], text[len(text.rstrip()):]
                changed = changed or text.strip() != new
                text, key = lead + new + trail, new_key
            if key == new_key:
                if seen_new:  # already there once: this one goes, with the separator before it
                    continue
                seen_new = True
            if i:
                kept.append(pieces[i - 1])
            kept.append(text)
        joined = "".join(kept).lstrip(";,| ") if kept else ""
        if joined.strip():
            out.append(joined)
    if not changed:
        return None
    return out
