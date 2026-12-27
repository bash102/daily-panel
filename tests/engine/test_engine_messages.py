"""Caller messages on the red button, and the message a parent asks the child for (SPEC 2.2)."""

import threading

import pytest

from zozobox.audio import AlsaAudioOut, AudioConfig, CardConfig, FakeProc, FakeTake, Output
from zozobox.buttons import ButtonArbiter
from zozobox.config import ButtonConfig, Role
from zozobox.engine import EngineSettings, RecordStep
from zozobox.leds import LedState
from zozobox.phone_line import announce_key, Caller, dump_phone_line, invite_key, PhoneLine
from zozobox.store import RecStatus, Slot

RED = Role.MESSAGES


def recording(box):
    return lambda: box.eng.current is not None and isinstance(box.eng.current.step, RecordStep)


def heard(box, rec_id):
    return box.store.recordings.get(rec_id).heard_at is not None


def fill(box, *names):
    """One message per caller, the first name's the newest: ids are the first letters."""
    box.set_callers(*names)
    for n in reversed(names):
        box.add_caller_message(n[0].lower(), n.lower())
        box.clock.advance(60)
    return box


@pytest.fixture
def quiet_names(make_box):
    """A box without announcement clips and with messages c, b, a (newest first)."""
    names = ("Cleo", "Ben", "Ana")
    return fill(make_box(missing_phrases=[announce_key(n) for n in names]), *names)


# ------------------------------------------------------------- rotation ---


def test_presses_play_announcement_and_message_in_order_and_wrap(box):
    fill(box, "Cleo", "Ben", "Ana")
    box.press(RED)
    assert box.playing() == [announce_key("Cleo")]
    assert not heard(box, "c") and not box.store.daily.message_heard  # only the announcement so far
    box.finish_audio()
    assert box.playing() == ["c"]
    assert heard(box, "c") and box.store.daily.message_heard  # from its start
    assert [e.payload["what"] for e in box.events("play")][-1] == "caller_message"
    box.step_through()
    for _ in range(3):
        box.tap(RED)
        box.step_through()
    order = [("Cleo", "c"), ("Ben", "b"), ("Ana", "a"), ("Cleo", "c")]
    assert box.sounds() == [s for name, rec in order for s in (announce_key(name), rec)]
    assert box.store.recordings.live(Slot.CHILD_USER) is None and box.audio_in.calls == []


def test_without_an_announcement_clip_the_message_plays_alone(quiet_names):
    quiet_names.press(RED)
    assert quiet_names.playing() == ["c"]


def test_no_messages_only_clicks(box):
    box.tap(RED)
    assert box.sounds() == [] and box.clicks() == 1
    assert not box.eng.busy


def test_missing_audio_is_left_out(quiet_names):
    box = quiet_names
    box.store.media_path(box.store.recordings.get("c").media).unlink()
    box.press(RED)
    assert box.playing() == ["b"]


def test_messages_of_unlisted_callers_do_not_play(quiet_names):
    box = quiet_names
    box.press(RED)
    box.set_callers("Ana")
    box.tap(RED)
    assert box.playing() == ["a"]  # not Ben's


def test_failed_start_is_not_heard_and_the_next_press_moves_on(quiet_names):
    box = quiet_names
    box.audio.check_files = True
    real = box.eng.audio_out.play

    def gone(path, output=Output.BOTH):
        return real(path.with_suffix(".gone") if path.stem == "c" else path, output)

    box.audio.play = gone
    box.press(RED)
    box.step_through()
    assert not heard(box, "c")
    box.press(RED)
    assert box.playing() == ["b"]


@pytest.mark.parametrize("dead", ["handset", "speaker"])
def test_one_working_output_counts_as_heard(quiet_names, dead):
    """Otherwise the two newest would alternate and the oldest never play."""
    box = quiet_names
    cfg = AudioConfig(handset=CardConfig("Handset"), speaker=CardConfig("Speaker"))
    procs = []

    def spawn(argv, **kw):
        if any(dead.capitalize() in a for a in argv):
            raise OSError("No such device")
        procs.append(FakeProc(argv))
        return procs[-1]

    box.eng.audio_out = AlsaAudioOut(cfg, spawn=spawn, run=lambda argv: None)
    for rec_id in "cba":
        box.press(RED)
        assert heard(box, rec_id)
        for p in procs:
            p.finish()
        box.tick()
        assert not box.eng.busy
    assert box.led(RED) is LedState.DIM


def test_a_store_error_does_not_stop_the_message(quiet_names):
    box = quiet_names

    def broken(*a, **k):
        raise RuntimeError("disk full")

    box.store.recordings.mark_heard = broken
    box.press(RED)
    assert box.playing() == ["c"]


# --------------------------------------------- press, release, hold during it ---


def test_press_alone_changes_nothing_release_skips(quiet_names):
    box = quiet_names
    box.press(RED)
    box.release(RED)  # of the press that started it
    box.press(RED)
    box.tick(3)
    assert box.playing() == ["c"] and box.clicks() == 2
    box.release(RED)
    assert box.playing() == ["b"] and heard(box, "b")
    box.release(RED)
    assert box.playing() == ["b"]


