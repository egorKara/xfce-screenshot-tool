"""Cheap liveness probe for an X11 display that never initialises GTK.

Opening a display with :func:`Gdk.Display.open` costs 5-15 ms because it performs
the whole X handshake and builds the GDK screen objects - work the application
immediately repeats when :class:`Gtk.Application` starts. A plain socket connect
to the display's listening socket answers the same question ("is anything there?")
in microseconds, and only when that check is negative do we fall back to GDK for
an authoritative answer.
"""

from __future__ import annotations

import socket
from collections.abc import Callable
from pathlib import Path

X11_SOCKET_DIR = Path("/tmp/.X11-unix")
TCP_DISPLAY_BASE = 6000
PROBE_TIMEOUT = 0.25

ConnectUnix = Callable[[str], None]
ConnectTcp = Callable[[str, int], None]


def parse_display(display: str) -> tuple[str, int] | None:
    """Split an X display string into ``(host, display_number)``.

    Handles the shapes Xlib accepts in ``DISPLAY``: ``:0``, ``:0.0``, ``unix:0``,
    ``host:10.0`` and an explicit socket path such as ``/tmp/.X11-unix/X0``.
    An empty host means a local (unix socket) display.
    """
    value = display.strip()
    if not value:
        return None
    if value.startswith("/"):
        name = value.rsplit("/", 1)[-1]
        if not name.startswith("X") or not name[1:].isdigit():
            return None
        return "", int(name[1:])
    if ":" not in value:
        return None
    host, _, rest = value.rpartition(":")
    number = rest.split(".", 1)[0]
    if not number.isdigit():
        return None
    if host in {"", "unix"}:
        return "", int(number)
    return host, int(number)


def _connect_unix(address: str) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(PROBE_TIMEOUT)
        connection.connect(address)


def _connect_tcp(host: str, port: int) -> None:
    with socket.create_connection((host, port), timeout=PROBE_TIMEOUT):
        pass


def x11_display_reachable(
    display: str,
    *,
    connect_unix: ConnectUnix | None = None,
    connect_tcp: ConnectTcp | None = None,
) -> bool:
    """Return True when the display's socket accepts a connection.

    A False result is advisory: callers confirm with GDK, because exotic setups
    (proxies, ssh forwards, non-standard socket directories) still work.
    """
    parsed = parse_display(display)
    if parsed is None:
        return False
    host, number = parsed
    if host:
        try:
            (connect_tcp or _connect_tcp)(host, TCP_DISPLAY_BASE + number)
        except OSError:
            return False
        return True
    path = str(X11_SOCKET_DIR / f"X{number}")
    # Xlib prefers the abstract namespace, then the filesystem socket.
    for address in ("\0" + path, path):
        try:
            (connect_unix or _connect_unix)(address)
        except OSError:
            continue
        return True
    return False
