"""Read-side helpers that turn the store into what each dashboard page shows.

Every function here only reads. Each section of the home page is computed
separately and failures are contained (logged, shown as unavailable), so a
problem in one table never takes the whole dashboard down.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Callable

from ..phone_line import DEFAULT_ID, effective, normalize_number
from ..store import (
    PRINT_ROTATION,
    RECORD_MESSAGE,
    Approval,
    BoxRequest,
    ContentItem,
    Event,
    EventType,
    Kind,
    Recording,
    RecStatus,
    RequestStatus,
    Safety,
    Slot,
    Store,
)
from ..store.settings import child_names
from ..sync.client import CONTROL_PREFIX
from ..today import (card_content, letter_words, media_file, next_card, sound_keys,
                     story_content)

if TYPE_CHECKING:  # pragma: no cover
    from ..engine.sources import PhraseBook, Soundboard

log = logging.getLogger(__name__)

SPEND_EVENT = "spend"
SPEND_CAP_EVENT = "spend_cap_reached"
SAFETY_FAILED_EVENT = "safety_failed"
WITHHOLD_EVENT = "dashboard_withhold"
PANEL_CHILD = "your child"

AUDIO_EXTS = {".wav": "audio/wav", ".opus": "audio/ogg", ".ogg": "audio/ogg",
              ".mp3": "audio/mpeg", ".flac": "audio/flac", ".m4a": "audio/mp4"}
IMAGE_EXTS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
              ".webp": "image/webp", ".gif": "image/gif"}
OTHER_EXTS = {".json": "application/json", ".txt": "text/plain; charset=utf-8"}
MEDIA_TYPES = {**AUDIO_EXTS, **IMAGE_EXTS, **OTHER_EXTS}

CONTENT_KINDS = [k.value for k in Kind]
ARCHIVE_KINDS = CONTENT_KINDS + ["prints", "recordings", "mood"]
MOOD_BAR_LABELS = ("happy", "mad", "sad", "neutral", "unknown", "silent")


def media_kind(rel: str | None) -> str | None:
    """'audio' | 'image' | 'other' | None, from the file extension."""
    if not rel:
        return None
    ext = PurePosixPath(rel).suffix.lower()
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in IMAGE_EXTS:
        return "image"
    return "other"


def safe(fn: Callable[[], Any], default: Any = None, what: str = "") -> Any:
    try:
        return fn()
    except Exception:
        log.exception("dashboard: could not load %s", what or getattr(fn, "__name__", "data"))
        return default


def _num(v: Any) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0.0
    f = float(v)
    return f if math.isfinite(f) else 0.0


# -- spend ------------------------------------------------------------------


@dataclass(frozen=True)
class Spend:
    month_to_date_usd: float
    cap_usd: float
    cap_reached_at: datetime | None
    by_provider: dict[str, float]

    @property
    def fraction(self) -> float:
        if self.cap_usd <= 0:
            return 1.0
        return min(self.month_to_date_usd / self.cap_usd, 1.0)

    @property
    def over(self) -> bool:
        return self.month_to_date_usd >= self.cap_usd or self.cap_reached_at is not None


def month_start_utc(store: Store, now: datetime | None = None) -> datetime:
    local = store.settings.local(now or store.now())
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc)


def spend(store: Store) -> Spend:
    since = month_start_utc(store)
    total = 0.0
    by: dict[str, float] = defaultdict(float)
    for ev in store.events.query(SPEND_EVENT, since=since, limit=None):
        usd = _num(ev.payload.get("usd"))
        total += usd
        by[str(ev.payload.get("provider") or "other")] += usd
    capped = store.events.query(SPEND_CAP_EVENT, since=since, limit=1, newest_first=True)
    return Spend(round(total, 4), float(store.settings.spend_cap_usd),
                 capped[0].ts if capped else None, dict(by))


# -- recordings / review window ------------------------------------------------


def _next_quiet_transition(t: datetime, quiet: Any, tz: Any) -> datetime:
    """The next instant after `t` (UTC) where quiet hours start or end."""
    local = t.astimezone(tz)
    best: datetime | None = None
    for days in (0, 1, 2):
        d = local.date() + timedelta(days=days)
        for hm in (quiet.start, quiet.end):
            cand = datetime.combine(d, hm.replace(tzinfo=None), tzinfo=tz).astimezone(timezone.utc)
            if cand > t and (best is None or cand < best):
                best = cand
    return best or (t + timedelta(days=1))


def effective_publish_at(recorded_at: datetime, review_delay_s: float, quiet: Any,
                         tz: Any) -> datetime:
    """When the cloud publishes a pending child message (docs/SYNC.md): the
    review clock runs only outside quiet hours. Mirrors computePublishAt in
    cloud/worker/src/time.ts: a message recorded in quiet hours starts its
    clock when they end, and a window that runs out exactly as quiet hours
    start publishes when they end."""
    remaining = max(0.0, float(review_delay_s))
    t = recorded_at.astimezone(timezone.utc)
    if quiet.start == quiet.end:
        return t + timedelta(seconds=remaining)
    for _ in range(2000):
        nt = _next_quiet_transition(t, quiet, tz)
        if quiet.contains(t.astimezone(tz).time()):
            t = nt
            continue
        left = (nt - t).total_seconds()
        if remaining < left:
            return t + timedelta(seconds=remaining)
        remaining -= left
        t = nt
    return t + timedelta(seconds=remaining)


@dataclass(frozen=True)
class ReviewInfo:
    """The child's live message as the parent should see it. `ends_at` is the
    effective publish time (review clock paused in quiet hours, like the
    cloud). The cloud is authoritative: `published` comes from the
    published_at the sync client copies back. A message a parent approved from
    hold has no review delay."""
    rec: Recording
    ends_at: datetime
    remaining_s: float
    quiet_now: bool = False

    @property
    def published(self) -> bool:
        return self.rec.published_at is not None

    @property
    def in_review(self) -> bool:
        return (self.remaining_s > 0 and self.rec.status is RecStatus.LIVE and not self.published
                and not self.rec.approved)

    @property
    def paused(self) -> bool:
        """In review and the clock is currently stopped for quiet hours."""
        return self.in_review and self.quiet_now

    @property
    def awaiting_publish(self) -> bool:
        """Window over locally, but the cloud hasn't reported publishing it."""
        return (not self.in_review and not self.published
                and self.rec.status is RecStatus.LIVE)


