"""The interaction engine (PLAN M5, SPEC sections 2 - 6).

A deterministic, tick-driven state machine:

    eng = Engine(cfg, store, audio_out, audio_in, printer, leds, phrases,
                 mood_classifier, soundboard, clock=time.monotonic)
    eng.handle(event)   # a buttons.Press, Hold, LongHold, Release or ParentChord
    eng.tick()          # drive the running experience, periodic checks
    eng.start(button_input.events)   # or: a thread running both, every ~20 ms

At most one experience runs at a time. A press of another button cancels it
(no print) and starts that button's experience; a press of the same button is
the role's skip rule. While a caller's message plays, that press waits: its
release skips to the next message, a hold stops. A long hold of the messages
button records a message from the child, whether or not one plays. Only the
message a parent asks for on the dashboard and the bell for a caller's new
message start without a press. Nothing in
here may crash the box: every failure is logged, the experience in progress
ends, and the engine carries on.
"""

from __future__ import annotations

import collections
import logging
import math
import queue
import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..audio import AudioIn, AudioOut, Output
from ..buttons import Hold, LongHold, ParentChord, Press, Release
from ..config import BoxConfig, Btn, Role
from ..leds import LedState
from ..store import RECORD_MESSAGE, Kind, RequestStatus
from ..store.events import EventType
from . import builders
from .experience import Experience
from .sources import MoodClassifier, PhraseBook, Soundboard, phrase_variants
from .steps import PlayStep

log = logging.getLogger(__name__)


@dataclass
class EngineSettings:
    """Engine tunables. Runtime settings (volume, cap, quiet hours) come from
    the store; these are fixed per install."""

    click: Path | None = None  # short click on every accepted press (box speaker)
    beep: Path | None = None  # "start talking" beep before the caller reply
    bell: Path | None = None  # a caller's new message arrived (box speaker)
    repeat_pause_s: float = 3.0  # letter: time for the child to repeat each word
    mood_record_s: float = 8.0
    classify_timeout_s: float = 20.0  # longer = treated as offline
    sleepy_interval_s: float = 300.0  # quiet hours: one "shh" per 5 min at most, but for each long hold
    recent_clips: int = 5  # soundboard: don't repeat any of the last N clips
    praise_phrases: tuple[str, ...] = ("praise_great_job", "praise_well_done", "praise_you_did_it")
    record_join_s: float = 3.0  # wait this long for the recorder to stop
    print_timeout_s: float = 60.0  # a print job running longer counts as failed
    close_join_s: float = 15.0  # close(): wait this long for print jobs / late saves
    click_retry_s: float = 2.0  # a click suppressed by the mute is retried this long
    max_play_s: float = 900.0  # a sound still "playing" after this is stopped
    state_poll_s: float = 1.0  # quiet hours / day rollover / volume checks
    led_refresh_s: float = 5.0  # re-read "something new" state (sync may add messages)
    tick_s: float = 0.02


