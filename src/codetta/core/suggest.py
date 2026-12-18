"""Search as you type, and search results by how well they match.

Typing "lil baby" should bring up Lil Baby himself first, then his albums and his songs, not a
song by Lil Uzi Vert and Baby Keem because each word happens to be in it. Everything here works on
the library only (the music-app catalogue in memory, never a service online), on plain data so each
rule can be tested on its own:

- ``norm``: the form names are compared in: no case or accents, "&" as "and", "$" as "s"
  (A$AP), punctuation as spaces.
- ``match``: how well a query fits one name, from 1.0 (the whole name) down to 0 (no match).
- ``Suggester``: artists (every name in a credit, so a featured artist counts), albums, songs and
  genres, built once per catalogue; ``suggest`` ranks them for a query, with a small nudge for
  what you play most.
- ``near``: typo tolerance ("radiohed" finds Radiohead), used only when nothing matches as typed,
  and only on artists, albums and genres so it stays quick.
- ``song_rank``: the order of a full search's songs (title first, then artist, album, file name).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

from codetta.core.artists import pieces
from codetta.core.genres import genre_key
from codetta.core.index import sfold

VARIOUS = {"various artists", "various", "va", "unknown artist", "unknown"}
MIN_SCORE = 0.3  # weaker matches aren't suggested
_AND = re.compile(r"\s*&\s*")


@lru_cache(maxsize=100_000)  # the same artists, albums and titles come round on every search: fold each once
def norm(text: str) -> str:
    """Comparison form: "A$AP Rocky" -> "asap rocky", "Simon & Garfunkel" -> "simon and garfunkel"."""
    return sfold(_AND.sub(" and ", (text or "").replace("$", "s")))


def match(q: str, name: str, qwords: list[str] | None = None) -> float:
    """How well ``q`` fits ``name`` (both already ``norm``-ed): the whole name 1.0, its start 0.9,
    the start of each of its words in order 0.75 (any order 0.65), inside its words 0.45."""
    if not q or not name:
        return 0.0
    if q == name or (name.startswith("the ") and q == name[4:]):
        return 1.0
    if name.startswith(q) or (name.startswith("the ") and name[4:].startswith(q)):
        return 0.9 if name[len(q):len(q) + 1] in (" ", "") else 0.85  # "lil baby" in "lil baby and gunna"; "lil bab"
    qwords = qwords if qwords is not None else q.split()
    words = name.split()
    pos, in_order = 0, True
    for w in qwords:
        for i in range(pos, len(words)):
            if words[i].startswith(w):
                pos = i + 1
                break
        else:
            in_order = False
            break
    if in_order:
        return 0.75
    if all(any(x.startswith(w) for x in words) for w in qwords):
        return 0.65
    if all(w in name for w in qwords):
        return 0.45
    return 0.0


def edits(a: str, b: str, most: int) -> int:
    """Typing mistakes between ``a`` and ``b`` (a letter wrong, missing, extra, or two swapped),
    or ``most + 1`` as soon as there are more than ``most``."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    prev2, prev = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            if prev2 is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > most:
            return most + 1
        prev2, prev = prev, cur
    return prev[-1]


def allowed(word: str) -> int:
    """How many mistakes a word may have: none under 4 letters, one up to 7, two from 8."""
    return 0 if len(word) < 4 else 1 if len(word) < 8 else 2


def near_word(w: str, words: list[str], last: bool) -> bool:
    """``w`` is one of ``words`` give or take a typo (the last word typed may be a word's start)."""
    most = allowed(w)
    for x in words:
        if x.startswith(w):
            return True
        if not most or x[0] != w[0]:  # the first letter is almost never the typo, and it keeps this quick
            continue
        if edits(w, x, most) <= most:
            return True
        if last and len(x) > len(w) and edits(w, x[:len(w)], most) <= most:
            return True
    return False


NEAR = 0.6  # a near match counts like a weak one: never above anything that matched as typed


def near(qwords: list[str], name: str) -> float:
    """How well a query with typos fits ``name``: ``NEAR`` when every word is there give or take a
    typo (and at least one needed it), else 0."""
    if not qwords or not any(allowed(w) for w in qwords):
        return 0.0
    words = name.split()
    if not words:
        return 0.0
    return NEAR if all(near_word(w, words, i == len(qwords) - 1) for i, w in enumerate(qwords)) else 0.0