def review_info(store: Store, rec: Recording | None) -> ReviewInfo | None:
    if rec is None:
        return None
    s = store.settings
    delay = s.review_delay_s
    try:
        ends = effective_publish_at(rec.created_at, delay, s.quiet_hours, s.tz)
    except Exception:
        log.exception("dashboard: could not compute review end; using the nominal one")
        ends = store.recordings.review_ends_at(rec, delay)
    now = store.now()
    quiet = safe(lambda: s.is_quiet(now), False, "quiet hours")
    return ReviewInfo(rec, ends, (ends - now).total_seconds(), bool(quiet))


# -- the callers' messages ----------------------------------------------------------


@dataclass(frozen=True)
class CallerMessage:
    rec: Recording
    name: str
    state: str


def caller_messages(store: Store) -> list[CallerMessage]:
    """Each listed caller's current message, newest first."""
    line = effective(store.settings.phone_line)
    recs = [rec for rec, _ in store.recordings.caller_messages(line)]
    return list(describe_messages(store, recs).values())


def describe_messages(store: Store, recs: list[Recording]) -> dict[str, CallerMessage]:
    """Who left each caller message in `recs` and whether the red button plays
    it, by recording id. The child's own recordings are left out."""
    line = effective(store.settings.phone_line)
    current = {rec.id: caller for rec, caller in store.recordings.caller_messages(line)}
    out = {}
    for rec in recs:
        if rec.slot is not Slot.ALLOWED_CALLERS:
            continue
        # Messages from before the caller list count as the reply contact's.
        old = rec.caller_id in (None, DEFAULT_ID)
        caller = current.get(rec.id) or line.caller(line.reply_contact if old else rec.caller_id)
        if rec.status is RecStatus.WITHHELD:
            state = "withheld"
        elif rec.status is RecStatus.HELD:
            state = "held"
        elif rec.id in current:
            state = "plays" if store.has_sound(rec) else "no_sound"
        elif rec.status is RecStatus.LIVE and caller is None and not old:
            state = "removed"
        else:
            state = "replaced"
        name = caller.name if caller else (
            rec.meta.get("caller_name") or ("Grandma-La" if old else "Someone not on the list"))
        out[rec.id] = CallerMessage(rec, name, state)
    return out


