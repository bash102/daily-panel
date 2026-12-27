"""Slap-proof button input.

`ButtonArbiter` is pure logic (no threads, no hardware) fed with raw edges and
timestamps, so it is fully unit-testable. `ButtonInput` wraps it with a
hardware backend and a polling thread, and publishes events on a queue.

Rules (SPEC section 3):
- 20 ms debounce per button. Edges inside the window are ignored, but the pin
  is re-read when the window closes, so a very short tap is never "lost" and a
  button is never left stuck in the wrong state.
- First press wins. After an accepted press, every press on any button is
  dropped (not queued) for `lockout_s`.
- An accepted press is followed by one Hold if the button is still down after
  `hold_s`, one LongHold after `long_hold_s`, and a Release when it comes up. A
  dropped press has none of them, unless that button alone is held down for
  `long_hold_s`: nobody slaps that long, so then it counts after all. When the
  accepted press came up less than `FLICKER_S` before, it goes on instead.
- Holding the chord buttons together for `chord_hold_s` emits one ParentChord.
  Once both are down, neither press gives any of those any more. A dropped one
  still can, when the chord is given up.

Interpreting presses (skip / switch / "Print ignored mid-item") is the
interaction engine's job, not this module's.
"""

from __future__ import annotations

import logging
import math
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, Protocol, Union

from .config import Btn, ButtonConfig

log = logging.getLogger(__name__)

FLICKER_S = 0.1  # a contact that opens for less than this did not end the press


@dataclass(frozen=True)
class Press:
    button: Btn
    t: float


@dataclass(frozen=True)
class Hold:
    button: Btn
    t: float


@dataclass(frozen=True)
class LongHold:
    button: Btn
    t: float


@dataclass(frozen=True)
class Release:
    button: Btn
    t: float


@dataclass(frozen=True)
class ParentChord:
    t: float


Event = Union[Press, Hold, LongHold, Release, ParentChord]
Reader = Callable[[Btn], bool]


class ButtonArbiter:
    """Debounce, lockout, hold and chord detection. Not thread-safe; callers lock."""

    def __init__(self, cfg: ButtonConfig, read: Reader):
        self.cfg = cfg
        self._read = read
        self._buttons = tuple(cfg.pins)
        self._down = {b: False for b in self._buttons}
        self._last_edge = {b: -math.inf for b in self._buttons}
        self._pending = {b: False for b in self._buttons}  # an edge was ignored
        self._last_accepted = -math.inf
        self._pressed_at: dict[Btn, float] = {}  # accepted presses still down
        self._holds: dict[Btn, list[type[Hold] | type[LongHold]]] = {}  # still to send, in order
        self._dropped_at: dict[Btn, float] = {}  # dropped presses still down: alone since
        self._ended: tuple[Btn, float, float] | None = None  # last accepted press: button, down, up
        self._chord_since: float | None = None
        self._chord_fired = False

    def is_down(self, button: Btn) -> bool:
        return self._down[button]

    def edge(self, button: Btn, pressed: bool, t: float) -> list[Event]:
        """Raw edge from hardware. Returns zero or more events."""
        if t - self._last_edge[button] < self.cfg.debounce_s:
            self._pending[button] = True  # re-read once the window closes
            return []
        return self._apply(button, pressed, t)

    def tick(self, t: float) -> list[Event]:
        """Call periodically: settles pending debounces and checks holds and
        the chord."""
        events: list[Event] = []
        for b in self._buttons:
            if self._pending[b] and t - self._last_edge[b] >= self.cfg.debounce_s:
                self._pending[b] = False
                level = bool(self._read(b))
                if level != self._down[b]:
                    events += self._apply(b, level, t)
            events += self._check_dropped(b, t) + self._check_hold(b, t)
        if (
            self._chord_since is not None
            and not self._chord_fired
            and t - self._chord_since >= self.cfg.chord_hold_s
        ):
            self._chord_fired = True
            for b in self.cfg.chord:
                self._dropped_at.pop(b, None)
            events.append(ParentChord(t))
        return events

    def _check_dropped(self, button: Btn, t: float) -> list[Event]:
        since = self._dropped_at.get(button)
        if since is None or t - since < self.cfg.long_hold_s or sum(self._down.values()) > 1:
            return []
        return self._accept(button, since, t)

    def _accept(self, button: Btn, since: float, t: float) -> list[Event]:
        self._dropped_at.pop(button, None)
        self._last_accepted = t
        self._pressed_at[button] = since
        self._holds[button] = [Hold, LongHold]
        return [Press(button, t)]

    def _check_hold(self, button: Btn, t: float) -> list[Event]:
        since = self._pressed_at.get(button)
        if since is None:
            return []
        after = {Hold: self.cfg.hold_s, LongHold: self.cfg.long_hold_s}
        left = self._holds[button]
        events: list[Event] = []
        while left and t - since >= after[left[0]]:
            events.append(left.pop(0)(button, t))
        return events

    def _apply(self, button: Btn, pressed: bool, t: float) -> list[Event]:
        if pressed == self._down[button]:
            return []  # duplicate edge, nothing changed
        self._last_edge[button] = t
        self._down[button] = pressed
        self._dropped_at = {b: since if b == button else t for b, since in self._dropped_at.items()}
        events: list[Event] = []
        if pressed and t - self._last_accepted >= self.cfg.lockout_s:
            events += self._accept(button, t, t)
        elif pressed and self._ended and self._ended[0] == button and t - self._ended[2] < FLICKER_S:
            self._pressed_at[button] = self._ended[1]
        elif pressed:
            self._dropped_at[button] = t
        elif button in self._pressed_at:  # only a release: a press starts from up
            events += self._check_hold(button, t)  # it may have come up between two ticks
            self._ended = (button, self._pressed_at.pop(button), t)
            events.append(Release(button, t))
        else:
            self._dropped_at.pop(button, None)
        both = all(self._down[b] for b in self.cfg.chord)
        if both:
            for b in self.cfg.chord:
                self._pressed_at.pop(b, None)
        if both and self._chord_since is None:
            self._chord_since, self._chord_fired = t, False
        elif not both:
            self._chord_since, self._chord_fired = None, False
        return events


