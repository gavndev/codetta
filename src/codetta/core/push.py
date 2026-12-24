"""Phone notifications: Codetta's notifications sent on to your phone, through ntfy, Gotify or a webhook.

The bell in the page only helps while the page is open. This sends the same notifications (only the
kinds you pick) to a push service, which puts them on your phone's lock screen:

* **ntfy** (ntfy.sh, or your own ntfy server): a topic name, and an access token if your server needs one.
* **Gotify** (your own server): an application token.
* **Webhook**: a JSON post to any address. It carries ``text`` and ``content`` fields too, so a
  Slack, Discord, Mattermost or Home Assistant webhook shows it as it is.

It's a connection (``push``), so offline mode blocks it. Settings live in ``push.json`` in the config
folder, readable by its owner only: tokens and webhook addresses are never sent back to the page.
Sending happens on one background thread, in order, so nothing that notifies waits for the network.
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from codetta.core.addresses import address_problem
from codetta.core.atomicwrite import atomic_write
from codetta.core.mediaserver import Request, ServerError, http_request

SERVICES = ("ntfy", "gotify", "webhook")
KINDS = ("inbox", "soulseek", "problem", "update")  # what can go to the phone; "warning" always does
NTFY = "https://ntfy.sh"
TOPIC = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass
class PushSettings:
    service: str = "ntfy"
    url: str = ""  # ntfy server, Gotify server, or the webhook's address
    topic: str = ""  # ntfy
    token: str = ""  # ntfy access token (optional), Gotify application token
    link: str = ""  # Codetta's own address: tapping the notification opens it
    kinds: list[str] = field(default_factory=lambda: list(KINDS))


def check_url(url: str, webhook: bool = False) -> str:
    """A clean http(s) address, or ValueError with what's wrong (for people)."""
    url = url.strip()
    if not webhook and not re.fullmatch(r"[a-z][a-z0-9+.-]*:/*", url, re.I):
        url = url.rstrip("/")
    if url and not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        url = "https://" + url
    if not url:
        return ""
    # A webhook's address may end in "?token=…"; the others are a server's address and nothing more.
    problem = address_problem(re.split(r"[?#]", url, maxsplit=1)[0] if webhook and not re.search(r"\s", url) else url)
    if problem == "port":
        raise ValueError("The port in that address should be a number, like :8080")
    if problem:
        raise ValueError("That address should look like https://ntfy.sh or http://192.168.1.50:8080")
    return url


class PushStore:
    def __init__(self, file: Path) -> None:
        self.file = file
        self.lock = threading.RLock()
        self.settings = PushSettings()
        try:
            data = json.loads(file.read_text("utf-8"))
            s = data.get("settings") if isinstance(data, dict) else None
            if isinstance(s, dict):
                kinds = s.get("kinds")
                self.settings = PushSettings(
                    **{k: str(v) for k, v in s.items() if k in PushSettings.__dataclass_fields__ and k != "kinds"},
                    kinds=[k for k in kinds if k in KINDS] if isinstance(kinds, list) else list(KINDS))
        except (OSError, ValueError, TypeError):
            pass
        if self.settings.service not in SERVICES:
            self.settings.service = "ntfy"

    @property
    def configured(self) -> bool:
        s = self.settings
        if s.service == "ntfy":
            return bool(s.topic)
        if s.service == "gotify":
            return bool(s.url and s.token)
        return bool(s.url)

    def save(self) -> None:
        with self.lock:
            atomic_write(self.file, json.dumps({"settings": asdict(self.settings)}), private=True)


def _priority(kind: str, service: str) -> int:
    urgent = kind in ("problem", "warning")
    return (4 if urgent else 3) if service == "ntfy" else (8 if urgent else 5)


class Push:
    def __init__(self, store: PushStore, enabled: Callable[[], bool], request: Request = http_request) -> None:
        self.store = store
        self.enabled = enabled
        self.request = request
        self.last: dict = {"at": 0.0, "error": ""}  # the last send, for Settings
        self.on_problem: Callable[[str | None], None] = lambda error: None  # error, or None once it works
        self._queue: queue.Queue = queue.Queue(maxsize=100)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        return self.enabled() and self.store.configured

    def notify(self, n: dict) -> None:
        """A new notification (from Notifications.add): send it if it's a kind that goes to the phone."""
        kind = n.get("kind")
        if not self.active or (kind != "warning" and kind not in self.store.settings.kinds):
            return
        try:
            self._queue.put_nowait(n)
        except queue.Full:
            return  # the service is down and a hundred are waiting: these would be stale anyway
        with self._lock:
            if not (self._thread and self._thread.is_alive()):
                self._thread = threading.Thread(target=self._run, name="codetta-push", daemon=True)
                self._thread.start()

    def _run(self) -> None:
        while True:
            try:
                n = self._queue.get(timeout=30)
            except queue.Empty:
                with self._lock:
                    if self._queue.empty():
                        self._thread = None
                        return
                continue
            try:
                self.send(n)
            except ServerError as exc:
                self.on_problem(str(exc))
            except Exception as exc:  # noqa: BLE001 - never let one bad send stop the next
                self.on_problem(str(exc))
            else:
                self.on_problem(None)

    def send(self, n: dict) -> None:
        """Send one now (ServerError when the service can't be reached or says no)."""
        s = self.store.settings
        title, message = n.get("title") or "Codetta", n.get("body") or ""
        kind = n.get("kind") or ""
        try:
            if s.service == "ntfy":
                payload = {"topic": s.topic, "title": title, "message": message or title,
                           "priority": _priority(kind, "ntfy"), "tags": ["warning"] if kind in ("problem", "warning") else ["musical_note"]}
                if s.link:
                    payload["click"] = s.link
                headers = {"Content-Type": "application/json"}
                if s.token:
                    headers["Authorization"] = f"Bearer {s.token}"
                url = s.url or NTFY
            elif s.service == "gotify":
                payload = {"title": title, "message": message or title, "priority": _priority(kind, "gotify")}
                if s.link:
                    payload["extras"] = {"client::notification": {"click": {"url": s.link}}}
                headers = {"Content-Type": "application/json", "X-Gotify-Key": s.token}
                url = f"{s.url}/message"
            else:
                text = f"{title}\n{message}" if message else title
                payload = {"source": "codetta", "kind": kind, "title": title, "message": message,
                           "time": n.get("time") or int(time.time()), "link": s.link or None, "text": text, "content": text}
                headers = {"Content-Type": "application/json"}
                url = s.url
            status, _ = self.request("POST", url, headers, json.dumps(payload, ensure_ascii=False).encode())
            if status in (401, 403):
                raise ServerError(f"{self.name} turned down the token ({status}). Check it in Settings → Notifications.")
            if not 200 <= status < 300:
                raise ServerError(f"{self.name} answered with an error ({status}).")
        except ServerError as exc:
            self.last = {"at": time.time(), "error": str(exc)}
            raise
        self.last = {"at": time.time(), "error": ""}

    @property
    def name(self) -> str:
        return {"ntfy": "ntfy", "gotify": "Gotify", "webhook": "The webhook"}[self.store.settings.service]
