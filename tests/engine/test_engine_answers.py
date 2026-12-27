"""Every try at recording a message gets an answer the child can hear."""

import pytest

from zozobox.audio import FakeTake
from zozobox.buttons import ButtonArbiter
from zozobox.config import ButtonConfig, Role
from zozobox.engine import RecordStep
from zozobox.phone_line import dump_phone_line, invite_key, PhoneLine
from zozobox.store import Slot

RED, YELLOW = Role.MESSAGES, Role.SOUNDBOARD
INVITE = invite_key("Grandma-La")


def talking(make_box, *takes, **kw):
    """A box where the child is being recorded, until something stops it."""
    box = make_box(takes=takes or [FakeTake(duration_s=5.0, wait_for_stop=True)] * 2, **kw)
    box.record_reply()
    box.step_through(until=lambda: box.eng.current and isinstance(box.eng.current.step, RecordStep))
    return box


class Fingers:
    """Presses that go through the real button timing."""

    def __init__(self, box):
        self.box, self.down = box, {}
        self.arbiter = ButtonArbiter(ButtonConfig(), lambda b: self.down.get(b, False))

    def set(self, role, down):
        btn = self.box.btn[role]
        self.down[btn] = down
        self._send(self.arbiter.edge(btn, down, self.box.clock.mono()))

    def wait(self, seconds):
        for _ in range(round(seconds / 0.05)):
            self.box.clock.advance(0.05)
            self._send(self.arbiter.tick(self.box.clock.mono()))
            self.box.tick()

    def _send(self, events):
        for e in events:
            self.box.eng.handle(e)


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


@pytest.mark.parametrize("clips", [True, False])
def test_another_button_is_answered_after_the_confirmation(make_box, clips):
    box = talking(make_box)
    if not clips:
        box.soundboard.clips = lambda: []
    box.press(YELLOW)
    assert box.playing() == ["message_saved"]
    if clips:
        box.finish_audio()
        assert box.playing()[0].startswith("clip")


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
    fingers = Fingers(box)
    fingers.set(ender, True)
    fingers.wait(0.2)
    fingers.set(ender, False)
    fingers.wait(gap)
    fingers.set(RED, True)
    fingers.wait(3.2)
    assert box.sounds()[-1] == INVITE and box.eng.current.name == "record_message"


def test_a_contact_that_flickers_does_not_lose_the_hold(make_box):
    box = make_box()
    fingers = Fingers(box)
    fingers.set(RED, True)
    fingers.wait(0.5)
    fingers.set(RED, False)
    fingers.wait(0.05)
    fingers.set(RED, True)
    fingers.wait(3.2)
    assert box.eng.current.name == "record_message"


def test_red_kept_down_after_ending_a_recording_only_confirms_it(make_box):
    box = talking(make_box)
    fingers = Fingers(box)
    fingers.set(RED, True)
    fingers.wait(5)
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
    box.store.settings.phone_line = dump_phone_line(PhoneLine(box.store.settings.phone_line.callers, None))
    box.press(RED)
    box.long_hold(RED)
    assert box.playing() == ["no_one_to_send_to"]


def test_a_hold_while_the_microphone_is_busy_says_so(box):
    box.press(RED)
    with box.audio.speaker_muted():
        box.long_hold(RED)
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
