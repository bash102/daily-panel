"""Pi <-> cloud sync (PLAN M8, protocol in docs/SYNC.md).

    store = Store(data_dir, recover_outbox=True)   # only this process recovers
    client = SyncClient(store, os.environ["ZOZOBOX_CLOUD_URL"], os.environ["ZOZOBOX_BOX_TOKEN"])
    client.run_once()          # one pass
    client.run(stop_event)     # loop with offline backoff

One pass:
1. config: when quiet hours, timezone, review delay, child's name or caller
   list differ from what was last queued, queue control/config.json in the outbox.
2. announce: each new live child reply (a held one only once approved) gets a
   control/child_user/<rec_id>.json {action: "new"} command queued in the outbox
   (after its audio, which the engine queued when it saved the take).
3. upload: first every pending withhold command (control/child_user/<id>-withhold.json),
   ignoring its backoff, so a withhold is never stuck behind other uploads;
   then drain the rest of the outbox. Files go up as raw bytes, JSON records
   as JSON, both with PUT /api/objects/<remote_key>. A "new" command whose
   reply was replaced, withheld or purged since it was queued is dropped unsent.
   Items claimed but not tried because the box went offline (or the token
   was refused) go back to the queue without a backoff penalty.
4. config check: when the worker reports another config than ours (it lost
   it, or was too old to know a field), queue ours again: never while one is
   still waiting to upload, and at most once per CONFIG_RESEND_S.
5. callers: fetch new caller messages, download, loudness-normalize, and put
   them in the store's allowed_callers slot (live; that caller's previous one is
   superseded), or held for a parent's OK (Store.holds_caller). Each pass looks
   CALLER_OVERLAP further back than the newest message it knows, because
   messages do not arrive in the order they started.
   Ids already imported are remembered (state + the store's event log), so a
   message the parent purged never comes back. A message that keeps failing
   for a reason retrying cannot fix (4xx, bad key, empty body) is skipped
   after CALLER_MAX_TRIES passes, so it cannot block newer ones.
6. rejected: log each call from someone not on the list as a "phone_rejected"
   event, at most REJECTED_PER_DAY per box day.
7. status: mark child replies the cloud has published.

Keys saved before the rename (recordings/grandma/) are still read; only new
ones are written.

Nothing here raises out of run_once(): errors are logged and reported, and
the next pass tries again.
"""

from __future__ import annotations

import logging
import mimetypes
import shutil
import tempfile
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from ..store import Slot, Store
from ..store.content import check_rel_path
from ..store.db import ts_str
from ..store.events import EventType
from ..store.outbox import DONE, INFLIGHT, PENDING
from ..store.recordings import RecStatus
from ..store.settings import SPECS, SettingsError
from .api import CallerMessage, CloudApi, CloudError, RejectedCall, iso_utc, parse_iso
from .state import SyncState, load_state, save_state, state_path
from .transport import Transport

log = logging.getLogger(__name__)

CONFIG_KEY = "control/config.json"
CHILD_PREFIX = "recordings/child_user/"
CONTROL_PREFIX = "control/child_user/"
# New name first (the only one written), then the old one (still read).
CALLER_PREFIXES = ("recordings/allowed_callers/", "recordings/grandma/")
# Messages are ordered by when they started, so a long one, or one whose copy the
# worker had to retry (for about an hour), can show up below the watermark.
CALLER_OVERLAP = timedelta(hours=2)
CALLER_MAX_TRIES = 3  # passes a permanently failing caller message is retried
REJECTED_PAGE = 50
REJECTED_PAGES = 4  # per pass
# ponytail: one cap for everyone, so a flood hides later callers that day; cap per number if it matters
REJECTED_PER_DAY = 200  # events kept per box day, however often someone redials
CONFIG_RESEND_S = 3600.0  # a config the worker does not take over is sent again this often
MAX_BACKOFF_EXP = 30

# normalizer(src, dst): write a loudness-normalized WAV of src to dst; raise on failure.
Normalizer = Callable[[Path, Path], Any]


