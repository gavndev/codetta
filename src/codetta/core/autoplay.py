"""Autoplay: when the queue runs out, keep playing songs like the last ones, from the library.

Every song that could follow is given a score for how well it fits the one that just played,
and the best fits play, with some variety. What counts, most first:

1. **The same people**: the playing artist's other songs, and those of everyone credited on the
   track (a feature leads to that artist's own songs, and to songs they appear on).
2. **Similar artists**: who people listen to together (ListenBrainz, by MusicBrainz ID) and
   Deezer's related artists (by name). Both are asked, and an artist both name counts for more.
3. **The same era**: a song from within a few years fits better; one from decades away fits worse.
4. **The same genres**: the more of the playing song's genres a song shares, the better.
5. **Your own listening**: songs you've played around the same time as this one.
6. **AudioMuse-AI** (the user's own server): songs that *sound* alike. A bonus, never the lead:
   sounding alike isn't the same as belonging together.

Everything is found among files already in the library (by MusicBrainz IDs where the tags have
them, otherwise by title and artist): Autoplay never downloads anything. The online sources
only run while their connection is switched on; with all of them off, the library's own tags
(artists, years, genres) and the listening history still do the work.
"""

from __future__ import annotations

import logging
import math
import random
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable

from codetta.core.catalogs import DeezerBusy, deezer_artist
from codetta.core.genres import genre_key

log = logging.getLogger("codetta")

# Artists people listen to in the same sittings: ListenBrainz's own dataset, most alike first.
LISTENBRAINZ_SIMILAR = ("https://labs.api.listenbrainz.org/similar-artists/json?algorithm="
                        "session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30&artist_mbids=")
SIMILAR_ARTISTS = 20  # how many of them to look for in the library
DEEZER_API = "https://api.deezer.com"
PER_ARTIST = 2  # songs by one artist in a batch of ten (more in a bigger batch)
SEEDS = 2  # recent songs to go on: the last one leads, the one before it only nudges
MBID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SOURCE_NAMES = {"audiomuse": "AudioMuse-AI", "listenbrainz": "ListenBrainz", "deezer": "Deezer", "library": "your library"}
# How songs are picked. "mix" is Codetta's own blend of everything below; the others go by one thing only.
# - "audiomuse": only what your AudioMuse-AI server says sounds alike, in its order
# - "artist": more by the artist playing and the people credited with them; nothing online
# - "genre": songs sharing the playing song's genres, the nearest in years first; nothing online
# A mode that runs out (an artist with three songs, AudioMuse not answering) is topped up by the mix,
# so the music goes on.
MODES = ("mix", "audiomuse", "artist", "genre")

# What a song scores for each way it fits the one that just played.
ARTIST = 1.0  # by the playing artist
CREDITED = 0.85  # by, or with, someone else credited on the track
SIMILAR = 0.8  # by the most similar artist, falling to SIMILAR_LAST for the least
SIMILAR_LAST = 0.4
AGREED = 0.2  # ListenBrainz and Deezer both name the artist
GENRE = 0.4  # every genre shared (less for a few of many)
SOUND = 0.3  # AudioMuse-AI says it sounds alike
TOGETHER = 0.3  # played around the same time as this song, three times or more
ERA = ((3, 0.35), (7, 0.15), (12, 0.0))  # years apart -> score; further apart than the last:
ERA_FAR = -0.35
OLDER_SEED = 0.5  # how much the song before the last one counts
LUCK = 0.2  # so the same song doesn't always lead to the same queue
FILLER = -0.6  # an interlude or a skit: part of its album, not something to queue by itself
BETWEEN_SONGS = re.compile(r"\b(interlude|skit|intro|outro|intermission)\b", re.IGNORECASE)
# Another cut of a song rather than the song: fine when asked for, odd when queued for you.
OTHER_CUT = re.compile(r"[(\[][^)\]]*\b(instrumental|sped[ -]?up|slowed|a ?cappella|karaoke|nightcore|reverb)\b[^)\]]*[)\]]", re.IGNORECASE)
SESSION = 30 * 60  # seconds: plays this close together were one sitting
JOINED = re.compile(r"\s+(?:feat\.?|ft\.?|featuring|with|x|vs\.?)\s+|\s*[&,;/+]\s*", re.IGNORECASE)

