"""The sync client's own small persistent state, as JSON next to the DB.

<data_dir>/sync_state.json holds:
- last_config, config_queued_at: the config last queued for control/config.json,
  and when
- announced: child recording ids already queued as control/child_user/<id>.json (bounded)
- caller_since: the newest recorded_at seen from GET /api/allowed_callers/messages
- caller_imported: caller message ids already imported (bounded); with the
  store's "recording" events they stop a purged message from coming back
- caller_skipped / caller_failures: messages given up on after repeated
  permanent failures, and the failure counts of those still being retried
- rejected_since / rejected_imported: the same watermark and ids for
  GET /api/phone/rejected
- status: last run summary (for the dashboard: load_status(data_dir))

The caller_* keys were grandma_*: old files still load, new names win.

Written atomically (temp file + rename). A missing or corrupt file starts
fresh: the worst case is re-sending idempotent commands.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

STATE_FILE = "sync_state.json"
MAX_ANNOUNCED = 500
MAX_CALLER_IDS = 2000


@dataclass
class SyncStatus:
    last_run_at: str | None = None
    last_ok_at: str | None = None
    online: bool | None = None
    last_error: str | None = None
    uploaded_total: int = 0
    imported_total: int = 0
    phone_number: str | None = None
    message_page: str | None = None  # the private links' address; None: the worker has no such page


@dataclass
class SyncState:
    last_config: dict[str, Any] | None = None
    config_queued_at: str | None = None
    announced: list[str] = field(default_factory=list)
    caller_since: str | None = None
    caller_imported: list[str] = field(default_factory=list)
    caller_skipped: list[str] = field(default_factory=list)
    caller_failures: dict[str, int] = field(default_factory=dict)
    rejected_since: str | None = None
    rejected_imported: list[str] = field(default_factory=list)
    status: SyncStatus = field(default_factory=SyncStatus)

    def is_announced(self, rec_id: str) -> bool:
        return rec_id in self.announced

    def add_announced(self, rec_id: str) -> None:
        if rec_id not in self.announced:
            self.announced.append(rec_id)
            del self.announced[:-MAX_ANNOUNCED]

    def is_caller_imported(self, rec_id: str) -> bool:
        return rec_id in self.caller_imported

    def add_caller_imported(self, rec_id: str) -> None:
        if rec_id not in self.caller_imported:
            self.caller_imported.append(rec_id)
            del self.caller_imported[:-MAX_CALLER_IDS]

    def add_caller_skipped(self, rec_id: str) -> None:
        if rec_id not in self.caller_skipped:
            self.caller_skipped.append(rec_id)
            del self.caller_skipped[:-MAX_CALLER_IDS]

    def add_rejected_imported(self, call_id: str) -> None:
        if call_id not in self.rejected_imported:
            self.rejected_imported.append(call_id)
            del self.rejected_imported[:-MAX_CALLER_IDS]

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SyncState":
        st = d.get("status") if isinstance(d.get("status"), dict) else {}
        known = SyncStatus.__dataclass_fields__

        def caller(name: str) -> Any:
            return d.get(f"caller_{name}", d.get(f"grandma_{name}"))

        return cls(
            last_config=d.get("last_config") if isinstance(d.get("last_config"), dict) else None,
            config_queued_at=d["config_queued_at"] if isinstance(d.get("config_queued_at"), str) else None,
            announced=[x for x in d.get("announced", []) if isinstance(x, str)][-MAX_ANNOUNCED:],
            caller_since=caller("since") if isinstance(caller("since"), str) else None,
            caller_imported=_str_list(caller("imported")),
            caller_skipped=_str_list(caller("skipped")),
            caller_failures={k: v for k, v in caller("failures").items()
                             if isinstance(k, str) and isinstance(v, int)}
            if isinstance(caller("failures"), dict) else {},
            rejected_since=d["rejected_since"] if isinstance(d.get("rejected_since"), str) else None,
            rejected_imported=_str_list(d.get("rejected_imported")),
            status=SyncStatus(**{k: v for k, v in st.items() if k in known}),
        )


def _str_list(v: Any) -> list[str]:
    if not isinstance(v, list):
        return []
    return [x for x in v if isinstance(x, str)][-MAX_CALLER_IDS:]


def state_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / STATE_FILE


def load_state(path: str | Path) -> SyncState:
    try:
        d = json.loads(Path(path).read_text("utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not an object")
        return SyncState.from_dict(d)
    except FileNotFoundError:
        return SyncState()
    except Exception as e:
        log.warning("sync: state file %s unreadable (%s); starting fresh", path, e)
        return SyncState()


def save_state(path: str | Path, state: SyncState) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(state), f, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_status(data_dir: str | Path) -> SyncStatus:
    """Last sync summary for the dashboard (read-only; safe from any process)."""
    return load_state(state_path(data_dir)).status
