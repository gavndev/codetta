"""Codetta Wrapped: a listener's year in music, told as a short story of cards.

Worked out on the server from the play history in ``listening.sqlite3`` (plays counted here, from
music apps, and imported from ListenBrainz alike: an import already skips a play that was counted
here), for the person who's signed in only. ``build`` works on plain data, the same as Stats
(core/stats.py) and with the same ``SongInfo``, so both pages count a year the same way.

It opens for December and January: in December the year so far, in January the year that just
ended. 2026's is a preview, the first version; ``PREVIEW_YEARS`` says which years are.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, tzinfo

from codetta.core.genres import genre_key
from codetta.core.lbimport import CLIENT as IMPORTED
from codetta.core.mixes import zone
from codetta.core.stats import SongInfo
from codetta.core.index import sfold

PREVIEW_YEARS = frozenset({2026})
MIN_PLAYS = 25  # fewer plays than this in the year: no Wrapped (there's nothing to tell yet)
TOP = 5
PLAYLIST_SONGS = 50
SESSION_GAP = 30 * 60  # a pause longer than this between plays starts a new listening session
REPEAT_PLAYS = 5  # "on repeat" needs one song played at least this often in one week
LOYAL_MONTHS = 3  # the song you kept coming back to: played in at least this many months
NIGHT_HOURS = (22, 23, 0, 1, 2)
SHORT_YEAR_DAYS = 60  # history that starts less than this before now: "your first weeks"


def known_zone(name: str) -> bool:
    """A real time zone's name ("America/Chicago")."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def season(now: float, tz=0) -> int | None:
    """The year whose Wrapped is open now: December shows this year so far, January last year."""
    today = datetime.fromtimestamp(now, zone(tz)).date()
    if today.month == 12:
        return today.year
    if today.month == 1:
        return today.year - 1
    return None


def open_until(year: int) -> date:
    """The last day a year's Wrapped can be opened."""
    return date(year + 1, 1, 31)


def _bounds(year: int, z: tzinfo) -> tuple[float, float]:
    return (datetime(year, 1, 1, tzinfo=z).timestamp(), datetime(year + 1, 1, 1, tzinfo=z).timestamp())


def year_plays(history: list[tuple[str, float, str]], year: int, now: float, tz=0) -> list[tuple[str, float, str]]:
    start, end = _bounds(year, zone(tz))
    return [h for h in history if start <= h[1] < end and h[1] <= now]


class _Year:
    """One year's plays, counted: who, what and when."""

    def __init__(self, plays: list[tuple[str, float, str]], songs: dict[str, SongInfo], z: tzinfo) -> None:
        self.plays = plays
        self.known = [(p, at) for p, at, _ in plays if p in songs]
        self.songs = Counter(p for p, _ in self.known)
        self.artists: Counter = Counter()
        self.artist_secs: Counter = Counter()
        self.spelled: dict[str, str] = {}
        self.albums: Counter = Counter()
        self.album_info: dict[str, SongInfo] = {}
        self.album_path: dict[str, str] = {}
        self.genres: Counter = Counter()
        self.genre_spelled: dict[str, str] = {}
        self.secs = 0.0
        for p, _ in self.known:
            info = songs[p]
            self.secs += info.duration
            for name in info.artists:
                k = sfold(name)
                self.artists[k] += 1
                self.artist_secs[k] += info.duration
                self.spelled.setdefault(k, name)
            if info.album:
                key = info.album_id or f"{sfold(info.album_artist)}\x1f{sfold(info.album)}"
                self.albums[key] += 1
                self.album_info.setdefault(key, info)
                self.album_path.setdefault(key, p)
            for k, g in {genre_key(g): g for g in info.genres if genre_key(g)}.items():
                self.genres[k] += 1
                self.genre_spelled.setdefault(k, g)
        self.local = [(p, datetime.fromtimestamp(at, z)) for p, at, _ in plays]

    @property
    def minutes(self) -> int:
        return round(self.secs / 60)

    def top_artist(self) -> str:
        return self.spelled[self.artists.most_common(1)[0][0]] if self.artists else ""

    def top_genre(self) -> str:
        return self.genre_spelled[self.genres.most_common(1)[0][0]] if self.genres else ""


def _longest_run(days: set[date]) -> int:
    best = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev and d - prev == timedelta(days=1) else 1
        best = max(best, run)
        prev = d
    return best


def _sessions(plays: list[tuple[str, float]], songs: dict[str, SongInfo]) -> dict | None:
    """The longest stretch of listening with no pause over SESSION_GAP between plays."""
    best = None
    start = last = None
    count = 0
    for p, at in sorted(plays, key=lambda x: x[1]):
        if last is not None and at - last[1] <= SESSION_GAP:
            count += 1
        else:
            start, count = at, 1
        last = (p, at)
        length = at - start + (songs[p].duration if p in songs else 0)
        if count >= 2 and (best is None or length > best[0]):
            best = (length, start, count)
    if best is None:
        return None
    return {"start": best[1], "minutes": round(best[0] / 60), "songs": best[2]}


