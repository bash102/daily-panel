import hashlib
import json
import logging
import re

import pytest

from zozobox.phone_line import (DEFAULT_ID, Caller, PhoneLine, dump_phone_line, effective,
                                new_caller_id, new_link, normalize_number, parse_phone_line,
                                announce_key, caller_phrases, invite_key)
from zozobox.store import SettingsError
from zozobox.store.settings import SPECS

LINK = "0123456789abcdef" * 4


def caller(i, number=None, name="Aunt Jo"):
    return {"id": f"c{i}", "name": name, "number": number or f"+1555123{i:04d}"}


def line(*callers, reply_contact=None):
    return {"callers": list(callers), "reply_contact": reply_contact}


@pytest.mark.parametrize("text", ["(555) 123-4567", "1 555 123 4567", "+15551234567",
                                  "555.123.4567",
                                  # pasted from a contacts app: direction marks,
                                  # non-breaking spaces and hyphens, en dashes
                                  "\u202a+1 (555) 123-4567\u202c", "\u200e5551234567",
                                  "+1\u00a0(555)\u202f123\u20114567", "555\u2013123\u20134567"])
def test_normalize_us_spellings(text):
    assert normalize_number(text) == "+15551234567"


def test_normalize_keeps_international():
    assert normalize_number("+442071838750") == "+442071838750"
    assert normalize_number("+44 (20) 7183 8750") == "+442071838750"
    assert normalize_number("+1 (206) 555-0100") == "+12065550100"


@pytest.mark.parametrize("text", ["", "12345", "+0123456789", "call me", "555-123-4567 ext 2",
                                  "+1234567890123456",
                                  # US numbers without ten digits after the 1
                                  "+1555123456", "+155512345678", "1 555 123 456", "(055) 123-4567",
                                  # Twilio's stand-ins for hidden callers
                                  "+266696687", "+7378742833", "+2562533", "+8656696",
                                  "+86282452253",
                                  # the 0 is only dialled inside the country
                                  "+44 (0) 20 7183 8750", "+44(0)2071838750", "(+44) (0) 20 7183 8750",
                                  "+44\u00a0(\u200e0)\u00a020 7183 8750",
                                  "+44 (020) 7183 8750", "+44(020)71838750", "(+44) ( 020) 7183 8750",
                                  # digits, but not ASCII ones
                                  "+1555123456\u0667", "\uff15551234567",
                                  # dialling prefixes instead of "+"
                                  "00442071838750", "0015551234567", "0044207183",
                                  "011442071838750"])
def test_normalize_rejects(text):
    with pytest.raises(ValueError):
        normalize_number(text)


def test_parse_cleans_and_dumps_the_worker_shape():
    p = parse_phone_line(line({"id": "a_1", "name": "  Aunt   Jo ", "number": "(555) 123-4567"},
                              reply_contact="a_1"))
    jo = Caller("a_1", "Aunt Jo", "+15551234567")
    assert p == PhoneLine((jo,), "a_1")
    assert p.caller("a_1") == jo and p.caller("nobody") is None
    assert dump_phone_line(p) == line(
        {"id": "a_1", "name": "Aunt Jo", "number": "+15551234567", "hold": False,
         "per_day": None, "link": None}, reply_contact="a_1")


def test_parse_reads_hold_and_per_day():
    """Neither is required: a list saved before they existed must still load."""
    p = parse_phone_line(line(caller(1), {**caller(2), "hold": True, "per_day": 1},
                              {**caller(3), "hold": False, "per_day": 20},
                              {**caller(4), "per_day": None}))
    assert [(c.hold, c.per_day) for c in p.callers] == [
        (False, None), (True, 1), (False, 20), (False, None)]
    assert parse_phone_line(dump_phone_line(p)) == p


@pytest.mark.parametrize("field, value", [
    ("hold", 1), ("hold", 0), ("hold", "true"), ("hold", None),
    ("per_day", 0), ("per_day", 21), ("per_day", 2.5), ("per_day", True), ("per_day", "3"),
])
def test_parse_rejects_bad_caller_settings(field, value):
    with pytest.raises(SettingsError, match="^caller 2: ") as e:
        parse_phone_line(line(caller(1), {**caller(2), field: value}))
    assert "555" not in str(e.value)


def test_new_link_is_a_secret_and_its_hash():
    secret, link = new_link()
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", secret)
    assert link == hashlib.sha256(secret.encode()).hexdigest()
    assert new_link()[0] != secret


def test_parse_reads_links_and_empty_numbers():
    """A link isn't required: a list saved before links existed must still load."""
    p = parse_phone_line(line(caller(1), {**caller(2), "number": "", "link": LINK},
                              {**caller(3), "number": "", "link": None}))
    assert [(c.number, c.link) for c in p.callers] == [
        ("+15551230001", None), ("", LINK), ("", None)]
    assert parse_phone_line(dump_phone_line(p)) == p


@pytest.mark.parametrize("bad", [LINK[:-1], LINK + "a", LINK.upper(), LINK[:-1] + "g", LINK + "\n",
                                 "", 5, False])
def test_parse_rejects_a_bad_link_without_quoting_it(bad):
    with pytest.raises(SettingsError, match="^caller 2: ") as e:
        parse_phone_line(line(caller(1), {**caller(2), "link": bad}))
    assert LINK[:10] not in str(e.value).lower()


