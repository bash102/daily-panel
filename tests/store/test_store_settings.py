import json
from datetime import date, time

import pytest

from zozobox.store import (PRINT_ROTATION, ComfortThing, Location, QuietHours, SettingsError,
                           Store)

from zoneinfo import ZoneInfo
from datetime import datetime

NY = ZoneInfo("America/New_York")


def local(*a):
    return datetime(*a, tzinfo=NY)


def test_defaults(store):
    s = store.settings
    assert s.timezone == "America/New_York"
    assert s.day_start == time(6, 0)
    assert s.rec_cap_s == 30
    assert s.spend_cap_usd == 30
    assert s.review_delay_s == 3600
    assert 0 <= s.handset_volume <= 1 and 0 <= s.speaker_volume <= 1
    assert s.location is None
    assert isinstance(s.quiet_hours, QuietHours)
    assert s.print_rotation == PRINT_ROTATION == ("letter", "weather", "mood", "coloring")


DEFAULT_HOLDS = ("story", "letter", "coloring", "phrase", "soundboard")


def test_new_store_holds_the_default_kinds(store):
    assert store.settings.holds == DEFAULT_HOLDS


@pytest.mark.parametrize("until,holds", [
    ("2026-03-11", DEFAULT_HOLDS),
    ("2026-03-10", ()),
    ("2026-03-09", ()),
    (None, ()),
    ("soon", DEFAULT_HOLDS),
])
def test_old_approval_date_becomes_holds_once(tmp_path, clock, until, holds):
    with Store(tmp_path, clock=clock) as s:
        waiting = s.content.add("story", safety="passed", approval="pending")
        with s.db.tx() as c:
            c.execute("DELETE FROM settings")
            c.execute("INSERT INTO settings(key, value, updated_at) VALUES (?,?,?)",
                      ("approval_required_until", json.dumps(until), "2026-03-01T00:00:00+00:00"))
    for _ in range(2):
        with Store(tmp_path, clock=clock) as s:
            assert s.settings.holds == holds
            assert s.content.get(waiting.id).approval.value == "pending"
            assert s.db.query_one("SELECT value FROM settings WHERE key='approval_required_until'")
        clock.advance(days=10)


def test_holds_are_deduplicated_and_ordered(store):
    store.settings.holds = ["weather", "story", "weather", "child"]
    assert store.settings.holds == ("child", "story", "weather")
    assert store.settings.as_dict()["holds"] == ["child", "story", "weather"]
    with pytest.raises(SettingsError):
        store.settings.holds = ["callers"]


def test_persisted_across_reopen(tmp_path, clock):
    with Store(tmp_path, clock=clock) as s:
        s.settings.set_quiet_hours("20:30", "06:15")
        s.settings.set_location("Home", 40.7, -74.0)
        s.settings.rec_cap_s = 120
        s.settings.timezone = "Europe/London"
        s.settings.day_start = "05:00"
    with Store(tmp_path, clock=clock) as s:
        assert s.settings.quiet_hours == QuietHours(time(20, 30), time(6, 15))
        assert s.settings.location == Location("Home", 40.7, -74.0)
        assert s.settings.rec_cap_s == 120
        assert s.settings.timezone == "Europe/London"
        assert s.settings.day_start == time(5, 0)


@pytest.mark.parametrize(
    "key,value",
    [
        ("rec_cap_s", 0),
        ("rec_cap_s", 301),
        ("rec_cap_s", "30"),
        ("rec_cap_s", True),
        ("rec_cap_s", float("nan")),
        ("handset_volume", -0.1),
        ("speaker_volume", 1.01),
        ("spend_cap_usd", -1),
        ("review_delay_s", -5),
        ("review_delay_s", 1.5),
        ("timezone", "Mars/Olympus"),
        ("timezone", ""),
        ("day_start", "6am"),
        ("day_start", "24:00"),
        ("quiet_hours", ("19:00",)),
        ("quiet_hours", {"start": "19:00", "end": "7"}),
        ("location", {"name": "", "lat": 0, "lon": 0}),
        ("location", {"name": "x", "lat": 91, "lon": 0}),
        ("location", {"name": "x", "lat": 0, "lon": 181}),
        ("holds", "story"),
        ("holds", None),
        ("holds", ["poem"]),
        ("holds", [["story"]]),
        ("units", "kelvin"),
        ("units", None),
        ("nope", 1),
    ],
)
def test_validation_rejects(store, key, value):
    before = store.settings.as_dict()
    with pytest.raises(SettingsError):
        store.settings.set(key, value)
    assert store.settings.as_dict() == before


def test_rec_cap_bounds_accepted(store):
    store.settings.rec_cap_s = 1
    assert store.settings.rec_cap_s == 1
    store.settings.rec_cap_s = 300
    assert store.settings.rec_cap_s == 300


