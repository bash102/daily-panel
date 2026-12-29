/** D1 data access. All SQL lives here; everything else talks to Repo. */

import { parsePhoneLine } from "./control";
import type { Caller, PhoneLine } from "./phoneLine";
import type { Logger, SqlDb } from "./types";
import { DEFAULT_CONFIG, type BoxConfig } from "./time";

export type ChildStatus = "pending" | "published" | "withheld" | "superseded";

export interface ChildRow {
  rec_id: string;
  media_key: string | null;
  recorded_at: string | null;
  duration_s: number | null;
  status: ChildStatus;
  registered_at: string;
  publish_at: string | null;
  published_at: string | null;
  withheld_at: string | null;
  superseded_by: string | null;
  sms_sent_at: string | null;
  sms_attempts: number;
  updated_at: string;
  approved: number;
}

export interface CallerMessageRow {
  id: string;
  key: string;
  recorded_at: string;
  duration_s: number | null;
  call_sid: string | null;
  created_at: string;
  /** Who left it, as listed at the time; null on rows from before the caller list. */
  caller_id: string | null;
  caller: string | null; // E.164; null too for a caller without a number
  caller_name: string | null;
}

export type IngestStatus = "pending" | "stored" | "done" | "failed" | "rejected";

export interface IngestRow {
  recording_sid: string;
  recording_url: string;
  call_sid: string | null;
  duration_s: number | null;
  recorded_at: string;
  status: IngestStatus;
  attempts: number;
  last_error: string | null;
  updated_at: string;
  caller_id: string | null;
  caller: string | null; // E.164
  caller_name: string | null;
}

/** A call that was let in, and who made it as listed then. */
export interface CallRow {
  call_sid: string;
  caller: string | null; // as Twilio sent it
  authed_at: string;
  caller_id: string | null;
  caller_name: string | null;
}

export type ReviewChoice = "open" | "keep" | "delete";

/** What the caller chose for a recording they just made. */
export interface ReviewRow {
  recording_sid: string;
  call_sid: string;
  choice: ReviewChoice;
  updated_at: string;
}

export interface RejectedCall {
  id: string; // CallSid
  caller: string | null; // null: hidden
  called_at: string;
}

export interface CallerLock {
  caller: string;
  failures: number;
  first_failure_at: string | null;
  locked_until: string | null;
  notified_at: string | null;
}

export interface GlobalLock {
  window_start: string | null;
  failures: number;
  locked_until: string | null;
  notified_at: string | null;
}

export interface NewChildMessage {
  rec_id: string;
  media_key: string;
  recorded_at: string;
  duration_s: number | null;
  approved?: boolean;
}

export type RegisterResult = "registered" | "superseded" | "exists" | "withheld";

export class Repo {
  constructor(
    private readonly db: SqlDb,
    private readonly log: Logger = console,
  ) {}

  // -- config -----------------------------------------------------------------
  /**
   * A saved caller list that no longer parses reads as null, or throws with
   * strictLine: null means "use the secret's number", which must not happen
   * when deciding who may call or whom to text.
   */
  async getConfig(opts: { strictLine?: boolean } = {}): Promise<BoxConfig> {
    const r = await this.db
      .prepare("SELECT quiet_start, quiet_end, timezone, review_delay_s, child_name, phone_line FROM config WHERE id = 1")
      .first<{
        quiet_start: string;
        quiet_end: string;
        timezone: string;
        review_delay_s: number;
        child_name: string | null;
        phone_line: string | null;
      }>();
    if (!r) return { ...DEFAULT_CONFIG, quiet_hours: { ...DEFAULT_CONFIG.quiet_hours } };
    return {
      quiet_hours: { start: r.quiet_start, end: r.quiet_end },
      timezone: r.timezone,
      review_delay_s: Number(r.review_delay_s),
      child_name: r.child_name ?? DEFAULT_CONFIG.child_name,
      phone_line: this.storedPhoneLine(r.phone_line, opts.strictLine ?? false),
    };
  }

