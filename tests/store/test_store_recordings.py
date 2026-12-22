from datetime import timedelta

import pytest

from zozobox.store import RecStatus, Slot, Store, StoreError


def test_empty_slots(store):
    assert store.recordings.live(Slot.CHILD_USER) is None
    assert store.recordings.live("allowed_callers") is None
    assert not store.recordings.has_unheard()


def test_overwrite_supersedes_and_keeps_old(store, clock):
    a = store.recordings.put(Slot.CHILD_USER, "rec/zozo/a.opus", duration_s=4.2)
    clock.advance(minutes=1)
    b = store.recordings.put(Slot.CHILD_USER, "rec/zozo/b.opus", duration_s=2.0)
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


def test_heard_and_published(store, clock):
    g = store.recordings.put(Slot.ALLOWED_CALLERS, "g.opus")
    assert store.recordings.has_unheard(Slot.ALLOWED_CALLERS)
    store.recordings.mark_heard(g.id)
    t = store.recordings.get(g.id).heard_at
    clock.advance(minutes=1)
    store.recordings.mark_heard(g.id)
    assert store.recordings.get(g.id).heard_at == t
    assert not store.recordings.has_unheard()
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
    assert Slot("zozo_message") is Slot.CHILD_USER
    with pytest.raises(ValueError):
        Slot("nope")