def child_new_key(rec_id: str) -> str:
    return f"{CONTROL_PREFIX}{rec_id}.json"


def child_withhold_key(rec_id: str) -> str:
    """The key M9's dashboard queues (with child_withhold_record) to withhold a reply."""
    return f"{CONTROL_PREFIX}{rec_id}-withhold.json"


def child_withhold_record(rec_id: str) -> dict[str, Any]:
    return {"action": "withhold", "rec_id": rec_id}


def _is_withhold_key(key: str) -> bool:
    return key.startswith(CONTROL_PREFIX) and key.endswith("-withhold.json")


def enqueue_withhold(store: Store, rec_id: str) -> None:
    """Helper for the dashboard: queue the withhold command (it must also call
    store.recordings.withhold(rec_id) itself)."""
    store.outbox.enqueue(child_withhold_key(rec_id), record=child_withhold_record(rec_id),
                         content_type="application/json")


def config_record(store: Store) -> dict[str, Any]:
    s = store.settings.as_dict()
    return {
        "quiet_hours": s["quiet_hours"],
        "timezone": s["timezone"],
        "review_delay_s": int(s["review_delay_s"]),
        "child_name": s["child_name"],
        "phone_line": s["phone_line"],
    }


def _parsed_config_value(key: str, value: Any) -> Any:
    """`value` as the setting reads it, so that spelling does not count as a
    difference, nor does a caller's `hold`, which only the box uses. None when
    it is not valid."""
    if key == "phone_line" and value is None:
        return SPECS[key].default  # the worker's null is our empty list
    try:
        parsed = SPECS[key].parse(value)
    except SettingsError:
        return None
    if key == "phone_line":
        return replace(parsed, callers=tuple(replace(c, hold=False) for c in parsed.callers))
    return parsed


def default_normalizer() -> Normalizer | None:
    """ffmpeg two-pass loudnorm to -16 LUFS (SPEC 5), or None without ffmpeg."""
    if shutil.which("ffmpeg") is None:
        return None
    from ..audio.loudness import normalize

    return lambda src, dst: normalize(src, dst)


class CallerImportError(CloudError):
    """A caller message that retrying cannot fix (bad key, empty body)."""

    def __init__(self, message: str):
        super().__init__(message, status=422)


def _permanent(e: CloudError) -> bool:
    return isinstance(e, CallerImportError) or (not e.retryable and not e.auth)


def _is_new_command(key: str) -> bool:
    return key.startswith(CONTROL_PREFIX) and key.endswith(".json") \
        and not key.endswith("-withhold.json")


@dataclass
class SyncReport:
    online: bool = True
    config_queued: bool = False
    announced: list[str] = field(default_factory=list)
    uploaded: int = 0
    failed: int = 0
    skipped_missing: int = 0
    released: int = 0
    dropped_withheld: list[str] = field(default_factory=list)
    imported: list[str] = field(default_factory=list)
    caller_skipped: list[str] = field(default_factory=list)
    published: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.online and not self.errors


_REC_ID_OK = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


def _valid_rec_id(rec_id: str) -> bool:
    return 0 < len(rec_id) <= 100 and set(rec_id) <= _REC_ID_OK


