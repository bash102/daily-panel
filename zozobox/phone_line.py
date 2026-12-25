"""Who may call the voicemail line, and who hears the child's messages.

The `phone_line` setting; `dump_phone_line` is also what the worker receives.
store/settings.py imports this module, so it imports the store's rules late.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import unicodedata
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

MAX_CALLERS = 20
CALLER_NAME_MAX = 30
MAX_PER_DAY = 20
DEFAULT_ID = "default"  # the fallback caller, see `effective`
_ID = re.compile(r"[A-Za-z0-9_]{1,64}")
_E164 = re.compile(r"\+[1-9][0-9]{6,14}")  # the worker checks the same pattern
_LINK = re.compile(r"[0-9a-f]{64}")
# Numbers Twilio reports when the caller hides theirs: one of these in the list
# would let every hidden caller in.
_HIDDEN = frozenset({"+266696687", "+7378742833", "+2562533", "+8656696", "+86282452253"})


@dataclass(frozen=True)
class Caller:
    id: str
    name: str
    number: str = field(repr=False)  # E.164, or "" for none
    hold: bool = False
    per_day: int | None = None
    link: str | None = field(default=None, repr=False)  # SHA-256 of the secret, in hex


@dataclass(frozen=True)
class PhoneLine:
    callers: tuple[Caller, ...]
    reply_contact: str | None

    def caller(self, id: str) -> Caller | None:
        return next((c for c in self.callers if c.id == id), None)


def new_caller_id() -> str:
    return uuid.uuid4().hex


def new_link() -> tuple[str, str]:
    """(secret, link) for a new private link. Only `link`, the secret's hash, is
    saved: show the secret once and never log it."""
    secret = secrets.token_urlsafe(32)
    return secret, hashlib.sha256(secret.encode()).hexdigest()


def normalize_number(s: str) -> str:
    """E.164, reading a number without "+" as a US one. The error never quotes
    the number: it may reach a log."""
    # Contacts apps add invisible direction marks, and hyphens that do not break.
    s = "".join(c for c in s if unicodedata.category(c) != "Cf")
    s = re.sub(r"[\s.\u2011\u2013-]", "", s)
    if "+" in s and "(0" in s:  # a 0 dialled only inside the country
        raise ValueError("not a phone number we can use")
    n = re.sub(r"[()]", "", s)
    if not n.startswith("+"):
        if len(n) == 10:
            n = "+1" + n
        elif len(n) == 11 and n.startswith("1"):
            n = "+" + n
    # A mistyped US number would silently turn that caller away.
    bad_us = n.startswith("+1") and (len(n) != 12 or n[2] in "01")
    if not _E164.fullmatch(n) or bad_us or n in _HIDDEN:
        raise ValueError("not a phone number we can use")
    return n


def parse_phone_line(v: Any) -> PhoneLine:
    from .store.settings import SettingsError, _parse_phrase

    if isinstance(v, PhoneLine):
        v = dump_phone_line(v)
    if not isinstance(v, dict):
        raise SettingsError("phone_line: expected callers and reply_contact")
    raw = v.get("callers")
    if not isinstance(raw, (list, tuple)):
        raise SettingsError("callers: must be a list")
    if len(raw) > MAX_CALLERS:
        raise SettingsError(f"at most {MAX_CALLERS} callers")
    callers: list[Caller] = []
    for i, entry in enumerate(raw, 1):
        where = f"caller {i}"
        if not isinstance(entry, dict):
            raise SettingsError(f"{where}: needs a name")
        cid, text = entry.get("id"), entry.get("number")
        if not isinstance(cid, str) or not _ID.fullmatch(cid) or cid == DEFAULT_ID:
            raise SettingsError(f"{where}: bad id")
        name = _parse_phrase(entry.get("name"), f"{where} name", 1, CALLER_NAME_MAX)
        try:
            number = "" if text == "" else normalize_number(text if isinstance(text, str) else "")
        except ValueError as e:
            raise SettingsError(f"{where}: check the phone number") from e
        hold, per_day = entry.get("hold", False), entry.get("per_day")
        if not isinstance(hold, bool):
            raise SettingsError(f"{where}: hold must be true or false")
        if per_day is not None and (type(per_day) is not int or not 1 <= per_day <= MAX_PER_DAY):
            raise SettingsError(f"{where}: messages per day must be 1 to {MAX_PER_DAY}, or empty")
        link = entry.get("link")
        if link is not None and not (isinstance(link, str) and _LINK.fullmatch(link)):
            raise SettingsError(f"{where}: bad link")
        for other in callers:
            if other.id == cid:
                raise SettingsError(f"{where}: same id as another caller")
            if number and other.number == number:
                raise SettingsError(f"{where}: same number as another caller")
            if link and other.link == link:
                raise SettingsError(f"{where}: same link as another caller")
        callers.append(Caller(cid, name, number, hold, per_day, link))
    reply = v.get("reply_contact")
    if reply is not None and not any(c.id == reply for c in callers):
        raise SettingsError("reply contact must be one of the callers")
    return PhoneLine(tuple(callers), reply)


def dump_phone_line(p: PhoneLine) -> dict[str, Any]:
    return {"callers": [asdict(c) for c in p.callers], "reply_contact": p.reply_contact}


def effective(p: PhoneLine) -> PhoneLine:
    """The line as the box treats it: an empty list means Grandma-La, whose
    number only the worker knows."""
    if p.callers:
        return p
    return PhoneLine((Caller(DEFAULT_ID, "Grandma-La", ""),), DEFAULT_ID)


# The key carries the name: a renamed caller gets a new clip, and the old one is
# simply no longer asked for.
def announce_key(name: str) -> str:
    return "message_from_" + hashlib.sha256(name.encode()).hexdigest()[:10]


def invite_key(name: str) -> str:
    return "send_to_" + hashlib.sha256(name.encode()).hexdigest()[:10]


def caller_phrases(line: PhoneLine) -> dict[str, str]:
    """The fixed phrases that name a caller, by phrase key. Pass the `effective` line."""
    out = {announce_key(c.name): f"A message from {c.name}!" for c in line.callers}
    reply = line.caller(line.reply_contact)
    if reply is not None:
        out[invite_key(reply.name)] = f"Let's send a message to {reply.name}! Talk after the beep."
    return out
