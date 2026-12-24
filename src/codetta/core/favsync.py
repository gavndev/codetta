"""Favourites kept the same in Codetta and Navidrome (or another Subsonic server), both ways: songs,
albums and artists. Each person links their own account there.

What both sides had after the last sync is written down (``base``), which is what makes "both ways"
possible. Something only one side has is either new there or gone from the other, and the base tells which:

- not in the base: it's new, so the other side gets it. The first sync has an empty base, so it only
  ever adds, on both sides.
- in the base: the other side took it away, so it goes here too. For Navidrome that's asked again,
  about that very song: one that isn't there any more (a rescan, a new database) says nothing about
  what you like, so the favourite stays. In Codetta it counts only while the song is in the library.

If more than half of them would go at once, nothing is done until the person says what they meant.

Songs are paired the way the Navidrome import does it (core/ndimport.py ``SongFinder``): by the end of
their path, their MusicBrainz ID, or title, artist and album. What isn't in both libraries is left alone.

Kept in ``navidrome-sync.json`` in each person's own folder (the config folder for the owner), readable
only by Codetta's user. The server's address is the owner's to set; everyone else adds their sign-in.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from codetta.core.addresses import address_problem
from codetta.core.atomicwrite import atomic_write
from codetta.core.index import sfold
from codetta.core.mediaserver import NotThere, Request, ServerError, SubsonicClient, clean_url, http_request
from codetta.core.ndimport import NdSong, SongFinder, when

log = logging.getLogger("codetta")

EVERY = 300.0  # seconds between looks at the other server
SOON = 10.0  # a change in Codetta goes over this soon
MISSED_AGAIN = 3600.0  # what wasn't found over there is looked for again after this
HOLD_FROM = 20  # this many removals at once, and more than half of everything: ask first
FILE = "navidrome-sync.json"
STAR_PARAM = {"s": "id", "a": "albumId", "r": "artistId"}
LISTS = {"s": "song", "a": "album", "r": "artist"}

Pair = tuple[str, str]  # (kind, id over there) or (kind, key here); kinds as in core/listening.py


def _list(value) -> list[dict]:
    """A list in a Subsonic answer (some servers send a single thing alone)."""
    value = [value] if isinstance(value, dict) else value
    return [x for x in value if isinstance(x, dict) and x.get("id") is not None] if isinstance(value, list) else []


def _song(x: dict) -> NdSong:
    text = lambda k: str(x.get(k) or "")  # noqa: E731
    return NdSong(str(x["id"]), text("path"), text("title"), text("artist"), text("album"), text("albumId"), text("musicBrainzId"))


class Here:
    """This library, for pairing: the music apps' catalogue and a song finder over it."""

    def __init__(self, cat) -> None:
        self.cat = cat
        self.songs = {s.path: s for s in cat.songs.values()}
        self.finder = SongFinder([(s.path, s.track) for s in cat.songs.values()])
        self.names: dict[str, list[str]] = {}
        for a in cat.artists.values():
            self.names.setdefault(sfold(a.name), []).append(a.id)
        self.mbids = {a.mbid.lower(): a.id for a in cat.artists.values() if a.mbid}

    def has(self, kind: str, key: str) -> bool:
        return key in {"s": self.songs, "a": self.cat.albums, "r": self.cat.artists}[kind]

    def name(self, kind: str, key: str) -> str:
        if kind == "s":
            tags = self.songs[key].track.get("tags") or {}
            return " · ".join(v for v in ((tags.get("title") or [""])[0], (tags.get("artist") or [""])[0]) if v) or key.rsplit("/", 1)[-1]
        if kind == "a":
            a = self.cat.albums[key]
            return " · ".join(v for v in (a.name, a.artist) if v)
        return self.cat.artists[key].name

    def artist(self, name: str, mbid: str) -> str | None:
        if mbid and mbid.lower() in self.mbids:
            return self.mbids[mbid.lower()]
        same = self.names.get(sfold(name), [])
        return same[0] if len(same) == 1 else None


