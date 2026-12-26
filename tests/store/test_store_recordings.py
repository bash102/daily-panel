from dataclasses import replace
from datetime import timedelta

import pytest

from zozobox.phone_line import Caller, PhoneLine, dump_phone_line, effective
from zozobox.store import RecStatus, Slot, Store, StoreError
from zozobox.store.recordings import next_message

GRANDMA = Caller("g1", "Grandma-La", "+12025550101")
ANA = Caller("a1", "Ana", "+12025550102")


def test_empty_slots(store):
    assert store.recordings.live(Slot.CHILD_USER) is None
    assert store.recordings.live("allowed_callers") is None


def test_overwrite_supersedes_and_keeps_old(store, clock):
    a = store.recordings.put(Slot.CHILD_USER, "rec/child/a.opus", duration_s=4.2)
    clock.advance(minutes=1)
    b = store.recordings.put(Slot.CHILD_USER, "rec/child/b.opus", duration_s=2.0)
    assert store.recordings.live(Slot.CHILD_USER).id == b.id
    old = store.recordings.get(a.id)
    assert old.status is RecStatus.SUPERSEDED and old.superseded_by == b.id
    assert [r.id for r in store.recordings.history(Slot.CHILD_USER)] == [b.id, a.id]


def test_slots_are_independent(store):
    z = store.recordings.put(Slot.CHILD_USER, "z.opus")
    g = store.recordings.put(Slot.ALLOWED_CALLERS, "g.opus")
    assert store.recordings.live(Slot.CHILD_USER).id == z.id
    assert store.recordings.live(Slot.ALLOWED_CALLERS).id == g.id
    assert len(store.recordings.history()) == 2


def test_withhold_is_parent_delete(store):
    g = store.recordings.put(Slot.ALLOWED_CALLERS, "g.opus")
    store.recordings.withhold(g.id)
    assert store.recordings.live(Slot.ALLOWED_CALLERS) is None
    kept = store.recordings.get(g.id)
    assert kept.status is RecStatus.WITHHELD and kept.withheld_at is not None
    assert kept.heard_at is None  # archive keeps messages he never heard


def test_late_sync_of_older_message_does_not_replace_live(store, clock):
    new = store.recordings.put(Slot.ALLOWED_CALLERS, "g2.opus")
    old = store.recordings.put(Slot.ALLOWED_CALLERS, "g1.opus", created_at=clock() - timedelta(hours=2))
    assert store.recordings.live(Slot.ALLOWED_CALLERS).id == new.id
    assert store.recordings.get(old.id).status is RecStatus.SUPERSEDED


def test_has_sound_needs_the_audio_file(store):
    rec = store.recordings.put(Slot.ALLOWED_CALLERS, "rec/g.wav")
    assert not store.has_sound(rec)
    store.write_media(rec.media, b"x")
    assert store.has_sound(rec)
    assert not store.has_sound(replace(rec, media="rec"))  # a folder
    assert not store.has_sound(replace(rec, media="../g.wav"))  # never a crash


def test_heard_and_published(store, clock):
    g = store.recordings.put(Slot.ALLOWED_CALLERS, "g.opus")
    assert g.heard_at is None
    store.recordings.mark_heard(g.id)
    t = store.recordings.get(g.id).heard_at
    clock.advance(minutes=1)
    store.recordings.mark_heard(g.id)
    assert store.recordings.get(g.id).heard_at == t
    z = store.recordings.put(Slot.CHILD_USER, "z.opus")
    assert store.recordings.mark_published(z.id).published_at == clock()


def test_review_ends_at(store):
    z = store.recordings.put(Slot.CHILD_USER, "z.opus")
    end = store.recordings.review_ends_at(z, store.settings.review_delay_s)
    assert end - z.created_at == timedelta(hours=1)


def test_validation(store):
    with pytest.raises(StoreError):
        store.recordings.put(Slot.CHILD_USER, "/abs.opus")
    with pytest.raises(ValueError):
        store.recordings.put("dad_message", "x.opus")
    store.recordings.put(Slot.CHILD_USER, "x.opus", rec_id="r1")
    with pytest.raises(StoreError):
        store.recordings.put(Slot.CHILD_USER, "y.opus", rec_id="r1")
    with pytest.raises(StoreError):
        store.recordings.withhold("nope")


