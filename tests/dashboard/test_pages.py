import html
import io
import json
import logging
import re
import shutil
import subprocess
import sys
from dataclasses import replace
from datetime import timedelta
from functools import partial
from hashlib import sha256
from types import SimpleNamespace

import pytest

from dash_helpers import Client, png_bytes
from markupsafe import escape

from zozobox.content import ClaudeError
from zozobox.dashboard import create_app
from zozobox.dashboard.queries import describe_messages, sync_info, withhold_status
from zozobox.dashboard.templates import CSS, JS
from zozobox.phone_line import Caller, PhoneLine, effective
from zozobox.store import PRINT_ROTATION, RECORD_MESSAGE, Kind, RecStatus, RequestStatus, Slot
from zozobox.store.settings import HOLD_KINDS, ComfortThing
from zozobox.sync.client import child_withhold_key


@pytest.fixture
def items(dash):
    return dash.populate()


def test_home_with_populated_store(dash, client, items):
    r = client.get("/")
    assert r.status_code == 200
    t = r.text
    assert "Tue Mar 10" in t
    assert "Sunny and cold" in t  # today's weather
    assert "$2.00 of $30.00" in t  # month-to-date spend, last month excluded
    assert "anthropic $1.25" in t
    assert "too scary" in t  # safety failure
    assert "in review" in t and "1 h left" in t
    assert "not heard yet" in t  # grandma unheard
    assert "waiting" in t and "Media" in t and "Free" in t
    assert "2 item(s) waiting" in t  # story + coloring; the safety-failed one is excluded


def today_rows(client) -> dict[str, str]:
    """The home page's text for each thing the box prints or says today."""
    parts = client.get("/").text.split('<div class="today">')[1:]
    return dict(zip((*PRINT_ROTATION, "story"), parts, strict=True))


def test_home_previews_what_prints_and_is_said(dash, client, items):
    rows = today_rows(client)
    assert "Letter: B" in rows["letter"] and "printed today" in rows["letter"]
    assert "Today&#39;s letter is B! B says buh!" in rows["letter"]
    assert "Can you say bear?" in rows["letter"]
    assert f'src="/card/{items["letter"].id}.png"' in rows["letter"]
    assert "not printed yet" in rows["weather"]
    assert "Nothing is ready, so the box skips this card" in rows["coloring"]
    assert "1 waiting for approval" in rows["coloring"]
    assert "How are you feeling today?" in rows["mood"]
    assert "Your story is still being made" in rows["story"]


def test_home_previews_approved_story_and_coloring(dash, client, items):
    s = dash.store
    for k in ("story", "coloring"):
        s.content.approve(items[k].id)
    s.write_media(items["coloring"].media["art"], png_bytes((400, 400)))
    rows = today_rows(client)
    assert "Once upon a time a bear shared." in rows["story"] and "heard today" in rows["story"]
    assert items["story"].media["chunk_0"] in rows["story"]
    assert "A happy whale" in rows["coloring"] and "not printed yet" in rows["coloring"]
    for k in ("story", "letter", "weather", "coloring"):
        assert not s.content.find(items[k].id).served


def test_home_marks_what_the_next_press_plays(dash, client):
    assert "next press" in today_rows(client)["mood"]
    dash.store.content.add(Kind.WEATHER, meta={"summary": "Sunny", "sentence": "It is sunny!"},
                           safety="passed", approval="auto", for_date=dash.store.box_day())
    rows = today_rows(client)
    assert "next press" in rows["weather"] and "next press" not in rows["mood"]
    assert "Says: “It is sunny!”" in rows["weather"]


def test_card_picture_is_the_card_that_prints(dash, client, items):
    from zozobox.printer import render_letter_card

    r = client.get(f"/card/{items['letter'].id}.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    want = io.BytesIO()
    render_letter_card("B", ["ball", "bear"], [None, None]).save(want, "PNG")
    assert r.content == want.getvalue()


def test_card_picture_refuses_what_has_no_card(dash, client, items):
    assert client.get(f"/card/{items['story'].id}.png").status_code == 404
    assert client.get("/card/nope.png").status_code == 404
    dash.store.media_path(items["coloring"].media["art"]).unlink()
    assert client.get(f"/card/{items['coloring'].id}.png").status_code == 404
    assert dash.client().get(f"/card/{items['letter'].id}.png").status_code == 303


def test_home_plays_the_sounds_the_button_plays(dash, client):
    from zozobox.engine import StoreSoundboard

    s = dash.store
    assert "No sounds yet" in client.get("/").text
    folder = s.data_dir / "soundboard" / "imported"
    folder.mkdir(parents=True)
    for n in ("cow", "duck", "row_boat"):
        (folder / f"{n}.wav").write_bytes(b"RIFF" + n.encode())
    for key, approval in (("animal_cow", "approved"), ("animal_duck", "pending")):
        s.content.add(Kind.PHRASE, meta={"key": key}, safety="passed", approval=approval,
                      media={"audio": f"phrases/{key}.wav"})
        s.write_media(f"phrases/{key}.wav", b"RIFF")
    for key, approval in (("pig", "approved"), ("owl", "rejected")):
        s.content.add(Kind.SOUNDBOARD, meta={"key": key}, safety="passed", approval=approval,
                      media={"audio": f"soundboard/{key}-1a2b3c4d.wav"})
        s.write_media(f"soundboard/{key}-1a2b3c4d.wav", b"RIFF")
    t = client.get("/").text
    urls = dict(re.findall(r'src="(/sound/[^"]+)" aria-label="([^"]+)"', t))
    assert list(urls.values()) == ["Cow", "That&#39;s a cow!", "Duck", "Pig", "Row boat"]
    assert len(StoreSoundboard(s, s.data_dir / "soundboard").clips()) == 4
    sounds = {name: client.get(url) for url, name in urls.items()}
    assert sounds["Row boat"].content == b"RIFFrow_boat"
    assert sounds["That&#39;s a cow!"].content == b"RIFF"
    assert all(r.headers["content-type"].startswith("audio/") for r in sounds.values())


def test_home_plays_same_named_clips_and_bundled_phrases(dash, client):
    root = dash.store.data_dir
    for rel in ("soundboard/a/cow.wav", "soundboard/b/cow.wav", "assets/phrases/animal_cow.wav"):
        (root / rel).parent.mkdir(parents=True)
        (root / rel).write_bytes(rel.encode())
    urls = re.findall(r'src="(/sound/[^"]+)"', client.get("/").text)
    assert [client.get(u).content for u in urls] == [
        b"soundboard/a/cow.wav", b"assets/phrases/animal_cow.wav",
        b"soundboard/b/cow.wav", b"assets/phrases/animal_cow.wav"]


def test_home_lists_sounds_when_the_phrase_folder_cannot_be_read(dash, client):
    root = dash.store.data_dir
    (root / "soundboard").mkdir()
    (root / "soundboard" / "cow.wav").write_bytes(b"RIFF")
    phrases = root / "assets" / "phrases"
    phrases.mkdir(parents=True)
    phrases.chmod(0)
    try:
        urls = re.findall(r'src="(/sound/[^"]+)"', client.get("/").text)
        assert [client.get(u).status_code for u in urls] == [200]
    finally:
        phrases.chmod(0o755)


def test_home_survives_a_file_name_that_is_not_utf8(client, monkeypatch):
    from pathlib import Path

    from zozobox.engine import StoreSoundboard

    monkeypatch.setattr(StoreSoundboard, "clips", lambda self: [Path("caf\udce9.wav")])
    r = client.get("/")
    assert r.status_code == 200 and "Caf\ufffd" in r.text


def test_sound_refuses_what_the_button_does_not_play(dash, client):
    from zozobox.dashboard.queries import sound_id

    s = dash.store
    (s.data_dir / "soundboard" / "starter").mkdir(parents=True)
    (s.data_dir / "soundboard" / "starter" / "old.wav").write_bytes(b"RIFF")
    (s.data_dir / "soundboard" / "cow.wav").write_bytes(b"RIFF")
    old = sound_id(s.data_dir / "soundboard" / "starter" / "old.wav")
    for path in (old, "cow.wav", "zozobox.db", "..%2Fzozobox.db"):
        assert client.get(f"/sound/{path}").status_code == 404
    cow = sound_id(s.data_dir / "soundboard" / "cow.wav")
    assert client.get(f"/sound/{cow}").status_code == 200
    assert dash.client().get(f"/sound/{cow}").status_code == 303


def set_phone_number(dash, number):
    _write_sync_status(dash, phone_number=number)


def set_message_page(dash, page, **ago):
    """As the sync client leaves it after its last good pass."""
    _write_sync_status(dash, message_page=page, last_run_at=dash.clock().isoformat(),
                       last_ok_at=(dash.clock() - timedelta(**ago)).isoformat())


@pytest.mark.parametrize("saved, shown", [
    (None, None), ("https://box.example.test/messages/", "https://box.example.test/messages/"), (5, None)])
def test_sync_info_has_the_message_page(dash, saved, shown):
    set_message_page(dash, saved)
    assert sync_info(dash.store).message_page == shown


@pytest.mark.parametrize("number, shown", [
    ("+15555550123", "(555) 555-0123"), ("+442079460000", "+442079460000")])
def test_number_to_call_on_home_and_settings(dash, client, number, shown):
    for page in ("/", "/settings"):
        assert "Number to call" not in client.get(page).text
    set_phone_number(dash, number)
    for page in ("/", "/settings"):
        assert f'<a href="tel:{number}">{shown}</a>' in client.get(page).text


def test_phone_card_prints_the_name_and_number(dash, client, items, monkeypatch):
    from zozobox import printer

    assert 'action="/phone-card"' not in client.get("/").text
    assert "not_found" in client.post("/phone-card").headers["location"]
    set_phone_number(dash, "+15555550123")
    dash.store.settings.child_name = "Ada"
    assert 'action="/phone-card"' in client.get("/").text
    drawn = []
    real = printer.render_phone_card
    monkeypatch.setattr(printer, "render_phone_card", lambda *a: drawn.append(a) or real(*a))
    before = dash.store.daily.snapshot(), len(dash.store.events.query("print"))
    r = client.post("/phone-card")
    assert r.status_code == 303 and "msg=reprinted" in r.headers["location"]
    assert drawn == [("Ada", "(555) 555-0123")] and dash.printer.count == 1
    assert (dash.store.daily.snapshot(), len(dash.store.events.query("print"))) == before


def test_phone_card_in_quiet_hours_and_with_a_broken_printer(dash, client, monkeypatch):
    set_phone_number(dash, "+15555550123")
    assert "print anyway" not in client.get("/").text
    dash.clock.set_local(2026, 3, 10, 21, 0)
    assert "print anyway" in client.get("/").text
    assert "print_quiet" in client.post("/phone-card").headers["location"]
    assert dash.printer.count == 0
    assert "reprinted" in client.post("/phone-card", {"force": "1"}).headers["location"]

    def boom(img):
        raise OSError("usb gone")

    monkeypatch.setattr(dash.printer, "print_image", boom)
    assert "print_failed" in client.post("/phone-card", {"force": "1"}).headers["location"]
    [err] = dash.store.events.query("error")
    assert err.payload["kind"] == "phone_card_failed"


def test_home_spend_cap_alert(dash, client, items):
    dash.store.settings.spend_cap_usd = 1.0
    assert "Monthly spend cap reached" in client.get("/").text


def test_home_contains_store_failures(dash, client, items, monkeypatch):
    def boom():
        raise RuntimeError("db gone")

    monkeypatch.setattr(dash.store.outbox, "stats", boom)
    monkeypatch.setattr(dash.store, "disk_usage", boom)
    r = client.get("/")
    assert r.status_code == 200
    assert "Unavailable." in r.text


def test_empty_store_pages_render(client):
    for p in ("/", "/approvals", "/recordings", "/archive", "/mood", "/stats", "/reprint",
              "/settings"):
        assert client.get(p).status_code == 200, p


# -- approvals --------------------------------------------------------------------------


def test_approvals_page_lists_pending(client, items):
    t = client.get("/approvals").text
    assert "The Kind Cloud" in t
    assert "Once upon a time a bear shared." in t
    assert '<audio controls' in t and items["story"].media["chunk_0"] in t
    assert '<img class="preview"' in t
    assert f"/approvals/{items['story'].id}/approve" in t


def test_approve_and_reject(dash, client, items):
    r = client.post(f"/approvals/{items['story'].id}/approve", page="/approvals")
    assert r.status_code == 303 and "msg=approved" in r.headers["location"]
    it = dash.store.content.get(items["story"].id)
    assert it.approval.value == "approved" and it.servable
    r = client.post(f"/approvals/{items['coloring'].id}/reject", page="/approvals")
    assert r.status_code == 303
    assert dash.store.content.get(items["coloring"].id).approval.value == "rejected"
    t = client.get("/approvals").text
    assert "The Kind Cloud" not in t and "A happy whale" not in t
    types = [e.type for e in dash.store.events.query(["dashboard_approve", "dashboard_reject"])]
    assert types == ["dashboard_approve", "dashboard_reject"]


def test_an_approved_sound_can_be_rejected_in_the_archive(dash, client, items):
    clip = dash.store.content.add("soundboard", meta={"key": "cow"}, safety="passed")
    dash.store.content.approve(clip.id)
    page, reject = f"/archive/item/{clip.id}", f"/approvals/{clip.id}/reject"
    assert reject in client.get(page).text
    assert client.post(reject, page=page).status_code == 303
    assert dash.store.content.get(clip.id).approval.value == "rejected"
    assert reject not in client.get(page).text
    approve = f"/approvals/{clip.id}/approve"
    assert approve in client.get(page).text
    client.post(approve, page=page)
    assert dash.store.content.get(clip.id).servable
    assert approve not in client.get(page).text
    assert "/reject" not in client.get(f"/archive/item/{items['story'].id}").text


def test_one_take_of_a_sound_is_in_use_and_the_parent_can_go_back(dash, client, items):
    content = dash.store.content

    def take(key="cow"):
        return content.add("soundboard", meta={"key": key}, safety="passed", approval="pending").id

    def press(action, item_id):
        page = f"/archive/item/{item_id}"
        assert f"/approvals/{item_id}/{action}" in client.get(page).text
        client.post(f"/approvals/{item_id}/{action}", page=page)

    def in_use():
        return {i.id for i in content.list("soundboard") if i.servable}

    duck, old = take("duck"), take()
    press("approve", duck)
    press("approve", old)
    new = take()
    assert in_use() == {duck, old}
    press("approve", new)
    assert in_use() == {duck, new}
    press("approve", old)
    assert in_use() == {duck, old}
    press("reject", old)
    assert in_use() == {duck}
    press("approve", new)
    assert in_use() == {duck, new}
    waiting = take()
    press("reject", new)
    press("approve", new)
    assert content.get(waiting) in content.pending_approval()


def test_cannot_approve_safety_failed(dash, client, items):
    assert "Scary one" not in client.get("/approvals").text
    r = client.post(f"/approvals/{items['failed'].id}/approve")
    assert r.status_code == 303 and "msg=error" in r.headers["location"]
    assert dash.store.content.get(items["failed"].id).approval.value == "pending"


def test_approve_unknown_and_bad_action(client):
    r = client.post("/approvals/nope/approve")
    assert r.status_code == 303 and "not_found" in r.headers["location"]
    assert client.post("/approvals/nope/delete").status_code == 404


# -- archive -------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["story", "letter", "weather", "coloring", "phrase", "prints",
                                  "recordings", "mood"])
def test_archive_tabs(client, items, kind):
    r = client.get(f"/archive?kind={kind}")
    assert r.status_code == 200


def test_archive_content_by_day(client, items):
    t = client.get("/archive?kind=story&day=2026-03-10").text
    assert "The Kind Cloud" in t
    t = client.get("/archive?kind=story&day=2026-03-01").text
    assert "The Kind Cloud" not in t and "Nothing here" in t
    assert client.get("/archive?kind=story&day=garbage").status_code == 200
    assert client.get("/archive?kind=bogus").status_code == 200


def test_archive_prints_and_recordings(client, items):
    t = client.get("/archive?kind=prints").text
    assert items["print"].media in t and f"/reprint/{items['print'].id}" in t
    t = client.get("/archive?kind=recordings").text
    assert items["child"].media in t and items["caller"].media in t
    t = client.get("/archive?kind=mood").text
    assert "I&#39;m happy!" in t and "pending" in t


def test_archive_item_detail(client, items):
    t = client.get(f"/archive/item/{items['failed'].id}").text
    assert "too scary" in t and "Type PURGE" in t
    assert client.get("/archive/item/nope").status_code == 404


def test_purge_requires_typed_confirmation(dash, client, items):
    sid = items["coloring"].id
    art = dash.store.media_path(items["coloring"].media["art"])
    for word in ("", "purge please", "yes"):
        r = client.post("/archive/purge", {"target": "content", "item_id": sid, "confirm": word})
        assert r.status_code == 303 and "purge_confirm" in r.headers["location"]
        assert dash.store.content.find(sid) is not None and art.exists()
    r = client.post("/archive/purge", {"target": "content", "item_id": sid, "confirm": "PURGE"})
    assert r.status_code == 303 and "purged" in r.headers["location"]
    assert dash.store.content.find(sid) is None and not art.exists()


