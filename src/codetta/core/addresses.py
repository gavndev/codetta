"""The addresses people type for their own servers (Navidrome, slskd, Lidarr…): read the same way everywhere."""

from __future__ import annotations

import re
from urllib.parse import urlsplit


def with_scheme(url: str) -> str:
    """What was typed, tidied: "navidrome:4533" -> "http://navidrome:4533", without a slash at the end.
    Any other scheme is left for ``address_problem`` to refuse."""
    url = url.strip()
    if re.fullmatch(r"[a-z][a-z0-9+.-]*:/*", url, re.I):
        return url  # "http://" and nothing after it: never a server called "http"
    url = url.rstrip("/")
    if url and not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        url = "http://" + url
    return url


def address_problem(url: str) -> str:
    """Why ``url`` can't be a server's address: "port" (not a number), "address" (anything else), or "" (it can)."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:  # "http://[::1", say
        return "address"
    if (parts.scheme not in ("http", "https") or not host or parts.username is not None or parts.password is not None
            or not url.isprintable() or any(c.isspace() for c in url) or parts.query or parts.fragment):
        return "address"
    try:
        parts.port  # one that isn't a number, or is over 65535, raises
    except ValueError:
        return "port"
    try:
        host.encode("idna")  # "a..b", or a name that's too long
    except UnicodeError:
        return "address"
    return ""