def test_update_is_all_or_nothing(store):
    with pytest.raises(SettingsError):
        store.settings.update({"speaker_volume": 0.2, "rec_cap_s": 999})
    assert store.settings.speaker_volume != 0.2


def test_as_dict_is_json_ready(store):
    import json

    store.settings.set_location("Park", 1.5, 2.5)
    d = store.settings.as_dict()
    assert json.loads(json.dumps(d)) == d
    assert d["location"] == {"name": "Park", "lat": 1.5, "lon": 2.5}
    assert d["quiet_hours"] == {"start": "19:00", "end": "07:00"}


def test_corrupt_stored_value_falls_back_to_default(store):
    with store.db.tx() as c:
        c.execute("INSERT INTO settings VALUES ('speaker_volume', '\"loud\"', 'x')")
    assert store.settings.speaker_volume == 0.7


def test_reset(store):
    store.settings.speaker_volume = 0.1
    store.settings.reset("speaker_volume")
    assert store.settings.speaker_volume == 0.7


def test_quiet_hours_spanning_midnight(store):
    store.settings.set_quiet_hours("19:00", "07:00")
    assert store.settings.is_quiet(local(2026, 3, 10, 19, 0))
    assert store.settings.is_quiet(local(2026, 3, 10, 23, 59))
    assert store.settings.is_quiet(local(2026, 3, 11, 0, 0))
    assert store.settings.is_quiet(local(2026, 3, 11, 6, 59))
    assert not store.settings.is_quiet(local(2026, 3, 11, 7, 0))
    assert not store.settings.is_quiet(local(2026, 3, 10, 18, 59))


def test_quiet_hours_same_day_and_disabled(store):
    store.settings.set_quiet_hours("13:00", "15:00")  # nap time
    assert store.settings.is_quiet(local(2026, 3, 10, 14, 0))
    assert not store.settings.is_quiet(local(2026, 3, 10, 15, 0))
    assert not store.settings.is_quiet(local(2026, 3, 10, 12, 59))
    store.settings.set_quiet_hours("00:00", "00:00")
    assert not store.settings.is_quiet(local(2026, 3, 10, 3, 0))


def test_is_quiet_uses_clock_and_timezone(store, clock):
    clock.set_local(2026, 3, 10, 20, 0)
    assert store.is_quiet()
    # 20:00 New York is 01:00 London: still quiet; 12:00 NY is 16:00 London: not.
    store.settings.timezone = "Europe/London"
    assert store.is_quiet()
    clock.set_local(2026, 3, 10, 12, 0)
    assert not store.is_quiet()


def test_box_day_rolls_at_day_start(store):
    assert store.box_day(local(2026, 3, 10, 5, 59)) == date(2026, 3, 9)
    assert store.box_day(local(2026, 3, 10, 6, 0)) == date(2026, 3, 10)
    assert store.box_day(local(2026, 3, 10, 23, 59)) == date(2026, 3, 10)
    assert store.box_day(local(2026, 3, 11, 1, 0)) == date(2026, 3, 10)
    store.settings.day_start = "00:00"
    assert store.box_day(local(2026, 3, 11, 1, 0)) == date(2026, 3, 11)


def test_box_day_across_dst(store):
    # 2026-03-08 US DST starts at 02:00. 06:00 local is still the boundary.
    assert store.box_day(local(2026, 3, 8, 5, 30)) == date(2026, 3, 7)
    assert store.box_day(local(2026, 3, 8, 6, 30)) == date(2026, 3, 8)


def test_child_name(store):
    assert store.settings.child_name == "the child"
    for raw, saved in (("  Ada ", "Ada"), ("Zoë 🦆/Ann", "Zoë 🦆/Ann"), ("x" * 30, "x" * 30)):
        store.settings.child_name = raw
        assert store.settings.child_name == saved
    for bad in ("", "   ", "x" * 31, "A\nB", "A\tB", "A\x7fB", "A\u2028B", "A\ud800", None, 5):
        with pytest.raises(SettingsError):
            store.settings.child_name = bad
    assert store.settings.child_name == "x" * 30


def test_child_name_is_normalized(store):
    store.settings.child_name = "Zoe\u0308"  # decomposed, as some keyboards send it
    assert store.settings.child_name == "Zo\u00eb"
    store.settings.child_name = "Mary  Ann"
    assert store.settings.child_name == "Mary Ann"
    store.settings.child_name = "x" * 29 + "e\u0308"  # 31 code points, 30 characters
    assert len(store.settings.child_name) == 30


LISTS = ("caregivers", "friends", "comfort_things", "places")


def thing(name="Bear", what=""):
    return {"name": name, "what": what}


