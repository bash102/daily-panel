/** Commands the Pi sends as JSON objects under control/ (see docs/SYNC.md). */

import { canGet, parseControlKey } from "./keys";
import { DEFAULT_ID, HIDDEN_NUMBERS, type Caller, type PhoneLine } from "./phoneLine";
import type { Repo } from "./repo";
import { DEFAULT_CONFIG, MAX_REVIEW_DELAY_S, iso, isHhmm, isValidTimeZone, parseIso, type BoxConfig } from "./time";

export class ControlError extends Error {}

export interface ControlOutcome {
  applied: boolean;
  result?: string;
}

function obj(v: unknown): Record<string, unknown> {
  if (typeof v !== "object" || v === null || Array.isArray(v)) throw new ControlError("expected a JSON object");
  return v as Record<string, unknown>;
}

/**
 * Same limits as the Pi (zozobox.store.settings), which also normalizes to NFC
 * and collapses spaces before sending.
 */
function parseName(v: unknown, what: string): string {
  const name = typeof v === "string" ? v.trim() : "";
  const length = [...name].length; // characters, not UTF-16 units
  if (length < 1 || length > 30 || /[\p{Cc}\p{Zl}\p{Zp}\p{Cs}]/u.test(name)) {
    throw new ControlError(`${what} must be 1..30 characters without control characters`);
  }
  return name;
}

const MAX_CALLERS = 20;
const MAX_PER_DAY = 20;
const CALLER_ID_RE = /^[A-Za-z0-9_]{1,64}$/;
const E164_RE = /^\+[1-9]\d{6,14}$/;
const LINK_RE = /^[0-9a-f]{64}$/;

/** Same limits as the Pi (zozobox.phone_line). Errors never quote a number or a link: they may be logged. */
export function parsePhoneLine(v: unknown): PhoneLine {
  const o = obj(v);
  if (!Array.isArray(o.callers)) throw new ControlError("phone_line.callers must be a list");
  if (o.callers.length > MAX_CALLERS) throw new ControlError(`phone_line: at most ${MAX_CALLERS} callers`);
  const callers: Caller[] = [];
  o.callers.forEach((entry: unknown, i) => {
    const where = `phone_line caller ${i + 1}`;
    const { id, name, number, per_day, link } = obj(entry);
    if (typeof id !== "string" || !CALLER_ID_RE.test(id) || id === DEFAULT_ID) throw new ControlError(`${where}: bad id`);
    if (typeof number !== "string" || (number && !E164_RE.test(number))) {
      throw new ControlError(`${where}: number must be E.164 or empty`);
    }
    if (HIDDEN_NUMBERS.has(number)) throw new ControlError(`${where}: number stands for hidden callers`);
    if (callers.some((c) => c.id === id)) throw new ControlError(`${where}: same id as another caller`);
    if (number && callers.some((c) => c.number === number)) throw new ControlError(`${where}: same number as another caller`);
    if (per_day != null && (typeof per_day !== "number" || !Number.isInteger(per_day) || per_day < 1 || per_day > MAX_PER_DAY)) {
      throw new ControlError(`${where}: per_day must be a whole number 1..${MAX_PER_DAY} or null`);
    }
    if (link != null && (typeof link !== "string" || !LINK_RE.test(link))) {
      throw new ControlError(`${where}: link must be 64 lowercase hex characters or null`);
    }
    if (link != null && callers.some((c) => c.link === link)) throw new ControlError(`${where}: same link as another caller`);
    // Kept as sent: the box compares GET /api/config with its own list.
    callers.push({
      id,
      name: parseName(name, `${where} name`),
      number,
      ...(per_day !== undefined && { per_day }),
      ...(link !== undefined && { link }),
    });
  });
  const reply = o.reply_contact;
  if (reply !== null && !callers.some((c) => c.id === reply)) {
    throw new ControlError("phone_line.reply_contact must be a listed caller's id or null");
  }
  return { callers, reply_contact: reply as string | null };
}

export function parseConfig(v: unknown): BoxConfig {
  const o = obj(v);
  const q = obj(o.quiet_hours);
  if (!isHhmm(q.start) || !isHhmm(q.end)) throw new ControlError("quiet_hours.start/end must be HH:MM");
  if (!isValidTimeZone(o.timezone)) throw new ControlError("timezone must be an IANA zone name");
  const d = o.review_delay_s;
  if (typeof d !== "number" || !Number.isInteger(d) || d < 0 || d > MAX_REVIEW_DELAY_S) {
    throw new ControlError(`review_delay_s must be an integer 0..${MAX_REVIEW_DELAY_S}`);
  }
  return {
    quiet_hours: { start: q.start, end: q.end },
    timezone: o.timezone,
    review_delay_s: d,
    // A box from before these settings sends neither.
    child_name: o.child_name === undefined ? DEFAULT_CONFIG.child_name : parseName(o.child_name, "child_name"),
    phone_line: o.phone_line === undefined ? null : parsePhoneLine(o.phone_line),
  };
}

/** Validate a control object before it is stored. Throws ControlError. */
export function validateControl(key: string, body: unknown): void {
  const ck = parseControlKey(key);
  if (ck.kind === "other") return;
  if (ck.kind === "config") {
    parseConfig(body);
    return;
  }
  const o = obj(body);
  if (o.rec_id !== ck.recId) throw new ControlError("rec_id does not match the key");
  if (ck.kind === "child_withhold") {
    if (o.action !== "withhold") throw new ControlError('action must be "withhold"');
    return;
  }
  if (o.action !== "new") throw new ControlError('action must be "new"');
  if (typeof o.media_key !== "string" || !canGet(o.media_key) || !o.media_key.startsWith("recordings/child_user/")) {
    throw new ControlError("media_key must be a key under recordings/child_user/");
  }
  if (!parseIso(o.recorded_at)) throw new ControlError("recorded_at must be ISO 8601 with a zone");
  if (o.duration_s !== undefined && o.duration_s !== null && typeof o.duration_s !== "number") {
    throw new ControlError("duration_s must be a number");
  }
  if (o.approved !== undefined && typeof o.approved !== "boolean") throw new ControlError("approved must be a boolean");
}

/** Apply a validated control object. Idempotent. */
export async function applyControl(repo: Repo, key: string, body: unknown, now: Date): Promise<ControlOutcome> {
  validateControl(key, body);
  const ck = parseControlKey(key);
  const nowIso = iso(now);
  switch (ck.kind) {
    case "config":
      await repo.setConfig(parseConfig(body), nowIso);
      return { applied: true, result: "config" };
    case "child_withhold":
      await repo.withholdChildMessage(ck.recId, nowIso);
      return { applied: true, result: "withheld" };
    case "child_new": {
      const o = body as Record<string, unknown>;
      const res = await repo.registerChildMessage(
        {
          rec_id: ck.recId,
          media_key: o.media_key as string,
          recorded_at: iso(parseIso(o.recorded_at)!),
          duration_s: typeof o.duration_s === "number" ? o.duration_s : null,
          approved: o.approved === true,
        },
        nowIso,
      );
      return { applied: true, result: res };
    }
    default:
      return { applied: false };
  }
}