def test_skipping_the_announcement_moves_on_and_leaves_the_message_unheard(box):
    fill(box, "Ben", "Ana")
    box.store.recordings.mark_heard("a")
    box.tap(RED)
    box.tap(RED)
    assert box.playing() == [announce_key("Ana")]
    assert not heard(box, "b")


def test_hold_stops_and_the_next_press_starts_over(quiet_names):
    box = quiet_names
    box.tap(RED)
    box.tap(RED)
    assert box.playing() == ["b"]
    box.press(RED)
    box.hold(RED)
    assert box.playing() == [] and not box.eng.busy
    box.release(RED)
    assert box.playing() == [] and not box.eng.busy
    box.tap(RED)
    assert box.playing() == ["a"]  # the unheard one first
    box.press(RED)
    box.hold(RED)
    box.release(RED)
    box.tap(RED)
    assert box.playing() == ["c"]  # then the newest


def test_holding_the_press_that_started_it_does_nothing(quiet_names):
    box = quiet_names
    box.press(RED)
    box.hold(RED)
    box.release(RED)
    assert box.playing() == ["c"]


def test_holding_the_press_whose_release_skipped_does_nothing_more(quiet_names):
    box = quiet_names
    box.tap(RED)
    box.tap(RED)
    box.hold(RED)
    assert box.playing() == ["b"]


def test_with_one_message_a_press_during_it_stops_it(box):
    box.add_caller_message()
    box.tap(RED)
    box.finish_audio()
    assert box.playing() == ["g1"]
    box.tap(RED)
    assert box.playing() == [] and not box.eng.busy
    box.tap(RED)
    box.finish_audio()
    assert box.playing() == ["g1"]


def test_with_one_message_that_ends_under_the_press_it_does_not_restart(box):
    box.add_caller_message()
    box.tap(RED)
    box.press(RED)
    box.step_through()
    box.release(RED)
    assert not box.eng.busy


def test_message_ends_while_red_is_down_release_starts_the_next(quiet_names):
    box = quiet_names
    box.tap(RED)
    box.press(RED)
    box.finish_audio()
    assert not box.eng.busy
    box.release(RED)
    assert box.playing() == ["b"]


def test_message_ends_while_red_is_down_hold_starts_nothing(quiet_names):
    box = quiet_names
    box.tap(RED)
    box.press(RED)
    box.finish_audio()
    box.hold(RED)
    box.release(RED)
    assert not box.eng.busy


@pytest.mark.parametrize("ended", [False, True])
def test_another_button_meanwhile_takes_over(quiet_names, ended):
    box = quiet_names
    box.tap(RED)
    box.press(RED)
    if ended:
        box.finish_audio()
    box.press(Role.SOUNDBOARD)
    box.release(RED)
    assert box.eng.current.name == "soundboard"
    box.step_through()
    box.release(RED)
    assert not box.eng.busy


def test_another_buttons_release_and_hold_do_not_count(quiet_names):
    box = quiet_names
    box.tap(RED)
    box.press(RED)
    box.release(Role.SOUNDBOARD)
    box.hold(Role.SOUNDBOARD)
    assert box.playing() == ["c"]
    box.release(RED)
    assert box.playing() == ["b"]


def test_real_button_edges_skip_hold_and_chord(quiet_names):
    """Through the arbiter, ticked as the input thread does."""
    box = quiet_names
    down = dict.fromkeys(box.btn.values(), False)
    arb = ButtonArbiter(ButtonConfig(), down.get)

    def run(seconds, **levels):
        for role, level in levels.items():
            btn = box.btn[Role(role)]
            down[btn] = level
            for ev in arb.edge(btn, level, box.clock.mono()):
                box.eng.handle(ev)
        for _ in range(round(seconds / 0.05)):
            box.clock.advance(0.05)
            for ev in arb.tick(box.clock.mono()):
                box.eng.handle(ev)
            box.tick()

    run(1.5, messages=True)  # a long first press only starts it
    run(0.5, messages=False)
    assert box.playing() == ["c"]
    run(0.3, messages=True)
    run(1, messages=False)
    assert box.playing() == ["b"]
    run(0.3, messages=True)
    run(2, soundboard=True)  # a chord, given up after 2 s
    run(1, messages=False, soundboard=False)
    assert box.playing() == ["b"] and box.chords == []
    run(0.9, messages=True)
    assert box.playing() == ["b"]
    run(0.2)
    assert box.playing() == []  # stopped while still down
    run(1, messages=False)
    assert box.playing() == []
    run(0.3, messages=True)
    assert box.playing() == ["a"]  # still unheard
    run(1, messages=False)
    run(0.3, messages=True)
    run(5.1, soundboard=True)
    assert len(box.chords) == 1 and not box.eng.busy
    run(1, messages=False, soundboard=False)
    assert not box.eng.busy


# --------------------------------------------------------- never left waiting ---


def waiting(box):
    box.tap(RED)
    box.press(RED)
    assert box.eng._red_waiting


def test_chord_clears_the_press(quiet_names):
    waiting(quiet_names)
    quiet_names.chord()
    quiet_names.release(RED)
    assert not quiet_names.eng.busy and not quiet_names.eng._red_waiting