def test_survives_restart(tmp_path, clock):
    with Store(tmp_path, clock=clock) as s:
        z = s.recordings.put(Slot.CHILD_USER, "z.opus", meta={"rms": 0.1})
    with Store(tmp_path, clock=clock) as s:
        got = s.recordings.live(Slot.CHILD_USER)
        assert got.id == z.id and got.meta == {"rms": 0.1}


def test_purge(store):
    store.write_media("rec/g.opus", b"x")
    g = store.recordings.put(Slot.ALLOWED_CALLERS, "rec/g.opus")
    with pytest.raises(StoreError):
        store.recordings.purge(g.id)
    store.recordings.purge(g.id, confirm=True)
    assert store.recordings.find(g.id) is None
    assert not store.media_exists("rec/g.opus")


def test_old_slot_values_resolve():
    # Old event-log payloads keep the old strings.
    assert Slot("grandma_message") is Slot.ALLOWED_CALLERS
    with pytest.raises(ValueError):
        Slot("nope")


# -- one live message per caller ----------------------------------------------
def leave(store, rec_id, caller_id=None, **kw):
    return store.recordings.put(
        Slot.ALLOWED_CALLERS, f"rec/{rec_id}.wav", rec_id=rec_id, caller_id=caller_id, **kw
    )


def listed(store, line):
    return [(r.id, c.name) for r, c in store.recordings.caller_messages(line)]


def test_new_message_supersedes_only_that_callers(store, clock):
    leave(store, "a-old", "a1")
    clock.advance(minutes=1)
    leave(store, "g", "g1")
    clock.advance(minutes=1)
    assert leave(store, "a-new", "a1").caller_id == "a1"
    old = store.recordings.get("a-old")
    assert old.status is RecStatus.SUPERSEDED and old.superseded_by == "a-new"
    assert store.recordings.get("g").live and store.recordings.get("a-new").live


def test_late_older_message_is_superseded_by_the_same_callers(store, clock):
    leave(store, "a-new", "a1")
    clock.advance(minutes=1)
    leave(store, "g", "g1")
    late = leave(store, "a-late", "a1", created_at=clock() - timedelta(hours=2))
    assert late.status is RecStatus.SUPERSEDED and late.superseded_by == "a-new"
    assert store.recordings.get("a-new").live and store.recordings.get("g").live


@pytest.mark.parametrize("first, second", [(None, "default"), ("default", None)])
def test_messages_without_a_listed_caller_are_one_persons(store, clock, first, second):
    leave(store, "m1", first)
    clock.advance(minutes=1)
    leave(store, "m2", second)
    assert store.recordings.get("m1").superseded_by == "m2"
    assert listed(store, effective(PhoneLine((), None))) == [("m2", "Grandma-La")]


def test_caller_messages_newest_first_by_when_they_were_left(store, clock):
    leave(store, "g", "g1")
    leave(store, "a", "a1", created_at=clock() - timedelta(hours=1))  # left first, imported last
    store.recordings.put(Slot.CHILD_USER, "rec/child.wav")
    line = PhoneLine((ANA, GRANDMA), "g1")
    assert listed(store, line) == [("g", "Grandma-La"), ("a", "Ana")]
    store.recordings.withhold("g")
    assert listed(store, line) == [("a", "Ana")]


@pytest.mark.parametrize("caller_id", [None, "default"])
def test_old_message_belongs_to_the_reply_contact(store, caller_id):
    leave(store, "old", caller_id)
    assert listed(store, PhoneLine((GRANDMA, ANA), "a1")) == [("old", "Ana")]
    assert listed(store, PhoneLine((ANA,), None)) == [("old", "Grandma-La")]


def test_new_message_replaces_the_one_from_before_the_list(store, clock):
    leave(store, "old")
    line = PhoneLine((GRANDMA, ANA), "g1")  # the parent saves a list: Grandma-La has a new id
    assert listed(store, line) == [("old", "Grandma-La")]
    clock.advance(minutes=1)
    leave(store, "new", "g1")
    assert listed(store, line) == [("new", "Grandma-La")]


def saved(store):
    return listed(store, effective(store.settings.phone_line))