  private storedPhoneLine(text: string | null, strict: boolean): PhoneLine | null {
    if (text === null) return null;
    try {
      return parsePhoneLine(JSON.parse(text));
    } catch {
      // Not the error itself: JSON.parse quotes the text, which holds phone numbers.
      if (strict) throw new Error("bad stored phone_line");
      this.log.warn("config: bad stored phone_line, using none");
      return null;
    }
  }

  async setConfig(cfg: BoxConfig, now: string): Promise<void> {
    await this.db
      .prepare(
        "INSERT INTO config(id, quiet_start, quiet_end, timezone, review_delay_s, child_name, phone_line, updated_at) " +
          "VALUES (1, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET quiet_start = excluded.quiet_start, " +
          "quiet_end = excluded.quiet_end, timezone = excluded.timezone, " +
          "review_delay_s = excluded.review_delay_s, child_name = excluded.child_name, " +
          "phone_line = excluded.phone_line, updated_at = excluded.updated_at",
      )
      .bind(
        cfg.quiet_hours.start,
        cfg.quiet_hours.end,
        cfg.timezone,
        cfg.review_delay_s,
        cfg.child_name,
        cfg.phone_line && JSON.stringify(cfg.phone_line),
        now,
      )
      .run();
  }

  // -- the child's messages --------------------------------------------------
  async getChildMessage(recId: string): Promise<ChildRow | null> {
    return this.db.prepare("SELECT * FROM child_messages WHERE rec_id = ?").bind(recId).first<ChildRow>();
  }

  /**
   * Register a reviewed-then-published child message. Idempotent. A message
   * the parent already withheld (withhold arrived first) stays withheld. The
   * single live slot: older pending messages are superseded by a newer one,
   * and a message older than an existing pending/published one is registered
   * as superseded straight away.
   */
  async registerChildMessage(m: NewChildMessage, now: string): Promise<RegisterResult> {
    const cur = await this.getChildMessage(m.rec_id);
    if (cur) {
      if (cur.media_key === null || cur.recorded_at === null) {
        await this.db
          .prepare(
            "UPDATE child_messages SET media_key = ?, recorded_at = ?, duration_s = ?, updated_at = ? WHERE rec_id = ?",
          )
          .bind(m.media_key, m.recorded_at, m.duration_s, now, m.rec_id)
          .run();
      }
      return cur.status === "withheld" ? "withheld" : "exists";
    }
    const newer = await this.db
      .prepare(
        "SELECT rec_id FROM child_messages WHERE status IN ('pending', 'published') AND recorded_at > ? " +
          "ORDER BY recorded_at DESC LIMIT 1",
      )
      .bind(m.recorded_at)
      .first<{ rec_id: string }>();
    const status: ChildStatus = newer ? "superseded" : "pending";
    await this.db
      .prepare(
        "INSERT INTO child_messages(rec_id, media_key, recorded_at, duration_s, status, registered_at, " +
          "superseded_by, updated_at, approved) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
      )
      .bind(m.rec_id, m.media_key, m.recorded_at, m.duration_s, status, now, newer?.rec_id ?? null, now, m.approved ?? false)
      .run();
    if (!newer) {
      await this.db
        .prepare(
          "UPDATE child_messages SET status = 'superseded', superseded_by = ?, updated_at = ? " +
            "WHERE status = 'pending' AND rec_id <> ? AND recorded_at <= ?",
        )
        .bind(m.rec_id, now, m.rec_id, m.recorded_at)
        .run();
    }
    return status === "pending" ? "registered" : "superseded";
  }

  /** Never publish (or unpublish). Unknown ids get a tombstone so a late "new" stays withheld. */
  async withholdChildMessage(recId: string, now: string): Promise<void> {
    await this.db
      .prepare(
        "INSERT INTO child_messages(rec_id, status, registered_at, withheld_at, updated_at) " +
          "VALUES (?, 'withheld', ?, ?, ?) ON CONFLICT(rec_id) DO UPDATE SET status = 'withheld', " +
          "withheld_at = COALESCE(child_messages.withheld_at, excluded.withheld_at), updated_at = excluded.updated_at",
      )
      .bind(recId, now, now, now)
      .run();
  }