Fetch = Callable[[str], object]  # url -> parsed JSON (None for 404)
History = Callable[[], Iterable[tuple]]  # the listener's plays, oldest first: (path, when, ...)


def _first(tags: dict, key: str) -> str:
    v = tags.get(key)
    if isinstance(v, list):
        v = v[0] if v else ""
    return str(v or "").strip()


def _all(tags: dict, key: str) -> list[str]:
    v = tags.get(key)
    return [str(x).strip() for x in (v if isinstance(v, list) else [v]) if str(x or "").strip()]


def _mbid(tags: dict, key: str) -> str:
    v = _first(tags, key).split(";")[0].split("/")[0].strip().lower()
    return v if MBID.match(v) else ""


def _year(tags: dict) -> int:
    """When the song first came out (a remaster's own date says little about its era)."""
    for key in ("originaldate", "originalyear", "date", "year"):
        m = re.match(r"\s*(\d{4})", _first(tags, key))
        if m and 1000 < int(m.group(1)) < 3000:
            return int(m.group(1))
    return 0


GENRE_SPLIT = re.compile(r"\s*[;,|/]\s*")  # several genres in one value: "Hip-Hop; Trap", "R&B, Soul"


def _genres(tags: dict) -> set[str]:
    """The song's genres, as keys: "Hip-Hop", "Hip Hop" and "HipHop" are one genre (core/genres.py)."""
    return {k for v in _all(tags, "genre") for g in GENRE_SPLIT.split(v) if (k := genre_key(g.strip()))}


def _era(a: int, b: int) -> float:
    if not (a and b):
        return 0.0
    gap = abs(a - b)
    return next((score for years, score in ERA if gap <= years), ERA_FAR)