def test_chord_given_up_leaves_the_message_playing_and_red_working(quiet_names):
    """The arbiter sends neither the hold nor the release of such a press."""
    box = quiet_names
    waiting(box)
    assert box.playing() == ["c"]
    box.step_through()
    box.press(RED)
    assert box.playing() == ["b"]  # at once, on the press
    box.release(RED)
    assert box.playing() == ["b"]


def test_quiet_hours_clear_the_press(quiet_names):
    box = quiet_names
    waiting(box)
    box.store.settings.set_quiet_hours("09:00", "12:00")
    box.clock.advance(box.settings.state_poll_s)
    box.tick()
    assert not box.eng._red_waiting
    box.release(RED)
    assert box.playing() == ["c"]  # what is playing may finish, nothing new starts


def test_release_in_quiet_hours_the_engine_has_not_noticed_yet_starts_nothing(quiet_names):
    box = quiet_names
    waiting(box)
    box.store.settings.set_quiet_hours("09:00", "12:00")
    box.release(RED)
    assert box.playing() == ["c"] and not box.eng._red_waiting


def test_audio_error_clears_the_press(box):
    fill(box, "Ben", "Ana")
    waiting(box)

    def broken(*a, **k):
        raise OSError("device unplugged")

    real, box.audio.play = box.audio.play, broken
    box.finish_audio()  # the announcement ends, the message cannot start
    box.audio.play = real
    assert not box.eng.busy and not box.eng._red_waiting
    box.release(RED)
    assert not box.eng.busy
    box.press(RED)
    assert box.eng.busy


def test_shutdown_clears_the_press(quiet_names):
    waiting(quiet_names)
    quiet_names.eng.close()
    assert not quiet_names.eng._red_waiting and quiet_names.playing() == []


# ---------------------------------------------------- the child's recording ---


def test_reply_is_saved_and_queued(make_box):
    box = make_box(takes=[FakeTake(duration_s=4.0)])
    box.record_reply()
    beep = box.audio.plays[-1]
    assert beep.path.name == "beep.wav" and beep.output is Output.SPEAKER
    box.step_through()
    assert box.audio_in.calls[0][1] == 30.0  # default rec_cap_s
    assert box.audio_in.muted_during == [True]
    live = box.store.recordings.live(Slot.CHILD_USER)
    assert live is not None and live.duration_s == 4.0
    assert box.store.media_exists(live.media)
    assert any(i.remote_key == live.media for i in box.store.outbox.pending())
    ev = box.events("recording")[-1]
    assert ev.payload["saved"] is True and ev.media == live.media


@pytest.mark.parametrize("listener,status", [
    ("nana1", RecStatus.LIVE), (None, RecStatus.LIVE), ("ben1", RecStatus.WITHHELD)])
def test_reply_is_only_for_whoever_the_invite_named(make_box, listener, status):
    """Also when a parent saves another listener while the child talks."""
    nana, ben = Caller("nana1", "Nana", ""), Caller("ben1", "Ben", "")
    box = make_box(takes=[FakeTake(duration_s=4.0)])
    box.store.settings.phone_line = PhoneLine((nana, ben), "nana1")
    box.record_reply()
    box.store.settings.phone_line = PhoneLine((nana, ben), listener)
    box.step_through()
    rec, = box.store.recordings.history(Slot.CHILD_USER)
    assert (rec.meta["to"], rec.meta["to_id"], rec.status) == ("Nana", "nana1", status)


def test_led_fast_pulse_while_recording_and_no_speaker_audio(make_box):
    box = make_box(takes=[FakeTake(duration_s=10.0, wait_for_stop=True)])
    box.record_reply()
    box.step_through(until=recording(box))
    assert box.led(Role.MESSAGES) is LedState.PULSE_FAST
    box.wait(lambda: box.audio.speaker_is_muted)
    n = len(box.audio.plays)
    box.tick(5)
    assert len(box.audio.plays) == n  # the engine plays nothing while recording
    box.press(Role.MESSAGES)  # stop and save
    assert box.audio.muted_plays == []  # the stop click came after unmuting
    assert [p.path.stem for p in box.audio.plays[-2:]] == ["click", "message_saved"]
    box.step_through()
    assert box.led(Role.MESSAGES) is LedState.DIM


def test_same_press_during_recording_stops_and_saves(make_box):
    box = make_box(takes=[FakeTake(duration_s=6.0, wait_for_stop=True)])
    box.record_reply()
    box.step_through(until=recording(box))
    box.press(Role.MESSAGES)
    box.tick()
    assert box.playing() == ["message_saved"]  # red itself just stops and saves
    assert box.store.recordings.live(Slot.CHILD_USER).duration_s == 6.0


def test_other_button_during_recording_saves_then_starts_it(make_box):
    box = make_box(takes=[FakeTake(duration_s=5.0, wait_for_stop=True)])
    box.add_story()
    box.record_reply()
    box.step_through(until=recording(box))
    box.press(Role.STORY)
    assert box.store.recordings.live(Slot.CHILD_USER) is not None  # saved first
    assert box.eng.current.name == "story"
    assert box.playing() == ["message_saved"]
    box.finish_audio()
    assert box.playing() == ["chunk_0"]