def reply_name(store: Store) -> str | None:
    """Who hears the child's messages, if anyone."""
    line = effective(store.settings.phone_line)
    contact = line.caller(line.reply_contact)
    return contact.name if contact else None


def held_messages(store: Store) -> list[tuple[Recording, str]]:
    """What waits for a parent's OK, oldest first, with whom each is from (and,
    for the child's own, to)."""
    recs = store.recordings.held()
    callers = describe_messages(store, recs)
    child, to = child_names(store.settings.child_name, PANEL_CHILD)["child"], reply_name(store)


    def own(rec: Recording) -> str:
        name = rec.meta.get("to") or to
        return f"{child} to {name}" if name else child

    return [(r, callers[r.id].name if r.id in callers else own(r)) for r in recs]


def record_request(store: Store) -> tuple[BoxRequest | None, bool]:
    """The last request to record a message, if it was made today (box day),
    and whether the box may still act on it."""
    req, now = store.requests.latest(RECORD_MESSAGE), store.now()
    waiting = req is not None and req.status is RequestStatus.PENDING and not req.stale(now)
    if req is not None and not waiting and store.box_day(req.created_at) != store.box_day(now):
        req = None
    return req, waiting


# -- sync status ------------------------------------------------------------------

SYNC_STALE_S = 10 * 60


@dataclass(frozen=True)
class SyncInfo:
    last_run_at: datetime | None
    last_ok_at: datetime | None
    online: bool | None
    last_error: str | None
    stale: bool          # no successful pass for SYNC_STALE_S (or never)
    never: bool          # the sync client has never reported
    phone_number: str | None
    message_page: str | None


def _parse_iso(v: Any) -> datetime | None:
    if not isinstance(v, str) or not v:
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def sync_info(store: Store) -> SyncInfo:
    """The sync client's last-pass summary (zozobox.sync.load_status)."""
    from ..sync.state import load_status

    st = load_status(store.data_dir)
    run, ok = _parse_iso(st.last_run_at), _parse_iso(st.last_ok_at)
    now = store.now()
    stale = ok is None or (now - ok).total_seconds() > SYNC_STALE_S
    err = st.last_error if isinstance(st.last_error, str) and st.last_error else None
    online = st.online if isinstance(st.online, bool) else None
    number = st.phone_number if isinstance(st.phone_number, str) else None
    page = st.message_page if isinstance(st.message_page, str) else None
    return SyncInfo(run, ok, online, err, stale, run is None and ok is None, number, page)


def process_status(store: Store) -> dict[str, str] | None:
    """Discard old reports, including after clock corrections."""
    path = store.data_dir / "supervisor-status.json"
    try:
        report = json.loads(path.read_text())
        age = (store.now() - datetime.fromisoformat(report["at"])).total_seconds()
        services = report["services"]
        if 0 <= age <= 90 and all(isinstance(services[k], str) for k in ("engine", "sync", "nightly")):
            return {k: services[k] for k in ("engine", "sync", "nightly")}
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None


