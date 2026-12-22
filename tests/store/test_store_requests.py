"""Requests from the dashboard to the engine (box_requests)."""

import sqlite3
import threading

import pytest

from zozobox.store import REQUEST_MAX_AGE_S, RequestStatus, Store, StoreError
from zozobox.store.db import MIGRATIONS, Database, ts_str

KIND = "record_message"


def rows(store):
    return store.db.query("SELECT * FROM box_requests ORDER BY id")


def test_add_then_pending_then_finish(store, clock):
    assert store.requests.pending(KIND) is None and store.requests.latest(KIND) is None
    r = store.requests.add(KIND)
    assert (r.kind, r.status, r.created_at, r.finished_at) == (KIND, "pending", clock(), None)
    assert store.requests.pending(KIND) == store.requests.latest(KIND) == r
    clock.advance(seconds=5)
    store.requests.finish(r.id, "started")
    assert store.requests.pending(KIND) is None
    done = store.requests.latest(KIND)
    assert (done.id, done.status, done.finished_at) == (r.id, RequestStatus.STARTED, clock())


def test_add_returns_the_pending_one(store, clock):
    first = store.requests.add(KIND)
    clock.advance(seconds=REQUEST_MAX_AGE_S)
    assert store.requests.add(KIND) == first
    assert store.requests.add("other").id != first.id
    store.requests.finish(first.id, "started")
    assert store.requests.add(KIND).id != first.id


@pytest.mark.parametrize("seconds", [REQUEST_MAX_AGE_S + 1, -REQUEST_MAX_AGE_S - 1])
def test_add_replaces_one_nobody_picked_up(store, clock, seconds):
    old = store.requests.add(KIND)
    clock.advance(seconds=seconds)
    new = store.requests.add(KIND)
    assert new.id != old.id and new.created_at == clock()
    assert [r["status"] for r in rows(store)] == ["dropped_stale", "pending"]


def test_stale_in_both_directions(store, clock):
    r = store.requests.add(KIND)
    t = clock()
    for off, stale in ((300, False), (301, True), (-300, False), (-301, True)):
        clock.t = t
        assert r.stale(clock.advance(seconds=off)) is stale


def test_finish_only_once_and_only_with_a_known_status(store):
    r = store.requests.add(KIND)
    with pytest.raises(ValueError):
        store.requests.finish(r.id, "nonsense")
    store.requests.finish(r.id, "dropped_quiet")
    with pytest.raises(StoreError):
        store.requests.finish(r.id, "started")
    assert store.requests.latest(KIND).status == "dropped_quiet"


def test_drop_pending_leaves_finished_ones(store, clock):
    done = store.requests.add(KIND)
    store.requests.finish(done.id, "started")
    store.requests.add(KIND)
    store.requests.add("other")
    store.requests.drop_pending()
    assert [r["status"] for r in rows(store)] == ["started", "dropped_stale", "dropped_stale"]
    assert store.requests.latest(KIND).finished_at == clock()
    store.requests.drop_pending()  # nothing left is fine


def test_database_refuses_a_second_pending_one(store, clock):
    store.requests.add(KIND)
    with pytest.raises(sqlite3.IntegrityError):
        store.db.conn.execute(
            "INSERT INTO box_requests(kind, created_at, status) VALUES (?,?,'pending')",
            (KIND, ts_str(clock())))


def test_two_connections_at_once_make_one_request(store):
    ids, barrier = [], threading.Barrier(4)

    def ask():
        with Store(store.data_dir, clock=store.clock) as other:
            barrier.wait(5)
            ids.append(other.requests.add(KIND).id)

    ts = [threading.Thread(target=ask) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert len(ids) == 4 and len(set(ids)) == 1 and len(rows(store)) == 1


def test_old_finished_requests_are_removed(store):
    for _ in range(130):
        last = store.requests.add(KIND)
        store.requests.finish(last.id, "started")
    assert len(rows(store)) == 100
    assert store.requests.latest(KIND).id == last.id


def test_pending_lookup_uses_the_index(store):
    plan = store.db.query(
        "EXPLAIN QUERY PLAN SELECT * FROM box_requests WHERE kind=? AND status='pending'", (KIND,))
    assert "box_requests_pending" in plan[0]["detail"]


def test_migration_keeps_existing_data(tmp_path, clock):
    db = Database(tmp_path / "zozobox.db", migrations=MIGRATIONS[:3])
    db.conn.execute(
        "INSERT INTO recordings(id, slot, media, created_at, caller_id) VALUES (?,?,?,?,?)",
        ("m", "allowed_callers", "rec/m.wav", ts_str(clock()), "c1"))
    db.close()
    with Store(tmp_path, clock=clock) as s:
        assert s.recordings.get("m").caller_id == "c1"
        assert s.requests.add(KIND).status == "pending"