  async pendingChildMessages(): Promise<ChildRow[]> {
    const r = await this.db
      .prepare(
        "SELECT * FROM child_messages WHERE status = 'pending' AND media_key IS NOT NULL " +
          "AND recorded_at IS NOT NULL ORDER BY recorded_at",
      )
      .all<ChildRow>();
    return r.results;
  }

  async setPublishAt(recId: string, publishAt: string): Promise<void> {
    await this.db
      .prepare("UPDATE child_messages SET publish_at = ? WHERE rec_id = ? AND status = 'pending'")
      .bind(publishAt, recId)
      .run();
  }

  /**
   * Returns false when the message stopped being pending (e.g. withheld meanwhile).
   * smsAttempts at the limit means nobody is ever texted about it.
   */
  async markChildPublished(recId: string, now: string, smsAttempts = 0): Promise<boolean> {
    const r = await this.db
      .prepare(
        "UPDATE child_messages SET status = 'published', published_at = ?, sms_attempts = ?, updated_at = ? " +
          "WHERE rec_id = ? AND status = 'pending'",
      )
      .bind(now, smsAttempts, now, recId)
      .run();
    return (r.meta.changes ?? 0) > 0;
  }

  async childMessagesNeedingSms(maxAttempts: number): Promise<ChildRow[]> {
    const r = await this.db
      .prepare(
        "SELECT * FROM child_messages WHERE status = 'published' AND sms_sent_at IS NULL " +
          "AND sms_attempts < ? ORDER BY published_at",
      )
      .bind(maxAttempts)
      .all<ChildRow>();
    return r.results;
  }

  async markSmsSent(recId: string, now: string): Promise<void> {
    await this.db
      .prepare(
        "UPDATE child_messages SET sms_sent_at = ?, sms_attempts = sms_attempts + 1, updated_at = ? WHERE rec_id = ?",
      )
      .bind(now, now, recId)
      .run();
  }

  async bumpSmsAttempt(recId: string, now: string): Promise<void> {
    await this.db
      .prepare("UPDATE child_messages SET sms_attempts = sms_attempts + 1, updated_at = ? WHERE rec_id = ?")
      .bind(now, recId)
      .run();
  }

  /** What a caller hears on "press 1": the newest published, non-withheld message. */
  async latestPublishedChildMessage(): Promise<ChildRow | null> {
    return this.db
      .prepare(
        "SELECT * FROM child_messages WHERE status = 'published' AND media_key IS NOT NULL " +
          "ORDER BY recorded_at DESC LIMIT 1",
      )
      .first<ChildRow>();
  }

  async listChildMessages(limit: number): Promise<ChildRow[]> {
    const r = await this.db
      .prepare("SELECT * FROM child_messages ORDER BY registered_at DESC LIMIT ?")
      .bind(limit)
      .all<ChildRow>();
    return r.results;
  }

  // -- callers' messages -----------------------------------------------------
  async insertCallerMessage(g: Omit<CallerMessageRow, "created_at">, now: string): Promise<void> {
    await this.db
      .prepare(
        "INSERT OR IGNORE INTO caller_messages(id, key, recorded_at, duration_s, call_sid, created_at, " +
          "caller_id, caller, caller_name) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
      )
      .bind(g.id, g.key, g.recorded_at, g.duration_s, g.call_sid, now, g.caller_id, g.caller, g.caller_name)
      .run();
  }

  async getCallerMessage(id: string): Promise<CallerMessageRow | null> {
    return this.db.prepare("SELECT * FROM caller_messages WHERE id = ?").bind(id).first<CallerMessageRow>();
  }

  /** Messages with recorded_at >= since (inclusive), oldest first. */
  async callerMessagesSince(since: string | null, limit: number): Promise<CallerMessageRow[]> {
    const r = await this.db
      .prepare(
        "SELECT * FROM caller_messages WHERE recorded_at >= ? ORDER BY recorded_at, id LIMIT ?",
      )
      .bind(since ?? "", limit)
      .all<CallerMessageRow>();
    return r.results;
  }

  // -- Twilio recording ingest -----------------------------------------------
  async getIngest(sid: string): Promise<IngestRow | null> {
    return this.db.prepare("SELECT * FROM twilio_ingest WHERE recording_sid = ?").bind(sid).first<IngestRow>();
  }