class SyncClient:
    def __init__(
        self,
        store: Store,
        base_url: str,
        token: str,
        clock: Callable[[], datetime] | None = None,
        *,
        transport: Transport | None = None,
        normalizer: Normalizer | None | str = "auto",
        batch_size: int = 10,
        max_uploads_per_run: int = 200,
        caller_page: int = 50,
        state_file: str | Path | None = None,
        timeout_s: float = 30.0,
    ):
        self.store = store
        self.api = CloudApi(base_url, token, transport, timeout_s=timeout_s)
        self.clock = clock or store.now
        self.normalizer: Normalizer | None = (
            default_normalizer() if normalizer == "auto" else normalizer  # type: ignore[assignment]
        )
        self.batch_size = batch_size
        self.max_uploads_per_run = max_uploads_per_run
        self.caller_page = caller_page
        self.state_file = Path(state_file) if state_file else state_path(store.data_dir)
        self.state: SyncState = load_state(self.state_file)
        self._lock = threading.Lock()
        self._event_ids: set[str] | None = None  # caller message ids seen in the event log

    def __repr__(self) -> str:
        return f"SyncClient({self.api.base_url!r})"

    # -- one pass ---------------------------------------------------------------
    def run_once(self) -> SyncReport:
        with self._lock:
            rep = SyncReport()
            # The step names prefix the errors the dashboard shows.
            for name, step in (
                ("config", self._push_config),
                ("announce", self._announce_child),
                ("upload", self._drain_outbox),
                ("config check", self._check_config),
                ("callers", self._import_callers),
                ("rejected", self._import_rejected),
                ("status", self._child_status),
            ):
                if not rep.online and name in ("config check", "callers", "rejected", "status"):
                    break  # no point trying more network calls this pass
                try:
                    step(rep)
                except CloudError as e:
                    if e.offline:
                        rep.online = False
                    rep.errors.append(f"{name}: {e}")
                    log.warning("sync: %s: %s", name, e)
                except Exception as e:  # never crash the sync process
                    rep.errors.append(f"{name}: {e!r}")
                    log.exception("sync: %s step failed", name)
            self._record_status(rep)
            return rep

    def _save(self) -> None:
        try:
            save_state(self.state_file, self.state)
        except Exception:
            log.exception("sync: could not save %s", self.state_file)

    def _record_status(self, rep: SyncReport) -> None:
        st = self.state.status
        now = iso_utc(self.clock())
        st.last_run_at = now
        st.online = rep.online
        st.uploaded_total += rep.uploaded
        st.imported_total += len(rep.imported)
        if rep.ok:
            st.last_ok_at = now
            st.last_error = None
        else:
            st.last_error = "; ".join(rep.errors)[:500] or None
        self._save()

    # -- 1. config --------------------------------------------------------------
    def _push_config(self, rep: SyncReport) -> None:
        cfg = config_record(self.store)
        last = self.state.last_config or {}
        if cfg != last:
            self._queue_config(cfg, [k for k in cfg if k not in last or cfg[k] != last[k]], rep)

    def _queue_config(self, cfg: dict[str, Any], changed: list[str], rep: SyncReport) -> None:
        self.store.outbox.enqueue(CONFIG_KEY, record=cfg, content_type="application/json")
        self.state.last_config = cfg
        self.state.config_queued_at = iso_utc(self.clock())
        self._save()
        rep.config_queued = True
        # Only the keys: the values hold family names and phone numbers.
        log.info("sync: queued config (%s)", ", ".join(changed))

    # -- 2. announce child replies -------------------------------------------------
    def _announce_child(self, rep: SyncReport) -> None:
        rec = self.store.recordings.live(Slot.CHILD_USER)
        if rec is None or self.state.is_announced(rec.id):
            return
        if not _valid_rec_id(rec.id) or not rec.media.startswith(CHILD_PREFIX):
            log.warning("sync: cannot announce recording %r (%s)", rec.id, rec.media)
        else:
            record = {
                "action": "new",
                "rec_id": rec.id,
                "media_key": rec.media,
                "recorded_at": iso_utc(rec.created_at),
                "duration_s": rec.duration_s,
            }
            if rec.approved:
                record["approved"] = True
            self.store.outbox.enqueue(child_new_key(rec.id), record=record,
                                      content_type="application/json")
            rep.announced.append(rec.id)
            log.info("sync: queued child reply %s for review/publish", rec.id)
        self.state.add_announced(rec.id)
        self._save()

    # -- 3. outbox ----------------------------------------------------------------
    def _drain_outbox(self, rep: SyncReport) -> None:
        self._send_withholds(rep)
        if not rep.online:
            return
        handled = 0
        while handled < self.max_uploads_per_run:
            batch = self.store.outbox.claim(min(self.batch_size, self.max_uploads_per_run - handled))
            if not batch:
                return
            for n, item in enumerate(batch):
                handled += 1
                if not self._upload(item, rep):
                    self._release_all(batch[n + 1:], rep)
                    return

    def _send_withholds(self, rep: SyncReport) -> None:
        """Withholds go first and ignore their backoff: the cloud must learn
        about them before it can publish (SPEC 2.2.4)."""
        try:
            rows = self.store.db.query(
                "SELECT id FROM outbox WHERE status=? AND remote_key GLOB ? ORDER BY id",
                (PENDING, f"{CONTROL_PREFIX}*-withhold.json"),
            )
        except Exception:
            log.exception("sync: could not list withhold commands")
            return
        for r in rows:
            if not self._lease(r["id"]):
                continue
            try:
                item = self.store.outbox.get(r["id"])
            except Exception:
                log.exception("sync: could not read outbox item %s", r["id"])
                continue
            if not self._upload(item, rep):
                return

    def _lease(self, item_id: int) -> bool:
        try:
            with self.store.db.tx() as c:
                return c.execute(
                    "UPDATE outbox SET status=?, claimed_at=? WHERE id=? AND status=?",
                    (INFLIGHT, ts_str(self.clock()), item_id, PENDING),
                ).rowcount == 1
        except Exception:
            log.exception("sync: could not lease outbox item %s", item_id)
            return False

    def _release_all(self, items, rep: SyncReport) -> None:
        """Back to the queue, due now, attempts unchanged: they were never tried."""
        for it in items:
            try:
                with self.store.db.tx() as c:
                    c.execute(
                        "UPDATE outbox SET status=?, claimed_at=NULL WHERE id=? AND status=?",
                        (PENDING, it.id, INFLIGHT),
                    )
                rep.released += 1
            except Exception:
                log.exception("sync: could not release outbox item %s", it.id)

    def _new_command_is_stale(self, item) -> bool:
        """Only the current live reply may be announced, including on retries."""
        rec_id = item.remote_key.rsplit("/", 1)[1][:-len(".json")]
        rec = self.store.recordings.find(rec_id)
        return rec is None or rec.slot is not Slot.CHILD_USER or rec.status is not RecStatus.LIVE

    def _newer_withhold_waits(self, item) -> bool:
        """Until the cloud confirms withholding a newer (or purged) reply, it would
        file this one as already replaced, for good."""
        return self.store.db.query_one(
            "SELECT 1 FROM outbox o LEFT JOIN recordings r ON o.remote_key = ? || r.id || '-withhold.json' "
            "WHERE o.status<>? AND o.remote_key GLOB ? AND (r.id IS NULL OR r.created_at > "
            "(SELECT created_at FROM recordings WHERE ? || id || '.json' = ?)) LIMIT 1",
            (CONTROL_PREFIX, DONE, f"{CONTROL_PREFIX}*-withhold.json", CONTROL_PREFIX, item.remote_key),
        ) is not None

    def _withhold_waits(self) -> bool:
        return self.store.db.query_one(
            "SELECT 1 FROM outbox WHERE status<>? AND remote_key GLOB ? LIMIT 1",
            (DONE, f"{CONTROL_PREFIX}*-withhold.json")) is not None

    def _upload(self, item, rep: SyncReport) -> bool:
        """Try one claimed item. False means stop this pass (offline or auth)."""
        try:
            if _is_new_command(item.remote_key) and self._new_command_is_stale(item):
                log.info("sync: %s: reply no longer live; not announcing it", item.remote_key)
                self.store.outbox.mark_done(item.id)
                rep.dropped_withheld.append(item.remote_key)
                return True
            if _is_new_command(item.remote_key) and self._newer_withhold_waits(item):
                raise CloudError("waiting for the cloud to confirm withholding a newer message")
            # It may name a new listener, who must not hear what is being withheld.
            if item.remote_key == CONFIG_KEY and self._withhold_waits():
                raise CloudError("waiting for the cloud to confirm withholding a message")
            if item.is_file:
                path = item.local_path
                assert path is not None
                try:
                    data = path.read_bytes()
                except FileNotFoundError:
                    # Purged or lost: it can never upload. Close it out loudly.
                    log.warning("sync: %s: local file %s is gone; dropping", item.remote_key, path)
                    self.store.outbox.mark_done(item.id)
                    rep.skipped_missing += 1
                    return True
                ctype = item.content_type or mimetypes.guess_type(path.name)[0] \
                    or "application/octet-stream"
                self.api.put_object(item.remote_key, data, ctype)
            else:
                ack = self.api.put_json(item.remote_key, item.record)
                if _is_withhold_key(item.remote_key):
                    if not (isinstance(ack, dict) and ack.get("ok") is True
                            and ack.get("key") == item.remote_key and ack.get("applied") is True
                            and ack.get("result") == "withheld"):
                        raise CloudError("Worker did not confirm withholding")
                elif _is_new_command(item.remote_key):
                    # A worker from before the rename stores the key without applying it.
                    if not (isinstance(ack, dict) and ack.get("applied") is True):
                        raise CloudError("Worker did not apply the new message command")
            self.store.outbox.mark_done(item.id)
            rep.uploaded += 1
            return True
        except CloudError as e:
            self._fail(item.id, str(e))
            rep.failed += 1
            if e.offline:
                rep.online = False
                rep.errors.append(f"upload: {e}")
                return False
            if e.auth:
                rep.errors.append(f"upload: {e}")
                return False
            log.warning("sync: upload of %s failed: %s", item.remote_key, e)
            # A withhold that keeps failing means a reply may still publish:
            # surface it on the Sync card even though it will be retried.
            if not e.retryable or _is_withhold_key(item.remote_key):
                rep.errors.append(f"upload {item.remote_key}: {e}")
            return True
        except Exception as e:
            log.exception("sync: upload of %s failed", item.remote_key)
            self._fail(item.id, repr(e))
            rep.failed += 1
            return True

    def _fail(self, item_id: int, err: str) -> None:
        try:
            self.store.outbox.mark_failed(item_id, err)
        except Exception:
            log.exception("sync: could not mark outbox item %s failed", item_id)

    # -- 4. config check ------------------------------------------------------------
    def _check_config(self, rep: SyncReport) -> None:
        cfg = config_record(self.store)
        if cfg != self.state.last_config:
            return  # changed during this pass: the next one queues it
        if self.store.db.query_one("SELECT 1 FROM outbox WHERE remote_key=? AND status<>? LIMIT 1",
                                   (CONFIG_KEY, DONE)):
            return  # not there yet, or refused: the outbox keeps retrying it
        theirs = self.api.config()
        if isinstance(number := theirs.get("phone_number"), str):  # an older worker sends none
            self.state.status.phone_number = number or None
        page = theirs.get("message_page")
        self.state.status.message_page = page if isinstance(page, str) and page else None
        if "phone_line" not in theirs:
            return  # an older worker drops the list, so it would always differ
        changed = [k for k, v in cfg.items()
                   if _parsed_config_value(k, theirs.get(k)) != _parsed_config_value(k, v)]
        if not changed:
            return
        queued = parse_iso(self.state.config_queued_at)
        # A time in the future means the clock was set back since.
        if queued and timedelta(0) <= self.clock() - queued < timedelta(seconds=CONFIG_RESEND_S):
            return
        self._queue_config(cfg, changed, rep)

    # -- 5. callers' messages ------------------------------------------------------
    def _import_callers(self, rep: SyncReport) -> None:
        # Every pass asks again for the last CALLER_OVERLAP; remembered ids make
        # the import idempotent, even after a purge.
        newest = parse_iso(self.state.caller_since)
        since = iso_utc(newest - CALLER_OVERLAP) if newest else None
        for _ in range(100):  # pages
            msgs = self.api.caller_messages(since, self.caller_page)
            for m in msgs:
                if not self._already_imported(m.id):
                    try:
                        self._import_one(m)
                    except CloudError as e:
                        if not _permanent(e) or not self._give_up_on(m.id, e, rep):
                            raise  # stop here, keep the watermark; retry next pass
                    else:
                        self.state.add_caller_imported(m.id)
                        self.state.caller_failures.pop(m.id, None)
                        rep.imported.append(m.id)
                        self._save()
                if newest is None or m.recorded_at > newest:
                    newest = m.recorded_at
                    self.state.caller_since = m.recorded_at_raw
                    self._save()
            if len(msgs) < self.caller_page or msgs[-1].recorded_at_raw == since:
                return
            since = msgs[-1].recorded_at_raw  # inclusive, like the first one

    def _already_imported(self, rec_id: str) -> bool:
        if self.state.is_caller_imported(rec_id) or rec_id in self.state.caller_skipped:
            return True
        if self.store.recordings.find(rec_id) is not None:
            self.state.add_caller_imported(rec_id)
            return True
        # Tombstones that survive both a purge and a lost sync_state.json:
        # every import logged a "recording" event with source "cloud".
        if self._event_ids is None:
            self._event_ids = set()
            try:
                for ev in self.store.events.query(types=["recording"], limit=None):
                    p = ev.payload if isinstance(ev.payload, dict) else {}
                    if p.get("source") == "cloud" and isinstance(p.get("rec_id"), str):
                        self._event_ids.add(p["rec_id"])
            except Exception:
                log.exception("sync: could not read the event log for imported ids")
        if rec_id in self._event_ids:
            self.state.add_caller_imported(rec_id)
            return True
        return False

    def _give_up_on(self, rec_id: str, e: CloudError, rep: SyncReport) -> bool:
        """Count a permanent failure; True once the message is skipped for good."""
        n = self.state.caller_failures.get(rec_id, 0) + 1
        if n < CALLER_MAX_TRIES:
            self.state.caller_failures[rec_id] = n
            self._save()
            return False
        self.state.caller_failures.pop(rec_id, None)
        self.state.add_caller_skipped(rec_id)
        self._save()
        log.error("sync: skipping caller message %s after %d tries: %s", rec_id, n, e)
        rep.caller_skipped.append(rec_id)
        rep.errors.append(f"caller messages: skipped {rec_id}: {e}")
        return True

    def _import_one(self, m: CallerMessage) -> None:
        if not m.key.startswith(CALLER_PREFIXES):
            raise CallerImportError(f"caller message {m.id}: unexpected key {m.key!r}")
        try:
            rel = check_rel_path(m.key)
        except Exception as e:
            raise CallerImportError(f"caller message {m.id}: bad key {m.key!r}: {e}") from e  # media/recordings/allowed_callers/YYYY/MM/DD/<id>.wav
        data = self.api.get_object(m.key)
        if not data:
            raise CallerImportError(f"caller message {m.id}: empty download")
        data = self._normalized(data, m.id)
        self.store.write_media(rel, data)
        with self.store.db.tx():
            rec = self.store.recordings.put(
                Slot.ALLOWED_CALLERS, rel, duration_s=m.duration_s, created_at=m.recorded_at,
                rec_id=m.id, caller_id=m.caller_id, held=self.store.holds_caller(m.caller_id),
                meta={"source": "cloud", "key": m.key, "caller_id": m.caller_id,
                      "caller": m.caller, "caller_name": m.caller_name},
            )
        try:
            self.store.events.append("recording", {
                "slot": Slot.ALLOWED_CALLERS.value, "saved": True, "rec_id": rec.id,
                "duration_s": m.duration_s, "source": "cloud", "live": rec.live,
            }, media=rel)
        except Exception:
            log.exception("sync: could not log caller message event")
        log.info("sync: imported caller message %s (%s)", m.id, rec.status.value)

    def _normalized(self, data: bytes, rec_id: str) -> bytes:
        if self.normalizer is None:
            return data
        with tempfile.TemporaryDirectory(prefix="zozobox-sync-") as td:
            src, dst = Path(td) / "in.wav", Path(td) / "out.wav"
            src.write_bytes(data)
            try:
                self.normalizer(src, dst)
                out = dst.read_bytes()
                if out:
                    return out
                log.warning("sync: normalizing %s gave nothing; keeping the original", rec_id)
            except Exception as e:
                log.warning("sync: normalizing %s failed (%s); keeping the original", rec_id, e)
        return data

    # -- 6. rejected calls -------------------------------------------------------------
    def _import_rejected(self, rep: SyncReport) -> None:
        # `since` is inclusive, ids are remembered. No overlap as for messages:
        # called_at is when the worker stores the row, so none arrives late.
        for _ in range(REJECTED_PAGES):
            before = self.state.rejected_since
            try:
                calls = self.api.rejected_calls(before, REJECTED_PAGE)
            except CloudError as e:
                if e.status == 404:
                    return  # a worker from before the caller list
                raise
            for c in calls:
                if c.id not in self.state.rejected_imported:
                    self._log_rejected(c)
                    self.state.add_rejected_imported(c.id)
                self.state.rejected_since = c.called_at_raw
            if self.state.rejected_since != before:
                self._save()
            if len(calls) < REJECTED_PAGE or self.state.rejected_since == before:
                return

    def _log_rejected(self, c: RejectedCall) -> None:
        events = self.store.events
        same_moment = events.query(EventType.PHONE_REJECTED, since=c.called_at,
                                   until=c.called_at + timedelta(milliseconds=1))
        if any(e.payload.get("call_id") == c.id for e in same_moment):
            return  # logged before sync_state.json was lost
        if events.count(EventType.PHONE_REJECTED, self.store.box_day(c.called_at)) >= REJECTED_PER_DAY:
            log.warning("sync: over %d rejected calls in a day; not logging %s", REJECTED_PER_DAY, c.id)
            return
        events.append(EventType.PHONE_REJECTED,
                      {"call_id": c.id, "caller": c.caller, "called_at": c.called_at_raw},
                      ts=c.called_at)

    # -- 7. child publish status -------------------------------------------------------
    def _child_status(self, rep: SyncReport) -> None:
        cancel = False
        for s in self.api.child_messages():
            # A was registered before the outage, B replaced it offline, and
            # B may never be announced (e.g. a parent withheld it). Cancel A
            # while pending. Leave previously published history alone.
            if s.status == "pending":
                rec = self.store.recordings.find(s.rec_id)
                if rec and rec.slot is Slot.CHILD_USER and rec.status is RecStatus.SUPERSEDED:
                    enqueue_withhold(self.store, rec.id)
                    cancel = True
                continue
            if s.status != "published" or s.published_at is None:
                continue
            rec = self.store.recordings.find(s.rec_id)
            if rec is None or rec.slot is not Slot.CHILD_USER or rec.published_at is not None:
                continue
            self.store.recordings.mark_published(s.rec_id, at=s.published_at)
            rep.published.append(s.rec_id)
        if cancel:
            self._send_withholds(rep)

    # -- loop -----------------------------------------------------------------------
    def run(
        self,
        stop: threading.Event | None = None,
        *,
        interval_s: float = 30.0,
        max_backoff_s: float = 600.0,
        max_passes: int | None = None,
        wait: Callable[[float], Any] | None = None,
    ) -> None:
        """Loop until `stop` is set: a pass every `interval_s`, backing off
        (doubling up to `max_backoff_s`) while offline or failing."""
        stop = stop or threading.Event()
        wait = wait or stop.wait
        failures = 0
        passes = 0
        while not stop.is_set():
            try:
                rep = self.run_once()
                ok = rep.ok
            except Exception:  # pragma: no cover - run_once guards itself
                log.exception("sync: pass failed")
                ok = False
            failures = 0 if ok else failures + 1
            passes += 1
            if max_passes is not None and passes >= max_passes:
                return
            delay = interval_s if failures == 0 else \
                min(interval_s * (2 ** min(failures, MAX_BACKOFF_EXP)), max_backoff_s)
            wait(delay)


__all__ = [
    "CallerImportError", "SyncClient", "SyncReport", "config_record", "enqueue_withhold", "child_new_key",
    "child_withhold_key", "child_withhold_record", "default_normalizer", "CALLER_PREFIXES",
    "CHILD_PREFIX", "CONTROL_PREFIX",
]