def test_purge_recording(dash, client, items):
    gid = items["caller"].id
    r = client.post("/archive/purge", {"target": "recording", "item_id": gid, "confirm": "nope"})
    assert dash.store.recordings.find(gid) is not None
    r = client.post("/archive/purge", {"target": "recording", "item_id": gid, "confirm": "PURGE"})
    assert r.status_code == 303
    assert dash.store.recordings.find(gid) is None
    assert client.post("/archive/purge", {"target": "event", "item_id": "1",
                                          "confirm": "PURGE"}).status_code == 404


def test_archive_shows_what_a_phrase_says(dash, client):
    add = dash.store.content.add
    add("phrase", meta={"key": "message_from_0123456789", "text": "A message from <Ben>!"})
    add("phrase", meta={"key": "no_text_yet"})
    t = client.get("/archive?kind=phrase").text
    assert "A message from &lt;Ben&gt;!" in t and "message_from_" not in t
    assert "no_text_yet" in t


# -- recordings ---------------------------------------------------------------------------


def test_recordings_page_review_window(dash, client, items):
    t = client.get("/recordings").text
    assert "In review" in t and "1 h left" in t
    end = (items["child"].created_at + timedelta(seconds=3600)).isoformat()
    assert f'data-ends="{end}"' in t
    dash.clock.advance(minutes=45)
    assert "15 min left" in client.get("/recordings").text
    dash.clock.advance(minutes=14, seconds=30)
    assert "1 min left" in client.get("/recordings").text
    dash.clock.advance(minutes=1)
    t = client.get("/recordings").text
    assert "review window is over but the cloud hasn't reported publishing" in t
    dash.store.recordings.mark_published(items["child"].id)
    assert "Published to Grandma-La's line" in client.get("/recordings").text
    assert "published to Grandma" in client.get("/").text


def test_review_window_uses_review_delay(dash, client, items):
    dash.store.settings.review_delay_s = 7200
    assert "2 h left" in client.get("/recordings").text


def test_withhold_child_enqueues_control_record(dash, client, items):
    rid = items["child"].id
    r = client.post(f"/recordings/{rid}/withhold", page="/recordings")
    assert r.status_code == 303 and "withheld_child" in r.headers["location"]
    rec = dash.store.recordings.get(rid)
    assert rec.status is RecStatus.WITHHELD
    assert dash.store.recordings.live(Slot.CHILD_USER) is None
    ctl = [i for i in dash.store.outbox.pending() if i.remote_key.startswith("control/")]
    assert len(ctl) == 1
    assert ctl[0].remote_key == f"control/child_user/{rid}-withhold.json"
    assert ctl[0].record == {"action": "withhold", "rec_id": rid}
    assert ctl[0].content_type == "application/json" and not ctl[0].is_file
    assert dash.store.events.query("dashboard_withhold")[0].payload == {
        "rec_id": rid, "slot": "child_user"}
    t = client.get("/recordings").text
    assert "No live message from your child" in t and "withheld" in t


def test_withhold_after_review_window_still_sends_control(dash, client, items):
    dash.clock.advance(hours=3)
    rid = items["child"].id
    client.post(f"/recordings/{rid}/withhold")
    keys = [i.remote_key for i in dash.store.outbox.pending()]
    assert f"control/child_user/{rid}-withhold.json" in keys


def test_withhold_superseded_child_message(dash, client, items):
    old = items["child"]
    dash.clock.advance(minutes=5)
    rel = dash.media("recordings/child_user/2026/03/10/new.wav", b"RIFF")
    dash.store.recordings.put(Slot.CHILD_USER, rel)
    assert dash.store.recordings.get(old.id).status is RecStatus.SUPERSEDED
    client.post(f"/recordings/{old.id}/withhold")
    assert dash.store.recordings.get(old.id).status is RecStatus.WITHHELD
    assert any(i.remote_key == f"control/child_user/{old.id}-withhold.json"
               for i in dash.store.outbox.pending())


def test_withhold_caller_message_is_local_only(dash, client, items):
    gid = items["caller"].id
    before = {i.remote_key for i in dash.store.outbox.pending()}
    r = client.post(f"/recordings/{gid}/withhold")
    assert r.status_code == 303 and "withheld_caller" in r.headers["location"]
    assert dash.store.recordings.get(gid).status is RecStatus.WITHHELD
    assert dash.store.recordings.live(Slot.ALLOWED_CALLERS) is None
    after = {i.remote_key for i in dash.store.outbox.pending()}
    assert after == before


def test_withhold_unknown_or_bad_id(dash, client, items):
    for rid in ("nope", "bad%20id", "bad-id", "a" * 101):
        r = client.post(f"/recordings/{rid}/withhold")
        assert r.status_code == 303 and "not_found" in r.headers["location"]
    assert not [i for i in dash.store.outbox.pending() if i.remote_key.startswith("control/")]


def test_withhold_is_atomic(dash, client, items, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(dash.store.outbox, "enqueue", boom)
    with pytest.raises(RuntimeError):
        from zozobox.dashboard import withhold_recording

        withhold_recording(dash.store, items["child"].id)
    assert dash.store.recordings.get(items["child"].id).status is RecStatus.LIVE


# -- mood / stats ---------------------------------------------------------------------------


def test_mood_log(client, items):
    t = client.get("/mood").text
    assert "<b>unknown</b>" in t  # first mood of the day
    assert "first recognized: happy" in t
    assert "I&#39;m happy!" in t and "blah" in t
    assert "waiting for recognition" in t
    assert "mood0002.wav" in t
    assert "Last 30 days" in t
    assert 'style="width:100%"' in t  # unknown = 1 of 1 first moods
    assert client.get("/mood?days=7").status_code == 200
    assert client.get("/mood?days=junk").status_code == 200


def test_mood_pending_resolved_hidden(dash, client, items):
    ev = dash.store.events.query("mood_pending")[0]
    dash.store.events.record_mood("sad", transcript="sad", source="offline", audio=ev.media,
                                  ts=ev.ts)
    assert "waiting for recognition" not in client.get("/mood").text


def test_stats(dash, client, items):
    from zozobox.dashboard import queries as Q

    # the fixture's "grandma" press is an old event; new ones say "messages"
    dash.store.events.append("press", {"button": "red", "role": "messages", "action": "start"})
    rows, cols = Q.stats(dash.store, 7)
    assert "messages" not in cols
    assert cols[:3] == ["print", "grandma", "story"]
    today = rows[0]
    assert today.presses == {"print": 2, "grandma": 2, "story": 1}  # ignored excluded
    assert today.prints == 1 and today.reprints == 0 and today.story_heard
    assert len(rows) == 7
    t = client.get("/stats?days=7").text
    assert "Tue Mar 10" in t and "<th>print</th>" in t


# -- reprint ---------------------------------------------------------------------------------


def test_reprint_page(client, items):
    t = client.get("/reprint").text
    assert f"/reprint/{items['print'].id}" in t and items["print"].media in t


def test_reprint_prints_and_logs_without_daily_limit(dash, client, items):
    snap_before = dash.store.daily.snapshot()
    r = client.post(f"/reprint/{items['print'].id}", page="/reprint")
    assert r.status_code == 303 and "msg=reprinted" in r.headers["location"]
    assert dash.printer.count == 1
    prints = dash.store.events.prints()
    assert len(prints) == 2
    re_ev = prints[-1]
    assert re_ev.payload["reprint"] is True and re_ev.payload["item"] == "letter"
    assert re_ev.payload["source_event"] == items["print"].id and re_ev.payload["letter"] == "B"
    assert re_ev.media != items["print"].media and re_ev.media.endswith("-reprint.png")
    assert dash.store.daily.snapshot() == snap_before
    # reprinted copy is queued for upload like any print
    assert any(i.remote_key == re_ev.media for i in dash.store.outbox.pending())
    # unlimited
    client.post(f"/reprint/{items['print'].id}")
    client.post(f"/reprint/{re_ev.id}")
    assert dash.printer.count == 3
    assert "Sent to the printer" in client.get("/reprint?msg=reprinted").text


def test_reprint_printer_error_is_polite(dash, client, items):
    dash.printer.fail_next = 1
    r = client.post(f"/reprint/{items['print'].id}")
    assert r.status_code == 303 and "print_failed" in r.headers["location"]
    assert len(dash.store.events.prints()) == 1
    err = dash.store.events.query("error")[-1]
    assert err.payload["kind"] == "reprint_failed"
    t = client.get(r.headers["location"]).text
    assert "has paper" in t and "Traceback" not in t


def test_reprint_unexpected_printer_exception(dash, client, items, monkeypatch):
    def boom(img):
        raise OSError("usb gone")

    monkeypatch.setattr(dash.printer, "print_image", boom)
    r = client.post(f"/reprint/{items['print'].id}")
    assert "print_failed" in r.headers["location"]


def test_reprint_quiet_hours_needs_force(dash, client, items):
    dash.clock.set_local(2026, 3, 10, 21, 0)
    r = client.post(f"/reprint/{items['print'].id}", page="/reprint")
    assert "print_quiet" in r.headers["location"] and dash.printer.count == 0
    assert "print anyway" in client.get("/reprint").text
    r = client.post(f"/reprint/{items['print'].id}", {"force": "1"})
    assert "reprinted" in r.headers["location"] and dash.printer.count == 1


def test_reprint_missing_and_non_print(dash, client, items):
    dash.store.media_path(items["print"].media).unlink()
    assert "print_missing" in client.post(f"/reprint/{items['print'].id}").headers["location"]
    press = dash.store.events.query("press")[0]
    assert "not_found" in client.post(f"/reprint/{press.id}").headers["location"]
    assert "not_found" in client.post("/reprint/999999").headers["location"]
    assert dash.printer.count == 0


# -- settings ---------------------------------------------------------------------------------


def _form(**over):
    f = {"quiet_start": "19:30", "quiet_end": "07:00", "timezone": "America/Chicago",
         "day_start": "06:30", "location_name": "Home", "location_lat": "41.88",
         "location_lon": "-87.63", "rec_cap_s": "45", "handset_volume": "0.5", "speaker_volume": "0.8", "spend_cap_usd": "25",
         "review_delay_min": "90", "child_name": "Ada"}
    f.update(over)
    return f


def test_settings_page_shows_values(client):
    t = client.get("/settings").text
    assert 'value="19:00"' in t and "America/New_York" in t and 'value="30"' in t


def test_settings_save(dash, client):
    r = client.post("/settings", _form())
    assert r.status_code == 303 and "saved" in r.headers["location"]
    s = dash.store.settings
    assert s.quiet_hours.start.strftime("%H:%M") == "19:30"
    assert s.timezone == "America/Chicago"
    assert s.location.name == "Home" and s.location.lat == pytest.approx(41.88)
    assert s.rec_cap_s == 45 and s.handset_volume == 0.5 and s.speaker_volume == 0.8 and s.spend_cap_usd == 25
    assert s.review_delay_s == 5400 and s.child_name == "Ada"
    ev = dash.store.events.query("settings_changed")[-1]
    assert "rec_cap_s" in ev.payload["keys"]


def test_weather_units_switch_the_card(dash, client, items):
    url = f"/card/{items['weather'].id}.png"
    assert 'value="metric" checked' in client.get("/settings").text
    celsius = client.get(url)
    assert "saved" in client.post("/settings", _form(units="imperial")).headers["location"]
    assert dash.store.settings.units == "imperial"
    assert 'value="imperial" checked' in client.get("/settings").text
    assert client.get(url).content != celsius.content
    assert celsius.headers["cache-control"] == "private, no-cache"
    assert "max-age" in client.get(f"/card/{items['letter'].id}.png").headers["cache-control"]
    client.post("/settings", _form())
    assert dash.store.settings.units == "imperial"
    client.post("/settings", _form(units="metric"))
    assert client.get(url).content == celsius.content


def test_settings_clear_location(dash, client):
    client.post("/settings", _form())
    r = client.post("/settings", _form(location_name="", location_lat="", location_lon=""))
    assert r.status_code == 303
    assert dash.store.settings.location is None


def _ticked(page):
    return re.findall(r'name="hold_(\w+)" value="1" checked', page)


def test_settings_shows_parental_controls(dash, client):
    dash.store.settings.child_name = "Ada"
    t = client.get("/settings").text
    assert "Parental controls" in t and "Wait for my OK" in t
    assert 'name="holds_shown"' in t
    assert ("A switch affects what arrives after you save. Anything already waiting "
            "stays on Approvals.") in t
    for kind, label in zip(HOLD_KINDS, (
            "Ada&#39;s outgoing messages", "Stories", "Letter cards",
            "Coloring pages", "Weather cards", "Spoken phrases and names",
            "Soundboard clips made by the computer voice"), strict=True):
        assert re.search(rf'name="hold_{kind}"[^>]*> {label}</label>', t), kind
    assert _ticked(t) == ["story", "letter", "coloring", "phrase", "soundboard"]
    assert "hold_callers" not in t
    assert "Review delay for Ada's outgoing messages (minutes)" in t
    helper = ('Messages from callers: choose for each person under '
              '<a href="#phone-line">Phone line</a>.')
    assert t.index('name="hold_soundboard"') < t.index(helper) < t.index('name="review_delay_min"')
    assert re.search(r'<form [^>]*action="/settings/phone-line"[^>]* id="phone-line"', t)


def test_settings_save_holds(dash, client):
    client.post("/settings", _form(holds_shown="1", hold_callers="1", hold_weather="1"))
    assert dash.store.settings.holds == ("weather",)
    assert "holds" in dash.store.events.query("settings_changed")[-1].payload["keys"]
    client.post("/settings", _form())
    assert dash.store.settings.holds == ("weather",)
    client.post("/settings", _form(holds_shown="1"))
    assert dash.store.settings.holds == ()


def test_refused_settings_keep_the_switches_as_typed(dash, client):
    r = client.post("/settings", _form(rec_cap_s="0", holds_shown="1", hold_child="1"))
    assert r.status_code == 400 and _ticked(r.text) == ["child"]
    r = client.post("/settings", _form(rec_cap_s="0"))
    assert _ticked(r.text) == ["story", "letter", "coloring", "phrase", "soundboard"]


@pytest.mark.parametrize("over,needle", [
    ({"units": "kelvin"}, "Weather units"),
    ({"rec_cap_s": "301"}, "Recording cap"),
    ({"rec_cap_s": "0"}, "Recording cap"),
    ({"rec_cap_s": "abc"}, "Recording cap"),
    ({"handset_volume": "1.5"}, "Handset volume"),
    ({"speaker_volume": "nan"}, "Speaker volume"),
    ({"spend_cap_usd": "-1"}, "Spend cap"),
    ({"timezone": "Mars/Olympus"}, "Time zone"),
    ({"quiet_start": "25:00"}, "Quiet hours"),
    ({"day_start": ""}, "Day start"),
    ({"location_lat": "95"}, "Weather location"),
    ({"location_lat": ""}, "Latitude"),
    ({"location_name": ""}, "Weather location"),
    ({"review_delay_min": "-5"}, "Review delay"),
    ({"child_name": "x" * 31}, "Child&#39;s name"),
])
def test_settings_validation_rejects(dash, client, over, needle):
    before = dash.store.settings.as_dict()
    r = client.post("/settings", _form(**over))
    assert r.status_code == 400
    assert needle in r.text
    assert dash.store.settings.as_dict() == before  # nothing partially saved


def test_rec_cap_over_300_rejected_and_form_keeps_input(dash, client):
    r = client.post("/settings", _form(rec_cap_s="600"))
    assert r.status_code == 400 and 'value="600"' in r.text
    assert dash.store.settings.rec_cap_s == 30


def test_parse_settings_form_unit():
    from zozobox.dashboard import parse_settings_form

    values, errors = parse_settings_form(_form(rec_cap_s="300"))
    assert not errors and values["rec_cap_s"] == 300
    _, errors = parse_settings_form(_form(rec_cap_s="300.5"))
    assert errors


# -- the child's world and Use my location --------------------------------------------------


def _textarea(html_text, name):
    body = re.search(rf'<textarea[^>]*name="{name}"[^>]*>(.*?)</textarea>', html_text, re.S)[1]
    return html.unescape(body.removeprefix("\n"))  # browsers drop the first newline


def _lists(dash):
    s = dash.store.settings
    return s.caregivers, s.friends, s.comfort_things, s.places


def test_world_lists_save_and_reload(dash, client):
    r = client.post("/settings", _form(
        caregivers="Mama\r\nGrandma La\r\n",
        friends="Mia\r\nOmar\r\n",
        comfort_things="Bunny: a gray rabbit: very soft\r\n\r\nLovey\r\n",
        places="the big orange bridge\r\nthe duck pond"))
    assert r.status_code == 303
    assert _lists(dash) == (
        ("Mama", "Grandma La"),
        ("Mia", "Omar"),
        (ComfortThing("Bunny", "a gray rabbit: very soft"), ComfortThing("Lovey", "")),
        ("the big orange bridge", "the duck pond"))
    assert dash.store.events.query("settings_changed")[-1].payload.keys() == {"keys"}
    assert {"caregivers", "friends", "comfort_things", "places"} <= set(
        dash.store.events.query("settings_changed")[-1].payload["keys"])
    t = client.get("/settings").text
    assert _textarea(t, "caregivers") == "Mama\nGrandma La"
    assert _textarea(t, "friends") == "Mia\nOmar"
    assert _textarea(t, "comfort_things") == "Bunny: a gray rabbit: very soft\nLovey"
    assert _textarea(t, "places") == "the big orange bridge\nthe duck pond"


def test_volumes_stay_when_the_page_is_from_before_them(dash, client):
    client.post("/settings", _form())
    old = _form(volume="0.1", rec_cap_s="50")
    del old["handset_volume"], old["speaker_volume"]
    assert client.post("/settings", old).status_code == 303
    s = dash.store.settings
    assert (s.rec_cap_s, s.handset_volume, s.speaker_volume) == (50, 0.5, 0.8)


def test_world_lists_clear_or_stay_when_absent(dash, client):
    client.post("/settings", _form(caregivers="Mama", friends="Mia", comfort_things="Bunny",
                                   places="the pond"))
    before = _lists(dash)
    assert client.post("/settings", _form()).status_code == 303  # page from before the fields
    assert _lists(dash) == before
    assert client.post("/settings", _form(caregivers="", friends="", comfort_things="\r\n",
                                          places="")).status_code == 303
    assert _lists(dash) == ((), (), (), ())


@pytest.mark.parametrize("field,typed,message", [
    ("caregivers", "a\nb\nc\nd\ne\nf\ng", "Caregivers: at most 6 entries"),
    ("caregivers", "Mama\n\n<b>Dad</b>", "Caregivers: line 3: no &lt; &gt;"),
    ("caregivers", "Priya, Omar", "Caregivers: line 1: put each name on its own line"),
    ("friends", "\n".join("abcdefghijk"), "Friends: at most 10 entries"),
    ("friends", "Mia, Omar", "Friends: line 1: put each name on its own line"),
    ("comfort_things", "Bunny\n\n\n: a gray rabbit", "Comfort things: line 4 name:"),
    ("comfort_things", "\nBunny\n<i>: soft", "Comfort things: line 3 name:"),
    ("places", "</textarea><script>x</script>", "Places: line 1:"),
    ("places", "a\nb\nc\nd\ne\nf\ng\nh\ni", "Places: at most 8 entries"),
])
def test_world_list_errors_keep_input(dash, client, field, typed, message):
    before = dash.store.settings.as_dict()
    r = client.post("/settings", _form(**{field: typed}))
    assert r.status_code == 400
    assert message in r.text
    assert _textarea(r.text, field) == typed
    assert "<script>x" not in r.text and "<b>Dad" not in r.text
    assert dash.store.settings.as_dict() == before


def test_world_section_and_location_button(dash, client):
    dash.store.settings.child_name = "O'Neil"
    t = client.get("/settings").text
    title = t.index("<h2>O&#39;Neil's world</h2>")
    assert t.index("<h2>Weather location</h2>") < title < t.index("<h2>Box</h2>")
    assert ("Used now and then in stories and coloring pages. These lists are sent to Claude. "
            "What a story or coloring page uses from them is also sent to Microsoft (the voice "
            "and, through OpenRouter, the drawings), and kept in your cloud archive.") in t
    assert '<button type="button" id="use-location">Use my location</button>' in t
    assert 'id="use-location-msg" role="status"' in t
    assert not re.search(r"\son\w+=", t)
    assert all(' src="' in tag for tag in re.findall(r"<script[^>]*>", t))


# -- Suggest places --------------------------------------------------------------------------

SUGGEST = "/settings/suggest-places"
NO_TOWN = {"error": "Type the town's name first."}
BAD_TOWN = {"error": "Use a town name of at most 100 characters, on one line."}
NO_IDEAS = {"error": "Couldn't get ideas right now. Try again later."}


def _assert_suggest(client, store, town, status, body):
    """Press the button; whatever the answer, no setting changes."""
    before = store.settings.as_dict()
    r = client.post(SUGGEST, {"town": town})
    assert (r.status_code, r.json()) == (status, body)
    assert store.settings.as_dict() == before


def test_suggest_places_button(client):
    t = client.get("/settings").text
    button = '<button type="button" id="suggest-places">Suggest places</button>'
    assert t.index('id="places"') < t.index(button) < t.index("<h2>Box</h2>")
    assert 'id="suggest-places-msg" role="status"' in t


def test_suggest_places_uses_one_client(dash, client):
    assert dash.claude_built == 0
    for town in ("Springfield", "Shelbyville"):
        _assert_suggest(client, dash.store, town, 200,
                        {"places": ["the duck pond", "the red train"]})
        assert town in dash.claude.calls[-1].text()
    assert dash.claude_built == 1


def test_suggest_places_falls_back_to_the_saved_town(dash, client):
    _assert_suggest(client, dash.store, " ", 400, NO_TOWN)
    assert not dash.claude.calls
    dash.store.settings.set_location("Oldtown", 41.2, -71.9)
    _assert_suggest(client, dash.store, " ", 200, {"places": ["the duck pond", "the red train"]})
    assert "Oldtown" in dash.claude.calls[0].text()


@pytest.mark.parametrize("town", ["x" * 101, "a\nb", "a\r\nb", "Springfield\n", "a\u2028b"])
def test_suggest_places_rejects_bad_towns(dash, client, town):
    _assert_suggest(client, dash.store, town, 400, BAD_TOWN)
    assert not dash.claude.calls


def test_suggest_places_accepts_a_town_of_100_characters(client):
    assert client.post(SUGGEST, {"town": "x" * 100}).status_code == 200


def test_suggest_places_at_the_spend_cap(dash, client):
    dash.store.settings.spend_cap_usd = 0
    _assert_suggest(client, dash.store, "Springfield", 409,
                    {"error": "This month's spending limit is reached."})
    assert not dash.claude.calls


@pytest.mark.parametrize("answer", [
    ClaudeError("sk-ant-secret Springfield"), TypeError("sk-ant-secret Springfield"),
    {}, {"places": "the pond"}, {"places": ["<b>zoo</b>", None, "x" * 500]},
])
def test_suggest_places_failures_are_generic(dash, client, caplog, answer):
    dash.claude.responder = lambda call: answer
    with caplog.at_level(logging.DEBUG, logger="zozobox"):
        _assert_suggest(client, dash.store, "Springfield", 502, NO_IDEAS)
    if isinstance(answer, Exception):
        assert type(answer).__name__ in caplog.text
    assert "sk-ant" not in caplog.text and "Springfield" not in caplog.text


def test_suggest_places_needs_login_and_csrf(dash, client):
    before = dash.store.settings.as_dict()
    r = client.post(SUGGEST, {"town": "Springfield"}, token="wrong")
    assert r.status_code == 403
    anonymous = dash.client()
    r = anonymous.post(SUGGEST, {"town": "Springfield"}, page="/login")
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert dash.claude_built == 0 and not dash.claude.calls
    assert dash.store.settings.as_dict() == before


def test_suggest_places_tries_again_after_the_client_could_not_be_built(dash):
    dash.authed_client()  # sets the password
    results = [RuntimeError("no key"), dash.claude]

    def factory():
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    c = Client(create_app(dash.store, dash.printer, config=dash.config, clock=dash.clock.epoch,
                          claude_factory=factory))
    assert c.login().status_code == 303
    _assert_suggest(c, dash.store, "Springfield", 502, NO_IDEAS)
    _assert_suggest(c, dash.store, "Springfield", 200,
                    {"places": ["the duck pond", "the red train"]})


def _default_client(dash):
    """A logged-in client of a dashboard that builds its own Claude client."""
    dash.authed_client()  # sets the password
    c = Client(create_app(dash.store, dash.printer, config=dash.config, clock=dash.clock.epoch))
    assert c.login().status_code == 303
    return c


def test_dashboard_works_without_a_key_or_the_anthropic_package(dash, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setitem(sys.modules, "anthropic", None)  # importing it fails
    c = _default_client(dash)
    for page in ("/", "/approvals", "/recordings", "/archive", "/mood", "/stats", "/reprint",
                 "/settings"):
        assert c.get(page).status_code == 200, page
    _assert_suggest(c, dash.store, "Springfield", 502, NO_IDEAS)


def test_default_claude_client_gives_up_quickly(dash, monkeypatch):
    built = []

    def anthropic_client(**kwargs):
        built.append(kwargs)
        raise RuntimeError("no key")

    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=anthropic_client))
    _assert_suggest(_default_client(dash), dash.store, "Springfield", 502, NO_IDEAS)
    assert built == [{"timeout": 60, "max_retries": 1}]