class There:
    """The other server, signed in as this person."""

    def __init__(self, client: SubsonicClient, here: Here) -> None:
        self.client, self.here = client, here

    def starred(self) -> dict[Pair, dict]:
        r = self.client.call("getStarred2").get("starred2")
        r = r if isinstance(r, dict) else {}
        return {(kind, str(x["id"])): x for kind, name in LISTS.items() for x in _list(r.get(name))}

    def still_starred(self, kind: str, nd: str) -> bool | None:
        """Asked about one thing: is it a favourite? None when it isn't there at all any more."""
        method, name = {"s": ("getSong", "song"), "a": ("getAlbum", "album"), "r": ("getArtist", "artist")}[kind]
        try:
            x = self.client.call(method, id=nd).get(name)
        except NotThere:
            return None
        return bool(x.get("starred")) if isinstance(x, dict) else None

    def star(self, kind: str, nd: str, on: bool) -> None:
        self.client.call("star" if on else "unstar", **{STAR_PARAM[kind]: nd})

    def key_of(self, kind: str, x: dict) -> str | None:
        """Something over there -> its key here."""
        if kind == "s":
            return self.here.finder.find(_song(x))
        if kind == "r":
            return self.here.artist(str(x.get("name") or ""), str(x.get("musicBrainzId") or ""))
        try:
            album = self.client.call("getAlbum", id=str(x["id"])).get("album")
        except NotThere:
            return None
        for s in _list(album.get("song") if isinstance(album, dict) else None)[:5]:
            path = self.here.finder.find(_song(s))
            if path and path in self.here.songs and self.here.songs[path].album_id:
                return self.here.songs[path].album_id
        return None

    def _search(self, query: str, kind: str) -> list[dict]:
        counts = {"songCount": 0, "albumCount": 0, "artistCount": 0} | {f"{LISTS[kind]}Count": 100}
        r = self.client.call("search3", query=query, **counts).get("searchResult3")
        return _list(r.get(LISTS[kind])) if isinstance(r, dict) else []

    def _find_song(self, path: str) -> NdSong | None:
        title = ((self.here.songs[path].track.get("tags") or {}).get("title") or [""])[0]
        if not title:
            return None
        return next((s for s in map(_song, self._search(title, "s")) if self.here.finder.find(s) == path), None)

    def find(self, kind: str, key: str) -> str | None:
        """Something here -> its ID over there."""
        if kind == "s":
            song = self._find_song(key)
            return song.id if song else None
        if kind == "a":
            for sid in self.here.cat.albums[key].songs[:3]:
                song = self._find_song(self.here.cat.songs[sid].path)
                if song and song.album_id:
                    return song.album_id
            return None
        name = self.here.cat.artists[key].name
        return next((str(x["id"]) for x in self._search(name, "r") if self.here.artist(str(x.get("name") or ""), str(x.get("musicBrainzId") or "")) == key), None)


class Account:
    """One person's link: their sign-in over there, and what both sides had last time."""

    def __init__(self, file: Path) -> None:
        self.file = file
        self.lock = threading.RLock()  # the saved settings
        self.running = threading.Lock()  # one sync at a time
        self.url = self.username = self.password = ""
        self.base: dict[Pair, str] = {}
        # Since Codetta started:
        self.generation = 0  # goes up when the link changes: a sync of the old one stops
        self.last = 0.0
        self.tried = -1e9
        self.error = ""
        self.result: dict = {}
        self.held: dict | None = None
        self.allow_removals = False
        self.unmatched: list[str] = []
        self.missed: dict[Pair, float] = {}
        self.unknown: dict[Pair, float] = {}
        self.sent: frozenset | None = None  # the favourites here, as of the last sync
        self.wanted = True  # sync now
        try:
            d = json.loads(file.read_text("utf-8"))
            self.url, self.username, self.password = (str(d.get(k) or "") for k in ("url", "username", "password"))
            self.base = {(str(k), str(nd)): str(key) for k, nd, key in d.get("base") or [] if k in STAR_PARAM}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError):
            log.warning("Couldn't read %s: link Navidrome again in Settings", file.name)
            self.url = self.username = self.password = ""

    def save(self) -> None:
        with self.lock:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.file, json.dumps({"url": self.url, "username": self.username, "password": self.password,
                                                "base": [[k, nd, key] for (k, nd), key in self.base.items()]}, ensure_ascii=False), private=True)

    def link(self, url: str, username: str, password: str) -> None:
        with self.lock:
            if (url, username) != (self.url, self.username):
                self.base = {}  # another account: start from nothing, which only adds
            self.url, self.username, self.password = url, username, password
            self._fresh()
            self.save()

    def unlink(self) -> None:
        with self.lock:
            self.url = self.username = self.password = ""
            self.base = {}
            self._fresh()
            self.file.unlink(missing_ok=True)

    def _fresh(self) -> None:
        self.generation += 1
        self.last, self.tried, self.error, self.result, self.held = 0.0, -1e9, "", {}, None
        self.allow_removals = False
        self.unmatched, self.missed, self.unknown, self.sent, self.wanted = [], {}, {}, None, True


class Changed(Exception):
    """The link was changed while a sync of the old one ran."""