def test_silent_reply_is_discarded_and_previous_kept(make_box):
    box = make_box(takes=[FakeTake(duration_s=3.0), FakeTake(duration_s=5.0, silent=True)])
    box.record_reply()
    box.step_through()
    first = box.store.recordings.live(Slot.CHILD_USER)
    box.record_reply()
    box.step_through()
    assert box.store.recordings.live(Slot.CHILD_USER).id == first.id
    assert len(box.store.recordings.history(Slot.CHILD_USER)) == 1
    last = box.events("recording")[-1]
    assert last.payload == {"slot": "child_user", "saved": False, "reason": "silent", "duration_s": 5.0}
    assert not box.audio_in.calls[1][0].exists()  # silent file removed


def test_empty_reply_when_stopped_instantly_is_discarded(make_box):
    box = make_box(takes=[FakeTake(duration_s=0.1, wait_for_stop=True)])
    box.record_reply()
    box.step_through(until=recording(box))
    box.press(Role.MESSAGES)
    box.step_through()
    assert box.store.recordings.live(Slot.CHILD_USER) is None


def test_new_reply_supersedes_old(make_box):
    box = make_box(takes=[FakeTake(duration_s=3.0), FakeTake(duration_s=4.0)])
    box.record_reply()
    box.step_through()
    old = box.store.recordings.live(Slot.CHILD_USER)
    box.clock.advance(60)
    box.record_reply()
    box.step_through()
    new = box.store.recordings.live(Slot.CHILD_USER)
    assert new.id != old.id
    assert box.store.recordings.get(old.id).status is RecStatus.SUPERSEDED


def test_record_cap_comes_from_settings(make_box):
    box = make_box(takes=[FakeTake(duration_s=100.0)])
    box.store.settings.rec_cap_s = 12
    box.record_reply()
    box.step_through()
    assert box.audio_in.calls[0][1] == 12.0
    assert box.store.recordings.live(Slot.CHILD_USER).duration_s == 12.0


def test_cap_enforced_on_engine_clock(make_box):
    box = make_box(takes=[FakeTake(duration_s=20.0, wait_for_stop=True)])
    box.store.settings.rec_cap_s = 15
    box.record_reply()
    box.step_through(until=recording(box))
    step = box.eng.current.step
    box.clock.advance(14)
    box.tick()
    assert not step.stop_event.is_set()
    box.clock.advance(1)
    box.tick()
    assert step.stop_event.is_set()
    box.step_through()
    assert box.store.recordings.live(Slot.CHILD_USER).duration_s == 15.0


def test_recording_failure_keeps_engine_alive(make_box):
    box = make_box()

    def broken(*a, **k):
        raise OSError("no mic")

    box.audio_in.record = broken
    box.record_reply()
    box.step_through()
    assert box.store.recordings.live(Slot.CHILD_USER) is None
    assert "record_failed" in [e.payload["kind"] for e in box.events("error")]
    box.press(Role.SOUNDBOARD)
    assert box.eng.current.name == "soundboard"


def test_parent_chord_during_recording_saves_and_stops(make_box):
    box = make_box(takes=[FakeTake(duration_s=7.0, wait_for_stop=True)])
    box.record_reply()
    box.step_through(until=recording(box))
    box.chord()
    assert not box.eng.busy
    assert box.store.recordings.live(Slot.CHILD_USER).duration_s == 7.0
    assert len(box.chords) == 1
    assert box.audio.stop_all_calls == 1


# ------------------------------------------------- a parent asks for a message ---

INVITE = invite_key("Grandma-La")  # the reply contact until callers are listed


def status(box):
    return box.store.requests.latest("record_message").status


def saved(box):
    return box.store.recordings.live(Slot.CHILD_USER)


def test_request_plays_invite_beep_and_records(make_box):
    box = make_box(takes=[FakeTake(duration_s=4.0)])
    box.request_message()
    assert box.playing() == [INVITE] and box.eng.current.name == "record_message"
    assert box.led(RED) is LedState.PULSE_SLOW
    assert box.audio_in.calls == []
    box.step_through()
    assert box.sounds() == [INVITE, "beep", "message_saved"] and box.clicks() == 0
    assert any(i.remote_key == saved(box).media for i in box.store.outbox.pending())
    assert status(box) == "started"
    box.poll_state()
    assert not box.eng.busy  # once per request


def test_invite_names_the_reply_contact(box):
    box.set_callers("Ana", "Ben")
    line = box.store.settings.phone_line
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, "ben"))
    box.request_message()
    assert box.playing() == [invite_key("Ben")]


def test_without_an_invite_clip_it_starts_at_the_beep(make_box):
    box = make_box(missing_phrases=[INVITE])
    box.request_message()
    assert box.playing() == ["beep"]
    box.step_through()
    assert saved(box) is not None


def test_busy_request_waits_until_idle(box):
    box.add_story(1)
    box.press(Role.STORY)
    box.request_message()
    assert box.playing() == ["chunk_0"] and status(box) == "pending"
    box.finish_audio()
    box.poll_state()
    assert box.playing() == [INVITE] and status(box) == "started"


def test_request_too_old_while_busy_never_records(box):
    box.add_story(1)
    box.press(Role.STORY)
    box.request_message()
    box.clock.advance(299)
    box.tick()
    assert status(box) == "pending"  # exactly 300 s old
    box.poll_state()
    assert status(box) == "dropped_stale"
    box.finish_audio()
    box.poll_state()
    assert not box.eng.busy and box.audio_in.calls == []


