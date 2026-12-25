import json
import logging
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from zozobox.phone_line import Caller, PhoneLine, dump_phone_line
from zozobox.store import RecStatus, Slot
from zozobox.sync import (
    CONFIG_KEY,
    SyncClient,
    enqueue_withhold,
    load_status,
    child_withhold_key,
)
from zozobox.sync.api import CloudError
from zozobox.store.events import EventType
from zozobox.sync.client import REJECTED_PER_DAY
from zozobox.sync.state import STATE_FILE, load_state

from zozobox.sync.fake import fake_normalizer

TOKEN = "box-token-for-tests"


def save_child_take(store, name="a", created_at=None, data=b"RIFFchild", held=False):
    """What the engine does when the child's reply is saved."""
    rel = f"recordings/child_user/2026/11/25/{name}.wav"
    path = store.write_media(rel, data)
    rec = store.recordings.put(Slot.CHILD_USER, rel, duration_s=4.0, created_at=created_at,
                               held=held)
    store.outbox.enqueue(rel, path=path, content_type="audio/wav")
    return rec


# -- config -----------------------------------------------------------------------


def test_first_pass_pushes_config(client, cloud):
    rep = client.run_once()
    assert rep.ok and rep.config_queued
    assert cloud.config == {
        "quiet_hours": {"start": "19:00", "end": "07:00"},
        "timezone": "America/New_York",
        "review_delay_s": 3600,
        "child_name": "the child",
        "phone_line": {"callers": [], "reply_contact": None},
    }
    assert cloud.puts() == [CONFIG_KEY]
    req = cloud.requests[0]
    assert req.headers["authorization"] == f"Bearer {TOKEN}"
    assert req.headers["content-type"] == "application/json"


def test_config_pushed_again_only_when_it_changes(client, cloud, store):
    client.run_once()
    client.run_once()
    assert cloud.puts(CONFIG_KEY) == [CONFIG_KEY]
    store.settings.set_quiet_hours("20:00", "06:30")
    store.settings.review_delay_s = 1800
    rep = client.run_once()
    assert rep.config_queued
    assert cloud.config["quiet_hours"] == {"start": "20:00", "end": "06:30"}
    assert cloud.config["review_delay_s"] == 1800
    store.settings.child_name = "Ada"
    assert client.run_once().config_queued and cloud.config["child_name"] == "Ada"
    store.settings.location = {"name": "Home", "lat": 1.0, "lon": 2.0}  # not part of the cloud config
    assert not client.run_once().config_queued


def test_config_state_survives_restart(make_client, cloud, store):
    make_client().run_once()
    assert not make_client().run_once().config_queued
    assert json.loads((store.data_dir / STATE_FILE).read_text())["last_config"]["timezone"] == "America/New_York"


JO = Caller("c1", "Aunt Jo", "+15551234567")
LINK = "0123456789abcdef" * 4


def test_changed_caller_list_is_pushed_once(client, cloud, store):
    client.run_once()
    store.settings.phone_line = PhoneLine((JO,), "c1")
    assert client.run_once().config_queued
    assert cloud.config["phone_line"] == {
        "callers": [{"id": "c1", "name": "Aunt Jo", "number": "+15551234567", "hold": False,
                     "per_day": None, "link": None}], "reply_contact": "c1"}
    assert not client.run_once().config_queued
    assert len(cloud.puts(CONFIG_KEY)) == 2
    store.settings.phone_line = PhoneLine((replace(JO, number="", link=LINK),), "c1")
    assert client.run_once().config_queued
    (sent,) = cloud.config["phone_line"]["callers"]
    assert (sent["number"], sent["link"]) == ("", LINK)
    assert not client.run_once().config_queued


@pytest.mark.parametrize("field, value", [
    ("child_name", "Ada"), ("timezone", "Europe/Paris"), ("review_delay_s", 60),
    ("quiet_hours", {"start": "20:00", "end": "07:00"}),
    ("phone_line", None),
    ("phone_line", "nonsense"),
])
def test_config_the_worker_lost_is_pushed_again(client, cloud, store, clock, field, value):
    store.settings.phone_line = PhoneLine((JO,), "c1")
    client.run_once()
    sent = dict(cloud.config)
    cloud.config[field] = value
    clock.advance(hours=1)
    rep = client.run_once()
    assert rep.ok and rep.config_queued
    client.run_once()  # uploads it
    assert cloud.config == sent
    clock.advance(hours=1)
    assert not client.run_once().config_queued


def test_config_the_worker_spells_differently_is_not_pushed_again(client, cloud, store, clock):
    client.run_once()
    cloud.config["phone_line"] = None  # what an empty list means to the worker
    cloud.config["child_name"] = " the child "
    clock.advance(hours=1)
    rep = client.run_once()
    assert rep.ok and not rep.config_queued


@pytest.mark.parametrize("dropped, resent", [
    (("hold",), False), (("hold", "per_day"), True), (("hold", "link"), True)])
def test_worker_never_keeps_hold_but_is_sent_what_else_it_dropped(client, cloud, store, clock,
                                                                  dropped, resent):
    store.settings.phone_line = PhoneLine((replace(JO, hold=True, per_day=2, link=LINK),), "c1")
    client.run_once()
    for caller in cloud.config["phone_line"]["callers"]:
        for key in dropped:
            del caller[key]
    clock.advance(hours=1)
    assert client.run_once().config_queued == resent


def test_number_callers_dial_is_kept_for_the_dashboard(client, cloud, clock):
    client.run_once()
    assert load_status(client.store.data_dir).phone_number is None
    cloud.config["phone_number"] = "+15555550123"
    clock.advance(hours=1)
    rep = client.run_once()
    assert rep.ok and not rep.config_queued
    del cloud.config["phone_number"]
    clock.advance(hours=1)
    assert client.run_once().ok
    assert load_status(client.store.data_dir).phone_number == "+15555550123"


def test_a_worker_from_before_links_is_not_sent_a_list_without_any_again(client, cloud, store,
                                                                         clock):
    store.settings.phone_line = PhoneLine((JO,), "c1")
    client.run_once()
    del cloud.config["phone_line"]["callers"][0]["link"]
    clock.advance(hours=1)
    assert not client.run_once().config_queued