def build(history: list[tuple[str, float, str]], songs: dict[str, SongInfo], year: int, now: float, tz=0,
          stars: dict[str, float] | None = None, folders: dict[str, str] | None = None) -> dict | None:
    """Everything Wrapped shows for ``year``, or None when there's too little to tell (under
    MIN_PLAYS plays). ``history``: every play (path, when, where), any order; ``stars``: song path ->
    when it was made a favourite; ``folders``: an artist's search form -> their folder (their picture)."""
    z = zone(tz)
    folders = folders or {}
    stars = stars or {}
    start, end = _bounds(year, z)
    until = min(now, end)
    this = _Year(year_plays(history, year, now, tz), songs, z)
    if len(this.plays) < MIN_PLAYS:
        return None
    before = [(p, at) for p, at, _ in history if at < start]
    played_before = {p for p, _ in before}
    artists_before = {sfold(n) for p in played_before if p in songs for n in songs[p].artists}
    first_ever = min((at for _, at, _ in history), default=start)
    today = datetime.fromtimestamp(until - 1, z).date()

    def artist_out(k: str, n: int) -> dict:
        return {"name": this.spelled[k], "folder": folders.get(k), "plays": n, "minutes": round(this.artist_secs[k] / 60)}

    def album_out(k: str, n: int) -> dict:
        info = this.album_info[k]
        path = this.album_path[k]
        return {"id": info.album_id, "name": info.album, "artist": info.album_artist or (info.artists[0] if info.artists else ""),
                "plays": n, "cover": {"path": info.cover, "hash": info.cover_hash} if info.cover else None,
                "folder": path.rsplit("/", 1)[0] if "/" in path else ""}

    def song_out(p: str, n: int) -> dict:
        info = songs[p]
        return {"path": p, "title": info.title, "artist": ", ".join(info.artists[:2]), "album": info.album, "plays": n,
                "cover": {"path": info.cover or p, "hash": info.cover_hash} if info.cover_hash else None}

    # When: months, days, hours.
    months = [0] * 12
    hours = [0] * 24
    days: Counter = Counter()
    for _p, t in this.local:
        months[t.month - 1] += 1
        hours[t.hour] += 1
        days[t.date()] += 1
    top_day = max(days.items(), key=lambda x: (x[1], -x[0].toordinal()))

    # New to you: never played before this year.
    new_songs = [p for p in this.songs if p not in played_before]
    new_artist_keys = [k for k in this.artists if k not in artists_before]
    top_new = max(new_artist_keys, key=lambda k: (this.artists[k], -len(k)), default=None)
    top_new_artist = artist_out(top_new, this.artists[top_new]) if top_new and this.artists[top_new] >= 3 else None

    # The song you kept coming back to: in the most months (then the most plays).
    song_months: dict[str, set[int]] = defaultdict(set)
    for p, t in this.local:
        if p in songs:
            song_months[p].add(t.month)
    loyal = max(song_months, key=lambda p: (len(song_months[p]), this.songs[p], p), default=None)
    loyal_out = ({**song_out(loyal, this.songs[loyal]), "months": len(song_months[loyal])}
                 if loyal and len(song_months[loyal]) >= LOYAL_MONTHS else None)

    # On repeat: the week one song was played the most.
    weeks: Counter = Counter()
    for p, t in this.local:
        if p in songs:
            monday = t.date() - timedelta(days=t.weekday())
            weeks[(monday, p)] += 1
    repeat = None
    if weeks:
        (monday, p), n = max(weeks.items(), key=lambda x: (x[1], x[0][0].toordinal()))
        if n >= REPEAT_PLAYS:
            repeat = {**song_out(p, this.songs[p]), "week": monday.isoformat(), "week_plays": n}

    favourites = sum(1 for p, at in stars.items() if at and start <= at < end and p in songs)

    # Last year, to compare (only when it has a story of its own).
    last = _Year(year_plays(history, year - 1, now, tz), songs, z)
    last_out = None
    if len(last.plays) >= MIN_PLAYS:
        last_out = {"plays": len(last.plays), "minutes": last.minutes, "artists": len(last.artists), "songs": len(last.songs),
                    "top_artist": last.top_artist(), "top_genre": last.top_genre(),
                    "top_song": songs[last.songs.most_common(1)[0][0]].title if last.songs else "",
                    "kept_artists": len(set(last.artists) & set(this.artists))}

    imported = sum(1 for _, _, c in this.plays if c == IMPORTED)
    since = datetime.fromtimestamp(max(first_ever, start), z).date()
    known_plays = len(this.known) or 1
    return {
        "year": year, "preview": year in PREVIEW_YEARS, "open_until": open_until(year).isoformat(),
        "through": today.isoformat(), "complete": now >= end,
        # Started this year, a short while ago: "your first weeks" rather than "your year".
        "since": since.isoformat(), "short": first_ever >= start and (until - first_ever) < SHORT_YEAR_DAYS * 86400,
        "sources": {"imported": imported, "here": len(this.plays) - imported},
        "totals": {"plays": len(this.plays), "minutes": this.minutes, "songs": len(this.songs), "artists": len(this.artists),
                   "albums": len(this.albums), "days": len(days), "streak": _longest_run(set(days)),
                   "new_songs": len(new_songs), "new_artists": len(new_artist_keys), "favourites": favourites},
        "top_artists": [artist_out(k, n) for k, n in this.artists.most_common(TOP)],
        "top_new_artist": top_new_artist,
        "top_songs": [song_out(p, n) for p, n in this.songs.most_common(TOP)],
        "top_albums": [album_out(k, n) for k, n in this.albums.most_common(TOP)],
        "top_genres": [{"name": this.genre_spelled[k], "plays": n, "share": round(n / known_plays, 3)}
                       for k, n in this.genres.most_common(TOP)],
        "months": months, "hours": hours,
        "top_day": {"date": top_day[0].isoformat(), "plays": top_day[1]},
        "night_share": round(sum(hours[h] for h in NIGHT_HOURS) / len(this.plays), 3),
        "session": _sessions(this.known, songs),
        "loyal": loyal_out, "repeat": repeat,
        "last_year": last_out,
        "playlist": [p for p, _ in this.songs.most_common(PLAYLIST_SONGS)],
    }
