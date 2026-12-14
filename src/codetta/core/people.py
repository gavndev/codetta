"""Listeners: other people in the household who play music from Codetta, in the page and in music
apps, with their own favourites, plays, playlists, queue and ListenBrainz. They can't change,
move or delete anything (see ``LISTENER_ROUTES`` in web/common.py).

A listener the owner trusts with the music can be made a **library manager** (``manager``): still
their own account and listening, and also everything that changes the library (tags, matching,
Organize, the Inbox, Recently deleted, undo; ``MANAGER_ROUTES``). Codetta's settings, connections
and the list of people stay the owner's.

Kept in ``people.json`` in the config folder (readable only by Codetta's user), apart from the
owner's account in ``auth.json``. Each person has a random ``id`` that never changes; their
listening data lives in ``people/<id>/`` so removing them is one folder delete.
"""

from __future__ import annotations

import hmac
import json
import secrets
import shutil
import threading
import time
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from pathlib import Path

from codetta.core.atomicwrite import atomic_write
from codetta.core.auth import AuthError, hash_password, validate_new_credentials, verify_password

MAX_PEOPLE = 50
DAMAGED = ("The listeners file (people.json in the config folder) is damaged, so listeners can't sign in. "
           "Remove it to start the list again (their listening data in the people folder is kept).")
# Whose request this is: None for the owner, else the listener's id. Set by the sign-in check for
# the page and by /rest after a music app signs in; per-person stores (listening, ListenBrainz)
# follow it. The thread pool that runs requests copies it along.
current_person: ContextVar[str | None] = ContextVar("codetta_person", default=None)
SEEN_EVERY = 300  # seconds: "last active" is written at most this often


@dataclass
class Person:
    id: str
    username: str
    password_hash: str
    app_password: str
    created: float
    last_seen: float | None = None
    manager: bool = False  # may change the library too (a library manager); settings stay the owner's

    def public(self) -> dict:
        return {"id": self.id, "username": self.username, "created": self.created, "last_seen": self.last_seen,
                "manager": self.manager}