def test_message_page_is_kept_until_the_worker_sends_none(client, cloud, store):
    page = "https://box.example.test/messages/"
    client.run_once()
    assert load_status(store.data_dir).message_page is None
    for sent, kept in ((page, page), ("", None), (page, page), (5, None), (page, page)):
        cloud.config["message_page"] = sent
        client.run_once()
        assert load_status(store.data_dir).message_page == kept
    del cloud.config["message_page"]
    client.run_once()
    assert load_status(store.data_dir).message_page is None


def test_older_worker_without_a_phone_line_is_left_alone(client, cloud, clock):
    client.run_once()
    del cloud.config["phone_line"]
    cloud.config["child_name"] = "Ada"
    clock.advance(hours=1)
    rep = client.run_once()
    assert rep.ok and not rep.config_queued


def test_worker_that_keeps_another_config_is_sent_ours_once_an_hour(make_client, cloud, clock):
    client = make_client()
    client.run_once()
    for _ in range(120):  # two hours of passes; the worker always reports another name
        cloud.config["child_name"] = "Ada"
        clock.advance(minutes=1)
        client.run_once()
        client = make_client()  # a restart does not reset the hour
    assert len(cloud.puts(CONFIG_KEY)) in (2, 3)


def test_clock_set_back_does_not_hold_the_config(client, cloud, clock):
    client.run_once()
    cloud.config["child_name"] = "Ada"
    clock.advance(days=-30)
    assert client.run_once().config_queued


def test_refused_config_is_not_queued_again_while_pending(client, cloud, store, clock, monkeypatch):
    client.run_once()
    real = cloud._put

    def refuse(key, body, ctype):
        return cloud._json({"error": "bad config"}, 422) if key == CONFIG_KEY else real(key, body, ctype)

    monkeypatch.setattr(cloud, "_put", refuse)
    store.settings.child_name = "Ada"
    assert client.run_once().config_queued
    for _ in range(300):  # five hours
        clock.advance(minutes=1)
        assert not client.run_once().config_queued
    [item] = store.outbox.pending()
    assert item.remote_key == CONFIG_KEY
    assert len(cloud.puts(CONFIG_KEY)) < 20  # the outbox's own backoff


def test_logs_never_show_a_caller(client, cloud, store, clock, caplog):
    store.settings.phone_line = PhoneLine((replace(JO, link=LINK),), "c1")
    cloud.add_rejected("CA1", "+15557654321", "2026-11-25T12:00:00.000Z")
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z", caller_id="c1",
                     caller="+15551234567", caller_name="Aunt Jo")
    with caplog.at_level(logging.DEBUG):
        assert client.run_once().config_queued
        cloud.config["phone_line"] = None
        clock.advance(hours=1)
        assert client.run_once().config_queued
        cloud.fail_next(422)
        client.run_once()
    assert "phone_line" in caplog.text
    for secret in ("Aunt Jo", "5551234567", "5557654321", LINK):
        assert secret not in caplog.text
        assert secret not in repr(client.api.caller_messages()) + repr(client.api.rejected_calls())


# -- uploads ----------------------------------------------------------------------


def test_drains_outbox_files_and_records(client, cloud, store):
    store.write_media("prints/2026/11/25/x.png", b"\x89PNG")
    store.outbox.enqueue("prints/2026/11/25/x.png", path=store.media_path("prints/2026/11/25/x.png"),
                         content_type="image/png")
    store.outbox.enqueue("content/index/abc.json", record={"id": "abc"}, content_type="application/json")
    rep = client.run_once()
    assert rep.uploaded == 3  # + config
    assert cloud.objects["prints/2026/11/25/x.png"] == (b"\x89PNG", "image/png")
    assert cloud.json_object("content/index/abc.json") == {"id": "abc"}
    assert store.outbox.stats().pending == 0
    assert store.outbox.stats().done == 3


def test_guesses_content_type_when_missing(client, cloud, store):
    store.write_media("mood/2026/11/25/m.wav", b"RIFF")
    store.outbox.enqueue("mood/2026/11/25/m.wav", path=store.media_path("mood/2026/11/25/m.wav"))
    client.run_once()
    assert cloud.objects["mood/2026/11/25/m.wav"][1] in ("audio/wav", "audio/x-wav")


def test_offline_keeps_everything_queued_and_backs_off(client, cloud, store, clock):
    store.outbox.enqueue("content/index/a.json", record={"a": 1})
    store.outbox.enqueue("content/index/b.json", record={"b": 1})
    cloud.offline = True
    rep = client.run_once()
    assert not rep.online and not rep.ok
    # only the first item was actually tried; the rest go back untouched
    assert rep.uploaded == 0 and rep.failed == 1 and rep.released == 2
    assert len(cloud.requests) == 0  # FakeCloud logs only answered requests
    st = store.outbox.stats()
    assert st.pending == 3 and st.failing == 1 and st.inflight == 0
    # the tried item backed off; the untried ones are due right away
    cloud.offline = False
    assert client.run_once().uploaded == 2
    clock.advance(seconds=31)
    rep = client.run_once()
    assert rep.ok and rep.uploaded == 1
    assert load_status(store.data_dir).online is True


def test_offline_passes_do_not_grow_backoff_of_untried_items(client, cloud, store, clock):
    client.run_once()
    cloud.offline = True
    store.outbox.enqueue("content/index/a.json", record={"a": 1})
    store.outbox.enqueue("content/index/b.json", record={"b": 1})
    for _ in range(20):
        clock.advance(minutes=10)
        client.run_once()
    # at most one real try per offline pass; untried items are not penalized
    assert sum(i.attempts for i in store.outbox.pending()) <= 20
    cloud.offline = False
    clock.advance(minutes=1)
    client.run_once()
    clock.advance(hours=1)
    client.run_once()
    assert "content/index/a.json" in cloud.objects and "content/index/b.json" in cloud.objects


