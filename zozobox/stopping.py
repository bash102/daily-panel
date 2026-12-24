"""Stop a long-running program cleanly on SIGTERM and SIGINT."""

from __future__ import annotations

import logging
import queue
import signal
import threading
from typing import Any

log = logging.getLogger(__name__)


def stop_on_signals(stop: threading.Event) -> dict[int, Any]:
    """Set `stop` on SIGTERM and SIGINT, and return the handlers this replaced.
    Call it on the main thread.

    A waiting thread sets the event. The handler interrupts the main thread,
    often inside `stop.wait()`, and calling `stop.set()` there can deadlock on
    the event's own lock. `SimpleQueue.put` is safe to call from a handler."""
    received: queue.SimpleQueue[int] = queue.SimpleQueue()

    def set_stop() -> None:
        signum = received.get()
        log.info("signal %s: stopping", signal.Signals(signum).name)
        stop.set()

    threading.Thread(target=set_stop, name="stop", daemon=True).start()
    return {s: signal.signal(s, lambda signum, _frame: received.put(signum))
            for s in (signal.SIGTERM, signal.SIGINT)}