def test_parse_rejects_a_link_used_twice_without_quoting_it():
    with pytest.raises(SettingsError, match="^caller 2: same link as another caller$"):
        parse_phone_line(line({**caller(1), "link": LINK}, {**caller(2), "link": LINK}))


@pytest.mark.parametrize("number", [None, 5, " "])
def test_parse_rejects_a_number_that_is_not_text_or_empty(number):
    with pytest.raises(SettingsError, match="^caller 1: check the phone number$"):
        parse_phone_line(line({**caller(1), "number": number}))


def test_parse_accepts_limits():
    p = parse_phone_line(line(*(caller(i) for i in range(20))))
    assert len(p.callers) == 20 and p.reply_contact is None
    assert parse_phone_line(line(caller(1, name="x" * 30))).callers[0].name == "x" * 30


@pytest.mark.parametrize("value, message", [
    (line(*(caller(i) for i in range(21))), "at most 20"),
    (line(caller(1, "+15551234567"), caller(2, "(555) 123-4567")), "caller 2: .*same number"),
    (line(caller(1), {**caller(2), "id": "c1"}), "caller 2: "),
    (line({**caller(1), "id": DEFAULT_ID}), "caller 1: "),
    (line({**caller(1), "id": "no spaces"}), "caller 1: "),
    (line({**caller(1), "id": "x" * 65}), "caller 1: "),
    (line(caller(1, name="")), "caller 1 name"),
    (line(caller(1, name="x" * 31)), "caller 1 name"),
    (line(caller(1, name="<b>")), "caller 1 name"),
    (line(caller(1), caller(2, "call me")), "caller 2: check the phone number"),
    (line(caller(1), caller(2, "+1555123456")), "caller 2: check the phone number"),
    (line(caller(1), reply_contact="c2"), "reply contact"),
    (line("Aunt Jo"), "caller 1"),
    ({"callers": "Aunt Jo"}, "list"),
    ([], "phone_line"),
])
def test_parse_rejects(store, value, message):
    with pytest.raises(SettingsError, match=message):
        store.settings.set("phone_line", value)


def test_errors_never_quote_a_number():
    with pytest.raises(SettingsError) as e:
        parse_phone_line(line(caller(1, "+15551234567"), caller(2, "+15551234567")))
    assert "5551234567" not in str(e.value)
    with pytest.raises(ValueError) as e:
        normalize_number("+86282452253")
    assert "86282452253" not in str(e.value)


def test_repr_leaves_out_the_number_and_the_link():
    p = PhoneLine((Caller("c1", "Aunt Jo", "+15551234567", link=LINK),), None)
    assert "Aunt Jo" in repr(p) and "5551234567" not in repr(p) and LINK not in repr(p)


def test_setting_round_trips(store):
    assert store.settings.phone_line == PhoneLine((), None)
    p = PhoneLine((Caller(new_caller_id(), "Aunt Jo", "+15551234567"),
                   Caller(new_caller_id(), "Nana", "", link=LINK)), None)
    store.settings.phone_line = p
    assert store.settings.phone_line == p
    assert store.settings.as_dict()["phone_line"] == dump_phone_line(p)


def test_effective_falls_back_to_grandma_la(store):
    assert effective(store.settings.phone_line) == PhoneLine(
        (Caller(DEFAULT_ID, "Grandma-La", ""),), DEFAULT_ID)
    p = parse_phone_line(line(caller(1)))
    assert effective(p) is p


@pytest.mark.parametrize("key, stored", [
    ("phone_line", line(caller(1, "+15551234567"), reply_contact="Secretname")),
    ("caregivers", ["Secretname, +15551234567"]),
    ("friends", ["Secretname, +15551234567"]),
    ("comfort_things", [{"name": "Secretname +15551234567" * 3}]),
    ("places", ["Secretname +15551234567" * 3]),
    ("child_last_name", "Secretname" * 4),
])
def test_bad_stored_personal_value_is_not_logged(store, caplog, key, stored):
    with store.db.tx() as c:
        c.execute("INSERT INTO settings(key, value, updated_at) VALUES (?,?,?)",
                  (key, json.dumps(stored), "2026-03-10T00:00:00Z"))
    with caplog.at_level(logging.DEBUG, logger="zozobox"):
        value = store.settings.get(key)
    assert value == SPECS[key].default
    assert key in caplog.text
    assert "Secretname" not in caplog.text and "5551234567" not in caplog.text


def test_caller_phrases():
    p = parse_phone_line(line(caller(1), caller(2, name="Pop"), reply_contact="c2"))
    assert caller_phrases(p) == {
        announce_key("Aunt Jo"): "A message from Aunt Jo!",
        announce_key("Pop"): "A message from Pop!",
        invite_key("Pop"): "Let's send a message to Pop! Talk after the beep.",
    }
    assert announce_key("Pop") == "message_from_" + hashlib.sha256(b"Pop").hexdigest()[:10]
    assert invite_key("Pop") == "send_to_" + hashlib.sha256(b"Pop").hexdigest()[:10]
    assert len(caller_phrases(parse_phone_line(line(caller(1))))) == 1  # no reply contact