def test_request_from_the_future_is_stale(box):
    box.store.requests.add("record_message")
    box.clock.advance(-301)
    box.eng._next_state_poll = box.clock.mono()  # the engine's own clock never goes back
    box.tick()
    assert status(box) == "dropped_stale" and not box.eng.busy


@pytest.mark.parametrize("age,quiet,contact,busy,expected", [
    (301, True, False, True, "dropped_stale"),
    (0, True, False, True, "dropped_quiet"),
    (0, False, False, True, "dropped_no_contact"),
    (0, False, True, True, "pending"),
    (0, False, True, False, "started"),
])
def test_order_of_the_checks(box, age, quiet, contact, busy, expected):
    box.add_story(1)
    if busy:
        box.press(Role.STORY)
    if not contact:
        box.set_callers("Ana")
    if quiet:
        box.store.settings.set_quiet_hours("09:00", "12:00")
    box.store.requests.add("record_message")
    box.clock.advance(age)
    box.poll_state()
    assert status(box) == expected
    assert box.playing() == {"started": [INVITE]}.get(expected, ["chunk_0"] if busy else [])
    assert box.audio_in.calls == []


def test_started_is_stored_before_the_invite_plays(box):
    seen = []
    real = box.audio.play

    def play(path, output=Output.BOTH):
        seen.append(status(box))
        return real(path, output)

    box.audio.play = play
    box.request_message()
    assert seen == ["started"]


def test_no_recording_when_the_request_cannot_be_marked(box, caplog):
    def broken(*a, **k):
        raise RuntimeError("disk full")

    real, box.store.requests.finish = box.store.requests.finish, broken
    box.request_message()
    box.poll_state()
    assert not box.eng.busy and box.sounds() == []
    assert caplog.messages.count("could not update the parent's request") == 1  # not every second
    box.store.requests.finish = real
    box.poll_state()
    assert box.playing() == [INVITE]
    box.step_through()
    box.store.requests.finish = broken
    box.request_message()
    assert caplog.messages.count("could not update the parent's request") == 2  # it had worked in between


def restart(box):
    from zozobox.engine import Engine

    box.eng.close()
    box.eng = Engine(box.cfg, box.store, box.audio, box.audio_in, box.printer, box.leds,
                     box.phrases, box.classifier, box.soundboard, clock=box.clock.mono,
                     settings=box.settings)


def test_engine_start_does_not_repeat_a_started_request(box):
    box.request_message()
    assert box.playing() == [INVITE]
    restart(box)
    box.poll_state()
    assert not box.eng.busy and status(box) == "started" and box.audio_in.calls == []


@pytest.mark.parametrize("clock_moved", [0, -20])
def test_engine_start_drops_a_pending_request(box, clock_moved):
    """The clock may be behind after a power cut, so its age says nothing."""
    box.store.requests.add("record_message")
    box.clock.advance(clock_moved)
    restart(box)
    assert status(box) == "dropped_stale"
    box.poll_state()
    assert not box.eng.busy and box.sounds() == []
    box.request_message()  # a new one works
    assert box.playing() == [INVITE]


def test_no_request_is_honoured_until_the_old_ones_are_dropped(box, caplog):
    real = box.store.requests.drop_pending

    def broken():
        raise RuntimeError("disk full")

    box.store.requests.drop_pending = broken
    box.store.requests.add("record_message")
    restart(box)
    for _ in range(3):
        box.poll_state()
    assert not box.eng.busy and status(box) == "pending"
    assert caplog.messages.count("could not update the parent's request") == 1
    box.store.requests.drop_pending = real
    box.poll_state()
    assert not box.eng.busy and status(box) == "dropped_stale"
    box.request_message()
    assert box.playing() == [INVITE]


def test_red_during_the_invite_cancels_without_recording(box):
    box.add_caller_message()
    box.request_message()
    box.press(RED)
    box.hold(RED)
    box.release(RED)
    assert box.playing() == ["message_cancelled"] and box.clicks() == 1
    box.finish_audio()
    box.poll_state()
    assert not box.eng.busy and status(box) == "started"
    assert box.audio_in.calls == [] and box.sounds() == [INVITE, "message_cancelled"]


def test_red_during_the_invite_cancels_it_in_quiet_hours_too(box):
    def quiet(*hours):
        box.store.settings.set_quiet_hours(*hours)
        box.poll_state()

    quiet("09:00", "12:00")
    box.press(Role.STORY)
    box.step_through()
    assert box.sounds() == ["sleepy"]
    quiet("13:00", "14:00")
    box.request_message()
    quiet("09:00", "12:00")
    box.press(Role.STORY)
    assert box.playing() == [INVITE]  # only red says no
    box.press(RED)
    box.tick()
    box.step_through()
    assert box.audio_in.calls == [] and box.sounds() == ["sleepy", INVITE, "message_cancelled"]


def test_red_during_the_beep_changes_nothing(box):
    box.record_reply()
    box.tap(RED)
    assert box.playing() == ["beep"]
    box.step_through()
    assert saved(box) is not None