def test_server_error_retries_later(client, cloud, store, clock):
    client.run_once()  # config out of the way
    store.outbox.enqueue("content/index/a.json", record={"a": 1})
    cloud.fail_next(503)
    rep = client.run_once()
    assert rep.failed == 1 and rep.online
    item = store.outbox.pending()[0]
    assert "503" in item.last_error and item.attempts == 1
    clock.advance(seconds=31)
    assert client.run_once().uploaded == 1


def test_bad_request_is_reported_and_kept(client, cloud, store, clock):
    client.run_once()
    store.outbox.enqueue("not-allowed/x.json", record={"a": 1})
    rep = client.run_once()
    assert rep.failed == 1 and not rep.ok
    assert any("not-allowed/x.json" in e for e in rep.errors)
    assert store.outbox.stats().pending == 1


def test_auth_error_stops_the_batch(make_client, cloud, store):
    store.outbox.enqueue("content/index/a.json", record={"a": 1})
    store.outbox.enqueue("content/index/b.json", record={"b": 1})
    client = SyncClient(store, cloud.base_url, "wrong-token", transport=cloud,
                        normalizer=None)
    rep = client.run_once()
    assert not rep.ok
    assert len([r for r in cloud.requests if r.method == "PUT"]) == 1
    assert store.outbox.stats().pending == 3


def test_missing_local_file_is_closed_out(client, cloud, store, tmp_path):
    ghost = tmp_path / "ghost.wav"
    store.outbox.enqueue("mood/2026/11/25/ghost.wav", path=ghost, content_type="audio/wav")
    rep = client.run_once()
    assert rep.skipped_missing == 1
    assert store.outbox.stats().pending == 0


def test_respects_max_uploads_per_run(make_client, cloud, store):
    for i in range(7):
        store.outbox.enqueue(f"content/index/{i}.json", record={"i": i})
    c = make_client(batch_size=2, max_uploads_per_run=5)
    assert c.run_once().uploaded == 5
    assert c.run_once().uploaded == 3


# -- child replies ------------------------------------------------------------------


def test_announces_a_new_child_reply_after_its_audio(client, cloud, store, clock):
    rec = save_child_take(store, created_at=datetime(2026, 11, 25, 14, 59, 30, 123456, tzinfo=timezone.utc))
    rep = client.run_once()
    assert rep.announced == [rec.id]
    puts = cloud.puts()
    assert puts.index(rec.media) < puts.index(f"control/child_user/{rec.id}.json")
    cmd = cloud.json_object(f"control/child_user/{rec.id}.json")
    assert cmd == {
        "action": "new",
        "rec_id": rec.id,
        "media_key": rec.media,
        "recorded_at": "2026-11-25T14:59:30.123Z",
        "duration_s": 4.0,
    }
    assert cloud.child[rec.id].status == "pending"
    # announced once only
    assert client.run_once().announced == []
    assert cloud.puts("control/child_user/") == [f"control/child_user/{rec.id}.json"]


def test_superseded_and_withheld_replies_are_not_announced(client, cloud, store, clock):
    old = save_child_take(store, "old")
    clock.advance(minutes=1)
    new = save_child_take(store, "new")
    assert store.recordings.get(old.id).status is RecStatus.SUPERSEDED
    rep = client.run_once()
    assert rep.announced == [new.id]

    clock.advance(minutes=1)
    third = save_child_take(store, "third")
    store.recordings.withhold(third.id)
    enqueue_withhold(store, third.id)  # what the dashboard does
    rep = client.run_once()
    assert rep.announced == []
    assert cloud.puts("control/child_user/") == [
        f"control/child_user/{new.id}.json", child_withhold_key(third.id), child_withhold_key(new.id)]
    assert cloud.child[new.id].status == "withheld"
    assert cloud.child[third.id].status == "withheld"


def test_dashboard_withhold_after_announce(client, cloud, store):
    rec = save_child_take(store)
    client.run_once()
    store.recordings.withhold(rec.id)
    enqueue_withhold(store, rec.id)
    client.run_once()
    assert cloud.child[rec.id].status == "withheld"
    assert cloud.json_object(child_withhold_key(rec.id)) == {"action": "withhold", "rec_id": rec.id}


def test_reply_withheld_while_offline_is_never_announced(client, cloud, store, clock):
    """Reviewer repro: recorded offline, withheld locally 40 min later, box back
    3 h later. The cloud must never get the "new" command, and the withhold
    must go out on the first pass back online."""
    client.run_once()  # config out of the way
    cloud.offline = True
    rec = save_child_take(store)  # 15:00
    for _ in range(4):  # offline passes queue and try the "new" command
        clock.advance(minutes=10)
        client.run_once()
    store.recordings.withhold(rec.id)  # ~15:40, what the dashboard does
    enqueue_withhold(store, rec.id)
    for _ in range(18):  # 3 more hours offline
        clock.advance(minutes=10)
        client.run_once()
    cloud.offline = False
    clock.advance(minutes=5)
    rep = client.run_once()
    assert rep.online and child_withhold_key(rec.id) in cloud.puts()
    assert f"control/child_user/{rec.id}.json" not in cloud.puts()
    assert cloud.child[rec.id].status == "withheld"
    assert cloud.child[rec.id].media_key is None  # never registered as "new"
    # drain everything that is still backing off: the "new" command never goes up
    for _ in range(12):
        clock.advance(minutes=10)
        client.run_once()
    assert f"control/child_user/{rec.id}.json" not in cloud.puts()
    assert store.outbox.stats().pending == 0


def test_withhold_goes_first_and_ignores_its_backoff(client, cloud, store, clock):
    rec = save_child_take(store)
    client.run_once()  # announced and uploaded
    cloud.offline = True
    store.recordings.withhold(rec.id)
    enqueue_withhold(store, rec.id)
    for i in range(30):  # a long outage: the withhold is tried (and fails) each pass
        clock.advance(minutes=10)
        store.outbox.enqueue(f"content/index/{i}.json", record={"i": i})
        client.run_once()
    w = [i for i in store.outbox.pending() if i.remote_key == child_withhold_key(rec.id)][0]
    assert w.next_attempt_at > clock()  # backed off ...
    cloud.offline = False
    cloud.requests.clear()
    client.run_once()  # ... but sent on the first pass back, before anything else
    assert cloud.puts()[0] == child_withhold_key(rec.id)
    assert cloud.child[rec.id].status == "withheld"