def withhold_status(store: Store) -> dict[str, bool]:
    """Latest command per parent-withheld reply. Absence (including pruned
    history) is unknown. Sync also sends withholds on its own, to cancel a
    superseded reply the cloud still holds as pending; that recording stays
    `superseded` (a parent withhold makes it `withheld`), so it is left out
    here and never shows as a parent's pending withhold. So is a held message
    that was never approved: the cloud has nothing to publish."""
    rows = store.db.query(
        "SELECT r.*, o.status AS sent FROM outbox o JOIN recordings r "
        "ON o.remote_key = ? || r.id || '-withhold.json' "
        "WHERE r.status = ? ORDER BY o.id",
        (CONTROL_PREFIX, RecStatus.WITHHELD.value),
    )
    return {r["id"]: r["sent"] == "done" for r in rows
            if not Recording.from_row(r).never_approved}


@dataclass(frozen=True)
class TodayItem:
    """A card in the print rotation, or the story. `item` is None for mood, and
    when nothing is ready; `waiting` counts items of this kind to approve."""

    kind: str
    item: ContentItem | None
    says: tuple[str, ...]
    audio: tuple[str, ...]
    done: bool
    next_up: bool
    waiting: int


def _says(kind: str, c: ContentItem | None) -> list[Any]:
    from ..content.evergreen import PHRASE_TEXTS, letter_intro, word_prompt_text

    if kind == "mood":
        return [PHRASE_TEXTS["ask_mood"]]
    if c is None:
        return [PHRASE_TEXTS["no_story_yet"]] if kind == "story" else []
    if kind == "letter":
        letter = str(c.meta["letter"]).strip()
        return [letter_intro(letter), *(word_prompt_text(letter, w) for w in letter_words(c))]
    return [c.meta.get({"weather": "sentence", "coloring": "intro_text", "story": "text"}[kind])]


def today_items(store: Store, pending: list[ContentItem]) -> list[TodayItem]:
    """What the box prints and says today, in print order, then the story."""
    day = store.daily.snapshot()
    waiting = Counter(i.kind.value for i in pending)
    next_kind, _ = next_card(store)

    def row(kind: str, c: ContentItem | None, done: bool) -> TodayItem:
        keys = [k for k in sound_keys(c) if media_file(store, c, k)] if c else []
        return TodayItem(kind, c, tuple(str(s) for s in _says(kind, c) if s),
                         tuple(c.media[k] for k in keys), done, kind == next_kind, waiting[kind])

    return [*(row(k, None if k == "mood" else card_content(store, k), k in day.printed)
              for k in PRINT_ROTATION),
            row("story", story_content(store), day.story_heard)]


@dataclass(frozen=True)
class Sound:
    """A clip the soundboard button can play, and the words said after it."""

    clip: Path
    name: str
    says: tuple[str, Path] | None


def sound_id(clip: Path) -> str:
    """Names a clip in a URL. File names can repeat across folders."""
    return hashlib.sha256(os.fsencode(clip)).hexdigest()[:16]


def sounds(soundboard: Soundboard, phrases: PhraseBook) -> list[Sound]:
    from ..content.evergreen import PHRASE_TEXTS
    from ..engine.sources import animal_phrase, clip_name

    out = []
    for clip in soundboard.clips():
        phrase = animal_phrase(clip)
        said = phrases.path_for(phrase) if phrase else None
        # A file name need not be valid UTF-8, but the page must be.
        name = os.fsencode(clip_name(clip)).decode("utf-8", "replace")
        out.append(Sound(clip, name.replace("_", " ").capitalize(),
                         (PHRASE_TEXTS[phrase], said) if said else None))
    return sorted(out, key=lambda s: (s.says is None, s.name))


# -- home ---------------------------------------------------------------------


@dataclass
class Home:
    today: date | None = None
    quiet: bool | None = None
    items: list[TodayItem] | None = None
    pending_approvals: int | None = None
    caller_messages: list[CallerMessage] | None = None
    reply_name: str | None = None
    child_review: ReviewInfo | None = None
    outbox: Any = None
    sync: SyncInfo | None = None
    withholds: dict[str, bool] | None = None
    processes: dict[str, str] | None = None
    disk: dict[str, int] | None = None
    spend: Spend | None = None
    safety_events: list[Event] = field(default_factory=list)
    safety_items: list[ContentItem] = field(default_factory=list)
    errors: list[Event] = field(default_factory=list)