class FavouriteSync:
    def __init__(self, folder_of: Callable[[str], Path], listening_of: Callable[[str], object], ids: Callable[[], Iterable[str]],
                 catalog: Callable[[], object | None], server_url: Callable[[], str], request: Request = http_request) -> None:
        """``catalog``: the library now, or None while it's still being read (no sync then: songs not
        read yet would look gone). ``server_url``: the address when the owner hasn't set one here."""
        self.folder_of, self.listening_of, self.ids = folder_of, listening_of, ids
        self.catalog, self.fallback_url, self.request = catalog, server_url, request
        self._accounts: dict[str, Account] = {}
        self._lock = threading.Lock()
        self._here: Here | None = None
        self._cv = threading.Condition()
        self._stop = False
        self._thread: threading.Thread | None = None

    def account(self, pid: str) -> Account:
        with self._lock:
            if pid not in self._accounts:
                self._accounts[pid] = Account(self.folder_of(pid) / FILE)
            return self._accounts[pid]

    def forget(self, pid: str) -> None:
        with self._lock:
            gone = self._accounts.pop(pid, None)
        if gone:
            gone.generation += 1

    def url(self) -> str:
        return self.account("").url or clean_url(self.fallback_url() or "")

    def client(self, username: str, password: str, url: str = "") -> SubsonicClient:
        return SubsonicClient(url or self.url(), username, password, self.request)

    # --- Settings ---------------------------------------------------------------------------------

    def link(self, pid: str, url: str, username: str, password: str) -> None:
        """Check the sign-in, then keep it. ServerError says what's wrong."""
        account = self.account(pid)
        url = clean_url(url) if not pid else ""
        problem = address_problem(url) if url else ""
        if problem:
            raise ServerError("The port in the server's address should be a number, like :4533" if problem == "port"
                              else "The server's address should look like http://navidrome:4533 or http://192.168.1.50:4533")
        password = password or (account.password if username == account.username and (pid or url == account.url) else "")
        if not password:
            raise ServerError("Add the password too.")
        self.client(username, password, url).call("ping")
        account.link(url, username, password)
        self.poke()

    def resolve(self, pid: str, remove: bool) -> None:
        """The answer to a held sync: take them away as asked, or keep everything on both sides."""
        account = self.account(pid)
        with account.lock:
            if remove:
                account.allow_removals = True
            else:
                account.base = {}  # nothing known in common: the next sync only adds
                account.save()
            account.held, account.wanted = None, True
        self.poke()

    def now(self, pid: str) -> None:
        account = self.account(pid)
        account.missed, account.unknown, account.wanted = {}, {}, True
        self.poke()

    def status(self, pid: str) -> dict:
        a = self.account(pid)
        with a.lock:
            return {"on": bool(a.username), "username": a.username, "server": bool(self.url()),
                    **({"url": a.url or self.url()} if not pid else {}),
                    "running": a.running.locked() or (a.wanted and bool(a.username) and not a.held), "last": a.last, "error": a.error,
                    "together": len(a.base), "result": a.result, "held": a.held, "unmatched": len(a.unmatched), "examples": a.unmatched[:30]}

    # --- The sync ---------------------------------------------------------------------------------

    def _library(self) -> Here | None:
        cat = self.catalog()
        if cat is None:
            return None
        if self._here is None or self._here.cat is not cat:
            self._here = Here(cat)
        return self._here

    def sync(self, pid: str) -> None:
        """One sync for one person, saying how it went in their account."""
        a = self.account(pid)
        if not a.username or a.held or not a.running.acquire(blocking=False):
            return
        generation = a.generation
        try:
            here = self._library()
            if here is None:
                return  # wanted stays: as soon as the library is read
            a.wanted, a.tried = False, time.monotonic()
            if not self.url():
                raise ServerError("The server's address isn't set any more. Whoever runs this Codetta can add it.")
            self._sync(a, generation, here, There(self.client(a.username, a.password), here), self.listening_of(pid))
            a.last, a.error = time.time(), ""
        except Changed:
            pass
        except ServerError as exc:
            if generation == a.generation:
                a.error = str(exc)
        except Exception:  # noqa: BLE001 - the next sync tries again
            log.exception("Syncing favourites failed")
            if generation == a.generation:
                a.error = "Something went wrong. Codetta tries again in a few minutes."
        finally:
            a.running.release()

    def _sync(self, a: Account, generation: int, here: Here, there: There, listening) -> None:
        def ours_now() -> dict[Pair, float]:
            return {(kind, key): m.starred for kind, marks in listening.marks().items() if kind in STAR_PARAM
                    for key, m in marks.items() if m.starred}

        ours = {p: t for p, t in ours_now().items() if here.has(*p)}
        theirs = there.starred()
        base = dict(a.base)
        done = {"here": 0, "there": 0, "gone_here": 0, "gone_there": 0}

        def check() -> None:
            if a.generation != generation or self._stop:
                raise Changed

        # What one side took away since last time.
        drop_there: list[tuple[Pair, str]] = []
        drop_here: list[tuple[Pair, str]] = []
        for (kind, nd), key in list(base.items()):
            check()
            on_there, on_here = (kind, nd) in theirs, (kind, key) in ours
            if on_there and on_here:
                continue
            if on_there and here.has(kind, key):
                drop_there.append(((kind, nd), key))
            elif on_here:
                still = there.still_starred(kind, nd)
                if still is False:
                    drop_here.append(((kind, nd), key))
                elif still is None:
                    del base[kind, nd]  # not there any more: looked for again below, like something new
            else:
                del base[kind, nd]
        goes = max(len(drop_there), len(drop_here))
        if goes >= HOLD_FROM and goes * 2 > len(a.base) and not a.allow_removals:
            side = "here" if len(drop_here) >= len(drop_there) else "there"
            a.held = {"side": side, "count": goes}  # "here": they'd go from Codetta, being gone over there
            return
        try:
            for pair, key in drop_there:
                check()
                there.star(*pair, False)
                theirs.pop(pair, None)
                del base[pair]
                done["gone_there"] += 1
            for pair, key in drop_here:
                check()
                listening.star(pair[0], [key], False)
                ours.pop((pair[0], key), None)
                del base[pair]
                done["gone_here"] += 1
            a.allow_removals = False

            # What's new on either side. Oldest first, so the newest favourite is the newest on both.
            now = time.monotonic()
            paired = {(kind, key) for (kind, _), key in base.items()}
            left: list[str] = []
            for pair, x in sorted(theirs.items(), key=lambda e: when(e[1].get("starred")) or 0):
                if pair in base:
                    continue
                check()
                key = None
                if now - a.unknown.get(pair, -1e9) > MISSED_AGAIN:
                    key = there.key_of(pair[0], x)
                if key is None or not here.has(pair[0], key):
                    a.unknown.setdefault(pair, now)
                    left.append(" · ".join(str(v) for v in (x.get("title") or x.get("name"), x.get("artist")) if v))
                    continue
                a.unknown.pop(pair, None)
                if (pair[0], key) not in ours:
                    song = here.songs[key].fp if pair[0] == "s" else ""
                    listening.star(pair[0], [key], True, {key: song} if song else None, at=when(x.get("starred")))
                    ours[pair[0], key] = time.time()
                    done["here"] += 1
                base[pair] = key
                paired.add((pair[0], key))
            for (kind, key), _ in sorted(ours.items(), key=lambda e: e[1]):
                if (kind, key) in paired:
                    continue
                check()
                nd = there.find(kind, key) if now - a.missed.get((kind, key), -1e9) > MISSED_AGAIN else None
                if nd is None:
                    a.missed.setdefault((kind, key), now)
                    left.append(here.name(kind, key))
                    continue
                a.missed.pop((kind, key), None)
                if (kind, nd) not in theirs:
                    there.star(kind, nd, True)
                    done["there"] += 1
                base[kind, nd] = key
            a.unmatched = left
        finally:  # what was done stays done, whatever stopped it
            with a.lock:
                if a.generation == generation and base != a.base:
                    a.base = base
                    a.save()
        a.sent = frozenset(ours)
        if any(done.values()):
            a.result = {**done, "at": time.time()}

    # --- In the background ------------------------------------------------------------------------

    def _due(self, pid: str) -> bool:
        a = self.account(pid)
        if not a.username or a.held:
            return False
        since = time.monotonic() - a.tried
        if a.wanted or since >= EVERY:
            return True
        if since < SOON or a.error or a.sent is None:
            return False
        here = self._here
        marks = self.listening_of(pid).marks()
        return here is not None and a.sent != {(k, key) for k in STAR_PARAM for key, m in marks.get(k, {}).items() if m.starred and here.has(k, key)}

    def poke(self) -> None:
        with self._cv:
            self._cv.notify_all()

    def start(self) -> None:
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="codetta-favourites", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        self.poke()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop:
            for pid in ["", *self.ids()]:
                try:
                    if not self._stop and self._due(pid):
                        self.sync(pid)
                except Exception:  # noqa: BLE001 - one person's trouble never stops the others'
                    log.exception("Syncing favourites failed")
            with self._cv:
                if not self._stop:
                    self._cv.wait(timeout=5.0)