@pytest.mark.parametrize("name", ["Grandma-La", "GRANDMA-LA"])
@pytest.mark.parametrize("caller_id", [None, "default"])
def test_first_list_gives_old_messages_to_grandma_la(store, name, caller_id):
    leave(store, "old", caller_id)
    grandma = Caller("g1", name, GRANDMA.number)
    store.settings.phone_line = PhoneLine((ANA, grandma), "a1")
    assert store.recordings.get("old").caller_id == "g1"
    assert saved(store) == [("old", name)]
    store.settings.phone_line = PhoneLine((ANA, grandma), "g1")
    store.settings.phone_line = PhoneLine((ANA, grandma), None)
    assert saved(store) == [("old", name)]


def test_first_list_without_grandma_la_gives_old_messages_to_the_reply_contact(store):
    leave(store, "old")
    ben = Caller("b1", "Ben", "+12025550103")
    store.settings.phone_line = PhoneLine((ANA, ben), "a1")
    store.settings.phone_line = PhoneLine((ANA, ben), "b1")
    assert saved(store) == [("old", "Ana")]


def test_first_list_leaves_old_messages_when_it_names_nobody_for_them(store):
    leave(store, "old")
    store.settings.phone_line = PhoneLine((ANA,), None)
    assert store.recordings.get("old").caller_id is None
    assert saved(store) == [("old", "Grandma-La")]


def test_only_the_first_list_assigns_old_messages(store):
    store.settings.phone_line = PhoneLine((ANA, GRANDMA), "a1")
    leave(store, "late", "default")  # from a call before the worker had the list
    store.settings.phone_line = PhoneLine((ANA, GRANDMA), "g1")
    assert store.recordings.get("late").caller_id == "default"
    assert saved(store) == [("late", "Grandma-La")]


@pytest.mark.parametrize("newer", ["g1", None])
def test_assigning_keeps_one_live_message_per_caller(store, clock, newer):
    """The list was emptied and is saved again with the same caller."""
    leave(store, "first", newer)
    clock.advance(minutes=1)
    leave(store, "second", None if newer else "g1")
    child = store.recordings.put(Slot.CHILD_USER, "rec/child.wav")
    store.settings.phone_line = PhoneLine((GRANDMA,), "g1")
    old = store.recordings.get("first")
    assert old.status is RecStatus.SUPERSEDED and old.superseded_by == "second"
    assert old.superseded_at == clock()
    assert saved(store) == [("second", "Grandma-La")]
    assert store.recordings.get(child.id).live and store.recordings.get(child.id).caller_id is None


def test_archived_old_messages_are_assigned_and_stay_archived(store, clock):
    leave(store, "older")
    clock.advance(minutes=1)
    leave(store, "old")
    store.recordings.withhold("old")
    store.settings.phone_line = PhoneLine((GRANDMA,), "g1")
    recs = [store.recordings.get(i) for i in ("older", "old")]
    assert [(r.caller_id, r.status) for r in recs] == [
        ("g1", RecStatus.SUPERSEDED), ("g1", RecStatus.WITHHELD)]
    assert saved(store) == []


def test_list_is_not_saved_when_old_messages_cannot_be_assigned(store, monkeypatch):
    def broken(line):
        raise RuntimeError("disk full")

    monkeypatch.setattr(store.recordings, "assign_old", broken)
    with pytest.raises(RuntimeError):
        store.settings.phone_line = PhoneLine((GRANDMA,), "g1")
    assert store.settings.phone_line.callers == ()


def test_removed_caller_is_absent_until_added_again(store, clock):
    leave(store, "a", "a1")
    clock.advance(minutes=1)
    leave(store, "g", "g1")
    assert listed(store, PhoneLine((GRANDMA,), "g1")) == [("g", "Grandma-La")]
    renamed = Caller("a1", "Aunt Ana", ANA.number)
    assert listed(store, PhoneLine((GRANDMA, renamed), "g1")) == [("g", "Grandma-La"), ("a", "Aunt Ana")]


# -- play order ---------------------------------------------------------------
@pytest.fixture
def cba(store, clock):
    """Messages from A, B, C, left in that order; returns a reader of the list."""
    line = PhoneLine(tuple(Caller(i, i.upper(), "") for i in "abc"), None)
    for i in "abc":
        leave(store, i, i)
        clock.advance(minutes=1)
    return lambda: store.recordings.caller_messages(line)


