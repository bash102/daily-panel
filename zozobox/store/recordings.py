"""Voice-message slots (SPEC 2.2, 7.3).

Two slots:
- `child_user`: the child's live reply to callers (reviewed, then published by the cloud).
- `allowed_callers`: each caller's latest message, played without review
  unless held.

`put()` makes a new recording live and marks the same person's previous live
one superseded. With `held=True` it instead waits, changing nothing else, until
`approve()` does that. `withhold()` is the parent 'delete': the recording stops being
live/published but stays in the archive. Nothing is hard-deleted except by
`purge()`.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Callable

from ..phone_line import DEFAULT_ID, Caller, PhoneLine, effective
from .content import check_rel_path
from .db import Database, StoreError, parse_ts, ts_str


class Slot(str, Enum):
    CHILD_USER = "child_user"
    ALLOWED_CALLERS = "allowed_callers"

    @classmethod
    def _missing_(cls, value):
        # Old name, still in event-log payloads.
        return cls.ALLOWED_CALLERS if value == "grandma_message" else None


class RecStatus(str, Enum):
    LIVE = "live"
    HELD = "held"
    SUPERSEDED = "superseded"
    WITHHELD = "withheld"


@dataclass(frozen=True)
class Recording:
    id: str
    slot: Slot
    media: str
    created_at: datetime
    duration_s: float | None
    status: RecStatus
    meta: dict[str, Any] = field(default_factory=dict)
    superseded_at: datetime | None = None
    superseded_by: str | None = None
    withheld_at: datetime | None = None
    heard_at: datetime | None = None
    published_at: datetime | None = None
    caller_id: str | None = None  # null or DEFAULT_ID: from before the caller list

    @property
    def live(self) -> bool:
        return self.status is RecStatus.LIVE

    @property
    def approved(self) -> bool:
        """It was held, and a parent approved it."""
        return bool(self.meta.get("approved"))

    @property
    def never_approved(self) -> bool:
        """Held, and no parent has approved it, so it was never announced to the cloud."""
        return bool(self.meta.get("held")) and not self.approved

    @property
    def held_since(self) -> datetime | None:
        """When it came to the box, if it had to wait for a parent's OK."""
        return parse_ts(self.meta.get("held_since"))

    @classmethod
    def from_row(cls, r) -> "Recording":
        return cls(
            id=r["id"],
            slot=Slot(r["slot"]),
            media=r["media"],
            created_at=parse_ts(r["created_at"]),
            duration_s=r["duration_s"],
            status=RecStatus(r["status"]),
            meta=json.loads(r["meta"]),
            superseded_at=parse_ts(r["superseded_at"]),
            superseded_by=r["superseded_by"],
            withheld_at=parse_ts(r["withheld_at"]),
            heard_at=parse_ts(r["heard_at"]),
            published_at=parse_ts(r["published_at"]),
            caller_id=r["caller_id"],
        )


def next_message(
    messages: list[tuple[Recording, Caller]], cursor: str | None
) -> tuple[Recording, Caller] | None:
    """What a red press plays, given `caller_messages` and the id played last:
    unheard ones first, then round and round, newest first."""
    ids = [r.id for r, _ in messages]
    for pair in messages:
        if pair[0].heard_at is None and pair[0].id != cursor:
            return pair
    if not messages:
        return None
    return messages[(ids.index(cursor) + 1) % len(ids) if cursor in ids else 0]


