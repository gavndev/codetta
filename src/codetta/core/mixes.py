"""Mixes: playlists that build themselves from how you listen (Your music, and every music app).

Plain functions over plain data, so each mix can be tested on its own: the songs in the library
(``SongInfo``), what someone played (marks: all-time counts, favourites, last play; the play history
from ``Listening.play_history``) and the time. The web layer caches the result for the day.

Rules every mix follows:
- **Names never change.** A music app keeps a pinned playlist by its name and ID, so "Genre Mix 1"
  stays "Genre Mix 1"; the genre it's about this week goes in the description (and on its card).
- **Contents are stable for the day.** Randomness is seeded by the day or the week, never the clock,
  so the same inputs give the same mix and playing a song doesn't reshuffle anything mid-afternoon.
- **Honest descriptions.** A mix that doesn't know enough yet says so ("Still learning…").
- **No album takes over:** at most ``PER_ALBUM`` songs from one album in a mixed playlist.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

DAY = 86400
SIZE = 50
PER_ALBUM = 3
LEARNING_PLAYS = 150  # plays in the history before the time-of-day mixes use it
SLOTS = {"genre": 3, "artist": 3, "decade": 2}
ENOUGH = {"genre": 8, "artist": 5, "decade": 8}  # songs a subject needs (after the per-album limit) to make a mix
ALBUM_LIMIT = {"genre": PER_ALBUM, "artist": 6, "decade": PER_ALBUM}
POOL = {"genre": 9, "artist": 15, "decade": 6}  # the deeper pool each kind rotates through, a slot-full a week
TIMES = (("morning", "Morning Mix", 5, 12), ("afternoon", "Afternoon Mix", 12, 17), ("evening", "Evening Mix", 17, 22), ("night", "Night Mix", 22, 5))
# Whole sentences, so the page can translate them (Settings → Language).
LEARNING = "Still learning when you listen to what, so for now this is built from your most played music. It gets more personal over the next few weeks."
KNOWN = {"morning": "Built from what you actually play in the morning. Refreshes daily.",
         "afternoon": "Built from what you actually play in the afternoon. Refreshes daily.",
         "evening": "Built from what you actually play in the evening. Refreshes daily.",
         "night": "Built from what you actually play at night. Refreshes daily."}
ABOUT = {"genre": "Your favourites in this genre, and some you haven't played. New picks every Monday.",
         "artist": "Their songs you play most, and the deeper cuts. New picks every Monday.",
         "decade": "Music from that decade in your library. New picks every Monday."}
# The families someone can switch off (Settings → Listening → Mixes), in the order they're listed.
FAMILIES = ("time", "onrepeat", "rediscover", "essentials", "new", "gems", "genre", "artist", "decade")


@dataclass
class SongInfo:
    path: str
    artist: str  # the album artist, as it reads
    artist_key: str  # the same artist whatever the spelling (the music-app artist ID)
    album_key: str
    genres: list[str] = field(default_factory=list)
    year: int | None = None
    added: float = 0.0


@dataclass
class Mark:
    plays: int = 0
    starred: float | None = None
    last_played: float | None = None


@dataclass
class Mix:
    id: str  # stable: "morning", "genre-1"…
    family: str
    name: str  # stable too
    description: str
    paths: list[str]
    subject: str = ""  # what it's about this week ("Hip hop", "Radiohead", "1990s"), shown big on its card
    note: str = ""  # the description without the subject (the page shows the subject apart, and translates this)


def _local(ts: float, offset_minutes: int) -> datetime:
    return datetime.fromtimestamp(ts, UTC) + timedelta(minutes=offset_minutes)


def week_key(now: float, offset_minutes: int = 0) -> int:
    """A number that goes up by one every Monday (local time)."""
    iso = _local(now, offset_minutes).isocalendar()
    return iso.year * 53 + iso.week


def day_key(now: float, offset_minutes: int = 0) -> str:
    return _local(now, offset_minutes).date().isoformat()


def _spread(paths: Iterable[str], album_of: dict[str, str], limit: int = SIZE, per_album: int = PER_ALBUM) -> list[str]:
    out, per = [], Counter()
    for p in paths:
        a = album_of.get(p, p)
        if per[a] >= per_album:
            continue
        per[a] += 1
        out.append(p)
        if len(out) >= limit:
            break
    return out


def build(songs: list[SongInfo], marks: dict[str, Mark], history: list[tuple[str, float]], now: float,
          offset_minutes: int = 0, off: Iterable[str] = ()) -> list[Mix]:
    """Every mix with something in it, in the order they're shown. ``history``: (path, when) plays,
    oldest first (the last ~6 months is plenty). ``off``: families switched off."""
    off = set(off)
    by_path = {s.path: s for s in songs}
    album_of = {s.path: s.album_key for s in songs}
    marks = {p: m for p, m in marks.items() if p in by_path}
    history = [(p, at) for p, at in history if p in by_path]
    day, week = day_key(now, offset_minutes), week_key(now, offset_minutes)
    rng = lambda key: random.Random(f"{key}:{day}")  # noqa: E731 - daily, the same all day
    weekly = lambda key: random.Random(f"{key}:{week}")  # noqa: E731
    most_played = sorted((p for p, m in marks.items() if m.plays > 0), key=lambda p: (-marks[p].plays, p))
    out: list[Mix] = []

    if "time" not in off:
        out += _time_of_day(history, most_played, album_of, by_path, offset_minutes, rng)

    if "onrepeat" not in off:
        recent = Counter(p for p, at in history if at >= now - 30 * DAY)
        repeat = [p for p, n in sorted(recent.items(), key=lambda kv: (-kv[1], kv[0])) if n >= 2]
        if history and history[0][1] <= now - 7 * DAY and repeat:
            out.append(Mix("onrepeat", "onrepeat", "On Repeat", "What you've played again and again in the last 30 days. Refreshes daily.",
                           repeat[:SIZE]))
        else:  # not a week of history yet: what you've been playing lately, by all-time plays
            lately = [p for p in most_played if (marks[p].last_played or 0) >= now - 30 * DAY]
            if lately:
                out.append(Mix("onrepeat", "onrepeat", "On Repeat",
                               "Still learning what you play on repeat, so for now this is your most played music of the "
                               "last 30 days. It gets sharper over the next week.", lately[:SIZE]))

    if "rediscover" not in off:
        loved = [p for p, m in marks.items() if (m.starred or m.plays >= 3) and (m.last_played or 0) < now - 90 * DAY]
        loved.sort(key=lambda p: (marks[p].last_played or 0, p))  # left alone longest first
        if loved:
            out.append(Mix("rediscover", "rediscover", "Rediscover",
                           "Songs you loved and haven't played in over three months, the longest forgotten first. Refreshes daily.",
                           _spread(loved, album_of)))

    if "essentials" not in off and most_played:
        out.append(Mix("essentials", "essentials", "Essentials", "Your most played songs of all time.", most_played[:SIZE]))

    if "new" not in off:
        out += new_mix(songs)

    if "gems" not in off:
        gems = [p for p, m in marks.items() if 1 <= m.plays <= 2 and (m.last_played or 0) < now - 60 * DAY]
        if gems:
            weekly("gems").shuffle(gems)
            out.append(Mix("gems", "gems", "Forgotten Gems",
                           "Songs you played once or twice, then left alone for months. New ones every Monday.", _spread(gems, album_of, 40)))

    plays_of = {p: m.plays for p, m in marks.items()}
    starred = {p for p, m in marks.items() if m.starred}

    def strength(key_of) -> list[str]:
        """Subjects (genres, artists, decades) strongest first: by plays, then by how much music you have."""
        played, have = Counter(), Counter()
        for s in songs:
            for k in key_of(s):
                played[k] += plays_of.get(s.path, 0)
                have[k] += 1
        return sorted(have, key=lambda k: (-played[k], -have[k], str(k)))

    def rotating(kind: str, ranked: list, members_of) -> list:
        """This week's subjects: the window moves through the pool every Monday. Only subjects with enough
        music for a real mix are in the pool (a genre with one album would make a 3-song "mix")."""
        pool, slots = [], SLOTS[kind]
        for k in ranked:  # strongest first, until the pool is full: never every subject in a big library
            if len(_spread(members_of(k), album_of, ENOUGH[kind], ALBUM_LIMIT[kind])) >= ENOUGH[kind]:
                pool.append(k)
                if len(pool) == POOL[kind]:
                    break
        if len(pool) <= slots:
            return pool
        windows = -(-len(pool) // slots)
        start = (week % windows) * slots
        picked = pool[start:start + slots]
        return picked + [k for k in pool if k not in picked][:slots - len(picked)]

    def subject_mix(kind: str, i: int, label: str, members: list[str]) -> Mix | None:
        if len(members) < ENOUGH[kind]:
            return None
        r = weekly(f"{kind}-{i}")
        ranked = sorted(members, key=lambda p: -(plays_of.get(p, 0) + (5 if p in starred else 0) + r.random() * 4))
        picked = _spread(ranked, album_of, SIZE, ALBUM_LIMIT[kind])
        r.shuffle(picked)
        name = {"genre": "Genre Mix", "artist": "Artist Mix", "decade": "Decade Mix"}[kind]
        note = ABOUT[kind]
        return Mix(f"{kind}-{i}", kind, f"{name} {i}", f"{label}: {note}", picked, subject=label, note=note)

    if "genre" not in off:
        ranked = strength(lambda s: {g.casefold() for g in s.genres})
        spelled: dict[str, str] = {}
        for s in songs:
            for g in s.genres:
                spelled.setdefault(g.casefold(), g)
        by_genre: dict[str, list[str]] = {}
        for s in songs:
            for g in {x.casefold() for x in s.genres}:
                by_genre.setdefault(g, []).append(s.path)
        genre_members = lambda g: by_genre.get(g, [])  # noqa: E731
        for i, g in enumerate(rotating("genre", ranked, genre_members), 1):
            members = genre_members(g)
            if (m := subject_mix("genre", i, spelled[g], members)):
                out.append(m)

    if "artist" not in off:
        ranked = strength(lambda s: {s.artist_key} if s.artist_key else set())
        names = {s.artist_key: s.artist for s in songs}
        by_artist: dict[str, list[str]] = {}
        for s in songs:
            by_artist.setdefault(s.artist_key, []).append(s.path)
        artist_members = lambda a: by_artist.get(a, [])  # noqa: E731
        for i, a in enumerate(rotating("artist", ranked, artist_members), 1):
            members = artist_members(a)
            if (m := subject_mix("artist", i, names[a], members)):
                out.append(m)

    if "decade" not in off:
        ranked = strength(lambda s: {s.year // 10 * 10} if s.year and 1900 <= s.year <= 2100 else set())
        by_decade: dict[int, list[str]] = {}
        for s in songs:
            if s.year and 1900 <= s.year <= 2100:
                by_decade.setdefault(s.year // 10 * 10, []).append(s.path)
        decade_members = lambda d: by_decade.get(d, [])  # noqa: E731
        for i, d in enumerate(rotating("decade", ranked, decade_members), 1):
            members = decade_members(d)
            if (m := subject_mix("decade", i, f"{d}s", members)):
                out.append(m)
    return out


def new_mix(songs: list[SongInfo]) -> list[Mix]:
    """New in Your Library: the newest arrivals, whole albums in their own order (no play data needed,
    so it's worked out again whenever the library changes, not once a day)."""
    newest = sorted(songs, key=lambda s: (-s.added, s.path))[:SIZE]
    if not newest:
        return []
    return [Mix("new", "new", "New in Your Library", "The newest music in your library, newest first.", [s.path for s in newest])]


def _time_of_day(history, most_played, album_of, by_path, offset, rng) -> list[Mix]:
    def bucket(ts: float) -> str:
        h = _local(ts, offset).hour
        for key, _name, start, end in TIMES:
            if (start <= h < end) if start < end else (h >= start or h < end):
                return key
        return "night"

    out = []
    learning = len(history) < LEARNING_PLAYS
    counts: dict[str, Counter] = {k: Counter() for k, *_ in TIMES}
    if not learning:
        for p, at in history:
            counts[bucket(at)][p] += 1
    pool = list(most_played[:200])
    rng("time").shuffle(pool)  # each part of the day takes its own slice of your most played (while learning)
    for i, (key, name, _start, _end) in enumerate(TIMES):
        if learning:
            paths = _spread(pool[i::4], album_of, 40)
            desc = LEARNING
        else:
            r = rng(key)
            ranked = sorted(counts[key], key=lambda p: -(counts[key][p] + r.random()))
            paths = _spread(ranked, album_of, 40)
            if len(paths) < 20:  # a quiet part of the day: more by the artists you play then
                artists = {by_path[p].artist_key for p in paths}
                more = [p for p in most_played if p not in paths and by_path[p].artist_key in artists]
                paths = _spread(paths + more, album_of, 30)
            desc = KNOWN[key]
        if paths:
            out.append(Mix(key, "time", name, desc, paths))
    return out