def test_config_waits_until_every_withhold_is_confirmed(client, cloud, store, clock, monkeypatch):
    """Else a new listener could hear what was recorded for the old one."""
    rec = save_child_take(store)
    client.run_once()
    before = cloud.json_object("control/config.json")
    store.recordings.withhold(rec.id)
    enqueue_withhold(store, rec.id)
    store.settings.child_name = "Ada"
    put_json = client.api.put_json

    def refuse_withholds(key, record):
        if key == child_withhold_key(rec.id):
            raise CloudError("busy", status=500)
        return put_json(key, record)

    monkeypatch.setattr(client.api, "put_json", refuse_withholds)
    client.run_once()
    assert cloud.json_object("control/config.json") == before
    monkeypatch.undo()
    clock.advance(minutes=10)
    client.run_once()
    assert cloud.child[rec.id].status == "withheld"
    assert cloud.json_object("control/config.json") != before


def test_new_command_for_purged_reply_is_dropped(client, cloud, store):
    cloud.offline = True
    rec = save_child_take(store)
    client.run_once()
    store.recordings.purge(rec.id, confirm=True)
    cloud.offline = False
    rep = client.run_once()
    assert f"control/child_user/{rec.id}.json" not in cloud.puts()
    assert f"control/child_user/{rec.id}.json" in rep.dropped_withheld


def test_marks_published_replies(client, cloud, store):
    rec = save_child_take(store)
    client.run_once()
    cloud.publish(rec.id, "2026-11-25T16:00:00.000Z")
    rep = client.run_once()
    assert rep.published == [rec.id]
    assert store.recordings.get(rec.id).published_at == datetime(2026, 11, 25, 16, tzinfo=timezone.utc)
    assert client.run_once().published == []


# -- grandma ----------------------------------------------------------------------------


def test_imports_grandma_messages_into_the_live_slot(make_client, cloud, store):
    calls = []
    client = make_client(normalizer=fake_normalizer(calls))
    cloud.add_caller("RE1", b"one", "2026-11-24T12:00:00.000Z", 5.0)
    cloud.add_caller("RE2", b"two", "2026-11-25T12:00:00.000Z", 7.5)
    rep = client.run_once()
    assert rep.imported == ["RE1", "RE2"]
    assert len(calls) == 2
    live = store.recordings.live(Slot.ALLOWED_CALLERS)
    assert live.id == "RE2"
    assert live.media == "recordings/allowed_callers/2026/11/25/RE2.wav"
    assert live.created_at == datetime(2026, 11, 25, 12, tzinfo=timezone.utc)
    assert live.duration_s == 7.5
    assert live.meta["source"] == "cloud"
    assert store.media_path(live.media).read_bytes() == b"NORM:two"
    assert store.recordings.get("RE1").status is RecStatus.SUPERSEDED
    assert live.heard_at is None
    # second pass: nothing new, asks from two hours before the watermark
    assert client.run_once().imported == []
    last = [r for r in cloud.requests if r.path == "/api/allowed_callers/messages"][-1]
    assert last.query["since"] == "2026-11-25T10:00:00.000Z"
    ev = store.events.query(types=["recording"])
    assert [(e.payload["rec_id"], e.payload["source"], e.media) for e in ev] == [
        ("RE1", "cloud", "recordings/allowed_callers/2026/11/24/RE1.wav"),
        ("RE2", "cloud", "recordings/allowed_callers/2026/11/25/RE2.wav"),
    ]


def test_new_grandma_message_supersedes_the_heard_one(client, cloud, store):
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z")
    client.run_once()
    store.recordings.mark_heard("RE1")
    cloud.add_caller("RE2", b"two", "2026-11-25T13:00:00.000Z")
    client.run_once()
    live = store.recordings.live(Slot.ALLOWED_CALLERS)
    assert live.id == "RE2" and live.heard_at is None


def test_each_caller_keeps_a_live_message(client, cloud, store):
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z", caller_id="c1")
    cloud.add_caller("RE2", b"two", "2026-11-25T13:00:00.000Z", caller_id="c2")
    cloud.add_caller("RE3", b"three", "2026-11-25T14:00:00.000Z", caller_id="c1")
    client.run_once()
    recs = [store.recordings.get(i) for i in ("RE1", "RE2", "RE3")]
    assert [(r.caller_id, r.live) for r in recs] == [("c1", False), ("c2", True), ("c1", True)]


def test_caller_paging(make_client, cloud, store):
    for i in range(5):
        cloud.add_caller(f"RE{i}", b"x", f"2026-11-25T1{i}:00:00.000Z")
    rep = make_client(caller_page=2).run_once()
    assert rep.imported == [f"RE{i}" for i in range(5)]


def downloads(cloud):
    return [r.path.rsplit("/", 1)[1] for r in cloud.requests
            if r.method == "GET" and r.path.startswith("/api/objects/")]


def test_message_that_started_first_but_arrives_last_is_imported(client, cloud, store):
    """Ann talks for 100 s; Bob starts later, talks for 5 s and is imported first."""
    cloud.add_caller("BOB", b"bob", "2026-11-25T12:01:00.000Z", caller_id="bob")
    assert client.run_once().imported == ["BOB"]
    cloud.add_caller("ANN", b"ann", "2026-11-25T12:00:00.000Z", caller_id="ann")
    assert client.run_once().imported == ["ANN"]
    assert store.recordings.get("ANN").live and store.recordings.get("BOB").live
    # The watermark did not move back, and nothing is fetched twice.
    assert client.state.caller_since == "2026-11-25T12:01:00.000Z"
    assert client.run_once().imported == []
    assert downloads(cloud) == ["BOB.wav", "ANN.wav"]


def test_message_late_after_worker_retries_does_not_replace_a_newer_one(client, cloud, store):
    cloud.add_caller("NEW", b"new", "2026-11-25T13:10:00.000Z", caller_id="ann")
    client.run_once()
    cloud.add_caller("OLD", b"old", "2026-11-25T12:00:00.000Z", caller_id="ann")
    assert client.run_once().imported == ["OLD"]
    assert store.recordings.get("OLD").status is RecStatus.SUPERSEDED
    assert store.recordings.live(Slot.ALLOWED_CALLERS).id == "NEW"