class RecordingSlots:
    def __init__(
        self,
        db: Database,
        clock: Callable[[], datetime],
        on_purge: Callable[[Recording], None] | None = None,
    ):
        self._db = db
        self._clock = clock
        self._on_purge = on_purge

    def put(
        self,
        slot: Slot | str,
        media: str,
        *,
        duration_s: float | None = None,
        created_at: datetime | None = None,
        meta: dict[str, Any] | None = None,
        rec_id: str | None = None,
        caller_id: str | None = None,
        held: bool = False,
    ) -> Recording:
        """Make a new recording live in `slot`; the old live one from the same
        caller becomes superseded. A recording older than that live one (e.g. a
        late sync), or than one already superseded, is archived as superseded
        instead. No caller and the fallback caller count as the same person. A
        `held` recording only waits for `approve`, and remembers in `meta` that
        it was held, and since when."""
        slot = Slot(slot)
        media = check_rel_path(media)
        created = created_at or self._clock()
        rec_id = rec_id or uuid.uuid4().hex
        meta = {**(meta or {}), **({"held": True, "held_since": ts_str(self._clock())} if held else {})}
        with self._db.tx() as c:
            if c.execute("SELECT 1 FROM recordings WHERE id=?", (rec_id,)).fetchone():
                raise StoreError(f"recording {rec_id!r} already exists")
            c.execute(
                "INSERT INTO recordings(id, slot, media, created_at, duration_s, meta, status, "
                "caller_id) VALUES (?,?,?,?,?,?,?,?)",
                (
                    rec_id,
                    slot.value,
                    media,
                    ts_str(created),
                    duration_s,
                    json.dumps(meta),
                    RecStatus.HELD.value,
                    caller_id or None,
                ),
            )
            if not held:
                self._go_live(c, rec_id)
        return self.get(rec_id)

    def approve(self, rec_id: str) -> Recording:
        """The parent's OK for a held recording: it goes live as in `put`, or is
        superseded if a newer one from the same person is live or was replaced."""
        with self._db.tx() as c:
            rec = self.get(rec_id)
            if rec.status is not RecStatus.HELD:
                raise StoreError(f"recording {rec_id!r} is not held")
            self._update(rec_id, "meta=?", (json.dumps({**rec.meta, "approved": True}),))
            self._go_live(c, rec_id)
        return self.get(rec_id)

    def held(self) -> list[Recording]:
        """What waits for a parent's OK, oldest first."""
        rows = self._db.query(
            "SELECT * FROM recordings WHERE status=? ORDER BY created_at, rowid",
            (RecStatus.HELD.value,),
        )
        return [Recording.from_row(r) for r in rows]

    def _go_live(self, c, rec_id: str) -> None:
        """Inside a transaction: make `rec_id` live in place of the same person's
        live recording, unless a newer one of theirs is live or superseded."""
        rec = self.get(rec_id)
        same = "slot=? AND COALESCE(caller_id, ?)=?"
        person = (rec.slot.value, DEFAULT_ID, rec.caller_id or DEFAULT_ID)
        newer = c.execute(
            f"SELECT id FROM recordings WHERE {same} AND status IN ('live', 'superseded') "
            "AND created_at>? ORDER BY status='live' DESC, created_at DESC, rowid DESC LIMIT 1",
            (*person, ts_str(rec.created_at)),
        ).fetchone()
        supersede = "UPDATE recordings SET status='superseded', superseded_at=?, superseded_by=? WHERE "
        now = ts_str(self._clock())
        if newer is not None:
            c.execute(supersede + "id=?", (now, newer["id"], rec_id))
        else:
            c.execute(supersede + f"{same} AND status='live'", (now, rec_id, *person))
            c.execute("UPDATE recordings SET status='live' WHERE id=?", (rec_id,))

    def get(self, rec_id: str) -> Recording:
        r = self._db.query_one("SELECT * FROM recordings WHERE id=?", (rec_id,))
        if r is None:
            raise StoreError(f"no recording {rec_id!r}")
        return Recording.from_row(r)

    def find(self, rec_id: str) -> Recording | None:
        r = self._db.query_one("SELECT * FROM recordings WHERE id=?", (rec_id,))
        return Recording.from_row(r) if r else None

    def live(self, slot: Slot | str) -> Recording | None:
        r = self._db.query_one(
            "SELECT * FROM recordings WHERE slot=? AND status='live' "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (Slot(slot).value,),
        )
        return Recording.from_row(r) if r else None

    def caller_messages(self, line: PhoneLine) -> list[tuple[Recording, Caller]]:
        """The newest live message of each caller on `line`, newest first.
        Messages from before the caller list that `assign_old` left, or that
        arrived after it, belong to the reply contact, or stay Grandma-La's if
        there is none."""
        fallback = line.caller(line.reply_contact) or effective(PhoneLine((), None)).callers[0]
        rows = self._db.query(
            "SELECT * FROM recordings WHERE slot=? AND status='live' "
            "ORDER BY created_at DESC, rowid DESC",
            (Slot.ALLOWED_CALLERS.value,),
        )
        newest: dict[str, tuple[Recording, Caller]] = {}
        for rec in map(Recording.from_row, rows):
            old = rec.caller_id in (None, DEFAULT_ID)
            caller = fallback if old else line.caller(rec.caller_id)
            if caller is not None:
                newest.setdefault(caller.id, (rec, caller))
        return list(newest.values())

    def assign_old(self, line: PhoneLine) -> None:
        """Give the messages without a listed caller to one on `line` for good,
        so that they don't move when the reply contact changes: to Grandma-La if
        she is listed by that name, else to the reply contact, else to nobody."""
        name = effective(PhoneLine((), None)).callers[0].name.casefold()
        owner = next((c for c in line.callers if c.name.casefold() == name),
                     line.caller(line.reply_contact))
        if owner is None:
            return
        with self._db.tx() as c:
            c.execute(
                "UPDATE recordings SET caller_id=? WHERE slot=? AND COALESCE(caller_id, ?)=?",
                (owner.id, Slot.ALLOWED_CALLERS.value, DEFAULT_ID, DEFAULT_ID),
            )
            live = c.execute(
                "SELECT id FROM recordings WHERE slot=? AND status='live' AND caller_id=? "
                "ORDER BY created_at DESC, rowid DESC",
                (Slot.ALLOWED_CALLERS.value, owner.id),
            ).fetchall()
            for r in live[1:]:  # the list was emptied and now has this caller again
                c.execute(
                    "UPDATE recordings SET status='superseded', superseded_at=?, superseded_by=? "
                    "WHERE id=?",
                    (ts_str(self._clock()), live[0]["id"], r["id"]),
                )

    def history(self, slot: Slot | str | None = None, *, limit: int = 100) -> list[Recording]:
        """Archive view, newest first, every status included."""
        if slot is None:
            rows = self._db.query(
                "SELECT * FROM recordings ORDER BY created_at DESC LIMIT ?", (limit,)
            )
        else:
            rows = self._db.query(
                "SELECT * FROM recordings WHERE slot=? ORDER BY created_at DESC LIMIT ?",
                (Slot(slot).value, limit),
            )
        return [Recording.from_row(r) for r in rows]

    def _update(self, rec_id: str, sql: str, params=()) -> Recording:
        with self._db.tx() as c:
            if c.execute(f"UPDATE recordings SET {sql} WHERE id=?", (*params, rec_id)).rowcount == 0:
                raise StoreError(f"no recording {rec_id!r}")
        return self.get(rec_id)

    def withhold(self, rec_id: str) -> Recording:
        """Parent delete: no longer live or published; kept in the archive."""
        return self._update(
            rec_id,
            "status='withheld', withheld_at=COALESCE(withheld_at, ?)",
            (ts_str(self._clock()),),
        )

    def keep_name(self, caller: Caller) -> None:
        """Before `caller` leaves the list: their messages stay under this name."""
        with self._db.tx() as c:
            c.execute("UPDATE recordings SET meta=json_set(meta, '$.caller_name', ?) "
                      "WHERE slot=? AND caller_id=?",
                      (caller.name, Slot.ALLOWED_CALLERS.value, caller.id))

    def not_for(self, before: Caller | None, after: Caller | None) -> list[str]:
        """The child's messages that `after` must not hear, because they were
        recorded for someone else. The older ones count too: the cloud plays the
        newest one that is not withheld. Those that don't say whom they are for
        are from before that was kept, so they are marked as for `before`. The fallback
        caller and a listed one with that name are the same person."""
        with self._db.tx() as c:
            if before is not None:
                c.execute("UPDATE recordings SET meta=json_set(meta, '$.to', ?, '$.to_id', ?) "
                          "WHERE slot=? AND json_extract(meta, '$.to_id') IS NULL",
                          (before.name, before.id, Slot.CHILD_USER.value))
            if after is None:
                return []
            if after.id == DEFAULT_ID:  # else she loses them when she is listed again
                c.execute("UPDATE recordings SET meta=json_set(meta, '$.to_id', ?) "
                          "WHERE slot=? AND lower(json_extract(meta, '$.to'))=lower(?)",
                          (DEFAULT_ID, Slot.CHILD_USER.value, after.name))
            rows = c.execute(
                "SELECT id, json_extract(meta, '$.to_id') AS to_id, json_extract(meta, '$.to') AS name "
                "FROM recordings WHERE slot=? AND status<>'withheld'", (Slot.CHILD_USER.value,)).fetchall()
        return [r["id"] for r in rows if r["to_id"] != after.id and not (
            r["to_id"] == DEFAULT_ID and r["name"].lower() == after.name.lower())]

    def mark_heard(self, rec_id: str, at: datetime | None = None) -> Recording:
        return self._update(
            rec_id, "heard_at=COALESCE(heard_at, ?)", (ts_str(at or self._clock()),)
        )

    def mark_unheard(self, rec_id: str) -> Recording:
        return self._update(rec_id, "heard_at=NULL", ())

    def mark_published(self, rec_id: str, at: datetime | None = None) -> Recording:
        return self._update(
            rec_id, "published_at=COALESCE(published_at, ?)", (ts_str(at or self._clock()),)
        )

    def review_ends_at(self, rec: Recording, review_delay_s: float) -> datetime:
        """Nominal end of the review window (recording time + delay). The cloud
        is authoritative and also pauses the window during quiet hours."""
        return rec.created_at + timedelta(seconds=review_delay_s)

    def purge(self, rec_id: str, *, confirm: bool = False) -> Recording:
        if not confirm:
            raise StoreError("purge needs confirm=True")
        rec = self.get(rec_id)
        with self._db.tx() as c:
            c.execute("DELETE FROM recordings WHERE id=?", (rec_id,))
        if self._on_purge:
            self._on_purge(rec)
        return rec