class ButtonBackend(Protocol):
    def start(self, on_edge: Callable[[Btn, bool], None]) -> None: ...
    def read(self, button: Btn) -> bool: ...
    def close(self) -> None: ...


class FakeButtonBackend:
    """In-memory backend for tests and desktop runs."""

    def __init__(self, buttons):
        self.levels = {b: False for b in buttons}
        self._on_edge: Callable[[Btn, bool], None] | None = None

    def start(self, on_edge):
        self._on_edge = on_edge

    def read(self, button):
        return self.levels[button]

    def set(self, button: Btn, pressed: bool, *, notify: bool = True):
        self.levels[button] = pressed
        if notify and self._on_edge:
            self._on_edge(button, pressed)

    def close(self):
        self._on_edge = None


class ButtonInput:
    """Runs the arbiter against a backend; events appear on `self.events`."""

    def __init__(
        self,
        cfg: ButtonConfig,
        backend: ButtonBackend,
        clock: Callable[[], float] = time.monotonic,
        *,
        start_thread: bool = True,
    ):
        self.cfg = cfg
        self.backend = backend
        self.clock = clock
        self.events: "queue.Queue[Event]" = queue.Queue()
        self._lock = threading.Lock()
        self._arbiter = ButtonArbiter(cfg, backend.read)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        backend.start(self._on_edge)
        if start_thread:
            self._thread = threading.Thread(target=self._run, name="buttons", daemon=True)
            self._thread.start()

    def _publish(self, events: list[Event]) -> None:
        """Call with the lock held: edges and polls come on different threads,
        and a Release must not overtake its Hold. The queue has no limit, so
        this never waits for the engine."""
        for e in events:
            log.debug("button event %s", e)
            self.events.put(e)

    def _on_edge(self, button: Btn, pressed: bool) -> None:
        with self._lock:
            self._publish(self._arbiter.edge(button, pressed, self.clock()))

    def poll(self) -> None:
        """One reconcile/chord check. The thread calls this; tests may too."""
        with self._lock:
            self._publish(self._arbiter.tick(self.clock()))

    def _run(self) -> None:
        while not self._stop.wait(self.cfg.poll_s):
            try:
                self.poll()
            except Exception:  # never let input die silently
                log.exception("button poll failed")

    def close(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
        self.backend.close()