def test_withheld_message_inside_the_overlap_stays_withheld(client, cloud, store):
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z", caller_id="ann")
    cloud.add_caller("RE2", b"two", "2026-11-25T12:30:00.000Z", caller_id="bob")
    client.run_once()
    store.recordings.withhold("RE1")
    client.state.caller_imported.clear()  # forgotten: the store still knows it
    rep = client.run_once()
    assert rep.ok and rep.imported == []
    assert store.recordings.get("RE1").status is RecStatus.WITHHELD
    assert downloads(cloud) == ["RE1.wav", "RE2.wav"]


def test_pages_of_imported_messages_do_not_stall_the_paging(make_client, cloud, store):
    client = make_client(caller_page=2)
    for i in range(7):
        cloud.add_caller(f"RE{i}", b"x", f"2026-11-25T12:0{i}:00.000Z")
    client.run_once()
    cloud.add_caller("NEXT", b"x", "2026-11-25T12:08:00.000Z")
    assert client.run_once().imported == ["NEXT"]
    assert client.state.caller_since == "2026-11-25T12:08:00.000Z"


def test_caller_download_failure_keeps_watermark(client, cloud, store):
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z")
    cloud.add_caller("RE2", b"two", "2026-11-25T13:00:00.000Z")
    del cloud.objects["recordings/allowed_callers/2026/11/25/RE2.wav"]
    rep = client.run_once()
    assert rep.imported == ["RE1"] and not rep.ok
    assert load_state(store.data_dir / STATE_FILE).caller_since == "2026-11-25T12:00:00.000Z"
    cloud.objects["recordings/allowed_callers/2026/11/25/RE2.wav"] = (b"two", "audio/wav")
    assert client.run_once().imported == ["RE2"]


def test_rejects_grandma_keys_outside_the_grandma_prefix(client, cloud, store):
    cloud.add_caller("RE1", b"x", "2026-11-25T12:00:00.000Z", key="prints/evil.wav")
    rep = client.run_once()
    assert rep.imported == [] and not rep.ok
    assert rep.errors[0].startswith("callers: caller message RE1: unexpected key")
    assert store.recordings.live(Slot.ALLOWED_CALLERS) is None


def test_normalizer_failure_keeps_original_audio(make_client, cloud, store):
    def broken(src, dst):
        raise RuntimeError("ffmpeg exploded")

    cloud.add_caller("RE1", b"raw", "2026-11-25T12:00:00.000Z")
    rep = make_client(normalizer=broken).run_once()
    assert rep.imported == ["RE1"]
    assert store.media_path(store.recordings.get("RE1").media).read_bytes() == b"raw"


def test_no_normalizer_stores_raw(make_client, cloud, store):
    cloud.add_caller("RE1", b"raw", "2026-11-25T12:00:00.000Z")
    make_client(normalizer=None).run_once()
    assert store.media_path(store.recordings.get("RE1").media).read_bytes() == b"raw"


def test_caller_messages_already_in_the_store_are_skipped(client, cloud, store):
    cloud.add_caller("RE1", b"x", "2026-11-25T12:00:00.000Z")
    client.run_once()
    (store.data_dir / STATE_FILE).unlink()  # lost state: re-lists everything
    c2 = SyncClient(store, cloud.base_url, TOKEN, transport=cloud, normalizer=None)
    assert c2.run_once().imported == []


def test_purged_grandma_message_never_comes_back(client, cloud, store):
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z")
    cloud.add_caller("RE2", b"two", "2026-11-25T13:00:00.000Z")
    assert client.run_once().imported == ["RE1", "RE2"]
    store.recordings.purge("RE2", confirm=True)
    rep = client.run_once()
    assert rep.imported == [] and rep.ok
    assert store.recordings.find("RE2") is None
    assert store.recordings.live(Slot.ALLOWED_CALLERS) is None


def test_purged_grandma_messages_stay_gone_after_state_loss(client, cloud, store):
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z")
    cloud.add_caller("RE2", b"two", "2026-11-25T13:00:00.000Z")
    client.run_once()
    store.recordings.purge("RE1", confirm=True)
    store.recordings.purge("RE2", confirm=True)
    (store.data_dir / STATE_FILE).write_text("{corrupt")
    c2 = SyncClient(store, cloud.base_url, TOKEN, transport=cloud, normalizer=None)
    assert c2.run_once().imported == []
    assert store.recordings.find("RE1") is None and store.recordings.find("RE2") is None
    cloud.add_caller("RE3", b"three", "2026-11-25T14:00:00.000Z")
    assert c2.run_once().imported == ["RE3"]


def test_permanently_missing_grandma_message_is_skipped_after_retries(client, cloud, store):
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z")
    cloud.add_caller("RE2", b"two", "2026-11-25T13:00:00.000Z")
    cloud.add_caller("RE3", b"three", "2026-11-25T14:00:00.000Z")
    del cloud.objects["recordings/allowed_callers/2026/11/25/RE2.wav"]  # 404 forever
    assert client.run_once().imported == ["RE1"]
    assert client.run_once().imported == []
    rep = client.run_once()  # third try: give up on RE2, carry on
    assert rep.caller_skipped == ["RE2"] and rep.imported == ["RE3"]
    assert any("skipped RE2" in e for e in rep.errors)
    assert store.recordings.live(Slot.ALLOWED_CALLERS).id == "RE3"
    rep = client.run_once()
    assert rep.ok and rep.imported == [] and rep.caller_skipped == []
    st = load_state(store.data_dir / STATE_FILE)
    assert st.caller_skipped == ["RE2"] and st.caller_failures == {}
    cloud.add_caller("RE4", b"four", "2026-11-25T15:00:00.000Z")
    assert client.run_once().imported == ["RE4"]


def test_bad_grandma_key_is_skipped_after_retries(client, cloud, store):
    cloud.add_caller("RE1", b"x", "2026-11-25T12:00:00.000Z", key="prints/evil.wav")
    cloud.add_caller("RE2", b"ok", "2026-11-25T13:00:00.000Z")
    client.run_once()
    client.run_once()
    rep = client.run_once()
    assert rep.caller_skipped == ["RE1"] and rep.imported == ["RE2"]