class Engine:
    def __init__(
        self,
        cfg: BoxConfig,
        store,
        audio_out: AudioOut,
        audio_in: AudioIn,
        printer,
        leds,
        phrases: PhraseBook,
        mood_classifier: MoodClassifier,
        soundboard: Soundboard,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
        *,
        settings: EngineSettings | None = None,
        on_parent_chord: Callable[[ParentChord], threading.Thread | None] | None = None,
    ):
        self.cfg = cfg
        self.roles: dict[Btn, Role] = dict(cfg.roles)
        self.store = store
        self.audio_out = audio_out
        self.audio_in = audio_in
        self.printer = printer
        self.leds = leds
        self.phrases = phrases
        self.mood_classifier = mood_classifier
        self.soundboard = soundboard
        self.clock = clock
        self.rng = rng or random.Random()
        self._last_wording: dict[str, str] = {}  # phrase -> wording played last
        self.settings = settings or EngineSettings()
        self.on_parent_chord = on_parent_chord

        self.current: Experience | None = None
        self._lock = threading.RLock()
        self._recent_clips: collections.deque[Path] = collections.deque(maxlen=max(self.settings.recent_clips, 1))
        self._red_waiting = False  # a red press during a message: skip or hold?
        self._may_record = False
        self._answer: str | None = None  # a phrase to say as soon as the box can
        self._last_chord = -math.inf
        self._red_waiting_until = -math.inf  # the arbiter has told by then, if it ever does
        self._chord_thread: threading.Thread | None = None  # the app handling the chord
        self._request_write_failed = False  # logged already
        self._last_sleepy = -math.inf
        self._volume: tuple[float, float] | None = None
        self._base: dict[Btn, LedState] = {b: LedState.OFF for b in self.roles}
        self._day = None
        self._quiet: bool | None = None
        self._next_state_poll = -math.inf
        self._next_led_refresh = -math.inf
        self._known_messages: set[str] | None = None  # None: not looked yet
        self._to_ring: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._click_retry_until: float | None = None
        # Print jobs: items whose job is running (never print one twice), and
        # one job at a time on the printer.
        self._printing: set[str] = set()
        self._printing_lock = threading.Lock()
        self.printer_lock = threading.Lock()
        # Helper threads that write to the store after their step is gone
        # (print jobs, late reply saves); close() waits for them.
        self._helpers: set[threading.Thread] = set()
        self._helpers_lock = threading.Lock()

        self._check_volume()
        try:
            self._periodic(force=True)
        except Exception:
            log.exception("engine: initial state check failed")
        # A request from before this start may be hours old and look fresh (no
        # clock battery), or have been started just before a power cut.
        self._drop_requests()

    # ------------------------------------------------------------ public ---
    def handle(self, event: Any) -> None:
        with self._lock:
            try:
                if isinstance(event, Press):
                    self._on_press(event)
                elif isinstance(event, Release):
                    self._on_release(event)
                elif isinstance(event, Hold):
                    self._on_hold(event)
                elif isinstance(event, LongHold):
                    self._on_long_hold(event)
                elif isinstance(event, ParentChord):
                    self._on_chord(event)
                else:
                    log.warning("engine: unknown event %r", event)
                self._say_answer()
            except Exception:
                log.exception("engine: handling %r failed", event)
                self.log_error("engine_error", where="handle", event=repr(event))
                if self.current is not None:
                    self._abort(self.current)
                if isinstance(event, LongHold) and self._answer is None:
                    self.answer("message_failed")

    def tick(self) -> None:
        with self._lock:
            self._retry_click()
            self._drive()
            self._say_answer()
            try:
                self._periodic()
            except Exception:
                log.exception("engine: periodic checks failed")

    def run(self, events: "queue.Queue", stop: threading.Event | None = None) -> None:
        """Loop: handle queued events, tick every settings.tick_s."""
        stop = stop or self._stop
        while not stop.is_set():
            try:
                ev = events.get(timeout=self.settings.tick_s)
            except queue.Empty:
                ev = None
            except Exception:
                log.exception("engine: event queue failed")
                ev = None
                time.sleep(self.settings.tick_s)
            if ev is not None:
                self.handle(ev)
            self.tick()

    def start(self, events: "queue.Queue") -> threading.Thread:
        self._stop.clear()
        self._thread = threading.Thread(target=self.run, args=(events,), name="engine", daemon=True)
        self._thread.start()
        return self._thread

    def close(self) -> None:
        """Stop the loop, cancel the running experience (saving a reply being
        recorded) and wait up to settings.close_join_s for print jobs and late
        saves, so their store writes land before the caller closes the store."""
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        with self._lock:
            self._red_waiting = False
            if self.current is not None:
                self._cancel(self.current, "close")
        deadline = time.monotonic() + max(self.settings.close_join_s, 0.0)
        with self._helpers_lock:
            helpers = list(self._helpers)
        for t in helpers:
            if t is threading.current_thread():
                continue
            t.join(timeout=max(deadline - time.monotonic(), 0.0))
            if t.is_alive():
                log.warning("engine close: %s still running", t.name)

    # ------------------------------------------- print jobs / helper threads ---
    def track_thread(self, t: threading.Thread) -> None:
        """Have close() wait for `t` (it must be started right after)."""
        with self._helpers_lock:
            self._helpers = {h for h in self._helpers if h.is_alive() or not h.ident}
            self._helpers.add(t)

    def print_in_flight(self, item: str) -> bool:
        with self._printing_lock:
            return item in self._printing

    def begin_print(self, item: str) -> bool:
        """Reserve `item` for a print job; False if one is already running."""
        with self._printing_lock:
            if item in self._printing:
                return False
            self._printing.add(item)
            return True

    def end_print(self, item: str) -> None:
        with self._printing_lock:
            self._printing.discard(item)

    @property
    def busy(self) -> bool:
        return self.current is not None

    # ------------------------------------------------- helpers for steps ---
    def phrase_path(self, name: str) -> Path | None:
        """One available wording of `name`, at random, and not the one played
        last time when there is another."""
        found: dict[str, Path] = {}
        for wording in phrase_variants(name):
            try:
                p = self.phrases.path_for(wording)
            except Exception:
                log.exception("phrase lookup failed: %s", wording)
                continue
            if p is not None:
                found[wording] = p
        if not found:
            log.info("phrase %r not available", name)
            return None
        choices = [w for w in found if w != self._last_wording.get(name)] or list(found)
        wording = self.rng.choice(choices)
        self._last_wording[name] = wording
        return found[wording]

    def log_event(self, type: str, payload: dict | None = None, *, media: str | None = None) -> None:
        try:
            self.store.events.append(type, payload or {}, media=media)
        except Exception:
            log.exception("could not log %s event", type)

    def log_play(self, label: str, path: Path, output: Output) -> None:
        self.log_event(EventType.PLAY, {
            "what": label, "path": str(path), "output": output.value,
            "experience": self.current.name if self.current else None,
        })

    def log_error(self, kind: str, **info: Any) -> None:
        self.log_event(EventType.ERROR, {"kind": kind, **{k: _jsonable(v) for k, v in info.items()}})

    def enqueue_upload(self, rel: str, path: Path) -> None:
        ctype = {".wav": "audio/wav", ".opus": "audio/opus", ".ogg": "audio/ogg"}.get(
            Path(path).suffix.lower(), "application/octet-stream")
        try:
            self.store.outbox.enqueue(rel, path=path, content_type=ctype)
        except Exception:
            log.exception("could not queue %s for upload", rel)

    def on_recording(self, active: bool) -> None:
        self._apply_leds()

    def answer(self, phrase: str, *, since: float = math.inf) -> None:
        """Say `phrase` before the next experience, or by itself once the box is
        free. Not if a parent chord came after `since`, when what it answers began."""
        if since > self._last_chord:
            self._answer = phrase

    def pick_praise(self) -> str | None:
        names = [n for n in self.settings.praise_phrases if self.phrase_path(n) is not None]
        return self.rng.choice(names) if names else None

    def pick_clip(self) -> Path | None:
        try:
            clips = list(self.soundboard.clips())
        except Exception:
            log.exception("soundboard listing failed")
            return None
        if not clips:
            return None
        avoid_n = min(self.settings.recent_clips, len(clips) - 1)
        recent = list(self._recent_clips)[-avoid_n:] if avoid_n > 0 else []
        candidates = [c for c in clips if c not in recent] or clips
        clip = self.rng.choice(candidates)
        self._recent_clips.append(clip)
        return clip

    # ------------------------------------------------------------ presses ---
    def _on_press(self, ev: Press) -> None:
        self._red_waiting = self._may_record = False  # a hold or release only counts for the latest press
        btn = ev.button
        role = self.roles.get(btn)
        if role is None:
            log.warning("press on unmapped button %s", btn)
            return
        cur = self.current
        if self._is_quiet():
            self._quiet_press(btn, role, cur)
            return
        # The press that ends a recording or its invite must not start another.
        self._may_record = role is Role.MESSAGES and (cur is None or cur.name != "record_message")
        if cur is not None and cur.name == "messages":
            self._drive()  # it may have ended since the last tick
            cur = self.current
        if cur is not None and cur.button == btn:
            if role is Role.PRINT:
                self._log_press(btn, role, "ignored")  # SPEC 2.1: does nothing
                return
            self._log_press(btn, role, "skip")
            if cur.name == "messages":
                self._red_waiting = True
                b = self.cfg.buttons  # a chord sends neither, and may be given up
                self._red_waiting_until = self.clock() + b.hold_s + b.chord_hold_s
                self._click()
                return
            if cur.on_same_press is not None:
                cur.on_same_press(self, cur)
            self._click()
            self._drive()
            return
        self._log_press(btn, role, "switch" if cur is not None else "start")
        if cur is not None:
            self._cancel(cur, "switch")
        self._click()
        exp = self._build(role, btn)
        if exp is not None:
            self._begin(exp)
        else:
            self._refresh_leds()

    def _build(self, role: Role, btn: Btn) -> Experience | None:
        try:
            return builders.BUILDERS[role](self, btn)
        except Exception:
            log.exception("could not build %s experience", role.value)
            self.log_error("build_failed", role=role.value)
            return None

    def _take_waiting(self, btn: Btn) -> bool:
        """Whether `btn` is red with a press waiting; it waits no longer."""
        if self.roles.get(btn) is not Role.MESSAGES or not self._red_waiting:
            return False
        self._red_waiting = False
        return True

    def _on_release(self, ev: Release) -> None:
        """Skip to the next message. If there is no other one, just stop."""
        if not self._take_waiting(ev.button) or self._is_quiet():
            return
        cur = self.current  # None: the message ended while red was down
        if cur is not None:
            self._cancel(cur, "skip")
            self.store.daily.set_message_cursor(cur.data["message"])
        last = self.store.daily.message_cursor
        exp = self._build(Role.MESSAGES, ev.button)
        if exp is not None and exp.data["message"] != last:
            self._begin(exp)

    def _on_hold(self, ev: Hold) -> None:
        """Stop the messages; the next press starts over."""
        if not self._take_waiting(ev.button):
            return
        if self.current is not None:
            self._cancel(self.current, "hold")
        self.store.daily.set_message_cursor(None)

    def _on_long_hold(self, ev: LongHold) -> None:
        """Record a message from the child, as when a parent asks for it, or say why not."""
        self._drive()  # the message may have ended since the last tick
        cur = self.current
        if (not self._may_record or self.roles.get(ev.button) is not Role.MESSAGES
                or (cur is not None and cur.name in ("record_message", "sleepy"))):
            return
        quiet = self._is_quiet()
        exp = None if quiet else builders.build_record_message(self, ev.button)
        # Started by this press: the Hold before stopped any other, unless quiet
        # hours began in between. Then the child has not heard it all either.
        if cur is not None:
            self._cancel(cur, "record")
        if cur is not None and cur.name == "messages":
            cursor, heard_at = cur.data["before"]
            try:
                self.store.daily.set_message_cursor(cursor)
                if heard_at is None:
                    self.store.recordings.mark_unheard(cur.data["message"])
            except Exception:  # the child still records
                log.exception("could not put message %s back", cur.data["message"])
        if quiet:
            self._say_sleepy()
            return
        if not self._idle():
            self.answer("message_busy")
            return
        if exp is None:
            self.answer("no_one_to_send_to")
            return
        self._begin(exp)
        # Else it would start next, and its recording would replace this one.
        req = self.store.requests.pending(RECORD_MESSAGE)
        if req is not None:
            self._write_request(self.store.requests.finish, req.id, RequestStatus.STARTED)

    def _quiet_press(self, btn: Btn, role: Role, cur: Experience | None) -> None:
        now = self.clock()
        sleepy = now - self._last_sleepy >= self.settings.sleepy_interval_s
        self.log_event(EventType.QUIET_PRESS, {"button": btn.value, "role": role.value, "sleepy": sleepy})
        if cur is not None and cur.recording:
            self._cancel(cur, "quiet")  # a caller reply is saved, not lost
        elif cur is not None and cur.name == "record_message" and cur.button == btn:
            cur.on_same_press(self, cur)  # red says no to the invite
        if sleepy:
            self._say_sleepy()
        else:
            # A long hold gets the answer, unless this press ended a recording or its invite.
            self._may_record = role is Role.MESSAGES and (cur is None or cur.name != "record_message")

    def _say_sleepy(self) -> None:
        self._last_sleepy = self.clock()
        if self.current is not None:
            self._cancel(self.current, "quiet")
        self._begin(builders.build_sleepy())

    def _on_chord(self, ev: ParentChord) -> None:
        log.info("parent chord")
        self._red_waiting = False
        self._last_chord = self.clock()
        if self.current is not None:
            self._cancel(self.current, "parent_chord")
        self._answer = None
        try:
            self.audio_out.stop_all()
        except Exception:
            log.exception("stop_all failed")
        self._refresh_leds()
        # Written last: a locked database must not delay the stop. Requests only
        # start from tick(), which waits for the lock held here.
        self._drop_requests()  # no invite while the box shuts down
        self.log_event("parent_chord", {})
        if self.on_parent_chord is not None:
            try:
                self._chord_thread = self.on_parent_chord(ev)
            except Exception:
                log.exception("on_parent_chord callback failed")

    def _log_press(self, btn: Btn, role: Role, action: str) -> None:
        self.log_event(EventType.PRESS, {"button": btn.value, "role": role.value, "action": action})

    def _click(self) -> None:
        self._click_retry_until = None
        if self._play_click():
            self._click_retry_until = self.clock() + self.settings.click_retry_s

    def _play_click(self) -> bool:
        """Play the click; True if it was suppressed (speaker muted)."""
        click = self.settings.click
        if click is None:
            return False
        try:
            if Path(click).is_file():
                pb = self.audio_out.play(Path(click), Output.SPEAKER)
                return bool(getattr(pb, "suppressed", False))
        except Exception:
            log.exception("click failed")
        return False

    def _retry_click(self) -> None:
        """Backstop: a click lost to the recording mute (a recorder that did
        not stop within record_join_s) is played once the mute is gone."""
        until = self._click_retry_until
        if until is None:
            return
        if self.clock() > until or (self.current is not None and self.current.recording):
            self._click_retry_until = None  # too late, or muted on purpose
            return
        if not self._play_click():
            self._click_retry_until = None

    # -------------------------------------------------------- experiences ---
    def _say_answer(self) -> None:
        if self._answer is not None and self._idle():
            self._begin(Experience("answer", []))

    def _begin(self, exp: Experience) -> None:
        log.info("start %s", exp.name)
        answer, self._answer = self._answer, None
        if answer is not None:
            exp.insert_next([PlayStep(phrase=answer)])
        self._red_waiting = False
        self.current = exp
        self._refresh_leds()
        self._drive()

    def _finish(self, exp: Experience) -> None:
        exp.finished = exp.completed = True
        if self.current is exp:
            self.current = None
        log.info("finished %s", exp.name)
        if exp.on_complete is not None:
            try:
                exp.on_complete(self)
            except Exception:
                log.exception("completing %s failed", exp.name)
                self.log_error("complete_failed", experience=exp.name)
        self._refresh_leds()

    def _cancel(self, exp: Experience, reason: str) -> None:
        log.info("cancel %s (%s)", exp.name, reason)
        self._red_waiting = False
        if self.current is exp:
            self.current = None
        exp.finished = True
        try:
            if exp.step is not None:
                exp.step.cancel(self)
        except Exception:
            log.exception("cancelling %s failed", exp.name)
        if exp.on_abandon is not None:
            try:
                exp.on_abandon(self)
            except Exception:
                log.exception("abandon hook of %s failed", exp.name)
        self._refresh_leds()

    def _abort(self, exp: Experience) -> None:
        self.log_error("experience_failed", experience=exp.name)
        self._cancel(exp, "error")
        if exp.name == "record_message" and self._answer is None:
            self.answer("message_failed")  # it broke before there was a take to answer

    def _drive(self) -> None:
        exp = self.current
        guard = 0
        try:
            while exp is not None and self.current is exp:
                guard += 1
                if guard > 500:  # a runaway sequence of instant steps
                    raise RuntimeError(f"{exp.name}: too many steps in one tick")
                step = exp.step
                if step is None:
                    step = exp.next()
                    if step is None:
                        self._finish(exp)
                        return
                    log.debug("%s: %r", exp.name, step)
                    step.start(self)
                    if step.recording:
                        self._apply_leds()
                if not step.poll(self):
                    return
                if exp.step is step:
                    exp.step = None
                if step.recording:
                    self._apply_leds()
        except Exception:
            log.exception("experience %s failed", exp.name if exp else None)
            if exp is not None and not exp.finished:
                self._abort(exp)

    # -------------------------------------------------- periodic / state ---
    def _is_quiet(self) -> bool:
        try:
            return bool(self.store.is_quiet())
        except Exception:
            log.exception("quiet-hours check failed")
            return False

    def _check_volume(self) -> None:
        try:
            s = self.store.settings
            v = (float(s.handset_volume), float(s.speaker_volume))
        except Exception:
            log.exception("could not read volume")
            return
        if v != self._volume:
            try:
                self.audio_out.set_volume(handset=v[0], speaker=v[1])
                self._volume = v
                log.info("volume set to handset %.2f, speaker %.2f", *v)
            except Exception:
                log.exception("set_volume failed")

    def _idle(self) -> bool:
        """Nothing plays or records, no red press waits and no parent chord is
        being handled. A print finishing in the background does not count."""
        return not (
            self.current is not None
            or (self._red_waiting and self.clock() < self._red_waiting_until)
            or (self._chord_thread is not None and self._chord_thread.is_alive())
            # A recorder that outlived its step still holds the mic and the mute.
            or getattr(self.audio_out, "speaker_is_muted", False)
        )

    def _write_request(self, write: Callable[..., None], *args: Any) -> bool:
        """Whether the store took it. Logs only the first failure in a row:
        it is tried again every second."""
        try:
            write(*args)
        except Exception:
            if not self._request_write_failed:
                log.exception("could not update the parent's request")
            self._request_write_failed = True
            return False
        self._request_write_failed = False
        return True

    def _drop_requests(self) -> None:
        """Forget what is pending. Until that works no request is honoured."""
        self._requests_dropped = self._write_request(self.store.requests.drop_pending)

    def _check_request(self) -> None:
        """Start the message a parent asked for, or say why not."""
        if not self._requests_dropped:
            self._drop_requests()
            return
        req = self.store.requests.pending(RECORD_MESSAGE)
        if req is None:
            return
        exp = None
        if req.stale(self.store.now()):
            status = RequestStatus.DROPPED_STALE
        elif self._quiet:
            status = RequestStatus.DROPPED_QUIET
        else:
            btn = next((b for b, r in self.roles.items() if r is Role.MESSAGES), None)
            exp = builders.build_record_message(self, btn)
            if exp is None:
                status = RequestStatus.DROPPED_NO_CONTACT
            elif self._idle():
                status = RequestStatus.STARTED
            else:
                return
        # Stored first: if this fails nothing is recorded, and a restart does
        # not record twice.
        if not self._write_request(self.store.requests.finish, req.id, status):
            return
        log.info("request %d: %s", req.id, status.value)
        if exp is not None:
            self._begin(exp)

    def _periodic(self, force: bool = False) -> None:
        now = self.clock()
        poll_requests = not force and now >= self._next_state_poll  # not while constructing
        if force or now >= self._next_state_poll:
            self._next_state_poll = now + self.settings.state_poll_s
            self._check_volume()
            day = self.store.box_day()
            quiet = self._is_quiet()
            if day != self._day or quiet != self._quiet:
                if self._day is not None and day != self._day:
                    log.info("box day rolled over to %s", day)
                if quiet != self._quiet:
                    self._known_messages = None  # what came just before the change doesn't ring
                self._day, self._quiet = day, quiet
                if quiet:
                    self._red_waiting = False
                force = True
        if force or now >= self._next_led_refresh:
            self._refresh_leds()
            try:
                self._check_bell()
            except Exception:
                log.exception("new-message bell failed")
        if poll_requests:
            self._check_request()

    def _refresh_leds(self) -> None:
        """Recompute the resting state of every button (SPEC 4), then overlay
        the running experience."""
        self._next_led_refresh = self.clock() + self.settings.led_refresh_s
        try:
            quiet = self._is_quiet()
            base: dict[Btn, LedState] = {}
            for btn, role in self.roles.items():
                if quiet:
                    base[btn] = LedState.OFF
                else:
                    base[btn] = LedState.PULSE_NEW if self._has_new(role) else LedState.DIM
            self._base = base
        except Exception:
            log.exception("LED state computation failed")
        self._apply_leds()

    def _check_bell(self) -> None:
        """Ring once for callers' messages that can now be played for the first
        time: at the next check, so that several sync brings in ring together,
        or once the box is free. Those that came in quiet hours don't
        ring, also not when a parent approves them later."""
        messages = {rec.id: rec for rec, _ in builders.playable_messages(self) if rec.heard_at is None}
        unheard = set(messages)
        if self._known_messages is None or self._quiet:
            self._known_messages, self._to_ring = unheard, set()
            return
        new = unheard - self._known_messages
        self._known_messages |= new
        by_day = {i for i in new
                  if (came := messages[i].held_since) is None or not self.store.is_quiet(came)}
        self._to_ring = (self._to_ring | by_day) & unheard
        if self._to_ring and not new and self.settings.bell is not None and self._idle():
            self._to_ring = set()
            self._begin(builders.build_bell(self))

    def _has_new(self, role: Role) -> bool:
        store = self.store
        if role is Role.PRINT:
            printed = store.daily.printed_items()
            return any(i not in printed for i in builders.printable_items(self))
        if role is Role.MESSAGES:
            return any(rec.heard_at is None for rec, _ in builders.playable_messages(self))
        if role is Role.STORY:
            return store.content.current_for_today(Kind.STORY) is not None and not store.daily.story_heard
        return False  # soundboard: always just available

    def _apply_leds(self) -> None:
        cur = self.current
        for btn in self.roles:
            state = self._base.get(btn, LedState.OFF)
            if cur is not None and cur.button == btn and not cur.finished:
                state = LedState.PULSE_FAST if cur.recording else LedState.PULSE_SLOW
            try:
                self.leds.set(btn, state)
            except Exception:
                log.exception("LED set failed for %s", btn)


def _jsonable(v: Any) -> Any:
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return repr(v)