# -- static files ----------------------------------------------------------------------------


@pytest.mark.parametrize("name,body", [("style.css", CSS), ("app.js", JS)])
def test_static_urls_change_with_the_file(client, name, body):
    url = f"/static/{name}?v={sha256(body.encode()).hexdigest()[:12]}"
    assert f'="{url}"' in client.get("/settings").text
    r = client.get(url)
    assert r.status_code == 200 and r.text == body
    assert r.headers["cache-control"] == "public, max-age=86400"


# -- media -----------------------------------------------------------------------------------


def test_media_served(dash, client, items):
    r = client.get("/media/" + items["print"].media)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content.startswith(b"\x89PNG")
    r = client.get("/media/" + items["child"].media)
    assert r.status_code == 200 and r.headers["content-type"].startswith("audio/wav")


@pytest.mark.parametrize("path", [
    "/media/../zozobox.db",
    "/media/%2e%2e/zozobox.db",
    "/media/%2E%2E%2Fzozobox.db",
    "/media/prints/..%2f..%2fzozobox.db",
    "/media/prints/%2e%2e/%2e%2e/dashboard_auth.json",
    "/media/..%5c..%5cdashboard_auth.json",
    "/media/%2fetc%2fpasswd",
    "//media/etc/passwd",
    "/media/prints/x.png%00.png",
    "/media/.hidden.png",
    "/media/prints/missing.png",
    "/media/secret.db",
    "/media/notes.py",
])
def test_media_traversal_rejected(dash, client, items, path):
    dash.store.write_media(".hidden.png", b"x")
    dash.store.write_media("secret.db", b"x")
    dash.store.write_media("notes.py", b"x")
    r = client.get(path)
    assert r.status_code in (404, 400, 303)
    assert b"SQLite" not in r.content and b"scrypt" not in r.content and b"root:" not in r.content


def test_media_symlink_escape_rejected(dash, client, items):
    target = dash.store.data_dir / "dashboard_auth.json"
    assert target.exists()
    link = dash.store.media_dir / "evil.json"
    link.symlink_to(target)
    r = client.get("/media/evil.json")
    assert r.status_code == 404 and b"scrypt" not in r.content


def test_resolve_media_unit(tmp_path):
    from zozobox.dashboard import resolve_media
    from zozobox.dashboard.app import _NotFound

    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b.png").write_bytes(b"x")
    assert resolve_media(tmp_path, "a/b.png") == (tmp_path / "a" / "b.png").resolve()
    for bad in ("../a/b.png", "a/../a/b.png", "/a/b.png", "a\\b.png", "a//b.png", "a/./b.png",
                "", "a/b.png\x00", "a/b.exe"):
        with pytest.raises(_NotFound):
            resolve_media(tmp_path, bad)


def test_generated_text_is_escaped(dash, client):
    dash.store.content.add("story", meta={"title": "<script>alert(1)</script>",
                                          "text": "<img src=x onerror=alert(1)>"},
                           safety="passed", approval="pending")
    t = client.get("/approvals").text
    assert "<script>alert(1)" not in t and "&lt;script&gt;" in t
    assert "<img src=x" not in t


def test_flash_codes_are_not_reflected(client):
    t = client.get("/?msg=<b>hi</b>").text
    assert "<b>hi</b>" not in t and "&lt;b&gt;" not in t


def _ctl_keys(dash):
    return [i.remote_key for i in dash.store.outbox.pending() if i.remote_key.startswith("control/")]


def test_purge_live_child_queues_withhold_first(dash, client, items):
    rid = items["child"].id
    r = client.post("/archive/purge", {"target": "recording", "item_id": rid, "confirm": "PURGE"})
    assert r.status_code == 303 and "purged" in r.headers["location"]
    assert dash.store.recordings.find(rid) is None
    assert _ctl_keys(dash) == [f"control/child_user/{rid}-withhold.json"]
    assert dash.store.events.query("dashboard_withhold")[0].payload["rec_id"] == rid


def test_purge_superseded_child_also_queues_withhold(dash, client, items):
    old = items["child"]
    dash.clock.advance(minutes=5)
    dash.store.recordings.put(Slot.CHILD_USER, dash.media("recordings/child_user/2026/03/10/n.wav", b"RIFF"))
    client.post("/archive/purge", {"target": "recording", "item_id": old.id, "confirm": "PURGE"})
    assert f"control/child_user/{old.id}-withhold.json" in _ctl_keys(dash)


def test_purge_already_withheld_child_does_not_duplicate(dash, client, items):
    rid = items["child"].id
    client.post(f"/recordings/{rid}/withhold")
    client.post("/archive/purge", {"target": "recording", "item_id": rid, "confirm": "PURGE"})
    assert _ctl_keys(dash) == [f"control/child_user/{rid}-withhold.json"]
    assert dash.store.recordings.find(rid) is None


def test_purge_caller_message_queues_nothing(dash, client, items):
    client.post("/archive/purge", {"target": "recording", "item_id": items["caller"].id,
                                   "confirm": "PURGE"})
    assert _ctl_keys(dash) == []


