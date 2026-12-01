"""Run a blocking job off the GTK main loop and report back on it.

Deliberately free of PyGObject imports at module level: the mechanics are testable
without a display, and ``GLib`` is imported only when the default scheduler is used.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

IdleAdd = Callable[..., Any]
Callback = Callable[[Any, Exception | None], None]


def run_in_background(
    work: Callable[[], Any],
    on_done: Callback,
    *,
    idle_add: IdleAdd | None = None,
    name: str = "screenshot-tool-worker",
) -> threading.Thread:
    """Execute ``work`` on a daemon thread, then call ``on_done(result, error)``.

    ``on_done`` always runs through ``idle_add`` (``GLib.idle_add`` by default), so a
    caller that touches GTK widgets from it stays on the main loop. The thread is a
    daemon: if the application quits mid-flight, the write is abandoned, not waited for.
    """
    if idle_add is None:
        from gi.repository import GLib

        idle_add = GLib.idle_add

    def runner() -> None:
        result: Any = None
        error: Exception | None = None
        try:
            result = work()
        except Exception as exc:  # delivered to the caller, not swallowed
            error = exc
        idle_add(_finish, on_done, result, error)

    thread = threading.Thread(target=runner, name=name, daemon=True)
    thread.start()
    return thread


def _finish(on_done: Callback, result: Any, error: Exception | None) -> bool:
    on_done(result, error)
    return False  # one-shot GLib idle source