class Autoplay:
    def __init__(self, index, tags_of: Callable[[list[str]], dict[str, dict]], enabled: Callable[[str], bool],
                 fetch: Fetch, audiomuse=None, rnd: random.Random | None = None) -> None:
        self.index = index  # LibraryIndex: paths_where(), random_paths()
        self.tags_of = tags_of  # paths -> {path: tags}
        self.enabled = enabled  # connection id -> on?
        self.fetch = fetch
        self.audiomuse = audiomuse
        self.rnd = rnd or random.Random()
        self._cache: OrderedDict[str, object] = OrderedDict()  # recent ListenBrainz/Deezer answers
        self._lock = threading.Lock()
        self._spellings: tuple[float, dict[str, set[str]]] = (0.0, {})  # genre key -> the tag values that have it

    # --- The answer ---------------------------------------------------------------------------

    def next_tracks(self, seeds: list[str], avoid: Iterable[str] = (), n: int = 10, history: History | None = None,
                    fill: bool = True, mode: str = "mix") -> dict:
        """Up to ``n`` library paths to play after ``seeds`` (most recent last), none of them in ``avoid``.
        ``history``: the listener's plays, for "you play these together". ``fill``: when too few songs
        fit, top up with anything so the music goes on (off for an app that wants a big pool of
        similar songs: better a shorter list than one padded with songs that aren't).

        ``{"paths": [...], "source": "audiomuse" | ..., "because": "<artist>"}``: the source is the
        online one that had a hand in the most songs, or the library when none did."""
        mode = mode if mode in MODES else "mix"
        if mode == "audiomuse" and not getattr(self.audiomuse, "ready", False):
            mode = "mix"  # switched off or never set up since it was chosen
        seeds = [s for s in seeds if s][-SEEDS * 3:]
        avoid = set(avoid) | set(seeds)
        tags = self.tags_of(seeds) if seeds else {}
        recent = [s for s in reversed(seeds) if s in tags][:SEEDS]  # most recent first
        seed_tags = [tags[s] for s in recent]
        because = (_first(seed_tags[0], "artist") or _first(seed_tags[0], "albumartist")) if seed_tags else ""
        fit: dict[str, float] = {}  # path -> how close its artist is to the playing one
        bonus: dict[str, float] = {}  # path -> what else speaks for it
        hand: dict[str, set[str]] = {}  # path -> the online sources that suggested it

        def better(path: str, score: float, source: str = "") -> None:
            if path in avoid:
                return
            fit[path] = max(fit.get(path, 0.0), score)
            if source:
                hand.setdefault(path, set()).add(source)

        def extra(path: str, score: float, source: str = "") -> None:
            if path in avoid:
                return
            bonus[path] = bonus.get(path, 0.0) + score
            fit.setdefault(path, 0.0)
            if source:
                hand.setdefault(path, set()).add(source)

        for i, t in enumerate(seed_tags):
            weight = 1.0 if i == 0 else OLDER_SEED
            if mode not in ("mix", "artist") or (mode == "artist" and i):  # "artist": the playing song's people only
                continue
            people = self._people(t)
            for j, (name, mbid) in enumerate(people):
                for p in self._by_artist(name, mbid, limit=200 if mode == "artist" else 80, wide=True):
                    better(p, weight * (ARTIST if j == 0 else CREDITED))
            said: dict[str, dict[str, float]] = {}
            for source, ask in (("listenbrainz", self._listenbrainz), ("deezer", self._deezer)):
                if mode != "mix" or not self.enabled(source):
                    continue
                try:
                    said[source] = ask(people)
                except Exception as exc:  # noqa: BLE001 - one source failing must not stop the music
                    log.info("Autoplay: %s didn't answer (%s)", SOURCE_NAMES[source], exc)
            for source, found in said.items():
                for p in found:
                    both = [other[p] for other in said.values() if p in other]
                    better(p, weight * (max(both) + (AGREED if len(both) > 1 else 0.0)), source)
        if seed_tags:
            if mode in ("mix", "genre"):
                for p in self._same_genres(seed_tags[0], each=200 if mode == "genre" else 80):
                    extra(p, 0.0)  # in the running: its genres and year are scored below
            if mode in ("mix", "audiomuse") and self.enabled("audiomuse"):
                try:
                    found = list(dict.fromkeys(self._audiomuse(seed_tags[:1])))
                    for k, p in enumerate(found):
                        if mode == "audiomuse":  # its order is the order: the closest in sound first
                            better(p, 1.0 - 0.5 * k / max(1, len(found)), "audiomuse")
                        else:
                            extra(p, SOUND, "audiomuse")
                except Exception as exc:  # noqa: BLE001
                    log.info("Autoplay: %s didn't answer (%s)", SOURCE_NAMES["audiomuse"], exc)
            if mode == "mix" and history is not None:
                try:
                    for p, score in self._together(recent[0], history()).items():
                        extra(p, score)
                except Exception as exc:  # noqa: BLE001 - the history is a nicety
                    log.info("Autoplay: couldn't read the listening history (%s)", exc)

        known = self.tags_of(list(fit)) if fit else {}
        scores: dict[str, float] = {}
        if seed_tags:
            year, genres = _year(seed_tags[0]), _genres(seed_tags[0])
            for p in fit:
                t = known.get(p)
                if t is None:
                    continue
                theirs = _genres(t)
                shared = len(genres & theirs) / math.sqrt(len(genres) * len(theirs)) if genres and theirs else 0.0
                filler = FILLER if BETWEEN_SONGS.search(_first(t, "title")) or OTHER_CUT.search(_first(t, "title")) else 0.0
                luck = self.rnd.random() * LUCK
                if mode == "genre":
                    if not shared:
                        continue  # the same genre, or it isn't in the running
                    scores[p] = shared + _era(year, _year(t)) + luck + filler
                elif mode == "artist":
                    scores[p] = fit[p] + luck * 2 + filler  # all by the same people: mostly chance decides the order
                elif mode == "audiomuse":
                    scores[p] = fit[p] + filler
                else:
                    scores[p] = fit[p] + bonus.get(p, 0.0) + GENRE * shared + _era(year, _year(t)) + luck + filler
        ranked = sorted(scores, key=lambda p: (-scores[p], p))
        one_artist = mode == "artist"  # nothing but that artist is the point: no cap, and one album may follow itself
        cap = n if one_artist else max(PER_ARTIST, math.ceil(n / 5))
        picked = self._pick(ranked, known, n, cap, same_album=one_artist)
        if len(picked) < n:  # more of the same people beats something unrelated
            picked += self._pick([p for p in ranked if p not in picked], known, n - len(picked), cap * 3, after=picked, same_album=one_artist)
        if mode != "mix" and len(picked) < n and fill:  # this mode has run out: the mix carries on from here
            own = len(picked)
            more = self.next_tracks(seeds, avoid | set(picked), n - own, history, fill, "mix")
            picked += [p for p in more["paths"] if p not in picked]
            mostly_own = own >= len(picked) - own  # who picked most of them
            # Say what really picked most of them: "More by X" over ten songs by other people would be untrue.
            return {"paths": picked, "because": because, "mode": mode if mostly_own else "mix",
                    "source": ("audiomuse" if mode == "audiomuse" else "library") if mostly_own else more["source"]}
        if len(picked) < n and (fill or not picked):  # nothing fits (or nothing was playing): anything, so the music goes on
            rest = [p for p in self.index.random_paths(max(40, n * 4)) if p not in avoid and p not in picked]
            self.rnd.shuffle(rest)
            known.update(self.tags_of(rest))
            picked += self._pick(rest, known, n - len(picked), cap, after=picked)
        hands: dict[str, int] = {}
        for p in picked:
            for source in hand.get(p, ()):
                hands[source] = hands.get(source, 0) + 1
        source = max(sorted(hands), key=lambda s: hands[s]) if hands else "library"
        return {"paths": picked, "source": source, "because": because, "mode": mode}

    def _pick(self, ranked: list[str], tags: dict[str, dict], n: int, cap: int, after: Iterable[str] = (),
              same_album: bool = False) -> list[str]:
        """The best ``n`` of ``ranked`` (best first), with variety: at most ``cap`` songs per artist,
        never the same album twice in a row (unless ``same_album``: one artist's songs may all be on
        one), and not the same artist twice in a row while another fits. ``after``: what's already
        picked, so the counts carry on."""
        def who(p: str) -> str:
            t = tags.get(p, {})
            return (_first(t, "albumartist") or _first(t, "artist")).casefold()

        def album(p: str) -> tuple[str, str]:
            return (who(p), _first(tags.get(p, {}), "album").casefold())

        def song(p: str) -> tuple[str, str]:
            """A song whatever its version: "Heart of a Woman (sped up)" is "Heart of a Woman" again."""
            title = re.sub(r"\s*[(\[][^)\]]*[)\]]", "", _first(tags.get(p, {}), "title")).strip().casefold()
            return (who(p), title or _first(tags.get(p, {}), "title").casefold())

        counts: dict[str, int] = {}
        heard: set[tuple[str, str]] = set()
        last = None
        for p in after:
            counts[who(p)] = counts.get(who(p), 0) + 1
            heard.add(song(p))
            last = p
        left = [p for p in ranked if p in tags]
        out: list[str] = []
        while left and len(out) < n:
            fits = [p for p in left if counts.get(who(p), 0) < cap and song(p) not in heard
                    and (same_album or last is None or album(p) != album(last))]
            if not fits:
                break
            choice = next((p for p in fits if last is None or who(p) != who(last)), fits[0])
            out.append(choice)
            left.remove(choice)
            counts[who(choice)] = counts.get(who(choice), 0) + 1
            heard.add(song(choice))
            last = choice
        return out

    # --- Finding files ------------------------------------------------------------------------

    def _by_title(self, title: str, artist: str) -> list[str]:
        hits = self.index.paths_where("title", title, limit=50)
        if not hits:
            return []
        for key in ("artist", "albumartist", "artists"):
            both = hits & self.index.paths_where(key, artist, limit=5000)
            if both:
                return sorted(both)[:1]
        return []

    def _by_artist(self, name: str = "", mbid: str = "", limit: int = 30, wide: bool = False) -> list[str]:
        """An artist's songs, by ID when the tags have it, else by name. ``wide``: both, and every
        song they're credited on (a feature on someone else's album)."""
        found: set[str] = set()
        if mbid:
            found |= self.index.paths_where("musicbrainz_artistid", mbid, limit=limit * 4)
        if name and (wide or not found):
            for key in ("albumartist", "artist", "artists") if wide else ("albumartist", "artist"):
                found |= self.index.paths_where(key, name, limit=limit * 4)
        out = sorted(found)
        self.rnd.shuffle(out)
        return out[:limit]

    def _people(self, tags: dict) -> list[tuple[str, str]]:
        """Everyone credited on a song, the main artist first: ``(name, MusicBrainz ID or "")``.
        From the "artists" tag when there is one (Picard writes it), otherwise by taking the artist
        and album artist apart ("A feat. B", "A & B"), keeping only the parts that are artists here."""
        names = _all(tags, "artists")
        ids = [i.lower() for v in _all(tags, "musicbrainz_artistid") for i in re.split(r"\s*[;/]\s*", v)]
        ids = [i for i in ids if MBID.match(i)]
        people: list[tuple[str, str]] = [(n, ids[k] if len(ids) == len(names) else "") for k, n in enumerate(names)]
        if not names and len(ids) == 1:
            people.append((_first(tags, "artist") or _first(tags, "albumartist"), ids[0]))
        if not people:
            people.append((_first(tags, "artist") or _first(tags, "albumartist"), ""))
        seen = {n.casefold() for n, _ in people}
        for whole in (_first(tags, "artist"), _first(tags, "albumartist")):
            for part in (x.strip() for x in JOINED.split(whole) if x and x.strip()):
                if part.casefold() in seen:
                    continue
                keys = ("albumartist",) if names else ("albumartist", "artist")
                if part != whole and not any(self.index.paths_where(k, part, limit=1) for k in keys):
                    continue  # only someone with songs of their own here: "Earth, Wind & Fire" isn't three artists
                seen.add(part.casefold())
                people.append((part, ""))
        return [(n, i) for n, i in people if n][:5]

    def _same_genres(self, tags: dict, each: int = 80) -> list[str]:
        """Songs sharing a genre with this one: a sample from each, the rarer genres first
        (in a library that's mostly hip hop, "hip hop" says little)."""
        spelled = self._genre_spellings()
        own: dict[str, set[str]] = {}  # the song's own spellings, always looked for
        for v in _all(tags, "genre"):
            for g in GENRE_SPLIT.split(v):
                if (k := genre_key(g.strip())):
                    own.setdefault(k, set()).update({v, g.strip()})
        hits = []
        for g in sorted(own):  # every spelling of each genre ("Hip-Hop" finds "Hip Hop" too)
            found: set[str] = set()
            for value in sorted(own[g] | spelled.get(g, set()))[:16]:
                found |= self.index.paths_where("genre", value, limit=2000)
            hits.append((sorted(found), g))
        hits.sort(key=lambda x: (len(x[0]), x[1]))
        out: list[str] = []
        for paths, _ in hits[:4]:
            self.rnd.shuffle(paths)
            out += paths[:each]
        return out

    def _genre_spellings(self) -> dict[str, set[str]]:
        """Every genre tag value in the library under its key, looked up again every ten minutes."""
        at, known = self._spellings
        if known and time.monotonic() - at < 600:
            return known
        known = {}
        try:
            values = self.index.distinct_values("genre")
        except Exception:  # noqa: BLE001 - an index without it (tests): each spelling as it is
            values = []
        for value in values:
            for g in GENRE_SPLIT.split(value):
                if (k := genre_key(g.strip())):
                    known.setdefault(k, set()).add(value)
        self._spellings = (time.monotonic(), known)
        return known

    def _together(self, seed: str, plays: Iterable[tuple]) -> dict[str, float]:
        """Songs played within half an hour of ``seed``, more than once: path -> score."""
        plays = [(row[0], float(row[1])) for row in plays]
        times = [at for path, at in plays if path == seed][-200:]
        if not times:
            return {}
        sittings: dict[str, set[int]] = {}
        i = 0
        for k, at in enumerate(times):
            while i < len(plays) and plays[i][1] < at - SESSION:
                i += 1
            j = i
            while j < len(plays) and plays[j][1] <= at + SESSION:
                if plays[j][0] != seed:
                    sittings.setdefault(plays[j][0], set()).add(k)
                j += 1
        return {p: TOGETHER * min(1.0, len(s) / 3) for p, s in sittings.items() if len(s) >= 2}

    def _remember(self, key: str, make: Callable[[], object]) -> object:
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        value = make()
        if isinstance(value, dict) and "error" in value:
            return value  # too busy just now (Deezer says so in an ordinary answer): asked again next time
        with self._lock:
            self._cache[key] = value
            while len(self._cache) > 200:
                self._cache.popitem(last=False)
        return value

    # --- Sources ------------------------------------------------------------------------------

    def _audiomuse(self, seeds: list[dict]) -> list[str]:
        if self.audiomuse is None or not self.audiomuse.store.configured:
            return []
        out: list[str] = []
        for t in seeds:
            title, artist = _first(t, "title"), _first(t, "artist") or _first(t, "albumartist")
            if not (title and artist):
                continue
            for s in self.audiomuse.similar(title, artist, 40):
                out += self._by_title(s["title"], s["artist"])
        return out

    @staticmethod
    def _ranked(position: int, of: int) -> float:
        """SIMILAR for the first similar artist, down to SIMILAR_LAST for the last."""
        return SIMILAR - (SIMILAR - SIMILAR_LAST) * min(1.0, position / max(1, of - 1))

    def _listenbrainz(self, people: list[tuple[str, str]]) -> dict[str, float]:
        """Songs by the artists people listen to together with these: path -> score."""
        out: dict[str, float] = {}
        mine = {mbid for _, mbid in people if mbid}
        for _, seed_artist in [x for x in people if x[1]][:2]:
            url = LISTENBRAINZ_SIMILAR + seed_artist
            data = self._remember(url, lambda u=url: self.fetch(u))
            others = [a for a in (data if isinstance(data, list) else [])
                      if isinstance(a, dict) and str(a.get("artist_mbid") or "").lower() not in mine]
            found = 0
            for a in others:  # most alike first; only those with songs here count towards the list
                mbid = str(a.get("artist_mbid") or "").lower()
                paths = self._by_artist(str(a.get("name") or ""), mbid if MBID.match(mbid) else "", limit=12)
                if not paths:
                    continue
                for p in paths:
                    out[p] = max(out.get(p, 0.0), self._ranked(found, SIMILAR_ARTISTS))
                found += 1
                if found >= SIMILAR_ARTISTS:
                    break
        return out

    def _deezer(self, people: list[tuple[str, str]]) -> dict[str, float]:
        """Songs by Deezer's related artists: path -> score."""
        out: dict[str, float] = {}
        mine = {name.casefold() for name, _ in people}
        for name, _ in people[:2]:
            try:
                best = self._remember("dz-artist:" + name.lower(), lambda n=name: deezer_artist(self.fetch, n, lenient=True))
            except DeezerBusy:
                continue  # Deezer is busy for this one: keep what the others found
            if not best:
                continue
            aid = int(best["id"])
            related = self._remember(f"dz-related:{aid}", lambda a=aid: self.fetch(f"{DEEZER_API}/artist/{a}/related?limit=25"))
            names = [str(a["name"]) for a in ((related.get("data") or []) if isinstance(related, dict) else [])
                     if isinstance(a, dict) and a.get("name") and str(a["name"]).casefold() not in mine]
            found = 0
            for other in names:
                paths = self._by_artist(other, limit=12)
                if not paths:
                    continue
                for p in paths:
                    out[p] = max(out.get(p, 0.0), self._ranked(found, SIMILAR_ARTISTS))
                found += 1
        return out