def pick(messages, cursor):
    return next_message(messages, cursor)[0].id


def test_live_and_caller_messages_agree_on_equal_times(store):
    leave(store, "first", "a1")
    leave(store, "second", "g1")
    line = PhoneLine((GRANDMA, ANA), "g1")
    assert store.recordings.live(Slot.ALLOWED_CALLERS).id == "second"
    assert store.recordings.caller_messages(line)[0][0].id == "second"


def test_next_message_unheard_first(store, cba):
    assert pick(cba(), None) == "c"
    store.recordings.mark_heard("c")
    assert pick(cba(), "c") == "b"
    store.recordings.mark_heard("b")
    assert pick(cba(), "c") == "a"  # not b, the next one after the cursor


def test_next_message_cycles_when_all_are_heard(store, cba):
    for i in "abc":
        store.recordings.mark_heard(i)
    assert [pick(cba(), cursor) for cursor in ("c", "b", "a", None, "gone")] == ["b", "a", "c", "c", "c"]


def test_next_message_moves_on_from_a_skipped_unheard_one(store, cba):
    store.recordings.mark_heard("a")
    store.recordings.mark_heard("c")
    assert pick(cba(), "b") == "a"


def test_next_message_with_one_or_none(store):
    assert next_message([], None) is None and next_message([], "x") is None
    leave(store, "only")
    assert pick(store.recordings.caller_messages(PhoneLine((), None)), "only") == "only"


def held_put(store, media, **kw):
    return store.recordings.put(Slot.ALLOWED_CALLERS, media, held=True, **kw)


def test_held_message_changes_nothing_for_the_child(store, clock):
    live = store.recordings.put(Slot.ALLOWED_CALLERS, "a.wav")
    clock.advance(minutes=1)
    held = held_put(store, "b.wav", meta={"k": 1})
    assert held.status is RecStatus.HELD and not held.live
    assert held.meta["k"] == 1 and held.meta["held"] and held.held_since == clock()
    live = store.recordings.get(live.id)
    assert live.live and live.heard_at is None
    messages = store.recordings.caller_messages(effective(store.settings.phone_line))
    assert [r.id for r, _ in messages] == [live.id]
    assert next_message(messages, live.id)[0].id == live.id
    assert [r.id for r in store.recordings.held()] == [held.id]


def test_approve_makes_it_live_and_supersedes_the_older_one(store, clock):
    old = store.recordings.put(Slot.ALLOWED_CALLERS, "a.wav")
    clock.advance(minutes=1)
    held = held_put(store, "b.wav")
    assert store.recordings.approve(held.id).live
    old = store.recordings.get(old.id)
    assert old.status is RecStatus.SUPERSEDED and old.superseded_by == held.id
    assert store.recordings.held() == []


def test_approve_does_not_replace_a_newer_live_one(store, clock):
    held = held_put(store, "a.wav")
    clock.advance(minutes=1)
    newer = store.recordings.put(Slot.ALLOWED_CALLERS, "b.wav")
    got = store.recordings.approve(held.id)
    assert got.status is RecStatus.SUPERSEDED and got.superseded_by == newer.id
    assert store.recordings.get(newer.id).live


def test_approving_newest_first_ends_with_the_newest_live(store, clock):
    first = held_put(store, "a.wav")
    clock.advance(minutes=1)
    second = held_put(store, "b.wav")
    assert [r.id for r in store.recordings.held()] == [first.id, second.id]
    store.recordings.approve(second.id)
    store.recordings.approve(first.id)
    assert store.recordings.get(second.id).live
    assert store.recordings.get(first.id).superseded_by == second.id


def test_approve_treats_no_caller_and_default_as_one_person(store, clock):
    old = store.recordings.put(Slot.ALLOWED_CALLERS, "a.wav")
    clock.advance(minutes=1)
    held = held_put(store, "b.wav", caller_id="default")
    other = store.recordings.put(Slot.ALLOWED_CALLERS, "c.wav", caller_id="a1")
    store.recordings.approve(held.id)
    assert store.recordings.get(old.id).superseded_by == held.id
    assert store.recordings.get(other.id).live


