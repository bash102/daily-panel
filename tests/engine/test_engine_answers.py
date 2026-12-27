"""Every try at recording a message gets an answer the child can hear."""

import threading

import pytest

from zozobox.audio import FakeTake
from zozobox.config import Role
from zozobox.phone_line import invite_key
from zozobox.store import Slot

RED, YELLOW = Role.MESSAGES, Role.SOUNDBOARD
INVITE = invite_key("Grandma-La")


def talking(make_box, **kw):
    """A box where the child is being recorded, until something stops it."""
    box = make_box(takes=[FakeTake(duration_s=5.0, wait_for_stop=True)] * 2, **kw)
    box.record_reply()
    box.step_through(until=box.is_recording)
    return box


# ------------------------------------------------- how a recording ends ---


def test_a_recording_is_confirmed_and_the_next_one_says_it_replaces_it(make_box):
    box = make_box(takes=[FakeTake(duration_s=3.0), FakeTake(duration_s=4.0)])
    box.record_reply()
    box.step_through()
    assert box.sounds()[-1] == "message_saved"
    box.record_reply()
    box.step_through()
    assert box.sounds()[-1] == "message_replaced"


def test_a_recording_that_waits_for_a_parent_replaces_nothing(make_box):
    box = make_box(takes=[FakeTake(duration_s=3.0), FakeTake(duration_s=4.0)])
    box.record_reply()
    box.step_through()
    box.store.settings.holds = ("child",)
    box.record_reply()
    box.step_through()
    assert box.sounds()[-1] == "message_saved"


def test_a_silent_recording_says_nothing_was_heard(make_box):
    box = make_box(takes=[FakeTake(duration_s=5.0, silent=True)])
    box.record_reply()
    box.step_through()
    assert box.sounds()[-1] == "message_silent"


@pytest.mark.parametrize("broken", ["mic", "store"])
def test_a_failed_recording_says_so(make_box, monkeypatch, broken):
    box = make_box(takes=[FakeTake(duration_s=5.0)])

    def fail(*a, **k):
        raise OSError("broken")

    monkeypatch.setattr(*((box.audio_in, "record") if broken == "mic" else (box.store.recordings, "put")), fail)
    box.record_reply()
    box.step_through()
    assert box.sounds()[-1] == "message_failed"
    assert "record_failed" in [e.payload["kind"] for e in box.events("error")]


def test_a_microphone_that_does_not_open_is_a_failure_not_silence(make_box):
    box = make_box(takes=[FakeTake(duration_s=0.0)])
    box.record_reply()
    box.step_through()
    assert box.sounds()[-1] == "message_failed"
    assert "record_failed" in [e.payload["kind"] for e in box.events("error")]


def test_a_saved_message_is_confirmed_when_only_its_log_entry_fails(make_box, monkeypatch):
    box = make_box(takes=[FakeTake(duration_s=5.0)])
    append = box.store.events.append

    def fail(type_, *a, **k):
        if type_ == "recording":
            raise OSError("broken")
        return append(type_, *a, **k)

    monkeypatch.setattr(box.store.events, "append", fail)
    box.record_reply()
    box.step_through()
    assert box.store.recordings.live(Slot.CHILD_USER) is not None
    assert box.sounds()[-1] == "message_saved"


@pytest.mark.parametrize("clips", [True, False])
def test_another_button_is_answered_after_the_confirmation(make_box, clips):
    box = talking(make_box, n_clips=6 if clips else 0)
    box.press(YELLOW)
    assert box.playing() == ["message_saved"]
    if clips:
        box.finish_audio()
        assert box.playing()[0].startswith("clip")


def test_a_recorder_that_stops_late_is_still_answered(make_box, monkeypatch):
    box = make_box()
    box.settings.record_join_s = 0.05
    let_go = threading.Event()
    record = box.audio_in.record

    def slow(path, max_s, stop):
        let_go.wait(5)
        return record(path, max_s, threading.Event())

    monkeypatch.setattr(box.audio_in, "record", slow)
    box.record_reply()
    box.step_through(until=box.is_recording)
    box.press(YELLOW)
    box.finish_audio()
    let_go.set()
    box.wait(lambda: box.playing() == ["message_saved"])


def test_no_thanks_to_the_invite_is_confirmed(box):
    box.request_message()
    box.press(RED)
    assert box.playing() == ["message_cancelled"]


def test_a_recording_stopped_in_quiet_hours_is_confirmed(make_box):
    box = talking(make_box)
    box.store.settings.set_quiet_hours("09:00", "12:00")
    box.press(RED)
    assert box.playing() == ["message_saved"]
    box.finish_audio()
    assert box.playing() == ["sleepy"]


# --------------------------------------------- a red hold right afterwards ---


@pytest.mark.parametrize("ender", [RED, YELLOW])
@pytest.mark.parametrize("gap", [0.3, 1.5])
def test_red_held_again_after_a_recording_records_again(make_box, ender, gap):
    box = talking(make_box)
    box.finger(ender, True)
    box.pass_time(0.2)
    box.finger(ender, False)
    box.pass_time(gap)
    box.finger(RED, True)
    box.pass_time(3.2)
    assert box.sounds()[-1] == INVITE and box.eng.current.name == "record_message"


def test_a_contact_that_flickers_does_not_lose_the_hold(make_box):
    box = make_box()
    box.finger(RED, True)
    box.pass_time(0.5)
    box.finger(RED, False)
    box.pass_time(0.05)
    box.finger(RED, True)
    box.pass_time(3.2)
    assert box.eng.current.name == "record_message"


def test_red_kept_down_after_ending_a_recording_only_confirms_it(make_box):
    box = talking(make_box)
    box.finger(RED, True)
    box.pass_time(5)
    assert box.sounds()[-1] == "message_saved" and len(box.audio_in.calls) == 1


def test_a_press_during_the_confirmation_is_a_new_press(make_box):
    box = talking(make_box)
    box.press(RED)
    assert box.playing() == ["message_saved"]
    box.press(RED)
    assert box.playing() == []
    box.long_hold(RED)
    assert box.playing() == [INVITE]


# --------------------------------------------- a hold that cannot record ---


def test_a_hold_without_a_listener_says_so(box):
    box.set_callers("Ana")
    box.press(RED)
    box.long_hold(RED)
    assert box.playing() == ["no_one_to_send_to"]


def test_a_hold_while_the_microphone_is_busy_says_so(box):
    box.press(RED)
    with box.audio.speaker_muted():
        box.long_hold(RED)
        box.tick()
        assert box.sounds() == []  # the speaker would not play it
    box.tick()
    assert box.sounds() == ["message_busy"]
    assert box.audio_in.calls == []


def test_a_hold_in_quiet_hours_is_answered_each_time(box):
    box.store.settings.set_quiet_hours("09:00", "12:00")
    for _ in range(2):
        box.press(RED)
        box.long_hold(RED)
        box.finish_audio()
    assert box.sounds() == ["sleepy", "sleepy"]  # the first by its press, the second by its hold
    assert box.audio_in.calls == [] and box.store.recordings.live(Slot.CHILD_USER) is None