@dataclass
class Entry:
    kind: str  # "artist", "album", "song", "genre"
    name: str
    key: str  # its norm form
    weight: float = 0.0  # how much of it the library has (log scale), a tie-breaker
    data: dict = field(default_factory=dict)
    paths: tuple = ()  # songs it stands for (for the plays nudge)
    others: tuple = ()  # (norm name, weight) of its artists (albums, songs): it also matches by them
    blob: str = ""  # every word it can match on, for the quick rule-out


FEATURED = 0.9  # a name after the first in a credit ("Drake & Lil Baby": Lil Baby) counts a little less


def weighted_names(credits: list[str]) -> list[tuple[str, float]]:
    """(norm name, weight) for every artist the credits name: the lead in full, the others a little less."""
    out: dict[str, float] = {}
    for credit in credits:
        for k, weight in _credit_weights(credit or ""):
            out[k] = max(out.get(k, 0.0), weight)
    return list(out.items())


@lru_cache(maxsize=50_000)  # one credit is on many songs: split and fold it once
def _credit_weights(credit: str) -> tuple[tuple[str, float], ...]:
    out: dict[str, float] = {}
    for i, name in enumerate(credit_names(credit)):
        k = norm(name)
        if k:
            out[k] = max(out.get(k, 0.0), 1.0 if i == 0 or name == credit else FEATURED)
    return tuple(out.items())


def credit_names(credit: str) -> list[str]:
    """Each name in a credit: "DJ Khaled, Future & Lil Baby" -> those three, plus the whole credit
    when it names several (a duo like "Simon & Garfunkel" is found either way)."""
    credit = (credit or "").strip()
    parts = [credit[a:b].strip() for a, b in pieces(credit)]
    names = [p for p in parts if p]
    if len(names) > 1:
        names.append(credit)
    return names or ([credit] if credit else [])