def test_lists_default_empty_and_survive_reload(store):
    s = store.settings
    assert all(s.get(k) == () and s.as_dict()[k] == [] for k in LISTS)
    s.caregivers = ["Mama", "Papa"]
    s.comfort_things = [thing("Bear", "a brown bear"), ComfortThing("Blankie", "")]
    s.places = ["the duck pond"]
    again = type(s)(store.db, s._clock)
    assert again.caregivers == ("Mama", "Papa")
    assert again.comfort_things == (ComfortThing("Bear", "a brown bear"),
                                    ComfortThing("Blankie", ""))
    assert again.places == ("the duck pond",)
    d = again.as_dict()
    assert d["caregivers"] == ["Mama", "Papa"] and d["places"] == ["the duck pond"]
    assert d["comfort_things"] == [thing("Bear", "a brown bear"), thing("Blankie")]


def test_lists_are_cleaned_and_deduplicated(store):
    s = store.settings
    s.caregivers = ["  Mama ", "", "mama", "Grandma  La", "Zoe\u0308", "Zo\u00eb"]
    assert s.caregivers == ("Mama", "Grandma La", "Zo\u00eb")
    s.places = [" the  park ", "  ", "The Park"]
    assert s.places == ("the park",)
    s.comfort_things = [thing(" Bear ", " a  bear "), thing("bear", "another")]
    assert s.comfort_things == (ComfortThing("Bear", "a bear"),)


@pytest.mark.parametrize("key, limit, make", [
    ("caregivers", 6, str),
    ("friends", 10, str),
    ("comfort_things", 6, thing),
    ("places", 8, str),
])
def test_list_limits_count_what_is_left_after_cleaning(store, key, limit, make):
    entries = [make(f"n{i}") for i in range(limit)]
    store.settings.set(key, entries + [make("N0")])
    assert len(store.settings.get(key)) == limit
    with pytest.raises(SettingsError, match=str(limit)):
        store.settings.set(key, entries + [make("one more")])
    assert len(store.settings.get(key)) == limit


@pytest.mark.parametrize("line", ["Priya, Omar", "Priya;Omar", "Mama,", "Priya, " * 10])
def test_caregivers_are_one_name_each(store, line):
    with pytest.raises(SettingsError, match="^entry 2: put each name on its own line$"):
        store.settings.caregivers = ["Mama", line]
    assert not store.settings.is_set("caregivers")
    store.settings.places = ["the pond, by the bridge"]
    store.settings.comfort_things = [thing("Bun, the bunny", "gray; very soft")]


@pytest.mark.parametrize("key, lo_hi, make", [
    ("caregivers", 30, lambda v: v),
    ("friends", 30, lambda v: v),
    ("comfort_things", 30, thing),
    ("comfort_things", 60, lambda v: thing(what=v)),
    ("places", 40, lambda v: v),
])
def test_list_entry_length_and_characters(store, key, lo_hi, make):
    store.settings.set(key, [make("  " + "x" * lo_hi + "  ")])  # limit applies after cleaning
    store.settings.set(key, [make("Zo\u00eb's caf\u00e9 \U0001f986")])
    saved = store.settings.get(key)
    bad = ["x" * (lo_hi + 1), "a\nb", "a\x07b", "a\u2028b", "a<b", "a>b", "a{b", "a}b",
           "see HtTp://x", None, 5]
    for v in bad:
        with pytest.raises(SettingsError, match="entry 2"):
            store.settings.set(key, [make("ok"), make(v)])
    assert store.settings.get(key) == saved


@pytest.mark.parametrize("key, bad", [
    *[(k, v) for k in LISTS for v in (None, "Mama", 5, {"name": "Bear"})],
    ("comfort_things", ["Bear"]),
    ("comfort_things", [{"what": "a bear"}]),
    ("comfort_things", [thing("  ", "a bear")]),
])
def test_lists_reject_wrong_shapes(store, key, bad):
    with pytest.raises(SettingsError):
        store.settings.set(key, bad)
    assert not store.settings.is_set(key)


def test_old_single_volume_is_copied_to_both_outputs_once(tmp_path, clock):
    with Store(tmp_path, clock=clock) as s:
        s.db.conn.execute("DELETE FROM settings WHERE key LIKE '%_volume'")
        s.db.conn.execute("INSERT INTO settings VALUES ('volume', '0.35', 'x')")
    with Store(tmp_path, clock=clock) as s:
        assert (s.settings.handset_volume, s.settings.speaker_volume) == (0.35, 0.35)
        s.settings.speaker_volume = 0.9
    with Store(tmp_path, clock=clock) as s:
        assert (s.settings.handset_volume, s.settings.speaker_volume) == (0.35, 0.9)
        old = s.db.query_one("SELECT value FROM settings WHERE key='volume'")
        assert old["value"] == "0.35"  # an older version of the box still reads it
