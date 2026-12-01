"""Phone notifications (Settings → Notifications): where they go, which kinds, and a test."""
from __future__ import annotations

import time
from urllib.parse import urlsplit

from fastapi import HTTPException

from codetta.core.mediaserver import ServerError
from codetta.core.push import KINDS, NTFY, TOPIC, check_url
from codetta.web.common import PushSettingsIn


def register(app, shared) -> None:
    push = shared.push
    store = push.store
    connections = shared.connections

    def push_out() -> dict:
        s = store.settings
        hook = urlsplit(s.url) if s.service == "webhook" and s.url else None
        return {
            "enabled": connections.enabled("push"),
            "locked_by": connections.locked_by("push"),
            "configured": store.configured,
            "service": s.service,
            # A webhook's address usually holds its secret (Discord, Slack): only its site is shown.
            "url": s.url if s.service != "webhook" else "",
            "webhook_site": hook.hostname if hook else "",
            "topic": s.topic, "has_token": bool(s.token), "link": s.link,
            "kinds": list(s.kinds), "choosable": list(KINDS),
            "last": push.last if push.last["at"] else None,
        }

    @app.get("/api/push")
    def get_push() -> dict:
        """Phone notifications: where they go (never the token or a webhook's address) and which kinds."""
        return push_out()

    @app.put("/api/push/settings")
    def put_push_settings(body: PushSettingsIn) -> dict:
        topic, url = body.topic.strip(), body.url.strip()
        if body.service == "ntfy" and "/" in topic:  # the whole address pasted: https://ntfy.sh/mytopic
            base, _, topic = topic.rstrip("/").rpartition("/")
            url = url or (base if "://" in base else "")
        try:
            url = check_url(url, webhook=body.service == "webhook") if url or body.service != "webhook" else ""
            link = check_url(body.link) if body.link.strip() else ""
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if body.service == "ntfy":
            if url == NTFY:
                url = ""
            if topic and not TOPIC.match(topic):
                raise HTTPException(422, "An ntfy topic is letters, numbers, - and _ only (up to 64).")
        token = body.token.strip() if body.token is not None else None
        if token and (not token.isprintable() or any(c.isspace() for c in token)):
            raise HTTPException(422, "That doesn't look like a token.")
        with store.lock:
            s = store.settings
            if body.service != s.service:  # another service: its token and address don't carry over
                s.token = ""
                if body.service == "webhook" or s.service == "webhook":
                    s.url = ""
            s.service = body.service
            if body.service != "webhook" or url:  # a webhook's saved address is kept when left empty
                s.url = url
            s.topic = topic if body.service == "ntfy" else ""
            if token is not None:
                s.token = token
            s.link = link
            if body.kinds is not None:
                s.kinds = [k for k in KINDS if k in body.kinds]
            try:
                store.save()
            except OSError as exc:
                raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return push_out()

    @app.post("/api/push/test")
    def test_push() -> dict:
        """Send a test notification now, and say how it went."""
        shared.require_connection("push")
        if not store.configured:
            raise HTTPException(409, {"ntfy": "Add a topic first.", "gotify": "Add your Gotify server's address and an application token first.",
                                      "webhook": "Add the webhook's address first."}[store.settings.service])
        try:
            push.send({"kind": "test", "title": "Codetta is connected",
                       "body": "Notifications you choose in Settings → Notifications will arrive here.", "time": int(time.time())})
        except ServerError as exc:
            raise HTTPException(502, str(exc)) from exc
        push.on_problem(None)
        return push_out()
