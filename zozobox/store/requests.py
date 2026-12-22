"""What a parent asks the box to do from the dashboard.

The dashboard process adds a request; the engine process polls for it and
finishes it. At most one request of a kind is pending: the database enforces
that (index `box_requests_pending`), because both processes write.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Callable

from .db import Database, StoreError, parse_ts, ts_str

RECORD_MESSAGE = "record_message"
REQUEST_MAX_AGE_S = 300
KEEP = 100  # rows; only the latest is ever shown


class RequestStatus(str, Enum):
    PENDING = "pending"
    STARTED = "started"
    DROPPED_QUIET = "dropped_quiet"
    DROPPED_STALE = "dropped_stale"
    DROPPED_NO_CONTACT = "dropped_no_contact"


@dataclass(frozen=True)
class BoxRequest:
    id: int
    kind: str
    created_at: datetime
    status: RequestStatus
    finished_at: datetime | None

    @classmethod
    def from_row(cls, r) -> "BoxRequest":
        return cls(id=r["id"], kind=r["kind"], created_at=parse_ts(r["created_at"]),
                   status=RequestStatus(r["status"]), finished_at=parse_ts(r["finished_at"]))

    def stale(self, now: datetime) -> bool:
        """Also when it is from the future: the clock was set back since."""
        return abs((now - self.created_at).total_seconds()) > REQUEST_MAX_AGE_S


class BoxRequests:
    def __init__(self, db: Database, clock: Callable[[], datetime]):
        self._db = db
        self._clock = clock

    def add(self, kind: str) -> BoxRequest:
        """A new pending request, or the one already pending. A pending one
        that is stale (the engine was off) is dropped and replaced."""
        now = self._clock()
        with self._db.tx() as c:
            old = self.pending(kind)
            if old is not None and old.stale(now):
                self.finish(old.id, RequestStatus.DROPPED_STALE)
            c.execute(
                "INSERT INTO box_requests(kind, created_at, status) VALUES (?,?,'pending') "
                "ON CONFLICT DO NOTHING", (kind, ts_str(now)))
            c.execute(
                "DELETE FROM box_requests WHERE status<>'pending' "
                "AND id <= (SELECT MAX(id) FROM box_requests) - ?", (KEEP,))
            return self.pending(kind)

    def pending(self, kind: str) -> BoxRequest | None:
        return self._one("SELECT * FROM box_requests WHERE kind=? AND status='pending'", kind)

    def latest(self, kind: str) -> BoxRequest | None:
        return self._one("SELECT * FROM box_requests WHERE kind=? ORDER BY id DESC LIMIT 1", kind)

    def _one(self, sql: str, kind: str) -> BoxRequest | None:
        r = self._db.query_one(sql, (kind,))
        return None if r is None else BoxRequest.from_row(r)

    def drop_pending(self) -> None:
        """Drop every pending request as stale, whatever its age."""
        with self._db.tx() as c:
            c.execute("UPDATE box_requests SET status=?, finished_at=? WHERE status='pending'",
                      (RequestStatus.DROPPED_STALE.value, ts_str(self._clock())))

    def finish(self, request_id: int, status: RequestStatus | str) -> None:
        """Raises if the request is not pending (any more)."""
        with self._db.tx() as c:
            done = c.execute(
                "UPDATE box_requests SET status=?, finished_at=? WHERE id=? AND status='pending'",
                (RequestStatus(status).value, ts_str(self._clock()), request_id)).rowcount
        if not done:
            raise StoreError(f"no pending request {request_id}")