  async insertIngest(
    row: Omit<IngestRow, "attempts" | "last_error" | "updated_at">,
    now: string,
  ): Promise<void> {
    await this.db
      .prepare(
        "INSERT OR IGNORE INTO twilio_ingest(recording_sid, recording_url, call_sid, duration_s, recorded_at, " +
          "status, updated_at, caller_id, caller, caller_name) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
      )
      .bind(
        row.recording_sid,
        row.recording_url,
        row.call_sid,
        row.duration_s,
        row.recorded_at,
        row.status,
        now,
        row.caller_id,
        row.caller,
        row.caller_name,
      )
      .run();
  }

  async updateIngest(
    sid: string,
    status: IngestStatus,
    now: string,
    opts: { error?: string | null; bump?: boolean } = {},
  ): Promise<void> {
    await this.db
      .prepare(
        "UPDATE twilio_ingest SET status = ?, last_error = ?, attempts = attempts + ?, updated_at = ? " +
          "WHERE recording_sid = ?",
      )
      .bind(status, opts.error ?? null, opts.bump ? 1 : 0, now, sid)
      .run();
  }

  async setIngestCaller(sid: string, from: string, who: Caller): Promise<void> {
    await this.db
      .prepare("UPDATE twilio_ingest SET caller_id = ?, caller = ?, caller_name = ? WHERE recording_sid = ?")
      .bind(who.id, from, who.name, sid)
      .run();
  }

  async ingestsToRetry(maxAttempts: number): Promise<IngestRow[]> {
    const r = await this.db
      .prepare(
        "SELECT * FROM twilio_ingest WHERE status IN ('pending', 'stored', 'rejected') AND attempts < ? " +
          "ORDER BY recorded_at LIMIT 20",
      )
      .bind(maxAttempts)
      .all<IngestRow>();
    return r.results;
  }

  /**
   * When this caller's messages since `since` were recorded: phone calls, except
   * empty, rejected, failed or deleted ones, and messages from the page.
   */
  async messageTimesSince(callerId: string, since: string): Promise<string[]> {
    const r = await this.db
      .prepare(
        "SELECT recorded_at FROM twilio_ingest WHERE caller_id = ? AND recorded_at >= ? " +
          "AND duration_s > 0 AND status NOT IN ('rejected', 'failed') " +
          "AND recording_sid NOT IN (SELECT recording_sid FROM recording_reviews WHERE choice = 'delete') " +
          "UNION ALL SELECT recorded_at FROM caller_messages WHERE caller_id = ? AND recorded_at >= ? " +
          "AND +id GLOB 'web_*'", // without +, SQLite reads every web message ever stored
      )
      .bind(callerId, since, callerId, since)
      .all<{ recorded_at: string }>();
    return r.results.map((row) => row.recorded_at);
  }

  // -- callers reviewing what they recorded -------------------------------------
  async getReview(sid: string): Promise<ReviewRow | null> {
    return this.db.prepare("SELECT * FROM recording_reviews WHERE recording_sid = ?").bind(sid).first<ReviewRow>();
  }

  /** "keep" and "delete" are final: false when the other one came first. */
  async setReview(sid: string, callSid: string, choice: ReviewChoice, now: string): Promise<boolean> {
    const r = await this.db
      .prepare(
        "INSERT INTO recording_reviews(recording_sid, call_sid, choice, updated_at) VALUES (?, ?, ?, ?) " +
          "ON CONFLICT(recording_sid) DO UPDATE SET choice = excluded.choice, updated_at = excluded.updated_at " +
          "WHERE recording_reviews.choice IN ('open', excluded.choice)",
      )
      .bind(sid, callSid, choice, now)
      .run();
    return (r.meta.changes ?? 0) > 0;
  }

  /** "keep" for a caller who has not pressed a key since `before`; false when they have. */
  async keepUnanswered(sid: string, callSid: string, before: string, now: string): Promise<boolean> {
    const r = await this.db
      .prepare(
        "INSERT INTO recording_reviews(recording_sid, call_sid, choice, updated_at) VALUES (?, ?, 'keep', ?) " +
          "ON CONFLICT(recording_sid) DO UPDATE SET choice = 'keep', updated_at = excluded.updated_at " +
          "WHERE recording_reviews.choice = 'open' AND recording_reviews.updated_at <= ?",
      )
      .bind(sid, callSid, now, before)
      .run();
    return (r.meta.changes ?? 0) > 0;
  }

