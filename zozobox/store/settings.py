"""Runtime settings set from the parent dashboard (SPEC section 8).

Every value is validated on the way in, persisted as JSON in the `settings`
table, and read back typed. A stored value that no longer parses (hand edits,
an old bug) is logged and replaced by its default rather than crashing the box.
"""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..phone_line import PhoneLine, dump_phone_line, parse_phone_line
from .db import Database, ts_str

log = logging.getLogger(__name__)

# SPEC 2.1: the Print button cycles through these, restarting at Letter each morning.
PRINT_ROTATION: tuple[str, ...] = ("letter", "weather", "mood", "coloring")

REC_CAP_MIN_S = 1.0
REC_CAP_MAX_S = 300.0  # SPEC 2.2 / 8: max 5 min
HOLD_KINDS: tuple[str, ...] = (
    "child", "story", "letter", "coloring", "weather", "phrase", "soundboard"
)
DEFAULT_CHILD_NAME = "the child"
CHILD_NAME_MAX = 30  # characters; the cloud worker has the same rules (control.ts)
# Personalization lists (SPEC 7.1): most entries, and most characters in each.
MAX_CAREGIVERS = 6
MAX_FRIENDS = 10
MAX_COMFORT_THINGS = 6
MAX_PLACES = 8
PERSON_MAX = 30
COMFORT_NAME_MAX = 30
COMFORT_WHAT_MAX = 60
PLACE_MAX = 40


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class QuietHours:
    """Local wall-clock window. May span midnight; start == end means never quiet."""

    start: time
    end: time

    def contains(self, t: time) -> bool:
        t = t.replace(tzinfo=None)
        if self.start == self.end:
            return False
        if self.start < self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end


@dataclass(frozen=True)
class Location:
    name: str
    lat: float
    lon: float


@dataclass(frozen=True)
class ComfortThing:
    name: str
    what: str  # a few words saying what it is; may be empty


_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_hhmm(v: Any) -> time:
    if isinstance(v, time):
        return v.replace(second=0, microsecond=0, tzinfo=None)
    if isinstance(v, str):
        m = _HHMM.match(v.strip())
        if m:
            return time(int(m.group(1)), int(m.group(2)))
    raise SettingsError(f"expected HH:MM, got {v!r}")


def _hhmm(t: time) -> str:
    return t.strftime("%H:%M")