def test_empty_grandma_download_is_skipped_after_retries(client, cloud, store):
    cloud.add_caller("RE1", b"", "2026-11-25T12:00:00.000Z")
    cloud.add_caller("RE2", b"ok", "2026-11-25T13:00:00.000Z")
    reps = [client.run_once() for _ in range(3)]
    assert reps[-1].caller_skipped == ["RE1"] and reps[-1].imported == ["RE2"]


def test_caller_server_errors_are_retried_forever(client, cloud, store):
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z")
    real = client.api.get_object

    def flaky(key):
        raise CloudError("503", status=503)

    client.api.get_object = flaky
    for _ in range(10):
        rep = client.run_once()
        assert rep.caller_skipped == [] and rep.imported == []
    client.api.get_object = real
    assert client.run_once().imported == ["RE1"]


def test_imported_message_keeps_who_called(client, cloud, store):
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z")  # a worker without the fields
    cloud.add_caller("RE2", b"two", "2026-11-25T13:00:00.000Z", caller_id="c1",
                     caller="+15551234567", caller_name="Aunt Jo")
    assert client.run_once().imported == ["RE1", "RE2"]

    def who(rec_id):
        meta = store.recordings.get(rec_id).meta
        return meta["caller_id"], meta["caller"], meta["caller_name"]

    assert who("RE1") == (None, None, None)
    assert who("RE2") == ("c1", "+15551234567", "Aunt Jo")


# -- rejected calls -------------------------------------------------------------------------


def rejected_ids(store):
    return [e.payload["call_id"] for e in store.events.query(EventType.PHONE_REJECTED, limit=None)]


def test_rejected_calls_become_one_event_each(client, cloud, store):
    cloud.add_rejected("CA1", "+15557654321", "2026-11-25T12:00:00.000Z")
    cloud.add_rejected("CA2", None, "2026-11-25T13:00:00.000Z")
    cloud.add_rejected("CA2", None, "2026-11-25T13:00:00.000Z")
    assert client.run_once().ok
    cloud.add_rejected("CA3", "+15557654321", "2026-11-25T13:00:00.000Z")  # same moment, seen later
    client.run_once()
    client.run_once()
    evs = store.events.query(EventType.PHONE_REJECTED)
    assert [e.payload for e in evs] == [
        {"call_id": "CA1", "caller": "+15557654321", "called_at": "2026-11-25T12:00:00.000Z"},
        {"call_id": "CA2", "caller": None, "called_at": "2026-11-25T13:00:00.000Z"},
        {"call_id": "CA3", "caller": "+15557654321", "called_at": "2026-11-25T13:00:00.000Z"}]
    assert evs[0].ts == datetime(2026, 11, 25, 12, tzinfo=timezone.utc)
    asked = [r.query.get("since") for r in cloud.requests if r.path == "/api/phone/rejected"]
    assert asked == [None, "2026-11-25T13:00:00.000Z", "2026-11-25T13:00:00.000Z"]


def test_rejected_calls_are_not_repeated_after_state_loss(client, cloud, store, make_client):
    cloud.add_rejected("CA1", None, "2026-11-25T12:00:00.000Z")
    client.run_once()
    (store.data_dir / STATE_FILE).unlink()
    make_client().run_once()
    assert rejected_ids(store) == ["CA1"]


def test_long_list_of_rejected_calls_is_spread_over_passes(client, cloud, store):
    start = datetime(2026, 11, 20, 15, tzinfo=timezone.utc)
    ids = [f"CA{i:03d}" for i in range(300)]
    for i, call_id in enumerate(ids):
        cloud.add_rejected(call_id, None, start + timedelta(minutes=20 * i))
    client.run_once()
    first = rejected_ids(store)
    assert 0 < len(first) < 300 and first == ids[:len(first)]
    client.run_once()
    assert rejected_ids(store) == ids


def test_redialing_does_not_fill_the_event_log(client, cloud, store, clock):
    start = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)
    for i in range(REJECTED_PER_DAY + 50):
        cloud.add_rejected(f"CA{i:03d}", "+15557654321", start + timedelta(seconds=i))
    cloud.add_rejected("NEXTDAY", None, "2026-11-25T15:00:00.000Z")
    for _ in range(4):
        assert client.run_once().ok
    assert store.events.count(EventType.PHONE_REJECTED) == REJECTED_PER_DAY + 1
    assert rejected_ids(store)[-1] == "NEXTDAY"


def test_worker_without_rejected_calls_is_fine(client, cloud, store):
    cloud.rejected = None  # 404
    assert client.run_once().ok
    assert rejected_ids(store) == []


def test_rejected_calls_error_is_reported(client, cloud, store, monkeypatch):
    def down(since, limit):
        raise CloudError("503", status=503)

    monkeypatch.setattr(client.api, "rejected_calls", down)
    rep = client.run_once()
    assert not rep.ok and rep.errors == ["rejected: 503"]


# -- robustness / status ------------------------------------------------------------------


def test_corrupt_state_file_starts_fresh(store, cloud):
    (store.data_dir / STATE_FILE).write_text("{nope")
    c = SyncClient(store, cloud.base_url, TOKEN, transport=cloud, normalizer=None)
    assert c.run_once().ok


def test_status_for_dashboard(client, cloud, store, clock):
    client.run_once()
    st = load_status(store.data_dir)
    assert st.online is True and st.last_ok_at == "2026-11-25T15:00:00.000Z" and st.last_error is None
    cloud.offline = True
    store.outbox.enqueue("content/index/a.json", record={"a": 1})
    clock.advance(minutes=1)
    client.run_once()
    st = load_status(store.data_dir)
    assert st.online is False and st.last_ok_at == "2026-11-25T15:00:00.000Z"
    assert "unreachable" in st.last_error