def home(store: Store) -> Home:
    h = Home()
    h.today = safe(store.box_day, None, "box day")
    h.quiet = safe(store.is_quiet, None, "quiet hours")

    pending = safe(lambda: pending_approvals(store), None, "approvals")
    h.pending_approvals = safe(lambda: waiting_count(store), None, "approvals")
    h.items = safe(lambda: today_items(store, pending or []), None, "today's content")
    h.caller_messages = safe(lambda: caller_messages(store), None, "caller messages")
    h.reply_name = safe(lambda: reply_name(store), None, "phone line")
    h.child_review = safe(lambda: review_info(store, store.recordings.live(Slot.CHILD_USER)), None,
                         "child message")
    h.outbox = safe(store.outbox.stats, None, "outbox")
    h.sync = safe(lambda: sync_info(store), None, "sync status")
    h.processes = process_status(store)
    h.withholds = safe(lambda: withhold_status(store), None, "withholds")
    h.disk = safe(store.disk_usage, None, "disk usage")
    h.spend = safe(lambda: spend(store), None, "spend")
    since = store.now() - timedelta(days=14)
    h.safety_events = safe(lambda: store.events.query(
        SAFETY_FAILED_EVENT, since=since, limit=10, newest_first=True), [], "safety events")
    h.safety_items = safe(lambda: store.content.list(safety=Safety.FAILED, limit=10), [],
                          "safety items")
    h.errors = safe(lambda: store.events.query(
        "error", since=store.now() - timedelta(days=1), limit=10, newest_first=True), [],
        "errors")
    return h


# -- archive --------------------------------------------------------------------


def parse_day(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s.strip())
    except ValueError:
        return None


def content_local_day(store: Store, item: ContentItem) -> date:
    return item.for_date or store.settings.local(item.created_at).date()


def archive(store: Store, kind: str, day: date | None, limit: int = 200) -> list[Any]:
    """Items for one archive tab, newest first, optionally limited to one day
    (box day for events, for_date / local creation date for content,
    local recording date for recordings)."""
    if kind in CONTENT_KINDS:
        items = store.content.list(kind, limit=5000)
        if day is not None:
            items = [i for i in items if content_local_day(store, i) == day]
        return items[:limit]
    if kind == "prints":
        return store.events.query("print", day_from=day, day_to=day, limit=limit,
                                  newest_first=True)
    if kind == "recordings":
        recs = store.recordings.history(limit=5000)
        if day is not None:
            recs = [r for r in recs if store.settings.local(r.created_at).date() == day]
        return recs[:limit]
    if kind == "mood":
        return store.events.query(["mood", "mood_pending"], day_from=day, day_to=day,
                                  limit=limit, newest_first=True)
    return []


# -- mood log -------------------------------------------------------------------


@dataclass
class MoodDay:
    day: date
    first: Event | None
    first_recognized: Event | None
    entries: list[Event]
    pending: list[Event]


def mood_log(store: Store, days: int = 30) -> tuple[list[MoodDay], list[tuple[str, int, int]]]:
    """Days newest first, plus a (label, count, percent) summary of each
    day's first mood over the window."""
    today = store.box_day()
    start = today - timedelta(days=days - 1)
    by_day: dict[date, list[Event]] = defaultdict(list)
    for ev in store.events.moods(start, today):
        by_day[ev.day].append(ev)
    resolved = {e.media for e in store.events.query("mood", limit=None) if e.media}
    pend: dict[date, list[Event]] = defaultdict(list)
    for ev in store.events.query("mood_pending", day_from=start, day_to=today, limit=None):
        if ev.media not in resolved:
            pend[ev.day].append(ev)
    out = []
    counts: Counter[str] = Counter()
    for i in range(days):
        d = today - timedelta(days=i)
        evs = by_day.get(d, [])
        first = evs[0] if evs else None
        rec = next((e for e in evs if e.payload.get("label") in ("happy", "mad", "sad",
                                                                 "neutral")), None)
        if first is not None:
            counts[str(first.payload.get("label"))] += 1
        if evs or pend.get(d):
            out.append(MoodDay(d, first, rec, evs, pend.get(d, [])))
    total = sum(counts.values()) or 1
    summary = [(lbl, counts.get(lbl, 0), round(100 * counts.get(lbl, 0) / total))
               for lbl in MOOD_BAR_LABELS]
    return out, summary


