import threading

import pytest

from zozobox.buttons import (ButtonArbiter, ButtonInput, FakeButtonBackend, Hold, LongHold, ParentChord, Press,
                             Release)
from zozobox.config import Btn, ButtonConfig

CFG = ButtonConfig()
R, G, B, Y = Btn.RED, Btn.GREEN, Btn.BLUE, Btn.YELLOW


class Pins:
    def __init__(self):
        self.level = {b: False for b in CFG.pins}

    def __call__(self, b):
        return self.level[b]


def arb():
    pins = Pins()
    return ButtonArbiter(CFG, pins), pins


def presses(events):
    return [e for e in events if isinstance(e, Press)]


def test_single_press_accepted():
    a, _ = arb()
    assert a.edge(R, True, 10.0) == [Press(R, 10.0)]


def test_bounce_is_filtered():
    a, pins = arb()
    ev = a.edge(R, True, 10.0)
    pins.level[R] = True
    ev += a.edge(R, False, 10.003)
    ev += a.edge(R, True, 10.006)
    ev += a.tick(10.03)
    assert presses(ev) == [Press(R, 10.0)]
    assert a.is_down(R)


def test_short_tap_inside_debounce_is_reconciled():
    # Press, then a real release within the debounce window: no later edges.
    a, pins = arb()
    a.edge(R, True, 10.0)
    a.edge(R, False, 10.010)  # ignored by debounce
    pins.level[R] = False
    a.tick(10.025)
    assert not a.is_down(R)  # not stuck down
    # And the next real press works.
    assert presses(a.edge(R, True, 12.0)) == [Press(R, 12.0)]


def test_lockout_drops_other_buttons_and_repeats():
    a, _ = arb()
    ev = a.edge(R, True, 10.0)
    a.edge(R, False, 10.1)
    ev += a.edge(G, True, 10.3)  # dropped
    a.edge(G, False, 10.4)
    ev += a.edge(R, True, 10.6)  # dropped
    a.edge(R, False, 10.7)
    ev += a.edge(B, True, 11.05)  # accepted
    assert presses(ev) == [Press(R, 10.0), Press(B, 11.05)]


def test_dropped_presses_are_not_queued():
    a, _ = arb()
    a.edge(R, True, 10.0)
    a.edge(G, True, 10.2)  # dropped, held down past lockout
    assert presses(a.tick(11.5)) == []


def test_simultaneous_slap_first_wins():
    a, _ = arb()
    ev = a.edge(Y, True, 10.0) + a.edge(B, True, 10.001) + a.edge(G, True, 10.002)
    assert presses(ev) == [Press(Y, 10.0)]


def test_chord_fires_once_after_hold():
    a, _ = arb()
    a.edge(R, True, 10.0)
    a.edge(Y, True, 10.2)
    assert not [e for e in a.tick(15.1) if isinstance(e, ParentChord)]
    assert a.tick(15.2) == [ParentChord(15.2)]
    assert a.tick(20.0) == []  # only once per hold


def test_chord_cancelled_by_release():
    a, _ = arb()
    a.edge(R, True, 10.0)
    a.edge(Y, True, 10.2)
    a.edge(Y, False, 12.0)
    assert not any(isinstance(e, ParentChord) for e in a.tick(16.0))


def test_chord_can_fire_again_after_release():
    a, _ = arb()
    a.edge(R, True, 0.0)
    a.edge(Y, True, 0.0 + 0.5)
    assert a.tick(5.6) == [ParentChord(5.6)]
    a.edge(Y, False, 6.0)
    a.edge(Y, True, 7.0)
    assert a.tick(12.1) == [ParentChord(12.1)]


def test_short_press_gives_press_and_release():
    a, _ = arb()
    ev = a.edge(R, True, 10.0) + a.tick(10.3) + a.edge(R, False, 10.4) + a.tick(12.0)
    assert ev == [Press(R, 10.0), Release(R, 10.4)]


def test_hold_is_sent_once_while_still_down():
    a, _ = arb()
    ev = a.edge(R, True, 10.0) + a.tick(10.99)
    assert ev == [Press(R, 10.0)]
    assert a.tick(11.0) == [Hold(R, 11.0)]
    assert a.tick(11.01) == [] and a.tick(12.99) == []
    assert a.tick(13.0) == [LongHold(R, 13.0)] and a.tick(14.0) == []
    assert a.edge(R, False, 14.5) == [Release(R, 14.5)]


def test_each_press_can_become_a_long_hold():
    a, _ = arb()
    a.edge(R, True, 10.0)
    assert a.tick(13.5) == [Hold(R, 13.5), LongHold(R, 13.5)]
    a.edge(R, False, 14.0)
    a.edge(R, True, 20.0)
    a.tick(21.0)
    assert a.tick(23.0) == [LongHold(R, 23.0)]


def test_a_long_hold_never_comes_before_the_hold():
    a = ButtonArbiter(ButtonConfig(hold_s=2.0, long_hold_s=1.0), Pins())
    a.edge(R, True, 10.0)
    assert a.tick(11.5) == []
    assert a.tick(12.0) == [Hold(R, 12.0), LongHold(R, 12.0)]


def test_hold_time_is_configurable():
    a = ButtonArbiter(ButtonConfig(hold_s=0.5), Pins())
    a.edge(R, True, 10.0)
    assert a.tick(10.5) == [Hold(R, 10.5)]