class Suggester:
    """The library's artists, albums, songs and genres, ready to rank for any query."""

    def __init__(self, cat, folders: dict[str, str] | None = None) -> None:
        from codetta.core.subsonic import _all, _first, _split

        folders = folders or {}
        self.artists: list[Entry] = []
        self.albums: list[Entry] = []
        self.songs: list[Entry] = []
        self.genres: list[Entry] = []
        songs_of: dict[str, list[str]] = {}  # artist norm -> paths
        spelled: dict[str, Counter] = {}
        albums_of: Counter = Counter()
        for a in cat.albums.values():
            for name in credit_names(a.artist):
                albums_of[norm(name)] += 1
        genre_songs: dict[str, list[str]] = {}
        genre_spelled: dict[str, Counter] = {}
        for s in cat.songs.values():
            tags = s.track.get("tags") or {}
            album = cat.albums.get(s.album_id)
            credits = (_all(tags, "artist") or []) + (_all(tags, "albumartist") or [])
            seen = set()
            for credit in credits:
                for name in credit_names(credit):
                    k = norm(name)
                    if not k or k in VARIOUS or k in seen:
                        continue
                    seen.add(k)
                    songs_of.setdefault(k, []).append(s.path)
                    spelled.setdefault(k, Counter())[name] += 1
            title = _first(tags, "title") or s.path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            artist = _first(tags, "artist") or (album.artist if album else "")
            others = tuple(weighted_names(credits or [artist]))
            self.songs.append(Entry("song", title, norm(title), 0.0,
                                    {"path": s.path, "name": title, "title": title, "artist": artist, "album": album.name if album else ""},
                                    (s.path,), others, " ".join([norm(title), *(k for k, _ in others)])))
            for g in _split(_all(tags, "genre")):
                k = genre_key(g) if norm(g) else ""  # every spelling of a genre is one match, as in Your music
                if k:
                    if not genre_songs.setdefault(k, []) or genre_songs[k][-1] != s.path:
                        genre_songs[k].append(s.path)
                    genre_spelled.setdefault(k, Counter())[g] += 1
        for k, paths in songs_of.items():
            name = spelled[k].most_common(1)[0][0]
            folder = folders.get(sfold(name))
            # A collaboration's whole credit is only an artist of its own with a folder or albums under it.
            if len(pieces(name)) > 1 and folder is None and albums_of[k] < 1:
                continue
            display = folder.rsplit("/", 1)[-1] if folder else name
            self.artists.append(Entry("artist", display, k, math.log1p(len(paths)),
                                      {"name": display, "folder": folder, "songs": len(paths), "albums": albums_of[k]},
                                      tuple(paths)))
        for a in cat.albums.values():
            paths = tuple(cat.songs[sid].path for sid in a.songs)
            cover = None
            if a.cover:
                song = next((cat.songs[sid] for sid in a.songs if cat.songs[sid].path == a.cover), None)
                cover = {"path": a.cover, "hash": ((song.track.get("art") or {}).get("hash") if song else None)}
            folder = paths[0].rsplit("/", 1)[0] if paths and "/" in paths[0] else ""
            others = tuple(weighted_names([a.artist]))
            self.albums.append(Entry("album", a.name, norm(a.name), math.log1p(len(paths)),
                                     {"id": a.id, "name": a.name, "artist": a.artist, "year": a.year, "songs": len(paths),
                                      "folder": folder, "cover": cover,
                                      "tagged": bool(_first(a.tags, "album") and _first(a.tags, "albumartist"))},
                                     paths, others, " ".join([norm(a.name), *(k for k, _ in others)])))
        for k, paths in genre_songs.items():
            name = genre_spelled[k].most_common(1)[0][0]
            self.genres.append(Entry("genre", name, norm(name), math.log1p(len(paths)), {"name": name, "songs": len(paths)}, tuple(paths),
                                     tuple((norm(sp), 1.0) for sp in genre_spelled[k] if norm(sp) != norm(name)),
                                     " ".join(dict.fromkeys(norm(sp) for sp in genre_spelled[k]))))

    def suggest(self, query: str, plays: dict[str, int] | None = None, limits: dict[str, int] | None = None) -> dict:
        """The best matches of each kind, and the one best of all (``top``)."""
        limits = {"artist": 4, "album": 4, "song": 6, "genre": 3, **(limits or {})}
        q = norm(query)
        qwords = q.split()
        plays = plays or {}
        if not q:
            return {"top": None, "artists": [], "albums": [], "songs": [], "genres": []}

        def played(e: Entry) -> float:
            n = sum(plays.get(p, 0) for p in e.paths[:2000])
            return math.log1p(n)

        def ranked(entries: list[Entry], kind_weight: float, also_other: float = 0.0) -> list[tuple[float, Entry]]:
            out = []
            for e in entries:
                if not all(w in (e.blob if also_other else e.key) for w in qwords):
                    continue  # cheap rule-out first: most entries never get scored
                m = match(q, e.key, qwords)
                if also_other:
                    m = max([m, *(also_other * wt * match(q, k, qwords) for k, wt in e.others)])
                if m < MIN_SCORE:
                    continue
                out.append((m * kind_weight + 0.015 * e.weight + 0.03 * played(e), e))
            out.sort(key=lambda x: (-x[0], x[1].name.casefold()))
            return out

        def nearly(entries: list[Entry], kind_weight: float) -> list[tuple[float, Entry]]:
            out = [(m * kind_weight + 0.015 * e.weight + 0.03 * played(e), e)
                   for e in entries if (m := near(qwords, e.key))]
            out.sort(key=lambda x: (-x[0], x[1].name.casefold()))
            return out

        artists = ranked(self.artists, 1.0)
        albums = ranked(self.albums, 0.97, also_other=0.7)
        songs = ranked(self.songs, 0.93, also_other=0.8)
        genres = ranked(self.genres, 0.9, also_other=1.0)  # by any of its spellings
        if not (artists or albums or songs or genres):  # nothing as typed: allow for a typo
            artists = nearly(self.artists, 1.0)
            albums = nearly(self.albums, 0.97)
            genres = nearly(self.genres, 0.9)
        best = max((x[0] for x in (artists[:1] + albums[:1] + songs[:1] + genres[:1])), default=0.0)
        top = next((x[1] for x in (artists[:1] + albums[:1] + songs[:1] + genres[:1]) if x[0] == best), None)

        def out(e: Entry) -> dict:
            return {"kind": e.kind, **e.data}
        return {"top": out(top) if top and best >= 0.6 else None,
                "artists": [out(e) for _, e in artists[:limits["artist"]]],
                "albums": [out(e) for _, e in albums[:limits["album"]]],
                "songs": [out(e) for _, e in songs[:limits["song"]]],
                "genres": [out(e) for _, e in genres[:limits["genre"]]]}


def song_rank(query: str, tags: dict, path: str) -> float:
    """How well a song fits a plain search: its title counts most, then its artists, album and file name."""
    from codetta.core.subsonic import _all, _first

    q = norm(query)
    qw = q.split()
    title = match(q, norm(_first(tags, "title")), qw)
    artist = max((wt * match(q, k, qw) for k, wt in weighted_names(_all(tags, "artist") + _all(tags, "albumartist"))), default=0.0)
    album = match(q, norm(_first(tags, "album")), qw)
    name = match(q, norm(path.rsplit("/", 1)[-1].rsplit(".", 1)[0]), qw)
    return max(title, 0.95 * artist, 0.8 * album, 0.5 * name)