  async pruneReviews(before: string): Promise<void> {
    await this.db.prepare("DELETE FROM recording_reviews WHERE updated_at < ?").bind(before).run();
  }

  // -- PIN lockouts -----------------------------------------------------------
  async getCallerLock(caller: string): Promise<CallerLock | null> {
    return this.db.prepare("SELECT * FROM pin_callers WHERE caller = ?").bind(caller).first<CallerLock>();
  }

  async saveCallerLock(l: CallerLock): Promise<void> {
    await this.db
      .prepare(
        "INSERT INTO pin_callers(caller, failures, first_failure_at, locked_until, notified_at) VALUES (?, ?, ?, ?, ?) " +
          "ON CONFLICT(caller) DO UPDATE SET failures = excluded.failures, first_failure_at = excluded.first_failure_at, " +
          "locked_until = excluded.locked_until, notified_at = excluded.notified_at",
      )
      .bind(l.caller, l.failures, l.first_failure_at, l.locked_until, l.notified_at)
      .run();
  }

  async getGlobalLock(): Promise<GlobalLock> {
    const r = await this.db.prepare("SELECT * FROM pin_global WHERE id = 1").first<GlobalLock>();
    return r ?? { window_start: null, failures: 0, locked_until: null, notified_at: null };
  }

  async saveGlobalLock(g: GlobalLock): Promise<void> {
    await this.db
      .prepare(
        "INSERT INTO pin_global(id, window_start, failures, locked_until, notified_at) VALUES (1, ?, ?, ?, ?) " +
          "ON CONFLICT(id) DO UPDATE SET window_start = excluded.window_start, failures = excluded.failures, " +
          "locked_until = excluded.locked_until, notified_at = excluded.notified_at",
      )
      .bind(g.window_start, g.failures, g.locked_until, g.notified_at)
      .run();
  }

  // -- calls that were let in --------------------------------------------------
  async markCallAuthed(callSid: string, from: string, who: Caller, now: string): Promise<void> {
    await this.db
      .prepare(
        "INSERT INTO calls(call_sid, caller, caller_id, caller_name, authed_at) VALUES (?, ?, ?, ?, ?) " +
          "ON CONFLICT(call_sid) DO UPDATE SET authed_at = excluded.authed_at",
      )
      .bind(callSid, from, who.id, who.name, now)
      .run();
  }

  /** Calls let in by the worker from before the caller list have no caller_id. */
  async authedCall(callSid: string, notBefore: string): Promise<CallRow | null> {
    if (!callSid) return null;
    return this.db
      .prepare("SELECT * FROM calls WHERE call_sid = ? AND authed_at >= ?")
      .bind(callSid, notBefore)
      .first<CallRow>();
  }

  async pruneCalls(before: string): Promise<void> {
    await this.db.prepare("DELETE FROM calls WHERE authed_at < ?").bind(before).run();
  }

  // -- calls that were turned away ----------------------------------------------
  /** One row per call, however often Twilio retries it. */
  async addRejectedCall(callSid: string, caller: string | null, now: string): Promise<void> {
    await this.db
      .prepare("INSERT OR IGNORE INTO rejected_calls(call_sid, caller, called_at) VALUES (?, ?, ?)")
      .bind(callSid, caller, now)
      .run();
  }

  /** Calls with called_at >= since (inclusive), oldest first. */
  async rejectedSince(since: string | null, limit: number): Promise<RejectedCall[]> {
    const r = await this.db
      .prepare(
        "SELECT call_sid AS id, caller, called_at FROM rejected_calls WHERE called_at >= ? " +
          "ORDER BY called_at, call_sid LIMIT ?",
      )
      .bind(since ?? "", limit)
      .all<RejectedCall>();
    return r.results;
  }

  async pruneRejected(before: string): Promise<void> {
    await this.db.prepare("DELETE FROM rejected_calls WHERE called_at < ?").bind(before).run();
  }
}