# -- unknown callers --------------------------------------------------------------

UNKNOWN_CALLER_DAYS = 90
UNKNOWN_CALLER_GROUPS = 20


@dataclass
class UnknownCaller:
    number: str | None = field(repr=False)  # None: hidden numbers, all together
    last_at: datetime
    count: int = 0


def unknown_callers(store: Store) -> list[UnknownCaller]:
    """Who was turned away lately, latest call first. Numbers added to the list
    since then are left out."""
    listed = {c.number for c in store.settings.phone_line.callers}
    groups: dict[str | None, UnknownCaller] = {}
    for ev in store.events.query(EventType.PHONE_REJECTED, limit=None, newest_first=True,
                                 since=store.now() - timedelta(days=UNKNOWN_CALLER_DAYS)):
        caller = ev.payload.get("caller")
        number = caller if isinstance(caller, str) and caller else None
        try:
            number = number and normalize_number(number)
        except ValueError:
            pass  # not a usual phone number: show it as it came
        if number not in listed:
            groups.setdefault(number, UnknownCaller(number, ev.ts)).count += 1
    return list(groups.values())[:UNKNOWN_CALLER_GROUPS]


# -- stats ----------------------------------------------------------------------


@dataclass
class StatsDay:
    day: date
    presses: dict[str, int]
    quiet_presses: int
    story_heard: bool
    prints: int
    reprints: int


def stats(store: Store, days: int = 14) -> tuple[list[StatsDay], list[str]]:
    today = store.box_day()
    start = today - timedelta(days=days - 1)
    presses: dict[date, Counter[str]] = defaultdict(Counter)
    columns: set[str] = set()
    for ev in store.events.query("press", day_from=start, day_to=today, limit=None):
        if ev.payload.get("action") == "ignored":
            continue
        role = str(ev.payload.get("role") or ev.payload.get("button") or "?")
        if role == "messages":
            role = "grandma"  # the column keeps its heading, and old events already say this
        columns.add(role)
        presses[ev.day][role] += 1
    quiet: Counter[date] = Counter(
        ev.day for ev in store.events.query("quiet_press", day_from=start, day_to=today,
                                            limit=None))
    prints: Counter[date] = Counter()
    reprints: Counter[date] = Counter()
    for ev in store.events.query("print", day_from=start, day_to=today, limit=None):
        (reprints if ev.payload.get("reprint") else prints)[ev.day] += 1
    order = ["print", "grandma", "story", "soundboard"]
    cols = [c for c in order if c in columns] + sorted(columns - set(order))
    if not cols:
        cols = order
    rows = []
    for i in range(days):
        d = today - timedelta(days=i)
        snap = store.daily.snapshot(d)
        rows.append(StatsDay(d, {c: presses[d].get(c, 0) for c in cols}, quiet[d],
                             snap.story_heard, prints[d], reprints[d]))
    return rows, cols


def pending_approvals(store: Store) -> list[ContentItem]:
    """The approval queue: pending items that haven't failed the safety check
    (failed ones are never servable and show under safety checks instead)."""
    return [i for i in store.content.pending_approval()
            if i.approval is Approval.PENDING and i.safety is not Safety.FAILED]


def waiting_count(store: Store) -> int:
    """Generated items and voice messages that wait for a parent's OK."""
    return len(pending_approvals(store)) + len(store.recordings.held())