def test_unexpected_exception_in_a_step_is_contained(client, cloud, store, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db on fire")

    monkeypatch.setattr(store.recordings, "live", boom)
    rep = client.run_once()
    assert not rep.ok and any("announce" in e for e in rep.errors)
    assert CONFIG_KEY in cloud.objects  # other steps still ran


def test_token_never_in_repr_or_status(client, cloud, store):
    cloud.offline = True
    client.run_once()
    assert TOKEN not in repr(client) and TOKEN not in repr(client.api)
    assert TOKEN not in (store.data_dir / STATE_FILE).read_text()


def test_requires_url_and_token(store, cloud):
    with pytest.raises(ValueError):
        SyncClient(store, "", TOKEN, transport=cloud)
    with pytest.raises(ValueError):
        SyncClient(store, cloud.base_url, "", transport=cloud)


# -- loop ----------------------------------------------------------------------------------


def test_run_loop_backs_off_while_offline(client, cloud):
    cloud.offline = True
    waits = []
    client.run(interval_s=30, max_backoff_s=200, max_passes=5, wait=waits.append)
    assert waits == [60, 120, 200, 200]


def test_run_loop_survives_thousands_of_failed_passes(client, cloud, monkeypatch):
    from zozobox.sync.client import SyncReport

    monkeypatch.setattr(client, "run_once", lambda: SyncReport(online=False))
    waits = []
    client.run(interval_s=30, max_backoff_s=600, max_passes=1100, wait=waits.append)
    assert len(waits) == 1099 and waits[-1] == 600 and max(waits) == 600


def test_run_loop_normal_interval_and_stop(client, cloud):
    stop = threading.Event()
    waits = []

    def wait(s):
        waits.append(s)
        if len(waits) == 3:
            stop.set()

    client.run(stop, interval_s=30, wait=wait)
    assert waits == [30, 30, 30]


def test_run_loop_recovers_after_outage(client, cloud):
    waits = []

    def wait(s):
        waits.append(s)
        cloud.offline = len(waits) < 2

    cloud.offline = True
    client.run(interval_s=10, max_passes=4, wait=wait)
    assert waits == [20, 40, 10]


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="needs ffmpeg")
def test_real_ffmpeg_normalization_of_a_twilio_style_wav(make_client, cloud, store):
    import io
    import math
    import struct
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:  # 8 kHz mono, like Twilio recordings
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i / 8000 * 2 * math.pi * 440)))
                               for i in range(8000)))
    cloud.add_caller("RE1", buf.getvalue(), "2026-11-25T12:00:00.000Z", 1.0)
    rep = make_client(normalizer="auto").run_once()
    assert rep.imported == ["RE1"]
    with wave.open(str(store.media_path(store.recordings.get("RE1").media))) as w:
        assert w.getframerate() == 48000 and w.getnchannels() == 1


@pytest.mark.parametrize("withdraw", [False, True])
def test_replaced_offline_announcement_is_never_sent(client, cloud, store, clock, withdraw):
    client.run_once()
    cloud.offline = True
    old = save_child_take(store, "old")
    assert client.run_once().announced == [old.id]
    clock.advance(minutes=2)
    new = save_child_take(store, "new")
    if withdraw:
        store.recordings.withhold(new.id)
        enqueue_withhold(store, new.id)
    clock.advance(hours=2)
    cloud.offline = False
    for _ in range(2):
        assert client.run_once().ok
    assert old.id not in cloud.child
    assert cloud.child[new.id].status == ("withheld" if withdraw else "pending")
    assert old.media in cloud.objects  # keep the archive
    assert store.outbox.stats().pending == 0


def test_already_published_history_survives_replacement(client, cloud, store, clock):
    old = save_child_take(store, "old")
    client.run_once()
    cloud.publish(old.id, clock().isoformat())
    clock.advance(minutes=2)
    save_child_take(store, "new")
    client.run_once()
    assert cloud.child[old.id].status == "published"


def test_unconfirmed_withhold_stays_queued(client, cloud, store, monkeypatch):
    client.run_once()
    rec = save_child_take(store)
    client.run_once()
    store.recordings.withhold(rec.id)
    enqueue_withhold(store, rec.id)
    with monkeypatch.context() as m:
        m.setattr(client.api, "put_json", lambda key, record: {"ok": True})
        rep = client.run_once()
        assert rep.failed and store.outbox.stats().pending == 1
        assert any("withhold" in e for e in rep.errors)  # visible on the Sync card
    assert client.run_once().ok
    assert cloud.child[rec.id].status == "withheld"
    assert store.outbox.stats().pending == 0


def test_unapplied_new_command_stays_queued(client, cloud, store, clock, monkeypatch):
    """A worker from before the rename stores control/child_user/ without applying it."""
    client.run_once()

    def old_worker(key, record):
        return {"ok": True, "key": key, "applied": False}

    rec = save_child_take(store)
    with monkeypatch.context() as m:
        m.setattr(client.api, "put_json", old_worker)
        assert client.run_once().failed == 1
    [item] = store.outbox.pending()
    assert item.remote_key == f"control/child_user/{rec.id}.json" and item.attempts == 1
    client.run_once()
    assert rec.id not in cloud.child  # normal backoff, unlike a withhold
    clock.advance(seconds=31)
    assert client.run_once().uploaded == 1
    assert cloud.child[rec.id].status == "pending"
    assert store.outbox.stats().pending == 0


@pytest.mark.parametrize("result", ["registered", "superseded", "exists", "withheld"])
def test_every_worker_answer_to_a_new_command_finishes_it(client, store, monkeypatch, result):
    client.run_once()
    save_child_take(store)
    monkeypatch.setattr(client.api, "put_json", lambda key, record: {
        "ok": True, "key": key, "applied": True, "result": result})
    assert client.run_once().failed == 0
    assert store.outbox.stats().pending == 0


# -- what a box wrote before the rename ----------------------------------------------