def test_purge_child_kept_if_withhold_cannot_be_queued(dash, client, items, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(dash.store.outbox, "enqueue", boom)
    rid = items["child"].id
    r = client.post("/archive/purge", {"target": "recording", "item_id": rid, "confirm": "PURGE"})
    assert r.status_code == 303 and "msg=error" in r.headers["location"]
    rec = dash.store.recordings.get(rid)
    assert rec.status is RecStatus.LIVE  # not purged, not half-withheld


# -- regression: safety-failed items without a recent event ------------------------------


def test_home_lists_safety_failed_items_without_events(dash, client):
    from zozobox.store import Kind

    it = dash.store.content.add(Kind.COLORING, meta={"title": "Spooky bat"}, safety="failed",
                                approval="pending")
    dash.store.content.set_safety(it.id, "failed", "teeth too sharp")
    t = client.get("/").text
    assert "Spooky bat" in t and "teeth too sharp" in t
    assert f'href="/archive/item/{it.id}"' in t
    assert "<ul></ul>" not in t and "No safety failures" not in t


def test_home_no_safety_failures(client):
    assert "No safety failures" in client.get("/").text


# -- regression: sync status on the home page -----------------------------------------------


def _write_sync_status(dash, **status):
    import json

    (dash.store.data_dir / "sync_state.json").write_text(json.dumps({"status": status}))


def test_home_sync_never_reported(client):
    assert "sync client hasn't reported yet" in client.get("/").text


def test_home_sync_ok(dash, client):
    from zozobox.sync import iso_utc

    now = dash.clock()
    _write_sync_status(dash, last_run_at=iso_utc(now), last_ok_at=iso_utc(now), online=True)
    t = client.get("/").text
    assert "online" in t and "Last good sync: Tue Mar 10 10:00" in t
    assert "No successful sync for a while" not in t


def test_home_sync_offline_and_stale(dash, client):
    from zozobox.sync import iso_utc

    now = dash.clock()
    _write_sync_status(dash, last_run_at=iso_utc(now),
                       last_ok_at=iso_utc(now - timedelta(minutes=11)), online=False,
                       last_error="grandma: offline <script>")
    t = client.get("/").text
    assert "offline" in t and "No successful sync for a while" in t
    assert "grandma: offline &lt;script&gt;" in t


def test_home_sync_status_unreadable_is_contained(dash, client, monkeypatch):
    from zozobox.dashboard import queries

    def boom(store):
        raise RuntimeError("bad")

    monkeypatch.setattr(queries, "sync_info", boom)
    r = client.get("/")
    assert r.status_code == 200 and "Sync status unavailable" in r.text


# -- regression: review window pauses during quiet hours -------------------------------------


def test_review_window_paused_by_quiet_hours(dash, client):
    # quiet 19:00-07:00 (default), delay 1 h, recorded 18:30: 30 min run before
    # quiet hours, the other 30 min after 07:00 -> publishes 07:30 next day.
    dash.clock.set_local(2026, 3, 10, 18, 30)
    rec = dash.store.recordings.put(Slot.CHILD_USER, dash.media("recordings/child_user/x.wav", b"RIFF"))
    dash.clock.set_local(2026, 3, 10, 19, 30)
    t = client.get("/recordings").text
    assert "In review (paused for quiet hours)" in t and "review window is over" not in t
    assert "Wed Mar 11 07:30" in t
    assert "paused for quiet hours" in client.get("/").text
    dash.clock.set_local(2026, 3, 11, 7, 20)
    assert "10 min left" in client.get("/recordings").text
    dash.clock.set_local(2026, 3, 11, 7, 31)
    assert "cloud hasn't reported publishing" in client.get("/recordings").text
    assert rec.id


def test_effective_publish_at_unit():
    from datetime import datetime, time, timezone
    from zoneinfo import ZoneInfo

    from zozobox.dashboard.queries import effective_publish_at
    from zozobox.store.settings import QuietHours

    ny = ZoneInfo("America/New_York")
    q = QuietHours(time(19, 0), time(7, 0))

    def at(*a):
        return datetime(*a, tzinfo=ny).astimezone(timezone.utc)

    # outside quiet hours: nominal
    assert effective_publish_at(at(2026, 3, 10, 10, 0), 3600, q, ny) == at(2026, 3, 10, 11, 0)
    # recorded during quiet hours: clock starts at 07:00
    assert effective_publish_at(at(2026, 3, 10, 23, 0), 3600, q, ny) == at(2026, 3, 11, 8, 0)
    # runs out exactly at quiet start -> publishes when quiet ends
    assert effective_publish_at(at(2026, 3, 10, 18, 0), 3600, q, ny) == at(2026, 3, 11, 7, 0)
    # spans quiet hours
    assert effective_publish_at(at(2026, 3, 10, 18, 30), 3600, q, ny) == at(2026, 3, 11, 7, 30)
    # never quiet
    never = QuietHours(time(7, 0), time(7, 0))
    assert effective_publish_at(at(2026, 3, 10, 23, 0), 60, never, ny) == at(2026, 3, 10, 23, 1)
    # zero delay during quiet hours waits for them to end
    assert effective_publish_at(at(2026, 3, 10, 20, 0), 0, q, ny) == at(2026, 3, 11, 7, 0)
    # DST spring-forward night (Mar 8 2026): still 07:00 local + remainder
    assert effective_publish_at(at(2026, 3, 7, 22, 0), 1800, q, ny) == at(2026, 3, 8, 7, 30)


def test_withhold_confirmation_tracks_delivery(dash, client, items):
    rid = items["child"].id
    client.post(f"/recordings/{rid}/withhold")
    item = next(i for i in dash.store.outbox.pending() if i.remote_key.endswith("-withhold.json"))
    assert "Withholding pending" in client.get("/").text
    assert "Withholding pending" in client.get("/recordings").text
    dash.store.outbox.mark_failed(item.id, "offline")
    assert "Cloud confirmed withholding" not in client.get("/recordings").text
    dash.store.outbox.mark_done(item.id)
    assert "Cloud confirmed withholding" in client.get("/recordings").text
    assert "Withholding pending" not in client.get("/").text
    with dash.store.db.tx() as c:
        c.execute("DELETE FROM outbox")  # no trace of the command
    assert "Cloud confirmation unavailable" in client.get("/recordings").text


def test_approvals_names_the_kinds_that_wait(dash, client):
    dash.store.settings.holds = ["child", "story"]
    dash.store.settings.child_name = "Ada"
    t = client.get("/approvals").text
    assert "These wait for your OK: Ada&#39;s outgoing messages, stories." in t
    assert "Nothing waits for approval right now." not in t
    dash.store.settings.holds = []
    t = client.get("/approvals").text
    assert "Nothing waits for approval right now." in t and 'href="/settings">Settings</a>' in t
    assert "Nothing is waiting for approval." not in t


def test_approvals_with_nothing_held_but_items_left(dash, client):
    dash.store.content.add("story", safety="passed", approval="pending")
    dash.store.settings.holds = []
    t = client.get("/approvals").text
    assert "New items don't wait for approval. The ones below still need your OK." in t
    assert "Nothing waits for approval right now." not in t


def test_home_has_no_approval_end_date(client):
    t = client.get("/").text
    assert "Manual review" not in t and "Extend review" not in t


def test_stale_supervisor_data_is_not_shown_as_current(dash, client):
    import json
    path = dash.store.data_dir / "supervisor-status.json"
    path.write_text(json.dumps({"at": dash.clock().isoformat(), "services": {
        "engine": "retrying · 2 restarts", "sync": "disabled", "nightly": "paused"}}))
    assert "retrying · 2 restarts" in client.get("/").text
    dash.clock.advance(seconds=91)
    assert "No recent supervisor report" in client.get("/").text
    path.write_text("{")
    assert "No recent supervisor report" in client.get("/").text


def test_automatic_cancel_of_a_superseded_reply_is_not_a_parent_withhold(dash, client, items):
    # Sync cancels a superseded reply the cloud still holds as pending; the
    # parent withheld nothing, so no withhold warning or chip may appear.
    from zozobox.sync.client import enqueue_withhold

    old = items["child"]
    dash.store.recordings.put(Slot.CHILD_USER, old.media, duration_s=3.0)  # supersedes old
    enqueue_withhold(dash.store, old.id)
    assert "Withholding pending" not in client.get("/").text
    page = client.get("/recordings").text
    assert "Withholding pending" not in page and "Cloud confirmed withholding" not in page


def test_live_published_reply_is_not_called_previous(dash, client, items):
    dash.store.recordings.mark_published(items["child"].id)
    t = client.get("/recordings").text
    assert 'chip ok">published' in t and "previously published" not in t
    dash.store.recordings.put(Slot.CHILD_USER, items["child"].media, duration_s=3.0)  # now superseded
    assert "previously published" in client.get("/recordings").text


# -- the child's name ------------------------------------------------------------------------


def _name_pages(client):
    return {p: client.get(p).text for p in (
        "/", "/recordings", "/archive?kind=recordings", "/settings",
        "/recordings?msg=withheld_caller")}


def test_pages_show_the_childs_name(dash, client, items):
    for page, t in _name_pages(client).items():
        assert "our child" in t, page
    dash.store.settings.child_name = "Ada"
    for page, t in _name_pages(client).items():
        assert "Ada" in t and "our child" not in t, page
    assert "Withheld. Ada won&#39;t hear this message." in t


def test_settings_page_says_what_a_new_name_changes(client):
    assert ("Stories that are already made keep the old name. "
            "New recordings can take up to a day.") in client.get("/settings").text


def test_childs_name_is_escaped(dash, client, items):
    dash.store.settings.child_name = '<b>"{x}'
    for page, t in _name_pages(client).items():
        assert "<b>&#34;" not in t and '<b>"' not in t and "&lt;b&gt;&#34;{x}" in t, page


# -- the phone line --------------------------------------------------------------------------

PHONE = "/settings/phone-line"
AVA = Caller("ava1", "Ava's mom", "+15551234567")
LA = Caller("la1", "Grandma-La", "+15552345678")
EMPTY = ("", "", "")
EMPTY_LIST_WARNING = "Once you save a list, only these numbers can call. Include Grandma-La."
FALLBACK = ("Until then, Grandma-La can call from the number set up with the phone line, and she "
            "hears your child's messages.")


def _row(c):
    return c.id, c.name, c.number


def _phone(*rows, reply=""):
    """Rows are (id, name, number), or with hold and messages per day after those."""
    ids, names, numbers, holds, per_day = zip(*((*r, "", "")[:5] for r in rows))
    return {"caller_id": ids, "caller_name": names, "caller_number": numbers,
            "caller_hold": holds, "caller_per_day": per_day, "reply_contact": reply}


def _save_line(dash, *callers, reply=None):
    dash.store.settings.phone_line = PhoneLine(callers, reply)


def _phone_rows(t):
    """What a browser would send back: (id, name, number) of each row, and the chosen position
    (None: no choice yet)."""
    t = re.sub(r"<(template|noscript)\b.*?</\1>", "", t, flags=re.S)

    def values(name):
        tags = re.findall(rf'<input[^>]*name="{name}"[^>]*>', t)
        return [html.unescape(re.search(r'value="([^"]*)"', tag)[1]) for tag in tags]

    checked = [re.search(r'value="([^"]*)"', tag)[1]
               for tag in re.findall(r'<input[^>]*name="reply_contact"[^>]*>', t)
               if " checked" in tag]
    assert len(checked) <= 1
    return list(zip(values("caller_id"), values("caller_name"), values("caller_number"),
                    strict=True)), (checked[0] if checked else None)


def _phone_settings(t):
    """(hold, messages per day) of each row, as a browser would send them back."""
    t = re.sub(r"<(template|noscript)\b.*?</\1>", "", t, flags=re.S)
    holds = []
    for options in re.findall(r'<select[^>]*name="caller_hold"[^>]*>(.*?)</select>', t, re.S):
        (picked,) = re.findall(r'<option value="([^"]*)" selected>', options)
        holds.append(picked)
    per_day = [html.unescape(re.search(r'value="([^"]*)"', tag)[1])
               for tag in re.findall(r'<input[^>]*name="caller_per_day"[^>]*>', t)]
    return list(zip(holds, per_day, strict=True))


def _post_phone(client, data, seen=None):
    """Post like a browser that opened the page just now, or when it was `seen`."""
    return client.post(PHONE, {"phone_line_seen": seen or _seen(client), **data})


def _seen(client):
    return re.search(r'name="phone_line_seen" value="([0-9a-f]+)"', client.get("/settings").text)[1]


def _phone_error(client, dash, data, *messages):
    """The post is refused with these messages and saves nothing; returns the page."""
    before = dash.store.settings.phone_line
    r = _post_phone(client, data)
    assert r.status_code == 400
    shown = [html.unescape(e) for e in re.findall(r"<li>(.*?)</li>", r.text)]
    assert shown == [f"Phone line: {m}" for m in messages]
    assert dash.store.settings.phone_line == before
    assert dash.store.events.query("settings_changed") == []
    return r.text


def test_refused_settings_form_is_marked_as_unsaved(client):
    """What it shows was typed but not saved; the script warns before it is lost."""
    def marked(page):
        return re.findall(r'<form [^>]*action="([^"]+)"[^>]* data-unsaved>', page)

    assert marked(client.get("/settings").text) == []
    assert marked(client.post("/settings", _form(location_lat="abc")).text) == ["/settings"]
    r = _post_phone(client, _phone(("", "Ben", "12"), reply=""))
    assert r.status_code == 400 and marked(r.text) == [PHONE]
    # Refused without showing what was typed: there is nothing left to lose.
    r = _post_phone(client, _phone(("", "Ben", "5551234567"), reply=""), seen="old")
    assert r.status_code == 400 and marked(r.text) == []


def test_phone_line_add_callers(dash, client):
    r = _post_phone(client, _phone(EMPTY, ("", " Ava's mom ", "(555) 123-4567"),
                                  ("", "Grandma-La", "555.234.5678"), reply="3"))
    assert r.status_code == 303 and r.headers["location"] == "/settings?msg=phone_line_new_names"
    line = dash.store.settings.phone_line
    assert [(c.name, c.number) for c in line.callers] == [
        (AVA.name, AVA.number), (LA.name, LA.number)]
    assert len({c.id for c in line.callers}) == 2
    assert line.caller(line.reply_contact).name == "Grandma-La"
    rows, reply = _phone_rows(client.get("/settings").text)
    assert rows == [*map(_row, line.callers)] and reply == "2"


def test_phone_line_change_number_add_and_remove(dash, client):
    ben = Caller("ben1", "Ben", "+15553456789")
    _save_line(dash, AVA, LA, ben, reply="la1")
    r = _post_phone(client, _phone(("ava1", AVA.name, ""), ("la1", LA.name, "5559876543"),
                                  ("ben1", "", " "), ("", "Cleo", "5554567890"), reply="2"))
    assert r.status_code == 303
    line = dash.store.settings.phone_line
    assert line.callers[:2] == (Caller("ava1", AVA.name, ""),
                                Caller("la1", LA.name, "+15559876543"))
    assert line.callers[2].name == "Cleo" and line.callers[2].id not in ("", "ben1")
    assert len(line.callers) == 3 and line.reply_contact == "la1"


def test_phone_line_saves_hold_and_messages_per_day(dash, client):
    r = _post_phone(client, _phone(("", "Ben", "5553456789", "1", "3"),
                                   ("", "Cleo", "5554567890", "", " "), reply=""))
    assert r.status_code == 303
    callers = dash.store.settings.phone_line.callers
    assert [(c.hold, c.per_day) for c in callers] == [(True, 3), (False, None)]
    assert _phone_settings(client.get("/settings").text) == [("1", "3"), ("", "")]


def test_phone_line_rows_offer_hold_and_messages_per_day(client):
    """The empty row, the script's row and the no-JavaScript row all have both."""
    t = client.get("/settings").text
    for kind in ("template", "noscript"):
        row = re.search(rf"<{kind}\b[^>]*>(.*?)</{kind}>", t[t.index('id="caller-row"') - 40:],
                        re.S)[1]
        assert 'name="caller_hold"' in row and 'name="caller_per_day"' in row
    assert _phone_settings(t) == [("", "")]
    assert re.search(r'<label for="ph1">Their messages</label><select id="ph1"', t)
    assert re.search(r'<label for="pd1">Messages per day</label><input id="pd1" type="number" '
                     r'name="caller_per_day" value="" min="1" max="20" placeholder="No limit"', t)
    assert ">Play right away</option>" in t and ">Wait for my OK</option>" in t


@pytest.mark.parametrize("hold", [False, True])
def test_phone_line_every_hold_choice_marks_one_option(dash, client, hold):
    """With none marked, the script takes an untouched select for an unsaved change."""
    _save_line(dash, replace(AVA, hold=hold))
    selects = re.findall(r'<select[^>]*name="caller_hold"[^>]*>(.*?)</select>',
                         client.get("/settings").text, re.S)
    assert len(selects) == 3
    assert [s.count(" selected") for s in selects] == [1, 1, 1]


@pytest.mark.parametrize("typed", ["0", "21", "abc", "2.5", "9" * 5000])
def test_phone_line_refuses_a_bad_daily_limit(dash, client, typed):
    _save_line(dash, AVA)
    rows = [(*_row(AVA), "", "2"), ("", "Ben", "5553456789", "1", typed)]
    t = _phone_error(client, dash, _phone(*rows, reply=""),
                     "Caller 2: messages per day must be 1 to 20, or empty")
    assert _phone_rows(t)[0] == [r[:3] for r in rows]
    assert _phone_settings(t) == [("", "2"), ("1", typed)]


def test_phone_line_settings_follow_the_person(dash, client):
    ben = Caller("ben1", "Ben", "+15553456789", hold=False, per_day=5)
    _save_line(dash, AVA, replace(LA, hold=True), ben)
    _post_phone(client, _phone(("ava1", "", ""), (*_row(LA), "1", ""), (*_row(ben), "", "5")))
    assert dash.store.settings.phone_line.callers == (replace(LA, hold=True), ben)
    _post_phone(client, _phone(("la1", LA.name, "5553456780", "1", ""), (*_row(ben), "", "5")))
    assert dash.store.settings.phone_line.callers == (
        replace(LA, number="+15553456780", hold=True), ben)


@pytest.mark.parametrize("saved", [(), (replace(AVA, hold=True, per_day=2),)])
def test_phone_line_page_from_before_the_settings_clears_nothing(dash, client, saved):
    _save_line(dash, *saved)
    data = _phone(("ava1", AVA.name, AVA.number), ("", "Ben", "5553456789"))
    del data["caller_hold"], data["caller_per_day"]
    _phone_error(client, dash, data,
                 "the form arrived incomplete, so nothing was saved. Please try again")


def test_phone_line_ids_come_only_from_the_saved_list(dash, client):
    _save_line(dash, AVA)
    _post_phone(client, _phone(_row(AVA), ("ava1", "Ben", "5553456789"),
                              ("default", "Cleo", "5554567890"), ("made_up", "Dee", "5555678901")))
    ids = [c.id for c in dash.store.settings.phone_line.callers]
    assert ids[0] == "ava1" and len(set(ids)) == 4
    assert not {"ava1", "default", "made_up"} & set(ids[1:])


def test_phone_line_shows_saved_callers_and_a_button_for_more(dash, client):
    """An empty row shows only when there is nothing else; the button adds the rest."""
    for saved, shown, more in ((0, 1, True), (1, 1, True), (19, 19, True), (20, 20, False)):
        _save_line(dash, *(Caller(f"c{i}", f"Caller {i}", f"+1555200{i:04}") for i in range(saved)))
        t = client.get("/settings").text
        rows, _ = _phone_rows(t)
        assert len(rows) == shown and rows[saved:] == [EMPTY] * (shown - saved)
        blank = re.search(r'<template id="caller-row" data-max="20">(.*?)</template>', t, re.S)
        assert ('id="add-caller"' in t) == bool(blank) == more
        assert not more or 'name="reply_contact" value="__N__"' in blank[1]  # __N__: row number
        # Without JavaScript the button can't work, so there is one empty row instead.
        spare = re.search(r"<noscript>\s*<fieldset>(.*?)</noscript>", t, re.S)
        assert bool(spare) == more
        if more:
            assert f'name="reply_contact" value="{shown + 1}"' in spare[1]


def test_phone_line_form_is_not_refilled_by_the_browser(client):
    """After Back, Chrome restores radio buttons by their order. The added rows are gone by
    then, so the choice of an added row would land on Nobody."""
    assert re.search(rf'<form [^>]*action="{PHONE}"[^>]* autocomplete="off"',
                     client.get("/settings").text)


def test_hidden_beats_the_display_of_buttons(client):
    """The script hides the button at 20 callers."""
    assert "[hidden]{display:none!important}" in client.get("/static/style.css").text


@pytest.mark.parametrize("rows,messages", [
    ([EMPTY, ("", "Ben", ""), ("", "", "555 345 6789")], ["Caller 3: add a name"]),
    ([EMPTY, ("", "Ben", "12345")], ["Caller 2: check the phone number"]),
    ([_row(AVA), EMPTY, ("", "Ben", "1 555 123 4567")],
     ["Caller 3: same number as another caller"]),
    ([EMPTY, ("", "x" * 31, "5553456789")], ["Caller 2 name: use 1 to 30 characters"]),
    ([("", f"C{i}", f"555200{i:04}") for i in range(21)], ["at most 20 callers"]),
])
def test_phone_line_errors_name_the_row_and_keep_input(dash, client, caplog, rows, messages):
    _save_line(dash, AVA)
    with caplog.at_level(logging.DEBUG, logger="zozobox"):
        t = _phone_error(client, dash, _phone(*rows, reply=str(len(rows))), *messages)
    assert _phone_rows(t) == (rows, str(len(rows)))
    assert "555" not in caplog.text


@pytest.mark.parametrize("last", [EMPTY, ("la1", "", "")])
def test_phone_line_chosen_row_must_be_filled(dash, client, last):
    _save_line(dash, AVA, LA, reply="la1")
    t = _phone_error(client, dash, _phone(_row(AVA), last, reply="2"),
                     "Caller 2 is chosen for your child's messages, but that row is empty. "
                     "Choose someone else, or Nobody.")
    assert _phone_rows(t) == ([_row(AVA), last], "2")


@pytest.mark.parametrize("broken", [
    {"caller_name": ["Ben"]}, {"caller_id": []},
    {"caller_id": [], "caller_name": [], "caller_number": []},
])
def test_phone_line_refuses_an_incomplete_form(dash, client, broken):
    """With a field missing, names could land on the wrong numbers."""
    _save_line(dash, AVA, LA, reply="la1")
    t = _phone_error(client, dash, {**_phone(_row(AVA), ("", "Ben", "5553456789")), **broken},
                     "the form arrived incomplete, so nothing was saved. Please try again")
    assert _phone_rows(t) == ([_row(AVA), _row(LA)], "2")


@pytest.mark.parametrize("reply", [[], "99", "x"])
def test_phone_line_needs_a_choice_of_who_hears_the_messages(dash, client, reply):
    rows, chosen = _phone_rows(client.get("/settings").text)
    assert chosen is None
    rows.append(("", "Ben", "5553456789"))
    t = _phone_error(client, dash, _phone(*rows, reply=reply),
                     "choose who hears your child's messages, or Nobody")
    assert _phone_rows(t) == (rows, None)


@pytest.mark.parametrize("reply", [[], "", "1"])
def test_phone_line_empty_list_needs_no_choice(dash, client, reply):
    _save_line(dash, AVA, reply="ava1")
    r = _post_phone(client, _phone(("ava1", "", ""), EMPTY, reply=reply))
    assert r.headers["location"] == "/settings?msg=phone_line_saved"
    assert dash.store.settings.phone_line == PhoneLine((), None)
    t = client.get("/settings").text
    assert EMPTY_LIST_WARNING in t and FALLBACK in t and _phone_rows(t)[1] is None


@pytest.mark.parametrize("rows,ids", [
    ([("ava1", "Ava's dad", AVA.number), _row(LA)], [None, "la1"]),                # name only
    ([("ava1", AVA.name, "5553456789"), _row(LA)], ["ava1", "la1"]),               # number only
    ([("ava1", "Ben", "5553456789"), _row(LA)], [None, "la1"]),                    # both
    ([("ava1", " Ava's  mom", "(555) 123-4567"), _row(LA)], ["ava1", "la1"]),      # neither
    ([("ava1", "", ""), _row(LA), ("", AVA.name, "555 123 4567")], ["la1", "ava1"]),  # retyped
    ([("ava1", LA.name, LA.number), ("la1", AVA.name, AVA.number)], ["la1", "ava1"]),
    ([_row(LA), _row(AVA)], ["la1", "ava1"]),
    ([("", "Ben", AVA.number), ("ava1", AVA.name, "5553456789")], [None, "ava1"]),  # id in use
])
def test_phone_line_ids_follow_the_person(dash, client, rows, ids):
    _save_line(dash, AVA, LA)
    assert _post_phone(client, _phone(*rows)).status_code == 303
    got = [c.id for c in dash.store.settings.phone_line.callers]
    assert [i if i in ("ava1", "la1") else None for i in got] == ids and len(set(got)) == len(ids)


def test_phone_line_caller_without_a_number(dash, client):
    assert _post_phone(client, _phone(("", "Nana", " "), ("", "Ben", ""), reply="1")).status_code == 303
    line = dash.store.settings.phone_line
    assert [(c.name, c.number, c.link) for c in line.callers] == [("Nana", "", None), ("Ben", "", None)]
    assert line.reply_contact == line.callers[0].id != line.callers[1].id
    assert _phone_rows(client.get("/settings").text) == ([*map(_row, line.callers)], "1")


NANA = Caller("nana1", "Nana", "", link="a" * 64)
POP = Caller("pop1", "Pop", "", link="b" * 64)


@pytest.mark.parametrize("rows,kept", [
    ([_row(AVA), _row(NANA), _row(POP)], ["ava1", "nana1", "pop1"]),
    ([_row(POP), _row(NANA), _row(AVA)], ["pop1", "nana1", "ava1"]),
    pytest.param([("ava1", "Ava's dad", AVA.number)], [None], id="name only"),
    pytest.param([("ava1", AVA.name, "5553456789")], ["ava1"], id="number only"),
    pytest.param([("ava1", AVA.name, "")], ["ava1"], id="number removed"),
    pytest.param([("", AVA.name, AVA.number)], ["ava1"], id="retyped"),
    pytest.param([("", "Ava", AVA.number)], [None], id="retyped, same number only"),
    pytest.param([_row(NANA), ("pop1", "Grandpa", "")], ["nana1", None], id="one is renamed"),
    pytest.param([("nana1", "Nana", "5553456789")], ["nana1"], id="got a number"),
    pytest.param([("ava1", "Ben", "5553456789")], [None], id="someone else"),
    ([("ava1", "Ben", "")], [None]),
    ([("nana1", "Ben", "5553456789")], [None]),
    pytest.param([("nana1", "", ""), ("", "Ben", "")], [None], id="new, also without a number"),
    ([("", "Nana", "")], [None]),
    pytest.param([("nana1", "Pop", ""), ("pop1", "", "")], ["pop1"], id="another saved caller's name"),
    ([("nana1", "Pop", ""), ("pop1", "Nana", "")], ["pop1", "nana1"]),
    ([("ava1", "Nana", ""), ("nana1", AVA.name, AVA.number)], ["nana1", "ava1"]),
])
def test_phone_line_links_follow_the_person(dash, client, rows, kept):
    ava = replace(AVA, link="c" * 64)
    saved = {c.id: c.link for c in (ava, NANA, POP)}
    _save_line(dash, ava, NANA, POP, LA)
    assert _post_phone(client, _phone(*rows)).status_code == 303
    got = [(c.id, c.link) for c in dash.store.settings.phone_line.callers]
    assert [(i if i in saved else None, link) for i, link in got] == [(k, saved.get(k)) for k in kept]
    assert len({i for i, _ in got}) == len(kept)


def _stop(who, link=False):
    return (f"{who}'s messages stop playing and stay in the archive under that name."
            + (f" {who}'s private link stops working." if link else ""))


def _new(who, name, link=False):
    return f"Change {who} to {name}? {name} starts with no messages. {_stop(who, link)}"


CHOOSE = "Nobody will hear your child's messages until you choose someone."


def _hears(who, old):
    return (f"{who} will hear your child's new messages. The ones for {old} stop playing on the "
            "phone line for good, and stay in the archive.")


def _questions(dash, client, rows, reply):
    """What the page's script asks before these rows are saved."""
    fields = {html.unescape(name): dict(re.findall(r'(data-[a-z]+)(?:="([^"]*)")?', html.unescape(tag)))
              for tag, name in re.findall(r'<input ([^>]*data-saved="([^"]*)"[^>]*)>', client.get("/settings").text)}
    names = {c.id: c.name for c in dash.store.settings.phone_line.callers}
    data = [{"value": name, "number": number, "hears": reply == str(n),
             "attrs": fields[names[cid]] if cid else {}}
            for n, (cid, name, number) in enumerate(rows, 1)]
    code = JS[JS.index("function callerChanges("):JS.index("function isSettings(")]
    return subprocess.run(["node", "-e", code + """
      const rows=JSON.parse(process.argv[1]).map(r=>({value:r.value,
        hasAttribute:n=>n in r.attrs,getAttribute:n=>r.attrs[n]??null,
        closest:()=>({querySelector:()=>({value:r.number,checked:r.hears})})}));
      process.stdout.write(callerChanges({querySelectorAll:()=>rows,
        getAttribute:()=>"your child"}));""", json.dumps(data)],
                          capture_output=True, text=True, check=True, timeout=30).stdout.splitlines()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("rows,reply,asks", [
    ([_row(AVA), _row(NANA), _row(LA)], "1", []),
    ([_row(LA), _row(NANA), _row(AVA)], "3", []),
    ([("ava1", " Ava's  mom", "(555) 123-4567"), _row(NANA), _row(LA)], "1", []),
    ([("ava1", AVA.name, "5553456789"), _row(NANA), _row(LA)], "1", []),
    ([_row(AVA), _row(NANA), _row(LA)], "", []),
    ([_row(AVA), _row(NANA), _row(LA)], "2", [_hears("Nana", "Ava's mom")]),
    ([("ava1", "Ben", AVA.number), _row(NANA), _row(LA)], "1", [_new("Ava's mom", "Ben", True), CHOOSE]),
    ([("ava1", "Ben", AVA.number), _row(NANA), _row(LA)], "", [_new("Ava's mom", "Ben", True)]),
    ([("ava1", "Ben", AVA.number), _row(NANA), _row(LA)], "3",
     [_new("Ava's mom", "Ben", True), _hears("Grandma-La", "Ava's mom")]),
    ([_row(AVA), _row(NANA), ("la1", "Ben", LA.number)], "1", [_new("Grandma-La", "Ben")]),
    ([_row(AVA), _row(NANA), ("la1", "Ben", "5553456789")], "1", [_new("Grandma-La", "Ben")]),
    ([_row(AVA), ("nana1", "Ben", ""), _row(LA)], "1", [_new("Nana", "Ben", True)]),
    ([_row(AVA), ("nana1", "", ""), ("la1", "", "")], "1",
     ["Remove Nana? " + _stop("Nana", True), "Remove Grandma-La? " + _stop("Grandma-La")]),
    pytest.param([("ava1", "Nana", ""), ("nana1", "", ""), _row(LA)], "1",
                 ["Remove Ava's mom? " + _stop("Ava's mom", True), CHOOSE], id="another saved caller's name"),
    pytest.param([("ava1", LA.name, LA.number), _row(NANA), ("la1", AVA.name, AVA.number)], "3", [],
                 id="swapped"),
    pytest.param([("ava1", LA.name, LA.number), _row(NANA), ("la1", AVA.name, AVA.number)], "1",
                 [CHOOSE], id="swapped, but not the choice"),
    pytest.param([("ava1", "", ""), _row(NANA), _row(LA), ("", AVA.name, AVA.number)], "4", [], id="retyped"),
    pytest.param([("ava1", "", ""), _row(NANA), _row(LA), ("", "Ben", AVA.number)], "4",
                 ["Remove Ava's mom? " + _stop("Ava's mom", True), _hears("Ben", "Ava's mom")],
                 id="retyped, same number only"),
    pytest.param([("ava1", "", AVA.number), ("nana1", "", ""), _row(LA)], "", [], id="refused"),
    pytest.param([("ava1", "", ""), _row(NANA), _row(LA)], "1", [], id="refused, empty row chosen"),
])
def test_phone_line_asks_about_what_the_save_does(dash, client, rows, reply, asks):
    """The questions come from the page's script, and the save must do what they say."""
    ava = replace(AVA, link="c" * 64)
    _save_line(dash, ava, NANA, LA, reply="ava1")
    old = _child_message(dash, ava)
    assert _questions(dash, client, rows, reply) == asks
    refused = any((number or reply == str(n)) and not name for n, (_, name, number) in enumerate(rows, 1))
    assert _post_phone(client, _phone(*rows, reply=reply)).status_code == (400 if refused else 303)
    line = dash.store.settings.phone_line
    after = {c.id: c for c in line.callers}
    for c in (ava, NANA, LA):
        asked = [a for a in asks if a.startswith((f"Change {c.name} to ", f"Remove {c.name}?"))]
        assert bool(asked) == (c.id not in after)
        assert ("private link stops" in "".join(asked)) == bool(c.link and c.id not in after)
    if not refused:
        assert (line.reply_contact is None) == (reply == "" or CHOOSE in asks)
    stops = any("for good" in a for a in asks)
    assert dash.store.recordings.get(old).status is (RecStatus.WITHHELD if stops else RecStatus.LIVE)


def _sound(dash, rel):
    path = dash.store.media_path(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF")


def _child_message(dash, to=None, name="msg"):
    rel = f"recordings/child_user/{name}.wav"
    _sound(dash, rel)
    return dash.store.recordings.put(Slot.CHILD_USER, rel, meta={"to": to.name, "to_id": to.id} if to else None).id


def _withheld_in_cloud(dash):
    return {r["remote_key"].split("/")[-1].removesuffix("-withhold.json") for r in dash.store.db.query(
        "SELECT remote_key FROM outbox WHERE remote_key GLOB 'control/child_user/*-withhold.json'")}


def test_a_new_listener_hears_nothing_recorded_for_the_old_one(dash, client):
    """The older ones too: the cloud plays the newest message that isn't withheld."""
    _save_line(dash, AVA, LA, reply="ava1")
    old = [_child_message(dash, name="before-names-were-kept"), _child_message(dash, AVA, "newer")]
    assert _post_phone(client, _phone(_row(AVA), _row(LA), reply="2")).status_code == 303
    assert _withheld_in_cloud(dash) == set(old)
    assert {dash.store.recordings.get(i).meta["to"] for i in old} == {AVA.name}
    assert html.unescape(client.get("/recordings").text).count(f"to {AVA.name}") >= 2
    new = _child_message(dash, LA, "for-la")
    assert _post_phone(client, _phone(_row(AVA), ("la1", LA.name, "5553456789"), reply="2")).status_code == 303
    assert dash.store.recordings.get(new).status is RecStatus.LIVE


def test_nobody_for_a_while_keeps_the_messages_for_the_same_listener(dash, client):
    _save_line(dash, AVA, LA, reply="ava1")
    rec = _child_message(dash)
    for reply in ("", "1"):
        assert _post_phone(client, _phone(_row(AVA), _row(LA), reply=reply)).status_code == 303
        assert _withheld_in_cloud(dash) == set()
    assert _post_phone(client, _phone(_row(AVA), _row(LA), reply="")).status_code == 303
    assert _post_phone(client, _phone(_row(AVA), _row(LA), reply="2")).status_code == 303
    assert _withheld_in_cloud(dash) == {rec}


@pytest.mark.parametrize("name", ["Grandma-La", "Grandma-la"])
def test_the_first_saved_list_keeps_messages_for_grandma_la(dash, client, name):
    rec = _child_message(dash)
    assert _post_phone(client, _phone(("", name, LA.number), reply="1")).status_code == 303
    assert dash.store.recordings.get(rec).status is RecStatus.LIVE and not _withheld_in_cloud(dash)


FALLBACK_CALLER = effective(PhoneLine((), None)).callers[0]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("line,to,rows,reply,asks,stops", [
    pytest.param(((AVA, LA), None), AVA, [_row(AVA), _row(LA)], "2",
                 [_hears("Grandma-La", "anyone else")], True, id="nobody, then someone new"),
    pytest.param(((AVA, LA), None), AVA, [_row(AVA), _row(LA)], "1",
                 [_hears("Ava's mom", "anyone else")], False, id="nobody, then the same person"),
    pytest.param(((), None), FALLBACK_CALLER, [("", "Nana", LA.number)], "1",
                 [_hears("Nana", "anyone else")], True, id="first list"),
    pytest.param(((AVA,), "ava1"), AVA, [("ava1", "", "")], "1",
                 ["Remove Ava's mom? " + _stop("Ava's mom"), _hears("Grandma-La", "anyone else")],
                 True, id="emptied, removed row still chosen"),
    pytest.param(((AVA,), None), AVA, [("ava1", "", "")], "",
                 ["Remove Ava's mom? " + _stop("Ava's mom"), _hears("Grandma-La", "anyone else")],
                 True, id="emptied, nobody chosen"),
    pytest.param(((LA,), "la1"), LA, [("la1", "", "")], "1",
                 ["Remove Grandma-La? " + _stop("Grandma-La"), _hears("Grandma-La", "anyone else")],
                 False, id="emptied, the fallback has the same name"),
])
def test_phone_line_asks_when_the_listener_comes_or_goes_with_the_list(
        dash, client, line, to, rows, reply, asks, stops):
    _save_line(dash, *line[0], reply=line[1])
    rec = _child_message(dash, to)
    assert _questions(dash, client, rows, reply) == asks
    assert _post_phone(client, _phone(*rows, reply=reply)).status_code == 303
    assert dash.store.recordings.get(rec).status is (RecStatus.WITHHELD if stops else RecStatus.LIVE)


def test_unmarked_messages_are_not_for_someone_chosen_after_nobody(dash, client):
    _save_line(dash, AVA, LA)
    rec = _child_message(dash)
    assert _post_phone(client, _phone(_row(AVA), _row(LA), reply="2")).status_code == 303
    assert _withheld_in_cloud(dash) == {rec}


def test_grandma_la_keeps_her_messages_when_the_list_is_emptied_and_made_again(dash, client):
    _save_line(dash, LA, reply="la1")
    rec = _child_message(dash, LA)
    for rows in ([("la1", "", "")], [("", LA.name, LA.number)]):
        assert _post_phone(client, _phone(*rows, reply="1")).status_code == 303
    assert dash.store.settings.phone_line.reply_contact not in (None, "la1", "default")
    assert not _withheld_in_cloud(dash) and dash.store.recordings.get(rec).status is RecStatus.LIVE


def test_messages_without_a_caller_stay_with_the_listener_they_counted_for(dash, client):
    _save_line(dash, AVA, reply="ava1")
    rel = "recordings/allowed_callers/late.wav"
    _sound(dash, rel)
    rec = dash.store.recordings.put(Slot.ALLOWED_CALLERS, rel, caller_id="default")
    assert _post_phone(client, _phone(("ava1", "Ben", AVA.number))).status_code == 303
    ben = dash.store.settings.phone_line.callers[0]
    assert _post_phone(client, _phone(_row(ben), reply="1")).status_code == 303
    m = describe_messages(dash.store, [dash.store.recordings.get(rec.id)])[rec.id]
    assert (m.name, m.state) == (AVA.name, "removed")


def test_a_new_name_leaves_the_messages_with_the_old_name(dash, client):
    _save_line(dash, AVA, LA, reply="la1")
    rel = "recordings/allowed_callers/hi.wav"
    _sound(dash, rel)
    rec = dash.store.recordings.put(Slot.ALLOWED_CALLERS, rel, caller_id="ava1")
    assert _post_phone(client, _phone(("ava1", "Ben", AVA.number), _row(LA), reply="2")).status_code == 303
    m = describe_messages(dash.store, [dash.store.recordings.get(rec.id)])[rec.id]
    assert (m.name, m.state) == (AVA.name, "removed")


def test_a_new_name_does_not_inherit_the_childs_messages(dash, client):
    _save_line(dash, AVA, LA, reply="ava1")
    r = _post_phone(client, _phone(("ava1", "Ben", AVA.number), _row(LA), reply="1"))
    assert r.headers["location"] == "/settings?msg=phone_line_no_listener"
    assert dash.store.settings.phone_line.reply_contact is None
    assert "nobody hears your child's messages now" in html.unescape(client.get(r.headers["location"]).text)


def test_phone_line_same_new_row_sent_twice(dash, client):
    seen, data = _seen(client), _phone(EMPTY, ("", "Ben", "5553456789"), reply="2")
    assert _post_phone(client, data, seen).status_code == 303
    line = dash.store.settings.phone_line
    r = _post_phone(client, data, seen)
    assert r.status_code == 303 and r.headers["location"] == "/settings?msg=saved"
    assert dash.store.settings.phone_line == line
    assert len(dash.store.events.query("settings_changed")) == 1


@pytest.mark.parametrize("number", ["5553456789", "123"])
def test_phone_line_outdated_tab(dash, client, number):
    _save_line(dash, AVA, reply="ava1")
    seen = _seen(client)
    assert AVA.number[2:] not in seen
    _save_line(dash, AVA, LA, reply="la1")
    before = dash.store.settings.phone_line
    r = _post_phone(client, _phone(_row(AVA), ("", "Ben", number), reply="1"), seen)
    assert r.status_code == 400 and dash.store.settings.phone_line == before
    assert ("Phone line: the list was changed in another tab or on another device, so nothing "
            "was saved. The current list is shown below") in r.text
    assert _phone_rows(r.text) == ([_row(AVA), _row(LA)], "2")


def test_phone_line_event_and_message_only_when_changed(dash, client):
    _post_phone(client, _phone(("", AVA.name, AVA.number)))
    assert [e.payload for e in dash.store.events.query("settings_changed")] == [
        {"keys": ["phone_line"]}]
    r = _post_phone(client, _phone(*map(_row, dash.store.settings.phone_line.callers)))
    assert r.headers["location"] == "/settings?msg=saved"
    assert len(dash.store.events.query("settings_changed")) == 1


@pytest.mark.parametrize("rows,msg", [
    ([_row(AVA), ("", "Ben", "5553456789")], "phone_line_new_names"),
    ([("ava1", "Ava's dad", AVA.number)], "phone_line_new_names"),
    ([("ava1", AVA.name, "5553456789")], "phone_line_saved"),
    ([_row(LA)], "phone_line_saved"),
])
def test_phone_line_mentions_voicing_only_for_new_names(dash, client, rows, msg):
    _save_line(dash, AVA, LA)
    r = _post_phone(client, _phone(*rows))
    assert r.headers["location"] == f"/settings?msg={msg}"
    note = ("New names are usually voiced within a day. If spoken phrases wait for your OK, "
            "they then wait in Approvals.")
    t = client.get(r.headers["location"]).text
    assert "Phone line saved." in t and (note in t) == (msg == "phone_line_new_names")


def test_phone_line_and_other_settings_are_saved_apart(dash, client):
    _save_line(dash, AVA, reply="ava1")
    line = dash.store.settings.phone_line
    assert client.post("/settings", _form()).status_code == 303
    assert dash.store.settings.phone_line == line
    before = dash.store.settings.as_dict()
    _post_phone(client, _phone(_row(LA)))
    after = dash.store.settings.as_dict()
    assert [k for k in after if after[k] != before[k]] == ["phone_line"]


def test_phone_line_needs_login_and_csrf(dash, client):
    data = _phone(_row(AVA))
    assert client.post(PHONE, data, token="wrong").status_code == 403
    r = dash.client().post(PHONE, data, page="/login")
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert dash.store.settings.phone_line.callers == ()


def test_phone_line_card_explains_itself(dash, client):
    t = client.get("/settings").text
    assert EMPTY_LIST_WARNING in t and FALLBACK in t
    assert ("To remove someone, clear both the name and the number, then save. A new name counts as a "
            "new person. The old person's messages stop playing and stay in the archive under the old "
            "name.") in t
    assert "Someone new hears only messages recorded for them." in t
    assert "Messages left with a private link go to the Cloudflare account, not to Twilio." in t
    assert ("Names and numbers go to your family's own Cloudflare account and to Twilio, the "
            "phone service. They are used to recognize callers, greet them by name and text "
            "whoever hears your child's messages. Names also go to Microsoft, which makes the box's "
            "voice. Nothing from "
            "this list goes to Claude.") in t
    _save_line(dash, AVA)
    t = client.get("/settings").text
    assert EMPTY_LIST_WARNING not in t and FALLBACK not in t


def test_phone_line_text_is_escaped(dash, client):
    nasty = '"><script>x</script>'
    r = _post_phone(client, _phone((nasty, nasty, nasty)))
    assert r.status_code == 400 and "<script>x" not in r.text
    assert _phone_rows(r.text)[0] == [(nasty, nasty, nasty)]
    _save_line(dash, Caller("q", '"Q" & co', "+15553456789"))
    assert "&#34;Q&#34; &amp; co" in client.get("/settings").text


PAGE = "https://box.example.test/messages/"
LINK_ON = replace(AVA, link="c" * 64)
NOT_YET = ("Private links need an updated phone line. If you just updated it, wait a minute and "
           "reload this page.")
OLD_LINK = "The old link stops working within a minute or so while the box is online."
STALE = "No successful sync for a while: the cloud isn't getting updates"
OUTDATED = ("Phone line: the list was changed in another tab or on another device, so nothing was "
            "saved. The current list is shown below")


def _links(t):
    """The phone line card, with the link forms that follow it."""
    return re.search(r'id="phone-line".*?(?=<form [^>]*action="/settings/password")', t, re.S)[0]


def _link_rows(t):
    """(saved name, the link's state, the buttons' accessible names) of each saved caller."""
    return [(html.unescape(re.search(r'data-saved="([^"]*)"', row)[1]),
             re.search(r'Private link: <span class="chip">(\w+)</span>', row)[1],
             [html.unescape(b) for b in re.findall(r'<button [^>]*aria-label="([^"]*)"', row)])
            for row in re.findall(r"<fieldset>(.*?)</fieldset>", _links(t), re.S) if "data-saved" in row]


def _link_forms(t):
    """{(caller id, action): (what the row showed, the question it asks first)}"""
    out = {}
    for tag, cid, body in re.findall(rf'(<form [^>]*action="{PHONE}/(\w+)/link"[^>]*>)(.*?)</form>',
                                     _links(t), re.S):
        action, shown = (re.search(rf'name="{n}" value="(\w*)"', body)[1] for n in ("action", "shown"))
        ask = re.search(r'data-confirm="([^"]*)"', tag)
        out[cid, action] = shown, ask and ask[1]
    return out


def _post_link(client, caller_id, action="create", shown=None, **kw):
    """Press the button on a page opened just now, or on one where the row `shown` a link or not."""
    if shown is None:
        shown = _link_forms(client.get("/settings").text).get((caller_id, action), ("",))[0]
    return client.post(f"{PHONE}/{caller_id}/link", {"action": action, "shown": shown}, **kw)


def _secret(t):
    """What follows the # in the address shown on the page."""
    return re.search(rf'id="link-address">{re.escape(PAGE)}#([^<]*)</p>', t)[1]


def test_private_links_lists_the_saved_callers(dash, client):
    set_message_page(dash, PAGE)
    _save_line(dash, LINK_ON, NANA, replace(POP, link=None))
    dash.store.settings.child_name = "Ada"
    t = client.get("/settings").text
    assert ("A private link lets someone leave a message from their phone's browser, without "
            "calling and without a phone number here. Send it only to that person: anyone who has it can leave a message as "
            "them. The link of whoever hears Ada's messages also plays the latest one.") in _links(t)
    assert _link_rows(t) == [
        ("Ava's mom", "On", ["Replace link for Ava's mom", "Turn off link for Ava's mom"]),
        ("Nana", "On", ["Replace link for Nana", "Turn off link for Nana"]),
        ("Pop", "None", ["Create link for Pop"])]
    assert NOT_YET not in t and 'id="link-address"' not in t
    assert "a" * 64 not in t and "c" * 64 not in t


def test_settings_say_who_has_neither_a_number_nor_a_link(dash, client):
    _save_line(dash, Caller("b", "Ben", ""), Caller("l", "Lia", "", link="c" * 64),
               Caller("p", "Pat", "+15553456789"))
    t = html.unescape(client.get("/settings").text)
    assert re.findall(r"(\w+) has no phone number and no private link, so they can't leave", t) == ["Ben"]


def test_private_links_without_saved_callers(dash, client):
    set_message_page(dash, PAGE)
    t = client.get("/settings").text
    assert _link_forms(t) == {} and "data-saved" not in t
    row = re.search(r"<fieldset>(.*?)</fieldset>", _links(t), re.S)[1]
    assert "Save the list first to create a private link." in row and "<button" not in row


@pytest.mark.parametrize("page", [None, ""])
def test_private_links_need_a_phone_line_that_has_them(dash, client, page):
    set_message_page(dash, page)
    _save_line(dash, LINK_ON, POP)
    before = dash.store.settings.phone_line
    t = client.get("/settings").text
    assert NOT_YET in _links(t) and _link_forms(t) == {}
    assert " link</button>" not in t and "Private link:" not in t
    r = _post_link(client, "ava1")
    assert r.status_code == 303 and r.headers["location"] == "/settings#phone-line"
    assert dash.store.settings.phone_line == before


@pytest.mark.parametrize("page", [PAGE, None])
def test_private_links_say_when_the_box_is_not_syncing(dash, client, page):
    for minutes, stale in ((9, False), (11, True)):
        set_message_page(dash, page, minutes=minutes)
        assert (STALE in html.unescape(_links(client.get("/settings").text))) == stale
        assert (STALE in html.unescape(client.get("/").text)) == stale


def test_private_link_buttons_belong_to_their_own_forms(dash, client):
    """Inside the list's form, a button without its own form would save the list."""
    set_message_page(dash, PAGE)
    _save_line(dash, LINK_ON, replace(POP, link=None))
    t = client.get("/settings").text
    buttons = re.findall(r'<button form="([^"]*)"[^>]*>\w+(?: off)? link</button>', t)
    assert buttons == ["link-ava1-create", "link-ava1-off", "link-pop1-create"]
    assert re.findall(r'<form class="link" id="([^"]*)"', t[t.index("Recent unknown"):]) == buttons


def test_phone_line_names_carry_what_the_confirmation_needs(dash, client):
    _save_line(dash, LINK_ON, replace(POP, link=None))
    for r in (client.get("/settings"),
              _post_phone(client, _phone(("ava1", "", "123"), ("pop1", "Bo", ""), ("", "Cy", "")))):
        assert re.findall(r'data-saved="([^"]*)" data-who="([^"]*)" data-number="(\d*)"( data-link)?>',
                          html.unescape(r.text)) == [
            ("Ava's mom", "Ava's mom", AVA.number[1:], " data-link"), ("Pop", "Pop", "", "")]


def test_private_links_ask_before_a_link_stops(dash, client):
    set_message_page(dash, PAGE)
    _save_line(dash, Caller("q", '"Q" & co', "", link="c" * 64), POP, replace(LA, link=None))
    forms = _link_forms(client.get("/settings").text)
    assert forms == {
        ("q", "create"): ("on", "Replace the link for &#34;Q&#34; &amp; co? The one they have "
                                "stops working."),
        ("q", "off"): ("on", "Turn off the link for &#34;Q&#34; &amp; co? They can&#39;t leave "
                             "messages with it any more."),
        ("pop1", "create"): ("on", "Replace the link for Pop? The one they have stops working."),
        ("pop1", "off"): ("on", "Turn off the link for Pop? They can&#39;t leave messages with it "
                                "any more."),
        ("la1", "create"): ("", None)}


@pytest.mark.parametrize("saved,action,shown", [
    (NANA, "create", ""), (replace(NANA, link=None), "create", "on"), (NANA, "off", "")])
def test_private_link_from_an_older_tab_changes_nothing(dash, client, saved, action, shown):
    set_message_page(dash, PAGE)
    _save_line(dash, saved)
    before = dash.store.settings.phone_line
    r = _post_link(client, "nana1", action, shown)
    assert r.status_code == 400 and OUTDATED in r.text
    assert 'id="new-link"' not in r.text and PAGE not in r.text
    assert _link_rows(r.text) == _link_rows(client.get("/settings").text)
    assert dash.store.settings.phone_line == before
    assert dash.store.events.query("settings_changed") == []


def test_private_links_tell_callers_with_the_same_name_apart(dash, client):
    set_message_page(dash, PAGE)
    _save_line(dash, LA, NANA, replace(POP, name="Nana", link=None))
    t = client.get("/settings").text
    assert _link_rows(t) == [
        ("Grandma-La", "None", ["Create link for Grandma-La"]),
        ("Nana", "On", ["Replace link for Nana (caller 2)", "Turn off link for Nana (caller 2)"]),
        ("Nana", "None", ["Create link for Nana (caller 3)"])]
    assert "for Nana (caller 2)?" in _link_forms(t)["nana1", "off"][1]
    assert re.findall(r'data-who="([^"]*)"', t) == ["Grandma-La", "Nana (caller 2)", "Nana (caller 3)"]
    assert "Private link for Nana (caller 3)</h2>" in _post_link(client, "pop1").text


def test_reloading_a_new_link_does_not_post_again():
    assert 'history.replaceState(null,"","/settings");' in JS


@pytest.mark.parametrize("caller", [replace(NANA, link=None), NANA, replace(LINK_ON, hold=True, per_day=3)])
def test_private_link_is_created_and_shown_once(dash, client, caplog, caller):
    set_message_page(dash, PAGE)
    _save_line(dash, LA, caller, POP, reply="la1")
    with caplog.at_level(logging.DEBUG):
        r = _post_link(client, caller.id)
        later = [client.get(p).text for p in ("/settings", "/", "/recordings")]
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    secret = _secret(r.text)
    link = sha256(secret.encode()).hexdigest()
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", secret) and r.text.count(secret) == 1
    assert dash.store.settings.phone_line == PhoneLine((LA, replace(caller, link=link), POP), "la1")
    assert ("It starts working within a minute or so while the box is online. This link is shown "
            "only now. You can send it again from the chat, or create a new one.") in r.text
    assert (OLD_LINK in r.text) == bool(caller.link)
    assert "<h1>Settings</h1>" in r.text and 'action="/settings/phone-line"' in r.text
    assert f'name="phone_line_seen" value="{_seen(client)}"' in r.text
    events = dash.store.events.query("settings_changed")
    assert [e.payload for e in events] == [{"keys": ["phone_line"]}]
    everything = [*later, caplog.text, *(str(e) for e in dash.store.events.query())]
    assert not [t for t in everything if secret in t or link in t]


def test_private_link_buttons_say_whose_it_is(dash, client):
    set_message_page(dash, PAGE)
    _save_line(dash, Caller("q", '"Q" & co', ""))
    t = _post_link(client, "q").text
    shown = t[t.index('id="new-link"'):t.index("Quiet hours")]
    assert _text(re.search(r'<h2 tabindex="-1">(.*?)</h2>', shown)[1]) == 'Private link for "Q" & co'
    assert re.findall(r'<button [^>]*aria-label="([^"]*)"[^>]*>(.*?)</button>', shown) == [
        ("Share link for &#34;Q&#34; &amp; co", "Share link"),
        ("Copy link for &#34;Q&#34; &amp; co", "Copy")]
    assert re.search(r'<p [^>]*id="link-msg" role="status"', shown)


def test_private_link_is_turned_off(dash, client):
    set_message_page(dash, PAGE)
    _save_line(dash, LINK_ON, NANA, reply="ava1")
    for _ in range(2):
        r = _post_link(client, "ava1", "off")
        assert r.status_code == 303 and r.headers["location"] == "/settings?msg=link_off"
        assert dash.store.settings.phone_line == PhoneLine((AVA, NANA), "ava1")
        assert [e.payload for e in dash.store.events.query("settings_changed")] == [
            {"keys": ["phone_line"]}]
    t = client.get(r.headers["location"]).text
    assert "The link is off. It stops working within a minute or so while the box is online." in t
    assert _link_rows(t)[0] == ("Ava's mom", "None", ["Create link for Ava's mom"])


def test_private_link_refuses_what_it_does_not_know(dash, client):
    set_message_page(dash, PAGE)
    _save_line(dash, LINK_ON)
    before = dash.store.settings.phone_line
    for action in ("create", "off"):
        for caller_id in ("gone1", "default"):
            r = _post_link(client, caller_id, action)
            assert r.status_code == 303 and r.headers["location"] == "/settings?msg=not_found"
        assert _post_link(client, "ava1", action, "on", token="wrong").status_code == 403
        r = _post_link(dash.client(), "ava1", action, "on", page="/login")
        assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert _post_link(client, "ava1", "x").status_code == 404
    assert dash.store.settings.phone_line == before
    assert dash.store.events.query("settings_changed") == []


# -- calls from people who are not on the list


def _rejected(dash, caller, **ago):
    ts = dash.clock() - timedelta(**ago)
    dash.store.events.append("phone_rejected", {
        "call_id": "CA1", "caller": caller, "called_at": ts.isoformat()}, ts=ts)


def _unknown(client):
    t = client.get("/settings").text
    section = t[t.index("Recent unknown callers"):t.index("Change password")]
    return [tuple(html.unescape(c) for c in re.findall(r"<td>(.*?)</td>", row))
            for row in re.findall(r"<tr>(<td>.*?)</tr>", section, re.S)]


def test_unknown_callers_are_grouped_newest_first(dash, client):
    assert "No unknown callers in the last 90 days." in client.get("/settings").text
    _save_line(dash, AVA)
    _rejected(dash, "+15553456789", days=3)
    _rejected(dash, None, days=2)
    _rejected(dash, "+15554567890", days=1)
    _rejected(dash, {"odd": 1}, hours=5)        # not text: counts as hidden
    _rejected(dash, "+15553456789", hours=1)
    _rejected(dash, AVA.number, minutes=5)      # on the list by now
    _rejected(dash, "+15559999999", days=91)    # too long ago
    assert _unknown(client) == [
        ("+15553456789", "Tue Mar 10 09:00", "2"),
        ("Hidden number", "Tue Mar 10 05:00", "2"),
        ("+15554567890", "Mon Mar 09 10:00", "1")]
    dash.store.settings.timezone = "America/Chicago"
    assert _unknown(client)[0][1] == "Tue Mar 10 08:00"


def test_unknown_callers_shows_twenty_at_most(dash, client):
    for i in range(22):
        _rejected(dash, f"+1555300{i:04}", minutes=i)
    assert [row[0] for row in _unknown(client)] == [f"+1555300{i:04}" for i in range(20)]


def test_settings_page_survives_an_unreadable_call_log(dash, client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db gone")

    monkeypatch.setattr(dash.store.events, "query", boom)
    r = client.get("/settings")
    assert r.status_code == 200 and "Unavailable." in r.text


# -- the callers' messages -------------------------------------------------------------------

BEN = Caller("ben1", "Ben", "+15553456789")
PLAYS = "plays on the red button"
REPLACED = "replaced by a newer one from the same caller"
REMOVED = "from someone no longer on the list, so it doesn't play"
NO_SOUND = "can't play: its sound file is missing"


def _message(dash, rec_id, caller_id=None, stored=None, *, sound=True, held=False,
             slot=Slot.ALLOWED_CALLERS, **ago):
    rel = f"recordings/{slot.value}/{rec_id}.wav"
    if sound:
        dash.media(rel, b"RIFF")
    return dash.store.recordings.put(
        slot, rel, rec_id=rec_id, caller_id=caller_id, held=held,
        created_at=dash.clock() - timedelta(**ago), meta={"caller_name": stored})


def _text(fragment):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _history(client):
    """(who, status) of each row in the history, newest first."""
    t = client.get("/recordings").text
    rows = re.findall(r"<tr>(<td>.*?)</tr>", t[t.index("<h2>History"):], re.S)
    cells = [re.findall(r"<td>(.*?)</td>", row, re.S) for row in rows]
    return [(_text(c[1]), _text(c[2])) for c in cells]


def _home_messages(client):
    t = client.get("/").text
    card = t[t.index("<h2>Messages"):]
    return [_text(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", card[:card.index("</div>")], re.S)]


def test_messages_show_who_left_them_and_which_ones_play(dash, client):
    _save_line(dash, AVA, BEN, reply="ben1")
    _message(dash, "ava_old", "ava1", "Ava's mom", hours=5)
    _message(dash, "ava_new", "ava1", "Old name", hours=1)
    _message(dash, "ben_held", "ben1", "Ben", hours=2)
    dash.store.recordings.withhold("ben_held")
    _message(dash, "cleo", "cleo1", "Cleo", hours=3)
    _message(dash, "nameless", "gone1", hours=4)
    assert _history(client) == [
        ("Ava's mom", PLAYS), ("Ben", "withheld"), ("Cleo", REMOVED),
        ("Someone not on the list", REMOVED), ("Ava's mom", REPLACED)]
    t = client.get("/recordings").text
    section = t[t.index("<h2>Messages for your child"):t.index("<h2>History")]
    assert "Ava&#39;s mom" in section and "Cleo" not in section
    assert "/recordings/ava_new/withhold" in section and "ava_old" not in section


def test_old_messages_belong_to_the_reply_contact_or_grandma_la(dash, client):
    """Like the box, which announces them that way."""
    _message(dash, "old", None, hours=2)
    assert _history(client) == [("Grandma-La", PLAYS)]
    _save_line(dash, AVA, BEN)
    assert _history(client) == [("Grandma-La", PLAYS)]
    _save_line(dash, AVA, BEN, reply="ben1")
    assert _history(client) == [("Ben", PLAYS)]
    _message(dash, "ben_new", "ben1", "Ben", hours=1)
    assert _history(client) == [("Ben", PLAYS), ("Ben", REPLACED)]


def test_home_covers_every_callers_message(dash, client):
    assert "No messages for your child." in _home_messages(client)
    _save_line(dash, AVA, BEN)
    _message(dash, "ava", "ava1", hours=2)
    _message(dash, "ben", "ben1", hours=1)
    _message(dash, "cleo", "cleo1", "Cleo")
    dash.store.recordings.mark_heard("ben")
    lines = _home_messages(client)
    assert lines[:2] == ["Ben: heard", "Ava's mom: new, not heard yet"]
    assert not any("Cleo" in line for line in lines)


def test_message_without_its_sound_is_not_called_new(dash, client):
    """The red light ignores it too."""
    _save_line(dash, AVA)
    _message(dash, "ava", "ava1", sound=False)
    assert _history(client) == [("Ava's mom", NO_SOUND)]
    assert _home_messages(client)[0] == f"Ava's mom: {NO_SOUND}"


def test_archive_shows_the_callers_names(dash, client):
    _save_line(dash, AVA)
    _message(dash, "ava", "ava1")
    _message(dash, "cleo", "cleo1", "Cleo")
    t = html.unescape(client.get("/archive?kind=recordings").text)
    assert "<b>Ava's mom</b>" in t and "<b>Cleo</b>" in t and "Grandma-La" not in t
    assert PLAYS in t and REMOVED in t


def test_message_names_are_escaped_and_numbers_stay_hidden(dash, client):
    _save_line(dash, Caller("caller_q1", '"Q" & co', "+15553456789"), reply="caller_q1")
    _message(dash, "q", "caller_q1")
    _message(dash, "gone", "caller_gone1", "<i>Z")
    dash.populate()
    for page in ("/", "/recordings", "/archive?kind=recordings"):
        t = client.get(page).text
        assert "&#34;Q&#34; &amp; co" in t and "<i>" not in t, page
        assert page == "/" or "&lt;i&gt;Z" in t
        assert "5553456789" not in t and "caller_q1" not in t and "caller_gone1" not in t, page


def test_childs_message_names_who_hears_it(dash, client, items):
    dash.store.recordings.mark_published(items["child"].id)
    _save_line(dash, BEN, reply="ben1")
    assert "Published to Ben's line" in client.get("/recordings").text
    assert "published to Ben" in client.get("/").text
    _save_line(dash, BEN)
    for page in ("/recordings", "/"):
        t = client.get(page).text
        assert "ublished" in t and "ublished to" not in t and "None" not in t, page


def test_unreadable_messages_are_not_reported_as_none(dash, client, monkeypatch):
    def boom(line):
        raise RuntimeError("db gone")

    monkeypatch.setattr(dash.store.recordings, "caller_messages", boom)
    for page in ("/", "/recordings"):
        r = client.get(page)
        assert r.status_code == 200 and "Messages unavailable." in r.text, page
        assert "No messages for" not in r.text, page


# -- asking the box to record a message --------------------------------------------------------

REQUEST = "/recordings/request"
BUTTON = f'action="{REQUEST}"'
WAITING = "Asked at 10:00. Waiting for the box to start. Reload this page to check."
MISSED = "The box didn't pick up the request from 10:00. You can ask again."
QUIET_NOTE = "It's quiet hours, so the box won't record now."


def _recordings(client):
    return html.unescape(client.get("/recordings").text)


def test_record_button_adds_one_request(dash, client):
    _save_line(dash, AVA, BEN, reply="ben1")
    t = _recordings(client)
    assert BUTTON in t and "Record a message for Ben" in t and "10:00" not in t
    assert "can also start one by holding the red button for about 3 seconds." in t
    assert BUTTON not in client.get("/").text
    r = client.post(REQUEST, page="/recordings")
    assert r.status_code == 303 and r.headers["location"] == "/recordings"
    first = dash.store.requests.pending(RECORD_MESSAGE)
    t = _recordings(client)
    assert WAITING in t and BUTTON not in t
    client.post(REQUEST)
    assert dash.store.requests.latest(RECORD_MESSAGE) == first


def test_record_request_never_redirects_elsewhere(client):
    r = client.post(REQUEST, {"next": "https://evil.example/"},
                    headers={"referer": "http://testserver//evil.example"})
    assert r.headers["location"] == "/recordings"


def test_record_request_needs_login_and_csrf(dash, client):
    assert client.post(REQUEST, token="wrong").status_code == 403
    r = dash.client().post(REQUEST, page="/login")
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert dash.store.requests.latest(RECORD_MESSAGE) is None


def test_record_button_needs_someone_to_hear_it(dash, client):
    assert "Record a message for Grandma-La" in _recordings(client)  # no list yet
    _save_line(dash, AVA)
    t = _recordings(client)
    assert BUTTON not in t and "Record a message for" not in t
    assert "Nobody is chosen to hear your child's messages." in t
    assert '<a href="/settings">Choose someone in Settings</a>' in t


@pytest.mark.parametrize("status,shown", [
    (RequestStatus.STARTED, "The box started at 10:01. If your child left a message, it's on this page."),
    (RequestStatus.DROPPED_STALE, "The box couldn't start the recording you asked for at 10:00. "
                                  "It may have been busy or restarted, or the parent buttons were held. "
                                  "You can ask again."),
    (RequestStatus.DROPPED_QUIET, "The request from 10:00 was dropped because of quiet hours."),
    (RequestStatus.DROPPED_NO_CONTACT, "The request from 10:00 was dropped because nobody was "
                                       "chosen to hear your child's messages."),
])
def test_record_request_outcome(dash, client, status, shown):
    req = dash.store.requests.add(RECORD_MESSAGE)
    dash.clock.advance(minutes=1)
    dash.store.requests.finish(req.id, status)
    t = _recordings(client)
    assert shown in t and BUTTON in t and "Waiting for the box" not in t
    dash.store.settings.timezone = "America/Chicago"
    assert shown.replace("10:0", "09:0") in _recordings(client)
    dash.clock.advance(days=1)
    assert "The box" not in _recordings(client) and "request from" not in _recordings(client)


def test_request_the_box_never_picked_up(dash, client):
    dash.store.requests.add(RECORD_MESSAGE)
    dash.clock.advance(minutes=5)
    assert WAITING in _recordings(client)
    dash.clock.advance(seconds=1)
    t = _recordings(client)
    assert MISSED in t and WAITING not in t and BUTTON in t
    client.post(REQUEST)
    t = _recordings(client)
    assert "Asked at 10:05" in t and MISSED not in t and BUTTON not in t


def test_waiting_request_shows_across_the_start_of_the_day(dash, client):
    dash.clock.set_local(2026, 3, 11, 5, 58)  # the box day starts at 06:00
    dash.store.requests.add(RECORD_MESSAGE)
    dash.clock.advance(minutes=3)
    t = _recordings(client)
    assert "Asked at 05:58" in t and BUTTON not in t


def test_quiet_hours_are_mentioned_by_the_button(dash, client):
    assert QUIET_NOTE not in _recordings(client)
    dash.clock.set_local(2026, 3, 10, 19, 30)
    t = _recordings(client)
    assert QUIET_NOTE in t and BUTTON in t


def test_contact_card(dash, client):
    assert "/contact.vcf" not in client.get("/").text
    assert client.get("/contact.vcf").status_code == 404
    set_phone_number(dash, "+15555550123")
    dash.store.settings.child_name = "Bud's, Jr; <b>"
    r = client.get("/contact.vcf")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/vcard")
    assert "attachment" in r.headers["content-disposition"]
    assert r.text.split("\r\n") == [
        "BEGIN:VCARD", "VERSION:3.0", r"N:;Bud's\, Jr\; <b>;;;", r"FN:Bud's\, Jr\; <b>",
        "item1.TEL;TYPE=X-Voicemail:+15555550123", "item1.X-ABLabel:Voicemail", "END:VCARD", ""]
    page = client.get("/").text
    assert 'href="/contact.vcf"' in page and f'data-card="{escape(r.text)}"' in page
    # The browser would save the login page as contact.vcf once the session has ended.
    assert 'download="contact.vcf"' not in page


@pytest.mark.parametrize("slot", [Slot.ALLOWED_CALLERS, Slot.CHILD_USER])
def test_pages_render_with_a_held_message(dash, client, items, slot):
    rec = dash.store.recordings.put(slot, "recordings/held.wav", held=True)
    for p in ("/", "/approvals", "/recordings", "/archive?kind=recordings", "/mood", "/stats",
              "/reprint", "/settings"):
        assert client.get(p).status_code == 200, p
    assert rec.media in client.get("/recordings").text


WAITS = '<a class="chip warn" href="/approvals">waiting for approval</a>'


_held = partial(_message, held=True)


def test_approvals_lists_held_messages_first(dash, client, items):
    _save_line(dash, AVA, reply="ava1")
    _held(dash, "ava_msg", "ava1", "Old name", hours=3)
    _held(dash, "cleo_msg", "cleo1", "Cleo", hours=2)
    _held(dash, "own_msg", slot=Slot.CHILD_USER, hours=1)
    t = html.unescape(client.get("/approvals").text)
    order = ["From Ava's mom", "From Cleo", "From your child to Ava's mom", "The Kind Cloud"]
    assert [t.index(s) for s in order] == sorted(t.index(s) for s in order)
    for rec_id, who, at in (("ava_msg", "Ava's mom", "07:00"), ("cleo_msg", "Cleo", "08:00"),
                            ("own_msg", "your child to Ava's mom", "09:00")):
        card = t[t.index(f'id="message-{rec_id}"'):]
        card = card[:card.index("</div></div>")]
        label = re.search(r'aria-label="Play the (message from [^"]+)"', card).group(1)
        assert label.startswith(f"message from {who}, ") and at in label and at in card
        assert f"/{rec_id}.wav" in card
        for action in ("approve", "reject"):
            assert f'action="/recordings/{rec_id}/{action}"' in card
            assert f'aria-label="{action.capitalize()} the {label}"' in card
    assert "5551234567" not in t


def test_held_child_message_with_nobody_to_hear_it(dash, client):
    _save_line(dash, AVA)
    _held(dash, "own_msg", slot=Slot.CHILD_USER)
    assert "From your child <span" in client.get("/approvals").text


def test_held_messages_are_counted_as_waiting(dash, client, items):
    _held(dash, "one")
    _held(dash, "two", slot=Slot.CHILD_USER)
    assert 'Approvals <span class="chip warn">4</span>' in client.get("/settings").text
    assert "4 item(s) waiting" in client.get("/").text


def test_approvals_text_with_only_a_held_message(dash, client):
    dash.store.settings.holds = []
    _held(dash, "one")
    t = client.get("/approvals").text
    assert "New items don't wait for approval. The ones below still need your OK." in t
    assert "Nothing waits for approval" not in t and "Nothing is waiting" not in t


def test_approvals_says_when_only_some_callers_wait(dash, client):
    _save_line(dash, replace(AVA, hold=True))
    dash.store.settings.holds = []
    t = client.get("/approvals").text
    assert "These wait for your OK: messages from some callers." in t
    assert "Nothing waits for approval right now." not in t
    assert "wait for approval. The ones below" not in t
    dash.store.settings.holds = ["child", "story", "letter"]
    assert ("These wait for your OK: messages from some callers, your child&#39;s outgoing "
            "messages, stories, letter cards." in client.get("/approvals").text)


@pytest.mark.parametrize("slot", [Slot.ALLOWED_CALLERS, Slot.CHILD_USER])
def test_approve_a_held_message(dash, client, slot):
    _held(dash, "one", slot=slot)
    r = client.post("/recordings/one/approve", page="/approvals")
    assert r.status_code == 303
    assert r.headers["location"] == "/approvals?msg=approved_message"
    assert dash.store.recordings.get("one").live
    assert dash.store.events.query("dashboard_approve")[0].payload == {
        "rec_id": "one", "slot": slot.value}
    t = client.get(r.headers["location"]).text
    assert "Approved." in t and "From " not in t


@pytest.mark.parametrize("slot", [Slot.ALLOWED_CALLERS, Slot.CHILD_USER])
def test_reject_a_held_message(dash, client, slot):
    _held(dash, "one", slot=slot)
    r = client.post("/recordings/one/reject", page="/approvals")
    assert r.status_code == 303 and r.headers["location"] == "/approvals?msg=rejected_message"
    assert "Rejected. It won&#39;t be played." in client.get(r.headers["location"]).text
    assert dash.store.recordings.get("one").status is RecStatus.WITHHELD
    assert dash.store.events.query("dashboard_withhold")[0].payload == {
        "rec_id": "one", "slot": slot.value}
    keys = [i.remote_key for i in dash.store.outbox.pending()]
    assert keys == ([child_withhold_key("one")] if slot is Slot.CHILD_USER else [])


def test_a_stale_approvals_page_changes_nothing(dash, client):
    _held(dash, "approved", "a1")
    _held(dash, "rejected", "b1", slot=Slot.CHILD_USER)
    client.post("/recordings/approved/approve")
    client.post("/recordings/rejected/reject")

    def state():
        return ([(r.id, r.status) for r in dash.store.recordings.history()],
                len(dash.store.events.query()), len(dash.store.outbox.pending()))

    before = state()
    for rec_id in ("approved", "rejected", "nope", "bad%20id"):
        for action in ("approve", "reject"):
            r = client.post(f"/recordings/{rec_id}/{action}")
            assert r.headers["location"] == "/approvals?msg=not_found", (rec_id, action)
    assert state() == before


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_held_message_actions_need_login_and_csrf(dash, client, action):
    _held(dash, "one")
    url = f"/recordings/one/{action}"
    anon = dash.client()
    r = anon.post(url, token="x", page="/login")
    assert r.status_code == 303 and "/login" in r.headers["location"]
    assert client.post(url, token="wrong").status_code == 403
    assert dash.store.recordings.get("one").status is RecStatus.HELD


def test_recordings_and_archive_link_held_messages_to_approvals(dash, client):
    _save_line(dash, AVA, reply="ava1")
    _held(dash, "ava_msg", "ava1")
    _held(dash, "own_msg", slot=Slot.CHILD_USER)
    for page in ("/recordings", "/archive?kind=recordings"):
        t = client.get(page).text
        assert t.count(WAITS) == 2, page
        assert REPLACED not in t, page
    for page in ("/", "/recordings", "/archive?kind=recordings"):
        t = client.get(page).text
        assert "_msg/withhold" not in t, page
    recs = dash.store.recordings.held()
    assert [m.state for m in describe_messages(dash.store, recs).values()] == ["held"]


def test_message_approved_early_shows_no_review_countdown(dash, client):
    _held(dash, "one", slot=Slot.CHILD_USER)
    dash.store.recordings.approve("one")
    for page in ("/recordings", "/"):
        t = client.get(page).text
        assert "data-ends" not in t and "in review" not in t.lower(), page
    t = client.get("/recordings").text
    assert "You approved it" in t and "review window is over" not in t


PENDING_WARNING = "A reply may still play or publish"


def test_rejected_held_child_message_raises_no_withholding_warning(dash, client):
    _held(dash, "one", slot=Slot.CHILD_USER)
    client.post("/recordings/one/reject")
    assert withhold_status(dash.store) == {}
    for page in ("/", "/recordings"):
        t = client.get(page).text
        assert PENDING_WARNING not in t, page
        assert "Withholding pending" not in t and "Cloud confirmation unavailable" not in t, page


def test_withholding_an_approved_message_still_warns(dash, client):
    _held(dash, "one", slot=Slot.CHILD_USER)
    client.post("/recordings/one/approve")
    client.post("/recordings/one/withhold")
    assert withhold_status(dash.store) == {"one": False}
    for page in ("/", "/recordings"):
        assert PENDING_WARNING in client.get(page).text, page


def test_home_says_an_approved_message_was_approved(dash, client):
    _held(dash, "one", slot=Slot.CHILD_USER)
    dash.store.recordings.approve("one")
    t = client.get("/").text
    assert "approved, waiting for the cloud to publish" in t and "review over" not in t


def test_approvals_does_not_call_an_unread_queue_empty(dash, client, monkeypatch):
    def boom():
        raise RuntimeError("db gone")

    dash.store.settings.holds = []
    monkeypatch.setattr(dash.store.recordings, "held", boom)
    t = client.get("/approvals").text
    assert "Messages unavailable." in t and "Nothing waits" not in t


def test_unreadable_holds_are_reported_once(dash, client, monkeypatch, caplog):
    def boom(self):
        raise RuntimeError("db gone")

    monkeypatch.setattr(type(dash.store.settings), "holds", property(boom))
    assert client.get("/approvals").status_code == 200
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == [
        "dashboard: could not load settings"]


NO_NAME_PAGES = ("/", "/approvals", "/recordings", "/settings", "/mood", "/stats", "/reprint",
                 *(f"/archive?kind={k}" for k in ("story", "recordings", "soundboard")),
                 "/?msg=withheld_caller")


def _assert_reads_without_a_name(t: str, page: str) -> None:
    for word in ("the child", "The child"):
        assert word not in t, (page, word)
    assert not re.findall(r'(?:>|(?<!data-child)="|[.!?] )\s*your child.{0,40}', t), page


def test_every_page_without_a_name(dash, client):
    pages = {f"{p} when empty": html.unescape(client.get(p).text) for p in NO_NAME_PAGES}
    dash.populate()
    pages.update({p: html.unescape(client.get(p).text) for p in NO_NAME_PAGES})
    _save_line(dash, AVA, reply="ava1")
    _held(dash, "own_msg", slot=Slot.CHILD_USER)
    dash.store.settings.holds = ["child", "story"]
    pages.update({f"{p} with a line": html.unescape(client.get(p).text) for p in NO_NAME_PAGES})
    r = _post_phone(client, _phone(("", "Ben", "5553456789"), reply=[]))
    pages["phone line error"] = html.unescape(r.text)
    _save_line(dash, AVA)
    pages["nobody hears"] = html.unescape(client.get("/recordings").text)
    for page, t in pages.items():
        _assert_reads_without_a_name(t, page)
    everything = "".join(pages.values())
    for sentence in ("What your child gets today", "Your child's outgoing messages",
                     "Messages for your child", "No messages for your child.",
                     "<h2>Your child's message", "<h2>Your child's world",
                     "Nobody is chosen to hear your child's messages.",
                     "Nobody hears your child's messages", "From your child to Ava's mom",
                     "Withheld. Your child won't hear this message.",
                     "your child's outgoing messages, stories",
                     "choose who hears your child's messages, or Nobody"):
        assert sentence in everything, sentence


def test_child_name_field_is_empty_until_one_is_saved(dash, client):
    def field():
        return re.search(r'<input id="cn"[^>]*>', client.get("/settings").text).group(0)

    assert 'value=""' in field() and 'placeholder="First name or nickname"' in field()
    assert "required" not in field()
    for typed, saved, shown in (("", "the child", ""), ("Ada", "Ada", "Ada"),
                                ("   ", "the child", "")):
        assert client.post("/settings", _form(child_name=typed)).status_code == 303
        assert dash.store.settings.child_name == saved
        assert f'value="{shown}"' in field()


def test_contact_card_has_the_last_name(dash, client):
    set_phone_number(dash, "+15555550123")
    dash.store.settings.child_last_name = "Love;lace"
    card = client.get("/contact.vcf").text
    assert "\r\nN:;The child;;;\r\nFN:The child\r\n" in card
    assert f'data-card="{escape(card)}"' in client.get("/").text
    dash.store.settings.child_name = "Ada"
    card = client.get("/contact.vcf").text
    assert "\r\nN:Love\\;lace;Ada;;;\r\nFN:Ada Love\\;lace\r\n" in card
    assert f'data-card="{escape(card)}"' in client.get("/").text


def test_last_name_saves_and_stays_out_of_the_log(dash, client):
    assert client.post("/settings", _form(child_last_name=" Lovelace ")).status_code == 303
    assert dash.store.settings.child_last_name == "Lovelace"
    assert 'name="child_last_name" value="Lovelace"' in client.get("/settings").text
    client.post("/settings", _form())
    assert dash.store.settings.child_last_name == "Lovelace"
    r = client.post("/settings", _form(child_last_name="x" * 31))
    assert r.status_code == 400 and "Child&#39;s last name: must be 0..30" in r.text
    client.post("/settings", _form(child_last_name=""))
    assert dash.store.settings.child_last_name == ""
    assert "Lovelace" not in str([e.payload for e in dash.store.events.query("settings_changed")])


def test_contact_card_and_phone_card_without_a_name(dash, client, monkeypatch):
    from zozobox import printer

    set_phone_number(dash, "+15555550123")
    assert "FN:The child" in client.get("/contact.vcf").text
    drawn = []
    real = printer.render_phone_card
    monkeypatch.setattr(printer, "render_phone_card",
                        lambda *a: drawn.append(a[0]) or real(*a))
    client.post("/phone-card", page="/")
    assert drawn == ["The child"]


def test_a_form_without_the_name_field_keeps_the_saved_name(dash, client):
    dash.store.settings.child_name = "Ada"
    form = _form()
    del form["child_name"]
    r = client.post("/settings", page="/settings", data=form)
    assert r.status_code == 400 and dash.store.settings.child_name == "Ada"


def test_an_emptied_name_field_goes_back_to_no_name(dash, client):
    dash.store.settings.child_name = "Ada"
    r = client.post("/settings", page="/settings", data=_form(child_name=""))
    assert r.status_code == 303 and dash.store.settings.child_name == "the child"


ONLY_NEWEST = '<p class="muted">Only the newest approved message from each person plays.</p>'


def test_approvals_says_only_the_newest_plays(dash, client):
    _held(dash, "one", hours=2)
    assert ONLY_NEWEST not in client.get("/approvals").text
    _held(dash, "two", hours=1)
    t = client.get("/approvals").text
    assert t.index(ONLY_NEWEST) < t.index('id="message-one"')


def test_approving_an_already_replaced_message_says_so(dash, client):
    _held(dash, "old", hours=2)
    _held(dash, "new", hours=1)
    client.post("/recordings/new/approve", page="/approvals")
    r = client.post("/recordings/old/approve", page="/approvals")
    assert r.headers["location"] == "/approvals?msg=replaced_message"
    t = client.get(r.headers["location"]).text
    assert "Approved, but a newer message has already replaced it." in t


def test_approving_a_message_from_nobody_known_says_when_a_newer_one_plays_instead(dash, client):
    mom, ana = Caller("m1", "Mom", "+15555550101"), Caller("a1", "Ana", "+15555550102", hold=True)
    dash.store.settings.phone_line = PhoneLine((mom, ana), "m1")
    now = dash.store.now()
    for rec_id, hours in (("old", 3), ("new", 1)):
        dash.store.recordings.put(Slot.ALLOWED_CALLERS, f"{rec_id}.wav", rec_id=rec_id, held=True,
                                  created_at=now - timedelta(hours=hours), caller_id="default")
    dash.store.recordings.put(Slot.ALLOWED_CALLERS, "mom.wav", rec_id="mom", caller_id="m1",
                              created_at=now - timedelta(hours=2))
    r = client.post("/recordings/old/approve", page="/approvals")
    assert r.headers["location"] == "/approvals?msg=replaced_message"
    r = client.post("/recordings/new/approve", page="/approvals")
    assert r.headers["location"] == "/approvals?msg=approved_message"


def test_approving_a_replaced_weather_card_says_so(dash, client):
    dash.store.settings.holds = ["weather"]
    old = dash.store.content.add("weather", safety="passed")
    page = client.get("/approvals").text
    assert old.id in page
    dash.store.settings.holds = []
    dash.store.content.add("weather", safety="passed")
    r = client.post(f"/approvals/{old.id}/approve", page="/approvals")
    assert r.headers["location"] == "/approvals?msg=replaced"
    assert "Approved, but a newer one has already replaced it." in client.get(r.headers["location"]).text


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_approval_colors_are_readable(theme):
    """WCAG AA: Approve, the "waiting for approval" link and the placeholders."""
    themes = re.findall(r":root\{(.*?)\}", CSS, re.S)
    colors = dict(re.findall(r"--(\w+):(#\w+)", themes[theme == "dark"]))

    def luminance(color):
        digits = color.lstrip("#")
        digits = digits if len(digits) == 6 else "".join(2 * d for d in digits)
        channels = [int(digits[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return sum(w * c for w, c in zip((0.2126, 0.7152, 0.0722), linear, strict=True))

    def value(selector):
        color = re.search(re.escape(selector) + r"\{[^}]*?(?<![-\w])color:([^;}]+)", CSS)[1]
        return colors[color[6:-1]] if color.startswith("var(") else color

    for selector, background in (("button.primary", "accent"), (".warn", "bg"),
                                 (".warn", "card"), ("::placeholder", "card")):
        dark, light = sorted((luminance(value(selector)), luminance(colors[background])))
        assert (light + 0.05) / (dark + 0.05) >= 4.5, (selector, background)