class People:
    def __init__(self, file: Path, folder: Path) -> None:
        self.file = file
        self.folder = folder  # people/<id>/ holds each person's listening data
        self.lock = threading.RLock()
        self.damaged = False
        self._people: list[Person] = []
        self._load()

    def _load(self) -> None:
        try:
            raw = self.file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError:
            self.damaged = True
            return
        try:
            data = json.loads(raw)
            self._people = [Person(**{k: p[k] for k in Person.__dataclass_fields__ if k in p}) for p in data["people"]]
            if not all(isinstance(p.id, str) and isinstance(p.username, str) and isinstance(p.password_hash, str)
                       and isinstance(p.app_password, str) and p.app_password and isinstance(p.manager, bool)
                       for p in self._people):
                raise ValueError("bad entry")
        except (ValueError, KeyError, TypeError):
            self._people, self.damaged = [], True

    def _save(self) -> None:
        if self.damaged:
            raise AuthError(DAMAGED)
        atomic_write(self.file, json.dumps({"people": [asdict(p) for p in self._people]}, indent=1), private=True)

    def list(self) -> list[Person]:
        with self.lock:
            return list(self._people)

    def get(self, username: str) -> Person | None:
        name = username.strip().casefold()
        with self.lock:
            return next((p for p in self._people if p.username.casefold() == name), None)

    def by_id(self, pid: str) -> Person | None:
        with self.lock:
            return next((p for p in self._people if p.id == pid), None)

    def data_dir(self, pid: str) -> Path:
        return self.folder / pid

    def add(self, username: str, password: str, owner: str = "") -> Person:
        username = validate_new_credentials(username, password)
        with self.lock:
            if owner and username.casefold() == owner.casefold() or self.get(username):
                raise AuthError(f"Someone is already called “{username}”. Choose another name.")
            if len(self._people) >= MAX_PEOPLE:
                raise AuthError(f"Codetta has room for {MAX_PEOPLE} listeners.")
            person = Person(secrets.token_hex(8), username, hash_password(password), secrets.token_urlsafe(18), time.time())
            self._people.append(person)
            try:
                self._save()
            except BaseException:
                self._people.remove(person)
                raise
            return person

    def remove(self, pid: str) -> Person | None:
        """Take a person off the list and delete their listening data."""
        with self.lock:
            person = self.by_id(pid)
            if person is None:
                return None
            self._people.remove(person)
            try:
                self._save()
            except BaseException:
                self._people.append(person)
                raise
        shutil.rmtree(self.data_dir(person.id), ignore_errors=True)
        return person

    def set_password(self, pid: str, password: str) -> Person:
        with self.lock:
            person = self.by_id(pid)
            if person is None:
                raise AuthError("That person isn't on the list any more.")
            validate_new_credentials(person.username, password)
            old = person.password_hash
            person.password_hash = hash_password(password)
            try:
                self._save()
            except BaseException:
                person.password_hash = old
                raise
            return person

    def set_manager(self, pid: str, on: bool) -> Person:
        """Make someone a library manager, or a listener again."""
        with self.lock:
            person = self.by_id(pid)
            if person is None:
                raise AuthError("That person isn't on the list any more.")
            if person.manager == on:
                return person
            person.manager = on
            try:
                self._save()
            except BaseException:
                person.manager = not on
                raise
            return person

    def new_app_password(self, pid: str) -> str:
        with self.lock:
            person = self.by_id(pid)
            if person is None:
                raise AuthError("That person isn't on the list any more.")
            old = person.app_password
            person.app_password = secrets.token_urlsafe(18)
            try:
                self._save()
            except BaseException:
                person.app_password = old
                raise
            return person.app_password

    def check(self, username: str, password: str) -> Person | None:
        if self.damaged:
            return None
        person = self.get(username)
        if person is None:
            hash_password(password)  # spend the same time either way: no telling which names exist
            return None
        return person if verify_password(password, person.password_hash) else None

    def by_app_password(self, key: str) -> Person | None:
        """The person whose music-app password (or API key) this is."""
        if self.damaged or not key:
            return None
        found = None
        for p in self.list():  # look at every one, so the time taken doesn't say which matched
            if hmac.compare_digest(p.app_password.encode(), key.encode()):
                found = p
        return found

    def touch(self, pid: str) -> None:
        """Remember when someone was last active (written at most every few minutes)."""
        with self.lock:
            person = self.by_id(pid)
            now = time.time()
            if person is None or (person.last_seen and now - person.last_seen < SEEN_EVERY):
                return
            person.last_seen = now
            try:
                self._save()
            except (OSError, AuthError):
                pass


class PerPerson:
    """One store per person (listening data, ListenBrainz): the owner's, made at startup, and each
    listener's, opened the first time it's needed from ``people/<id>/``."""

    def __init__(self, owner, make, ids) -> None:
        self.owner = owner
        self._make = make  # person id -> their store
        self._ids = ids  # () -> the ids of everyone on the list now
        self._others: dict = {}
        self._lock = threading.Lock()

    def get(self, pid: str | None = None):
        pid = current_person.get() if pid is None else pid
        if not pid:
            return self.owner
        with self._lock:
            store = self._others.get(pid)
            if store is None:
                store = self._others[pid] = self._make(pid)
            return store

    def all(self) -> list:
        """Everyone's store: what happens to files (a move, a rename) happens for everyone."""
        return [self.owner] + [self.get(pid) for pid in self._ids()]

    def forget(self, pid: str) -> None:
        with self._lock:
            store = self._others.pop(pid, None)
        close = getattr(store, "close", None)
        if close:
            close()


class ForPerson:
    """Stands in for the current person's store, so code written for one store needs no change:
    ``listening.star(...)`` stars for whoever's request this is. ``.hub`` reaches them all."""

    def __init__(self, hub: PerPerson) -> None:
        object.__setattr__(self, "hub", hub)

    def __getattr__(self, name):
        return getattr(self.hub.get(), name)

    def __setattr__(self, name, value):
        setattr(self.hub.get(), name, value)