def test_release_past_the_hold_time_between_two_ticks_is_still_a_hold():
    a, _ = arb()
    a.edge(R, True, 10.0)
    a.tick(10.995)
    assert a.edge(R, False, 11.001) == [Hold(R, 11.001), Release(R, 11.001)]


def test_press_ignored_by_the_lockout_has_no_hold_or_release():
    a, _ = arb()
    a.edge(R, True, 10.0)
    a.edge(R, False, 10.1)
    ev = a.edge(R, True, 10.5) + a.tick(12.0) + a.edge(R, False, 12.5)
    assert ev == []


def test_press_ignored_by_the_lockout_counts_once_it_is_a_long_hold():
    a, _ = arb()
    a.edge(G, True, 10.0)
    a.edge(G, False, 10.1)
    ev = a.edge(R, True, 10.5) + a.tick(13.4)
    assert ev == []
    assert a.tick(13.5) == [Press(R, 13.5), Hold(R, 13.5), LongHold(R, 13.5)]
    assert a.tick(20.0) == []
    assert a.edge(R, False, 20.1) == [Release(R, 20.1)]


def test_late_press_needs_one_button_alone_and_no_chord():
    a, _ = arb()
    a.edge(B, True, 10.0)
    a.edge(G, True, 10.2)
    assert presses(a.tick(14.0)) == []
    a.edge(B, False, 14.1)
    assert presses(a.tick(17.0)) == []
    assert presses(a.tick(17.1)) == [Press(G, 17.1)]
    a, _ = arb()
    a.edge(R, True, 10.0)
    a.edge(Y, True, 10.2)
    a.tick(15.3)
    a.edge(R, False, 15.4)
    assert presses(a.tick(18.5)) == []


def test_a_dropped_press_outlives_a_chord_that_is_given_up():
    a, _ = arb()
    a.edge(Y, True, 10.0)
    a.edge(R, True, 10.4)
    a.edge(Y, False, 11.0)
    assert presses(a.tick(13.9)) == []
    assert presses(a.tick(14.0)) == [Press(R, 14.0)]


def test_bounce_on_release_gives_one_release():
    a, pins = arb()
    a.edge(R, True, 10.0)
    ev = a.edge(R, False, 10.4) + a.edge(R, True, 10.403) + a.edge(R, False, 10.406)
    pins.level[R] = False
    assert ev + a.tick(10.43) == [Release(R, 10.4)]


def test_chord_drops_hold_and_release_of_its_buttons():
    a, _ = arb()
    ev = a.edge(R, True, 10.0) + a.edge(Y, True, 10.2) + a.tick(11.5) + a.tick(15.2)
    ev += a.edge(R, False, 16.0) + a.edge(Y, False, 16.1)
    assert ev == [Press(R, 10.0), ParentChord(15.2)]


@pytest.mark.parametrize("yellow, extra", [(10.2, []), (11.5, [Press(Y, 11.5)])])
def test_chord_given_up_early_lets_a_long_hold_count_again(yellow, extra):
    a, _ = arb()
    ev = a.edge(R, True, 10.0) + a.edge(Y, True, yellow) + a.edge(Y, False, 12.0)
    assert ev + a.tick(14.9) == [Press(R, 10.0), *extra]
    assert a.tick(15.0) == [Press(R, 15.0), Hold(R, 15.0), LongHold(R, 15.0)]


def test_chord_given_up_early_drops_a_short_hold():
    a, _ = arb()
    ev = a.edge(R, True, 10.0) + a.edge(Y, True, 10.2) + a.edge(Y, False, 10.6)
    assert ev + a.tick(13.5) + a.edge(R, False, 13.55) == [Press(R, 10.0)]
    # the next press is a normal one again
    assert a.edge(R, True, 14.0) + a.edge(R, False, 14.2) == [Press(R, 14.0), Release(R, 14.2)]


def test_a_release_cannot_overtake_the_hold():
    """Edges come on the backend's thread, holds on the poll thread."""
    t = [100.0]
    be = FakeButtonBackend(CFG.pins)
    bi = ButtonInput(CFG, be, clock=lambda: t[0], start_thread=False)
    be.set(R, True)
    t[0] = 101.0
    release = threading.Thread(target=be.set, args=(R, False))
    put = bi.events.put

    def slow_put(ev):
        if isinstance(ev, Hold):
            release.start()  # the button comes up while the hold is being sent
            release.join(0.05)
        put(ev)

    bi.events.put = slow_put
    bi.poll()
    release.join(5)
    assert not release.is_alive()
    assert [type(bi.events.get_nowait()) for _ in range(3)] == [Press, Hold, Release]
    bi.close()


def test_button_input_publishes_events_with_fake_backend():
    t = [100.0]
    be = FakeButtonBackend(CFG.pins)
    bi = ButtonInput(CFG, be, clock=lambda: t[0], start_thread=False)
    be.set(G, True)
    assert bi.events.get_nowait() == Press(G, 100.0)
    t[0] = 100.005
    be.set(G, False)  # inside debounce: ignored, then reconciled by poll
    t[0] = 100.03
    bi.poll()
    assert bi.events.get_nowait() == Release(G, 100.03)
    assert bi.events.empty()
    assert not bi._arbiter.is_down(G)
    t[0] = 102.0
    be.set(R, True)
    t[0] = 103.0
    bi.poll()  # the hold comes while the button is still down
    assert [bi.events.get_nowait() for _ in range(2)] == [Press(R, 102.0), Hold(R, 103.0)]
    bi.close()
