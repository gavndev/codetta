"""Settings → People: the owner adds and removes listeners (owner-only, like every route not in
LISTENER_ROUTES). Listeners' own music-app password is in routes/subsonic.py."""
from __future__ import annotations

import logging

from fastapi import HTTPException

from codetta.core.auth import AuthError, BusyError
from codetta.core.people import DAMAGED
from codetta.web.common import PersonIn, PersonPasswordIn, PersonRoleIn

log = logging.getLogger("codetta")


def register(app, shared) -> None:
    settings = shared.settings
    people = shared.people
    sessions = shared.sessions
    avatars = shared.avatars
    forget = shared.later("forget_person")  # routes/listening.py: closes their listening data

    def needs_sign_in() -> None:
        if not settings.auth or settings.desktop_token:
            raise HTTPException(409, "Listeners need sign-in, which is off on this Codetta.")

    def owner_name() -> str:
        account = shared.accounts.get()
        return account.username if account else ""

    @app.get("/api/people")
    def list_people() -> dict:
        """Listeners: names and when each was last active (never what they play)."""
        return {"people": [p.public() for p in people.list()], "damaged": DAMAGED if people.damaged else None,
                "available": bool(settings.auth and not settings.desktop_token)}

    @app.post("/api/people")
    def add_person(body: PersonIn) -> dict:
        needs_sign_in()
        try:
            person = people.add(body.username, body.password, owner=owner_name())
        except BusyError as exc:
            raise HTTPException(503, str(exc), headers={"Retry-After": "5"}) from exc
        except AuthError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save the list of listeners: {exc}") from exc
        log.info("Listener %r added", person.username)
        return person.public()

    @app.post("/api/people/{pid}/password")
    def reset_person_password(pid: str, body: PersonPasswordIn) -> dict:
        """A new password for a listener; their browsers are signed out."""
        needs_sign_in()
        try:
            person = people.set_password(pid, body.password)
        except BusyError as exc:
            raise HTTPException(503, str(exc), headers={"Retry-After": "5"}) from exc
        except AuthError as exc:
            raise HTTPException(404 if people.by_id(pid) is None else 422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save the new password: {exc}") from exc
        sessions.revoke_user(person.username)
        return person.public()

    @app.put("/api/people/{pid}")
    def set_person_role(pid: str, body: PersonRoleIn) -> dict:
        """Make someone a library manager (they may change the library too), or a listener again. Their
        open pages pick it up on the next request: the role is read from the list every time."""
        needs_sign_in()
        try:
            person = people.set_manager(pid, body.manager)
        except BusyError as exc:
            raise HTTPException(503, str(exc), headers={"Retry-After": "5"}) from exc
        except AuthError as exc:
            raise HTTPException(404 if people.by_id(pid) is None else 422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save the list of listeners: {exc}") from exc
        log.info("%r is now %s", person.username, "a library manager" if person.manager else "a listener")
        return person.public()

    @app.delete("/api/people/{pid}")
    def remove_person(pid: str) -> dict:
        """Remove a listener: their account, sign-ins, music-app password, picture and listening data."""
        person = people.by_id(pid)
        if person is None:
            raise HTTPException(404, "That person isn't on the list any more.")
        forget(pid)
        try:
            people.remove(pid)
        except (AuthError, OSError) as exc:
            raise HTTPException(500, f"Could not save the list of listeners: {exc}") from exc
        sessions.revoke_user(person.username)
        avatars.delete(person.username)
        shared.prefs.forget(person.username)
        log.info("Listener %r removed", person.username)
        return {"ok": True}
