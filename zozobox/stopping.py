"""Stop a long-running program cleanly on SIGTERM and SIGINT."""

from __future__ import annotations

import logging
import signal
import threading
from typing import Any

log = logging.getLogger(__name__)


def stop_on_signals(stop: threading.Event) -> dict[int, Any]:
    """Set `stop` on SIGTERM and SIGINT, and return the handlers this replaced.
    Call it on the main thread.

    The handler sets the event from another thread. It interrupts the main
    thread, often inside `stop.wait()`, and calling `stop.set()` there can
    deadlock on the event's own lock."""
    def set_stop(signum: int) -> None:
        log.info("signal %s: stopping", signal.Signals(signum).name)
        stop.set()

    def handler(signum: int, _frame: Any) -> None:
        threading.Thread(target=set_stop, args=(signum,), name="stop", daemon=True).start()

    return {s: signal.signal(s, handler) for s in (signal.SIGTERM, signal.SIGINT)}