def test_red_while_recording_only_saves(make_box):
    box = make_box(takes=[FakeTake(duration_s=6.0, wait_for_stop=True)])
    box.add_caller_message()
    box.record_reply()
    box.step_through(until=recording(box))
    box.press(RED)
    assert saved(box).duration_s == 6.0  # at once
    box.hold(RED)
    box.release(RED)
    box.step_through()
    assert box.sounds() == [INVITE, "beep", "message_saved"]


@pytest.mark.parametrize("pressed", ["during the beep", "as it ends"])
def test_red_held_while_the_recording_reaches_its_maximum(make_box, pressed):
    box = make_box(takes=[FakeTake(duration_s=20.0, wait_for_stop=True)])
    box.add_caller_message()
    box.store.settings.rec_cap_s = 15
    box.record_reply()
    if pressed == "during the beep":
        box.press(RED)
    box.step_through(until=recording(box))
    step = box.eng.current.step
    if pressed == "during the beep":
        box.hold(RED)
    assert box.eng.current.step is step and not step.stop_event.is_set()
    box.clock.advance(15)
    if pressed == "as it ends":
        step.stop_event.set()  # the recorder's own limit, not yet seen by a tick
        assert step._done.wait(5)
        box.press(RED)
        box.hold(RED)
    box.step_through()
    box.release(RED)
    box.tick(3)
    assert saved(box).duration_s == 15.0
    assert len(box.store.recordings.history(Slot.CHILD_USER)) == 1
    box.step_through()
    assert box.sounds() == [INVITE, "beep", "message_saved"]


def test_other_button_during_the_invite_takes_over(box):
    box.add_story()
    box.request_message()
    box.press(Role.STORY)
    assert box.playing() == ["chunk_0"]
    box.step_through()
    assert box.audio_in.calls == []


def test_request_waits_for_a_red_press_whose_message_ended(quiet_names):
    box = quiet_names
    box.store.settings.phone_line = dump_phone_line(
        PhoneLine(box.store.settings.phone_line.callers, "ana"))
    waiting(box)
    box.finish_audio()
    box.request_message()
    assert not box.eng.busy and status(box) == "pending"
    box.release(RED)
    assert box.playing() == ["b"]


def test_a_chord_given_up_does_not_block_requests(quiet_names):
    """The arbiter never says how such a red press ended."""
    box = quiet_names
    box.store.settings.phone_line = dump_phone_line(
        PhoneLine(box.store.settings.phone_line.callers, "ana"))
    waiting(box)
    box.finish_audio()
    box.request_message()
    box.clock.advance(6)
    box.tick()
    assert box.playing() == [invite_key("Ana")]


def test_request_waits_while_the_chord_is_handled(make_box):
    done = threading.Event()
    t = threading.Thread(target=done.wait, args=(5,))
    t.start()
    box = make_box(on_parent_chord=lambda ev: t)
    box.chord()
    box.request_message()
    assert not box.eng.busy and status(box) == "pending"
    done.set()
    t.join(5)
    box.poll_state()
    assert box.playing() == [INVITE]


def test_request_waits_for_a_recorder_that_has_not_stopped(box):
    with box.audio.speaker_muted():
        box.request_message()
        assert not box.eng.busy and status(box) == "pending"
    box.poll_state()
    assert box.playing() == [INVITE]


def test_chord_drops_a_pending_request(box):
    box.add_story(1)
    box.press(Role.STORY)
    box.request_message()
    box.chord()
    assert status(box) == "dropped_stale" and len(box.chords) == 1
    box.poll_state()
    assert not box.eng.busy


def test_chord_stops_the_sound_before_it_writes(box, monkeypatch):
    """A locked database must not keep the story playing."""
    box.add_story(1)
    box.press(Role.STORY)
    box.request_message()
    order = []
    for obj, name in ((box.audio, "stop_all"), (box.store.requests, "drop_pending"),
                      (box.store.events, "append")):
        def spy(*a, _real=getattr(obj, name), _name=name, **kw):
            order.append((_name, box.eng.busy))
            return _real(*a, **kw)
        monkeypatch.setattr(obj, name, spy)
    box.chord()
    assert order == [("stop_all", False), ("drop_pending", False), ("append", False)]
    assert status(box) == "dropped_stale" and box.events("parent_chord")


def test_chord_works_when_the_request_cannot_be_dropped(box):
    def broken():
        raise RuntimeError("disk full")

    box.add_story(1)
    box.press(Role.STORY)
    box.request_message()
    box.store.requests.drop_pending = broken
    box.chord()
    box.poll_state()
    assert len(box.chords) == 1 and not box.eng.busy


def test_held_reply_is_saved_and_still_archived(make_box):
    box = make_box(takes=[FakeTake(duration_s=4.0)])
    box.store.settings.holds = ("child",)
    box.record_reply()
    box.step_through()
    held, = box.store.recordings.held()
    assert held.slot is Slot.CHILD_USER and box.store.recordings.live(Slot.CHILD_USER) is None
    assert any(i.remote_key == held.media for i in box.store.outbox.pending())
    ev = box.events("recording")[-1]
    assert ev.payload["saved"] is True and ev.media == held.media