def test_old_sync_state_is_kept(make_client, cloud, store):
    (store.data_dir / STATE_FILE).write_text(json.dumps({
        "grandma_since": "2026-11-25T12:00:00.000Z",
        "grandma_imported": ["RE1"],
        "grandma_skipped": ["RE0"],
        "grandma_failures": {"RE9": 2},
    }))
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z")
    client = make_client()
    assert client.state.caller_since == "2026-11-25T12:00:00.000Z"
    assert client.state.caller_imported == ["RE1"]
    assert client.state.caller_skipped == ["RE0"]
    assert client.state.caller_failures == {"RE9": 2}
    rep = client.run_once()
    assert rep.ok and rep.imported == []
    asked = [r for r in cloud.requests if r.path == "/api/allowed_callers/messages"]
    assert asked[0].query["since"] == "2026-11-25T10:00:00.000Z"
    saved = (store.data_dir / STATE_FILE).read_text()
    assert "caller_since" in saved and "grandma" not in saved


def test_new_sync_state_keys_win_over_old(store):
    path = store.data_dir / STATE_FILE
    path.write_text(json.dumps({"grandma_since": "old", "caller_since": "new",
                                "grandma_imported": ["RE1"], "caller_imported": []}))
    state = load_state(path)
    assert state.caller_since == "new" and state.caller_imported == []


def test_imports_old_and_new_keys(client, cloud):
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z",
                     key="recordings/grandma/2026/11/25/RE1.wav")
    cloud.add_caller("RE2", b"two", "2026-11-25T13:00:00.000Z",
                     key="recordings/allowed_callers/2026/11/25/RE2.wav")
    assert client.run_once().imported == ["RE1", "RE2"]


def test_queued_new_command_is_dropped_once_withheld(client, cloud, store):
    rec = save_child_take(store)
    key = f"control/child_user/{rec.id}.json"
    store.outbox.enqueue(key, record={"action": "new", "rec_id": rec.id, "media_key": rec.media,
                                      "recorded_at": rec.created_at.isoformat(), "duration_s": 4.0})
    store.recordings.withhold(rec.id)
    rep = client.run_once()
    assert rep.ok
    assert key not in cloud.puts()
    assert key in rep.dropped_withheld
    assert store.outbox.stats().pending == 0


def test_import_holds_messages_by_the_rule(client, cloud, store):
    store.settings.phone_line = dump_phone_line(PhoneLine((
        Caller("c1", "Aunt Jo", "+15551234567", hold=True),
        Caller("c2", "Ben", "+15551234568")), None))
    cloud.add_caller("RE1", b"one", "2026-11-25T12:00:00.000Z", caller_id="c1")
    cloud.add_caller("RE2", b"two", "2026-11-25T13:00:00.000Z", caller_id="c2")
    client.run_once()
    assert store.recordings.get("RE1").status is RecStatus.HELD
    assert store.recordings.get("RE2").live
    assert store.events.query(types=["recording"])[0].payload["live"] is False
    store.recordings.approve("RE1")
    assert client.run_once().imported == []
    assert store.recordings.get("RE1").live
    assert len(store.recordings.history()) == 2
    assert len(store.events.query(types=["recording"])) == 2


def test_messages_from_a_private_link_are_imported_and_held_by_the_rule(client, cloud, store):
    store.settings.phone_line = PhoneLine((
        Caller("c1", "Nana", "", link=LINK), Caller("c2", "Ben", "", hold=True)), None)
    free, waits = "web_" + "1" * 32, "web_" + "2" * 32
    cloud.add_caller(free, b"one", "2026-11-25T12:00:00.000Z", caller_id="c1", caller=None,
                     caller_name="Nana")
    cloud.add_caller(waits, b"two", "2026-11-25T13:00:00.000Z", caller_id="c2", caller=None,
                     caller_name="Ben")
    assert client.run_once().imported == [free, waits]
    assert store.recordings.get(free).live
    assert store.recordings.get(waits).status is RecStatus.HELD


def test_held_child_message_is_announced_only_once_approved(client, cloud, store, clock):
    rec = save_child_take(store, held=True)
    for i in range(25):
        clock.advance(minutes=1)
        save_child_take(store, f"later{i}", held=True)
    assert client.run_once().announced == []
    assert cloud.puts("control/") == [CONFIG_KEY]
    assert rec.media in cloud.puts()
    assert not load_state(store.data_dir / STATE_FILE).is_announced(rec.id)

    store.recordings.approve(rec.id)
    assert client.run_once().announced == [rec.id]
    cmd = cloud.json_object(f"control/child_user/{rec.id}.json")
    assert cmd["action"] == "new" and cmd["approved"] is True
    assert client.run_once().announced == []


def test_approving_a_held_child_message_cancels_the_older_pending_one(client, cloud, store, clock):
    old = save_child_take(store, "old")
    client.run_once()
    assert cloud.child[old.id].status == "pending"
    clock.advance(minutes=5)
    new = save_child_take(store, held=True)
    client.run_once()
    store.recordings.approve(new.id)
    assert client.run_once().announced == [new.id]
    assert cloud.json_object(f"control/child_user/{new.id}.json")["approved"] is True
    client.run_once()
    cloud.publish(old.id, clock().isoformat())
    assert cloud.child[old.id].status == "withheld"
    assert cloud.child[new.id].status == "pending"


@pytest.mark.parametrize("purge", [False, True])
def test_approved_message_waits_until_a_newer_one_is_withheld(client, cloud, store, clock, purge):
    old = save_child_take(store, held=True)
    clock.advance(minutes=5)
    newer = save_child_take(store, "newer")
    client.run_once()
    store.recordings.withhold(newer.id)
    enqueue_withhold(store, newer.id)
    if purge:
        store.recordings.purge(newer.id, confirm=True)
    store.recordings.approve(old.id)
    cloud.fail_next(500)
    client.run_once()
    assert old.id not in cloud.child and cloud.child[newer.id].status == "pending"
    clock.advance(hours=1)
    client.run_once()
    assert cloud.child[newer.id].status == "withheld"
    assert cloud.child[old.id].status == "pending"


def test_unheld_child_message_carries_no_approved_key(client, cloud, store):
    rec = save_child_take(store)
    client.run_once()
    assert "approved" not in cloud.json_object(f"control/child_user/{rec.id}.json")


def test_held_child_message_that_was_withheld_is_never_announced(client, cloud, store):
    rec = save_child_take(store, held=True)
    client.run_once()
    store.recordings.withhold(rec.id)
    assert client.run_once().announced == []
    assert f"control/child_user/{rec.id}.json" not in cloud.puts()