def _number(v: Any, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise SettingsError(f"{name}: expected a number, got {v!r}")
    f = float(v)
    if not math.isfinite(f):
        raise SettingsError(f"{name}: must be finite")
    return f


def _range(lo: float | None, hi: float | None, name: str) -> Callable[[Any], float]:
    def parse(v: Any) -> float:
        f = _number(v, name)
        if (lo is not None and f < lo) or (hi is not None and f > hi):
            raise SettingsError(f"{name}: {f} outside {lo}..{hi}")
        return f

    return parse


def _parse_quiet(v: Any) -> QuietHours:
    if isinstance(v, QuietHours):
        return QuietHours(parse_hhmm(v.start), parse_hhmm(v.end))
    if isinstance(v, dict):
        return QuietHours(parse_hhmm(v.get("start")), parse_hhmm(v.get("end")))
    if isinstance(v, (tuple, list)) and len(v) == 2:
        return QuietHours(parse_hhmm(v[0]), parse_hhmm(v[1]))
    raise SettingsError(f"quiet_hours: expected start/end, got {v!r}")


def _parse_tz(v: Any) -> str:
    if isinstance(v, ZoneInfo):
        v = v.key
    if not isinstance(v, str) or not v:
        raise SettingsError(f"timezone: expected an IANA name, got {v!r}")
    try:
        ZoneInfo(v)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise SettingsError(f"timezone: unknown zone {v!r}") from e
    return v


def _parse_units(v: Any) -> str:
    if v not in ("metric", "imperial"):
        raise SettingsError(f"units: expected metric or imperial, got {v!r}")
    return v


def _parse_location(v: Any) -> Location | None:
    if v is None:
        return None
    if isinstance(v, Location):
        name, lat, lon = v.name, v.lat, v.lon
    elif isinstance(v, dict):
        name, lat, lon = v.get("name"), v.get("lat"), v.get("lon")
    else:
        raise SettingsError(f"location: expected name/lat/lon, got {v!r}")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise SettingsError("location: name must be 1..100 characters")
    lat = _range(-90, 90, "location.lat")(lat)
    lon = _range(-180, 180, "location.lon")(lon)
    return Location(name.strip(), lat, lon)


def _ident(v: Any) -> Any:
    return v


def _clean(v: str) -> str:
    # NFC and single spaces, so one name is spelled one way and counted as typed.
    return re.sub(" {2,}", " ", unicodedata.normalize("NFC", v).strip())


def _has_control_chars(s: str) -> bool:
    # Control characters, line/paragraph separators, lone surrogates.
    return any(unicodedata.category(c) in ("Cc", "Zl", "Zp", "Cs") for c in s)


def _parse_child_name(lo: int) -> Callable[[Any], str]:
    def parse(v: Any) -> str:
        if not isinstance(v, str) or not lo <= len(name := _clean(v)) <= CHILD_NAME_MAX:
            raise SettingsError(f"must be {lo}..{CHILD_NAME_MAX} characters")
        if _has_control_chars(name):
            raise SettingsError("must not contain control characters or line breaks")
        return name

    return parse


def child_names(name: str, stand_in: str = DEFAULT_CHILD_NAME) -> dict[str, str]:
    """`child` for the middle of a sentence, `Child` for the start of one or of a
    title. Until a name is saved they are `stand_in`, capitalised in `Child`; a saved
    name stays as typed."""
    if name != DEFAULT_CHILD_NAME:
        return {"child": name, "Child": name}
    return {"child": stand_in, "Child": stand_in[0].upper() + stand_in[1:]}


def _parse_phrase(v: Any, name: str, lo: int, hi: int) -> str:
    """A short piece of parent text that goes into prompts and HTML; `name` says
    which entry it is in the error."""
    if not isinstance(v, str):
        raise SettingsError(f"{name}: must be text")
    text = _clean(v)
    if not lo <= len(text) <= hi:
        raise SettingsError(f"{name}: use {f'{lo} to' if lo else 'at most'} {hi} characters")
    if _has_control_chars(text):
        raise SettingsError(f"{name}: no line breaks or control characters")
    if any(c in "<>{}" for c in text) or "http" in text.casefold():
        raise SettingsError(f"{name}: no < > {{ }} or web addresses")
    return text


def _parse_list(limit: int, entry: Callable[[Any, str], Any], key: Callable[[Any], str]):
    """A list of at most `limit` entries. `entry` parses one (None drops it);
    entries whose `key` differs only in case are duplicates and the first wins."""

    def parse(v: Any) -> tuple:
        if not isinstance(v, (list, tuple)):
            raise SettingsError("must be a list")
        kept: dict[str, Any] = {}
        for i, raw in enumerate(v, 1):
            item = entry(raw, f"entry {i}")
            if item is not None:
                kept.setdefault(key(item).casefold(), item)
        if len(kept) > limit:
            raise SettingsError(f"at most {limit} entries")
        return tuple(kept.values())

    return parse


def _parse_person(v: Any, name: str) -> str | None:
    # Two names saved as one would not be recognized in a drawing request (content/world.py).
    if isinstance(v, str) and ("," in v or ";" in v):
        raise SettingsError(f"{name}: put each name on its own line")
    return _parse_phrase(v, name, 0, PERSON_MAX) or None


def _parse_place(v: Any, name: str) -> str | None:
    return _parse_phrase(v, name, 0, PLACE_MAX) or None


def _parse_comfort_thing(v: Any, name: str) -> ComfortThing:
    if isinstance(v, ComfortThing):
        v = {"name": v.name, "what": v.what}
    if not isinstance(v, dict):
        raise SettingsError(f"{name}: needs a name")
    return ComfortThing(
        _parse_phrase(v.get("name", ""), f"{name} name", 1, COMFORT_NAME_MAX),
        _parse_phrase(v.get("what", ""), f"{name} description", 0, COMFORT_WHAT_MAX),
    )


def _parse_holds(v: Any) -> tuple[str, ...]:
    if not isinstance(v, (list, tuple)) or any(k not in HOLD_KINDS for k in v):
        raise SettingsError(f"holds: expected a list from {', '.join(HOLD_KINDS)}, got {v!r}")
    return tuple(k for k in HOLD_KINDS if k in v)


def _parse_int_range(lo: int, hi: int, name: str) -> Callable[[Any], int]:
    def parse(v: Any) -> int:
        f = _range(lo, hi, name)(v)
        if f != int(f):
            raise SettingsError(f"{name}: must be whole seconds")
        return int(f)

    return parse


@dataclass(frozen=True)
class _Spec:
    default: Any
    parse: Callable[[Any], Any]  # python or JSON form -> typed (validates)
    dump: Callable[[Any], Any]  # typed -> JSON-able
    private: bool = False  # family names or numbers: never log the stored value


SPECS: dict[str, _Spec] = {
    "quiet_hours": _Spec(
        QuietHours(time(19, 0), time(7, 0)),
        _parse_quiet,
        lambda q: {"start": _hhmm(q.start), "end": _hhmm(q.end)},
    ),
    "timezone": _Spec("America/New_York", _parse_tz, _ident),
    "day_start": _Spec(time(6, 0), parse_hhmm, _hhmm),
    "location": _Spec(
        None,
        _parse_location,
        lambda l: None if l is None else {"name": l.name, "lat": l.lat, "lon": l.lon},
    ),
    "units": _Spec("metric", _parse_units, _ident),
    "rec_cap_s": _Spec(30.0, _range(REC_CAP_MIN_S, REC_CAP_MAX_S, "rec_cap_s"), _ident),
    "handset_volume": _Spec(0.7, _range(0.0, 1.0, "handset_volume"), _ident),
    "speaker_volume": _Spec(0.7, _range(0.0, 1.0, "speaker_volume"), _ident),
    "spend_cap_usd": _Spec(30.0, _range(0.0, 10_000.0, "spend_cap_usd"), _ident),
    "review_delay_s": _Spec(3600, _parse_int_range(0, 7 * 86400, "review_delay_s"), _ident),
    "holds": _Spec(("story", "letter", "coloring", "phrase", "soundboard"), _parse_holds, list),
    "child_name": _Spec(DEFAULT_CHILD_NAME, _parse_child_name(1), _ident),
    "child_last_name": _Spec("", _parse_child_name(0), _ident, private=True),
    "caregivers": _Spec(
        (), _parse_list(MAX_CAREGIVERS, _parse_person, _ident), list, private=True
    ),
    "friends": _Spec((), _parse_list(MAX_FRIENDS, _parse_person, _ident), list, private=True),
    "comfort_things": _Spec(
        (),
        _parse_list(MAX_COMFORT_THINGS, _parse_comfort_thing, lambda t: t.name),
        lambda ts: [{"name": t.name, "what": t.what} for t in ts],
        private=True,
    ),
    "places": _Spec((), _parse_list(MAX_PLACES, _parse_place, _ident), list, private=True),
    "phone_line": _Spec(PhoneLine((), None), parse_phone_line, dump_phone_line, private=True),
}


class Settings:
    def __init__(
        self,
        db: Database,
        clock: Callable[[], datetime],
        on_first_callers: Callable[[PhoneLine], None] | None = None,
    ):
        self._db = db
        self._clock = clock
        self._on_first_callers = on_first_callers

    # -- generic access (dashboard) -------------------------------------------
    def get(self, key: str) -> Any:
        spec = self._spec(key)
        row = self._db.query_one("SELECT value FROM settings WHERE key=?", (key,))
        if row is None:
            return spec.default
        try:
            return spec.parse(json.loads(row["value"]))
        except (SettingsError, ValueError, TypeError):
            if spec.private:
                log.warning("settings: bad stored %s, using default", key)
            else:
                log.warning("settings: bad stored %s=%r, using default", key, row["value"])
            return spec.default

    def set(self, key: str, value: Any) -> Any:
        self.update({key: value})
        return self.get(key)

    def update(self, values: dict[str, Any]) -> None:
        """Validate every value first, then write all of them in one transaction.
        A caller list where there was none also settles whose the old messages are."""
        parsed = {k: self._spec(k).parse(v) for k, v in values.items()}
        now = ts_str(self._clock())
        line = parsed.get("phone_line")
        with self._db.tx() as c:
            if self._on_first_callers and line and line.callers and not self.phone_line.callers:
                self._on_first_callers(line)
            for k, v in parsed.items():
                c.execute(
                    "INSERT INTO settings(key, value, updated_at) VALUES (?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                    (k, json.dumps(SPECS[k].dump(v)), now),
                )

    def reset(self, key: str) -> None:
        self._spec(key)
        with self._db.tx() as c:
            c.execute("DELETE FROM settings WHERE key=?", (key,))

    def is_set(self, key: str) -> bool:
        self._spec(key)
        return self._db.query_one("SELECT 1 FROM settings WHERE key=?", (key,)) is not None

    def as_dict(self) -> dict[str, Any]:
        """JSON-ready snapshot of every setting (defaults included)."""
        return {k: s.dump(self.get(k)) for k, s in SPECS.items()}

    @staticmethod
    def _spec(key: str) -> _Spec:
        try:
            return SPECS[key]
        except KeyError:
            raise SettingsError(f"unknown setting {key!r}") from None

    # -- typed properties -----------------------------------------------------
    quiet_hours: QuietHours = property(  # type: ignore[assignment]
        lambda self: self.get("quiet_hours"), lambda self, v: self.set("quiet_hours", v)
    )
    timezone: str = property(  # type: ignore[assignment]
        lambda self: self.get("timezone"), lambda self, v: self.set("timezone", v)
    )
    day_start: time = property(  # type: ignore[assignment]
        lambda self: self.get("day_start"), lambda self, v: self.set("day_start", v)
    )
    location: Location | None = property(  # type: ignore[assignment]
        lambda self: self.get("location"), lambda self, v: self.set("location", v)
    )
    units: str = property(  # type: ignore[assignment]
        lambda self: self.get("units"), lambda self, v: self.set("units", v)
    )
    rec_cap_s: float = property(  # type: ignore[assignment]
        lambda self: self.get("rec_cap_s"), lambda self, v: self.set("rec_cap_s", v)
    )
    handset_volume: float = property(  # type: ignore[assignment]
        lambda self: self.get("handset_volume"), lambda self, v: self.set("handset_volume", v)
    )
    speaker_volume: float = property(  # type: ignore[assignment]
        lambda self: self.get("speaker_volume"), lambda self, v: self.set("speaker_volume", v)
    )
    spend_cap_usd: float = property(  # type: ignore[assignment]
        lambda self: self.get("spend_cap_usd"), lambda self, v: self.set("spend_cap_usd", v)
    )
    review_delay_s: int = property(  # type: ignore[assignment]
        lambda self: self.get("review_delay_s"), lambda self, v: self.set("review_delay_s", v)
    )
    holds: tuple[str, ...] = property(  # type: ignore[assignment]
        lambda self: self.get("holds"), lambda self, v: self.set("holds", v)
    )
    child_name: str = property(  # type: ignore[assignment]
        lambda self: self.get("child_name"), lambda self, v: self.set("child_name", v)
    )
    child_last_name: str = property(  # type: ignore[assignment]
        lambda self: self.get("child_last_name"), lambda self, v: self.set("child_last_name", v)
    )

    caregivers: tuple[str, ...] = property(  # type: ignore[assignment]
        lambda self: self.get("caregivers"), lambda self, v: self.set("caregivers", v)
    )
    friends: tuple[str, ...] = property(  # type: ignore[assignment]
        lambda self: self.get("friends"), lambda self, v: self.set("friends", v)
    )
    comfort_things: tuple[ComfortThing, ...] = property(  # type: ignore[assignment]
        lambda self: self.get("comfort_things"), lambda self, v: self.set("comfort_things", v)
    )
    places: tuple[str, ...] = property(  # type: ignore[assignment]
        lambda self: self.get("places"), lambda self, v: self.set("places", v)
    )
    phone_line: PhoneLine = property(  # type: ignore[assignment]
        lambda self: self.get("phone_line"), lambda self, v: self.set("phone_line", v)
    )

    @property
    def print_rotation(self) -> tuple[str, ...]:
        return PRINT_ROTATION

    # -- helpers --------------------------------------------------------------
    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def set_quiet_hours(self, start: str | time, end: str | time) -> QuietHours:
        return self.set("quiet_hours", (start, end))

    def set_location(self, name: str, lat: float, lon: float) -> Location:
        return self.set("location", {"name": name, "lat": lat, "lon": lon})

    def local(self, dt: datetime | None = None) -> datetime:
        from .db import to_utc

        return to_utc(dt or self._clock()).astimezone(self.tz)

    def is_quiet(self, dt: datetime | None = None) -> bool:
        """True during quiet hours. Naive datetimes are treated as UTC."""
        return self.quiet_hours.contains(self.local(dt).time())

    def box_day(self, dt: datetime | None = None) -> date:
        """The 'box day': local date, rolling over at day_start rather than midnight."""
        local = self.local(dt)
        d = local.date()
        if local.time().replace(tzinfo=None) < self.day_start:
            d -= timedelta(days=1)
        return d

    def init_defaults(self) -> None:
        """Copy the old single volume to both outputs, and seed `holds`, once
        each. A box that still has the old approval date keeps holding the
        default kinds only while that date is in the future; an unreadable date
        holds them too."""
        with self._db.tx() as c:  # several processes open the store at once
            for key in ("handset_volume", "speaker_volume"):
                # The old row stays: an older version of the box still reads it.
                c.execute(
                    "INSERT OR IGNORE INTO settings (key, value, updated_at)"
                    " SELECT ?, value, updated_at FROM settings WHERE key='volume'", (key,))
            if self.is_set("holds"):
                return
            holds = SPECS["holds"].default
            # Left in place: an older version of the box still reads it.
            row = self._db.query_one(
                "SELECT value FROM settings WHERE key='approval_required_until'"
            )
            if row is not None:
                try:
                    until = json.loads(row["value"])
                    if until is None or date.fromisoformat(until) <= self.box_day():
                        holds = ()
                except (TypeError, ValueError):
                    log.warning("settings: bad stored approval date %r", row["value"])
            self.set("holds", holds)