def test_red_does_not_pulse_for_a_held_message(box):
    box.add_caller_message("g1", held=True)
    box.refresh()
    assert box.led(Role.MESSAGES) is LedState.DIM
    box.press(Role.MESSAGES)
    box.step_through()
    assert box.store.recordings.get("g1").heard_at is None
    box.store.recordings.approve("g1")
    box.refresh()
    assert box.led(Role.MESSAGES) is LedState.PULSE_NEW


# ------------------------------------------- a long hold records a message ---


def test_long_hold_records_without_a_parents_request(make_box):
    box = make_box(takes=[FakeTake(duration_s=4.0)])
    box.press(RED)
    box.long_hold(RED)
    assert box.playing() == [INVITE] and box.eng.current.name == "record_message"
    box.release(RED)
    box.step_through()
    assert box.sounds() == [INVITE, "beep", "message_saved"] and saved(box).duration_s == 4.0
    assert saved(box).meta == {"to": "Grandma-La", "to_id": "default"}


@pytest.mark.parametrize("announced", [False, True])
def test_long_hold_leaves_the_message_it_interrupts_unheard(make_box, announced):
    box = fill(make_box(missing_phrases=[] if announced else [announce_key("Cleo")]), "Cleo", "Ben")
    line = box.store.settings.phone_line
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, "ben"))
    box.press(RED)
    assert box.playing() == ([announce_key("Cleo")] if announced else ["c"])
    box.long_hold(RED)
    assert box.playing() == [invite_key("Ben")]
    assert not heard(box, "c") and box.store.daily.message_cursor is None
    box.release(RED)
    box.press(RED)
    box.release(RED)
    box.tick()
    box.press(RED)
    if announced:
        box.finish_audio()
    assert box.playing() == ["c"]


def test_long_hold_during_a_message_stops_it_and_then_records(quiet_names):
    box = quiet_names
    line = box.store.settings.phone_line
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, line.callers[0].id))
    waiting(box)
    box.hold(RED)
    assert not box.eng.busy
    box.long_hold(RED)
    assert box.eng.current.name == "record_message" and heard(box, "c")


def test_long_hold_just_after_the_message_ended_leaves_it_heard(quiet_names):
    box = quiet_names
    line = box.store.settings.phone_line
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, "ben"))
    box.press(RED)
    box.audio.plays[-1].proc.finish()
    box.long_hold(RED)
    assert box.eng.current.name == "record_message" and heard(box, "c")
    assert box.store.daily.message_cursor == "c"


def test_long_hold_records_when_the_message_was_purged_meanwhile(quiet_names):
    box = quiet_names
    line = box.store.settings.phone_line
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, "ben"))
    box.press(RED)
    box.store.recordings.purge("c", confirm=True)
    box.long_hold(RED)
    assert box.eng.current is not None and box.eng.current.name == "record_message"


def test_long_hold_while_the_speaker_is_still_muted_puts_the_message_back(quiet_names):
    box = quiet_names
    line = box.store.settings.phone_line
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, "ben"))
    box.press(RED)
    with box.audio.speaker_muted():
        box.long_hold(RED)
        assert box.playing() == ["message_busy"] and box.audio_in.calls == []
        box.finish_audio()
    assert not heard(box, "c") and box.led(RED) is LedState.PULSE_NEW


def test_the_press_that_ends_a_recording_does_not_start_another(make_box):
    box = make_box(takes=[FakeTake(duration_s=60.0, wait_for_stop=True)])
    box.record_reply()
    box.step_through(until=recording(box))
    box.press(RED)
    box.tick()
    box.hold(RED)
    box.long_hold(RED)
    assert box.playing() == ["message_saved"] and len(box.audio_in.calls) == 1


def test_the_press_that_declines_the_invite_does_not_start_another(box):
    box.request_message()
    box.press(RED)
    box.tick()
    box.long_hold(RED)
    assert box.playing() == ["message_cancelled"] and box.audio_in.calls == []


def test_long_hold_of_another_button_or_after_one_records_nothing(box):
    box.add_story()
    box.press(RED)
    box.press(Role.STORY)
    box.long_hold(RED)
    box.long_hold(Role.STORY)
    assert box.eng.current.name == "story"


def test_long_hold_of_another_button_does_not_use_up_reds(box):
    box.add_story()
    box.press(Role.STORY)
    box.press(RED)
    box.long_hold(Role.STORY)
    assert not box.eng.busy
    box.long_hold(RED)
    assert box.eng.current.name == "record_message"


def test_long_hold_in_quiet_hours_records_nothing(box):
    box.press(RED)
    box.store.settings.set_quiet_hours("09:00", "12:00")
    box.long_hold(RED)
    assert box.audio_in.calls == [] and INVITE not in box.sounds()


def test_long_hold_without_a_listener_puts_the_message_back(quiet_names):
    box = quiet_names
    line = box.store.settings.phone_line
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, None))
    box.press(RED)
    box.long_hold(RED)
    assert box.playing() == ["no_one_to_send_to"] and not heard(box, "c")


def test_listener_changed_while_the_child_talks(make_box):
    box = make_box(takes=[FakeTake(duration_s=5.0, wait_for_stop=True)])
    box.set_callers("Ana", "Ben")
    line = box.store.settings.phone_line
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, "ana"))
    box.record_reply()
    box.step_through(until=recording(box))
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, "ben"))
    box.press(RED)
    box.tick()
    assert box.store.recordings.live(Slot.CHILD_USER) is None
    assert [r.meta["to"] for r in box.store.recordings.history(Slot.CHILD_USER)] == ["Ana"]