def test_approve_needs_a_held_message(store):
    live = store.recordings.put(Slot.ALLOWED_CALLERS, "a.wav")
    gone = held_put(store, "b.wav")
    assert store.recordings.withhold(gone.id).status is RecStatus.WITHHELD
    for rec_id in (live.id, gone.id, "nope"):
        with pytest.raises(StoreError):
            store.recordings.approve(rec_id)
    assert store.recordings.get(live.id).live
    assert store.recordings.get(gone.id).status is RecStatus.WITHHELD


def test_holds_caller(store):
    assert not store.holds_caller(None) and not store.holds_caller("default")
    store.settings.phone_line = dump_phone_line(
        PhoneLine((replace(GRANDMA, hold=True), ANA), "g1"))
    assert store.holds_caller("g1") and not store.holds_caller("a1")
    assert store.holds_caller(None) and store.holds_caller("default")
    assert not store.holds_caller("stranger")
    store.settings.phone_line = dump_phone_line(
        PhoneLine((GRANDMA, replace(ANA, hold=True)), "g1"))
    assert not store.holds_caller("g1") and store.holds_caller("a1")
    assert store.holds_caller(None) and store.holds_caller("default")
    store.settings.phone_line = dump_phone_line(PhoneLine((GRANDMA, replace(ANA, hold=True)), None))
    assert store.holds_caller(None) and store.holds_caller("default")
    store.settings.phone_line = dump_phone_line(PhoneLine((GRANDMA, ANA), None))
    assert not store.holds_caller(None) and not store.holds_caller("default")


@pytest.mark.parametrize("slot, caller", [(Slot.ALLOWED_CALLERS, "a1"), (Slot.CHILD_USER, None)])
def test_a_message_replaced_before_it_was_approved_stays_replaced(store, clock, slot, caller):
    recs = []
    for name in "abc":
        recs.append(store.recordings.put(slot, f"{name}.wav", caller_id=caller, held=True))
        clock.advance(minutes=1)
    a, b, c = recs
    store.recordings.approve(b.id)
    store.recordings.approve(c.id)
    store.recordings.withhold(c.id)
    approved = store.recordings.approve(a.id)
    assert approved.status is RecStatus.SUPERSEDED and approved.superseded_by == b.id
    assert store.recordings.live(slot) is None


def test_a_newer_rejected_message_does_not_replace_an_older_one(store, clock):
    old = store.recordings.put(Slot.ALLOWED_CALLERS, "a.wav", caller_id="a1", held=True)
    clock.advance(minutes=1)
    new = store.recordings.put(Slot.ALLOWED_CALLERS, "b.wav", caller_id="a1", held=True)
    store.recordings.withhold(new.id)
    assert store.recordings.approve(old.id).live


def test_one_callers_replaced_message_does_not_affect_another(store, clock):
    mine = store.recordings.put(Slot.ALLOWED_CALLERS, "a.wav", caller_id="a1", held=True)
    clock.advance(minutes=1)
    store.recordings.put(Slot.ALLOWED_CALLERS, "b.wav", caller_id="g1")
    store.recordings.put(Slot.ALLOWED_CALLERS, "c.wav", caller_id="g1")
    assert store.recordings.approve(mine.id).live


def test_a_late_message_older_than_a_replaced_one_does_not_go_live(store, clock):
    start = clock()
    b = store.recordings.put(Slot.ALLOWED_CALLERS, "b.wav", caller_id="a1")
    clock.advance(minutes=1)
    c = store.recordings.put(Slot.ALLOWED_CALLERS, "c.wav", caller_id="a1")
    store.recordings.withhold(c.id)
    late = store.recordings.put(Slot.ALLOWED_CALLERS, "a.wav", caller_id="a1",
                                created_at=start - timedelta(minutes=1))
    assert late.status is RecStatus.SUPERSEDED and late.superseded_by == b.id


def test_an_approved_message_plays_when_every_newer_one_was_withheld(store, clock):
    a, b, c = (store.recordings.put(Slot.ALLOWED_CALLERS, f"{name}.wav", caller_id="a1", held=True,
                                    created_at=clock() + timedelta(minutes=i))
               for i, name in enumerate("abc"))
    for newer in (b, c):
        store.recordings.approve(newer.id)
    for newer in (b, c):
        store.recordings.withhold(newer.id)
    assert store.recordings.approve(a.id).live
