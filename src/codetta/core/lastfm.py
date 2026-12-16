"""Last.fm scrobbling: what you play in music apps (and Codetta's own player) is added to your
Last.fm profile, next to (or instead of) ListenBrainz.

Last.fm needs an API account: an API key and its shared secret (last.fm/api/account/create). Since
2026 only Last.fm Pro members can create one, but scrobbling works with any key, old or new, and
only the scrobbling calls are used here (auth.getToken, auth.getSession, track.updateNowPlaying,
track.scrobble). The owner adds the key once (``lastfm-app.json`` in the config folder, owner-only,
or ``CODETTA_LASTFM_API_KEY`` / ``CODETTA_LASTFM_SECRET``); then each person connects their own
Last.fm account by approving Codetta on last.fm, which gives a session key (``lastfm.json``, in
their own folder). Neither the secret nor a session key is ever sent back to the page.

Like ListenBrainz: sends happen on a background thread, and a scrobble that can't be sent yet is
kept in ``lastfm-pending.jsonl`` and sent with the next one that goes through.
"""

from __future__ import annotations

import hashlib
import json
import logging
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from codetta.core.atomicwrite import atomic_write

log = logging.getLogger("codetta")

API = "https://ws.audioscrobbler.com/2.0/"
AUTH_PAGE = "https://www.last.fm/api/auth/"
MAX_PENDING = 2000
BATCH = 50  # Last.fm takes up to 50 scrobbles in one call
MIN_SECONDS = 30  # Last.fm's rule: a shorter song isn't a scrobble
HEX32 = re.compile(r"^[0-9a-fA-F]{32}$")  # an API key and a shared secret both look like this

Post = Callable[[dict], tuple[int, bytes]]  # (form fields) -> (status, body)

# Last.fm's error codes that only the person can fix: the session or the key stopped working.
NEEDS_YOU = {4, 9, 10, 14, 15, 26}
# Worth trying again later: Last.fm is busy, down, or asks to slow down.
TRY_LATER = {8, 11, 16, 29}


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirects)


def http_post(fields: dict, timeout: float = 10, limit: int = 100_000) -> tuple[int, bytes]:
    req = urllib.request.Request(API, data=urllib.parse.urlencode(fields).encode(), method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "Codetta"})
    try:
        with _OPENER.open(req, timeout=timeout) as resp:  # a fixed https address, no redirects
            return resp.status, resp.read(limit)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(10_000) if exc.fp else b""


def sign(fields: dict, secret: str) -> str:
    """Last.fm's signature: every field but ``format``, sorted by name, names and values run
    together, then the shared secret, MD5'd (their scheme, not a choice made here)."""
    raw = "".join(f"{k}{fields[k]}" for k in sorted(fields) if k not in ("format", "callback")) + secret
    return hashlib.md5(raw.encode("utf-8")).hexdigest()  # noqa: S324 - the API's own signing scheme


class LastfmError(Exception):
    pass


class LastfmApp:
    """The API key and shared secret (the owner's, used for everyone on this server)."""

    def __init__(self, folder: Path, env_key: str | None = None, env_secret: str | None = None) -> None:
        self.file = folder / "lastfm-app.json"
        self.env_key = (env_key or "").strip() or None
        self.env_secret = (env_secret or "").strip() or None
        self._key = self._secret = ""
        try:
            data = json.loads(self.file.read_text("utf-8"))
            self._key, self._secret = str(data.get("key") or ""), str(data.get("secret") or "")
        except (OSError, ValueError, AttributeError):
            pass

    @property
    def locked(self) -> bool:
        return bool(self.env_key and self.env_secret)

    @property
    def key(self) -> str:
        return self.env_key if self.locked else self._key

    @property
    def secret(self) -> str:
        return self.env_secret if self.locked else self._secret

    @property
    def ready(self) -> bool:
        return bool(self.key and self.secret)

    def set(self, key: str, secret: str) -> None:
        if self.locked:
            return
        self._key, self._secret = key.strip(), secret.strip()
        atomic_write(self.file, json.dumps({"key": self._key, "secret": self._secret}), private=True)