def test_a_long_hold_answers_a_waiting_request(make_box):
    box = make_box(takes=[FakeTake(duration_s=4.0)])
    fill(box, "Cleo")
    line = box.store.settings.phone_line
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, line.callers[0].id))
    box.press(RED)
    box.request_message()
    assert status(box) == "pending"
    box.long_hold(RED)
    assert status(box) == "started"
    box.release(RED)
    box.step_through()
    box.poll_state()
    assert not box.eng.busy and len(box.audio_in.calls) == 1


# ----------------------------------------------------------------- bell ---


@pytest.fixture
def bell_box(make_box, tmp_path):
    (tmp_path / "bell.wav").write_bytes(b"RIFF")
    box = make_box(settings=EngineSettings(bell=tmp_path / "bell.wav"))
    return fill(box, "Ana")


def rings(box):
    return [e.payload["what"] for e in box.events("play")].count("bell")


def settle(box):
    """A check that sees what is new, and the one that rings for it."""
    box.refresh()
    box.refresh()


def test_new_messages_ring_one_bell_on_the_speaker(bell_box):
    box = bell_box
    settle(box)
    assert rings(box) == 1 and box.eng.current.step.output is Output.SPEAKER
    box.step_through()
    settle(box)
    assert rings(box) == 1  # not again for the same message
    box.set_callers("Ana", "Ben", "Cleo")
    for rec, name in (("b", "ben"), ("c", "cleo")):  # sync adds them one by one
        box.add_caller_message(rec, name)
        box.refresh()
        assert rings(box) == 1
    settle(box)
    box.step_through()
    settle(box)
    assert rings(box) == 2


def test_a_press_cuts_the_bell_off_and_plays_the_message(bell_box):
    settle(bell_box)
    bell_box.press(RED)
    assert bell_box.playing() == [announce_key("Ana")]


def test_the_bell_waits_until_the_box_is_free(bell_box):
    box = bell_box
    box.press(Role.STORY)
    settle(box)
    assert box.eng.busy and rings(box) == 0
    box.step_through()
    box.refresh()
    assert rings(box) == 1


def test_no_bell_for_a_message_heard_while_an_older_one_waits(bell_box):
    box = bell_box
    settle(box)
    box.step_through()
    box.press(Role.STORY)
    box.set_callers("Ana", "Ben")
    box.add_caller_message("b", "ben")
    settle(box)
    box.press(RED)
    box.step_through()
    settle(box)
    assert heard(box, "b") and not heard(box, "a") and rings(box) == 1


def test_messages_from_quiet_hours_or_on_the_box_at_its_start_do_not_ring(bell_box):
    box = bell_box
    box.eng._known_messages = None  # as after a restart
    settle(box)
    assert rings(box) == 0 and box.led(RED) is LedState.PULSE_NEW
    box.store.settings.set_quiet_hours("09:00", "11:00")  # it is 10:00
    box.poll_state()
    box.set_callers("Ana", "Ben", "Cleo")
    box.add_caller_message("b", "ben")
    settle(box)
    box.add_caller_message("c", "cleo")  # not seen before quiet hours end
    box.clock.set_local(2026, 3, 10, 11, 1)
    box.poll_state()
    settle(box)
    assert not box.eng._quiet and rings(box) == 0 and box.led(RED) is LedState.PULSE_NEW


def test_the_bell_does_not_come_between_a_hold_and_its_recording(bell_box):
    box = bell_box
    settle(box)
    box.step_through()
    box.set_callers("Ana", "Ben")
    line = box.store.settings.phone_line
    box.store.settings.phone_line = dump_phone_line(PhoneLine(line.callers, "ana"))
    box.tap(RED)
    box.add_caller_message("b", "ben")
    box.refresh()  # the bell is due
    box.clock.advance(3.9)
    box.press(RED)
    box.clock.advance(1)
    box.hold(RED)  # stops the message
    assert not box.eng.busy
    for _ in range(20):
        box.clock.advance(0.1)
        box.tick()
    box.long_hold(RED)
    assert box.eng.current.name == "record_message" and rings(box) == 1


@pytest.mark.parametrize(("arrives", "expected"), [((2026, 3, 10, 10, 0), 0), ((2026, 3, 10, 8, 0), 1)])
def test_a_message_approved_later_rings_unless_it_came_in_quiet_hours(bell_box, arrives, expected):
    box = bell_box
    settle(box)
    box.step_through()
    box.store.settings.set_quiet_hours("09:00", "11:00")
    box.set_callers("Ana", "Ben")
    box.clock.set_local(*arrives)
    box.poll_state()
    box.add_caller_message("b", "ben", held=True)
    settle(box)
    for hour in (10, 12):
        box.clock.set_local(2026, 3, 10, hour, 30)
        box.poll_state()
        settle(box)
    before = rings(box)
    box.store.recordings.approve("b")
    settle(box)
    assert rings(box) - before == expected and box.led(RED) is LedState.PULSE_NEW