class LastfmScrobbler:
    """One person's Last.fm: their session (from approving Codetta on last.fm) and their scrobbles."""

    def __init__(self, folder: Path, enabled: Callable[[], bool], app: LastfmApp, post: Post = http_post) -> None:
        self.file = folder / "lastfm.json"
        self.pending_file = folder / "lastfm-pending.jsonl"
        self.enabled = enabled
        self.app = app
        self.post = post
        self._session = ""
        self._token = ""  # asked for, waiting for the person to approve it on last.fm
        self.user_name = ""
        self.last_error: str | None = None
        self.on_problem: Callable[[str | None], None] = lambda error: None
        self.sent = 0
        try:
            data = json.loads(self.file.read_text("utf-8"))
            self._session = str(data.get("session") or "")
            self._token = str(data.get("token") or "")
            self.user_name = str(data.get("user_name") or "")
        except (OSError, ValueError, AttributeError):
            pass
        self._queue: queue.Queue = queue.Queue(maxsize=500)
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None

    # --- Connecting an account ------------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return bool(self._session)

    @property
    def waiting(self) -> bool:
        return bool(self._token) and not self._session

    @property
    def ready(self) -> bool:
        return self.connected and self.app.ready and self.enabled()

    def _save(self) -> None:
        atomic_write(self.file, json.dumps({"session": self._session, "token": self._token, "user_name": self.user_name}), private=True)

    def _call(self, method: str, fields: dict | None = None, session: bool = False) -> dict:
        """One signed call; LastfmError with Last.fm's own message when it says no."""
        form = {**(fields or {}), "method": method, "api_key": self.app.key}
        if session:
            form["sk"] = self._session
        form["api_sig"] = sign(form, self.app.secret)
        form["format"] = "json"
        try:
            status, raw = self.post(form)
        except (OSError, ValueError) as exc:
            raise LastfmError(f"Couldn't reach Last.fm: {exc}") from exc
        data = _json(raw)
        if "error" in data or status != 200:
            code = data.get("error")
            err = LastfmError(f"Last.fm said: {data.get('message') or status}")
            err.code = code if isinstance(code, int) else None  # type: ignore[attr-defined]
            raise err
        return data

    def recent_tracks(self, page: int, to: int, limit: int = 200) -> dict:
        """One page of this person's scrobbles up to ``to`` (a Unix time), newest first
        (user.getRecentTracks). Sent with their session, so a profile that hides its listening still
        answers. For bringing their history into Codetta (core/lfimport.py)."""
        return self._call("user.getRecentTracks", {"user": self.user_name, "page": str(page), "limit": str(limit),
                                                   "to": str(to)}, session=True)

    def start(self) -> str:
        """Ask Last.fm for a token and give back the page where the person approves Codetta."""
        if not self.app.ready:
            raise LastfmError("Add the Last.fm API key and secret first.")
        token = str((self._call("auth.getToken")).get("token") or "")
        if not token:
            raise LastfmError("Last.fm didn't hand out a sign-in token. Try again.")
        self._token = token
        self._save()
        return f"{AUTH_PAGE}?{urllib.parse.urlencode({'api_key': self.app.key, 'token': token})}"

    def finish(self) -> str:
        """After approving on last.fm: swap the token for a session. The Last.fm user name."""
        if not self._token:
            raise LastfmError("Start by connecting your Last.fm account.")
        try:
            data = self._call("auth.getSession", {"token": self._token})
        except LastfmError as exc:
            if getattr(exc, "code", None) == 14:  # not approved yet
                raise LastfmError("Last.fm hasn't been told yet. Approve Codetta on the Last.fm page, then come back.") from None
            if getattr(exc, "code", None) == 15:  # the token ran out (they last an hour)
                self._token = ""
                self._save()
                raise LastfmError("That sign-in ran out. Connect again.") from None
            raise
        sess = data.get("session") or {}
        self._session, self.user_name, self._token = str(sess.get("key") or ""), str(sess.get("name") or ""), ""
        if not self._session:
            raise LastfmError("Last.fm didn't send a session back. Try connecting again.")
        self._save()
        self.last_error = None
        self.on_problem(None)
        return self.user_name

    def disconnect(self) -> None:
        self._session = self._token = self.user_name = ""
        self.last_error = None
        self._save()
        self.on_problem(None)

    # --- Scrobbles ------------------------------------------------------------------------------

    def now_playing(self, meta: dict, player: str = "") -> None:
        self._enqueue(("now", self._fields(meta)), keep=False)

    def listened(self, meta: dict, when: float | None = None, player: str = "") -> None:
        if meta.get("duration") and meta["duration"] < MIN_SECONDS:
            return
        self._enqueue(("scrobble", {**self._fields(meta), "timestamp": int(when or time.time())}), keep=True)

    @staticmethod
    def _fields(meta: dict) -> dict:
        out = {"artist": meta.get("artist") or "Unknown artist", "track": meta.get("title") or "Unknown title"}
        for name, key in (("album", "album"), ("albumArtist", "albumartist"), ("mbid", "recording_mbid"), ("trackNumber", "tracknumber")):
            if meta.get(key):
                out[name] = str(meta[key])
        if meta.get("duration"):
            out["duration"] = int(meta["duration"])
        return out

    def _enqueue(self, item: tuple, keep: bool) -> None:
        if not self.ready:
            return  # connection off, no key or not connected: nothing leaves the server
        try:
            self._queue.put_nowait((item, keep))
        except queue.Full:
            if keep:
                self._keep([item[1]])
            return
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, name="lastfm", daemon=True)
                self._worker.start()

    def _run(self) -> None:
        while True:
            try:
                (kind, fields), keep = self._queue.get(timeout=30)
            except queue.Empty:
                return
            if kind == "now":
                self._send("track.updateNowPlaying", fields)
            elif self._send_scrobbles([fields]) == "sent":
                self.flush()
            else:
                self._keep([fields])

    def _send(self, method: str, fields: dict) -> str:
        """"sent", "dropped" (Last.fm refused it for good) or "later" (keep it for another try)."""
        if not self.ready:
            return "later"
        try:
            self._call(method, fields, session=True)
        except LastfmError as exc:
            code = getattr(exc, "code", None)
            self.last_error = str(exc)
            if code in NEEDS_YOU:
                self.on_problem(self.last_error)
                return "later"
            return "later" if code in TRY_LATER or code is None else "dropped"
        self.last_error = None
        self.on_problem(None)
        return "sent"

    def _send_scrobbles(self, batch: list[dict]) -> str:
        fields = {f"{k}[{i}]": v for i, one in enumerate(batch) for k, v in one.items()}
        result = self._send("track.scrobble", fields)
        if result == "sent":
            self.sent += len(batch)
        return result

    # --- Scrobbles that couldn't be sent yet ----------------------------------------------------

    def _keep(self, items: list[dict]) -> None:
        with self._lock:
            try:
                lines = self.pending_file.read_text("utf-8").splitlines() if self.pending_file.exists() else []
                lines = (lines + [json.dumps(x) for x in items])[-MAX_PENDING:]
                atomic_write(self.pending_file, "\n".join(lines) + "\n")
            except OSError:
                pass

    def pending(self) -> int:
        try:
            return sum(1 for line in self.pending_file.read_text("utf-8").splitlines() if line.strip())
        except OSError:
            return 0

    def flush(self) -> None:
        """Send scrobbles kept from earlier (50 at a time; whatever can't go yet stays kept)."""
        with self._lock:
            try:
                lines = [line for line in self.pending_file.read_text("utf-8").splitlines() if line.strip()]
            except OSError:
                return
            self.pending_file.unlink(missing_ok=True)
        items = []
        for line in lines:
            try:
                items.append(json.loads(line))
            except ValueError:
                continue
        for i in range(0, len(items), BATCH):
            if self._send_scrobbles(items[i:i + BATCH]) == "later":
                self._keep(items[i:])
                return


def _json(raw: bytes) -> dict:
    try:
        data = json.loads(raw or b"{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}
