/** Who may call the line, and who hears the child's messages. */

import { sameNumber } from "./pin";
import type { BoxConfig } from "./time";

export interface Caller {
  id: string;
  name: string;
  number: string; // E.164, or "" for someone who only uses their link
  per_day?: number | null;
  link?: string | null; // SHA-256 of their private link's secret, in hex
}

export interface PhoneLine {
  callers: Caller[];
  reply_contact: string | null; // a listed caller's id
}

/** The fallback caller's id; a saved list may not use it. */
export const DEFAULT_ID = "default";

/** What Twilio reports when callers hide their number (same set as zozobox.phone_line). */
export const HIDDEN_NUMBERS: ReadonlySet<string> = new Set([
  "+266696687",
  "+7378742833",
  "+2562533",
  "+8656696",
  "+86282452253",
]);

/** The saved list, or the secret's number alone until a parent saves one. */
export function effectiveLine(cfg: BoxConfig, replyContactNumber: string): PhoneLine {
  if (cfg.phone_line?.callers.length) return cfg.phone_line;
  if (!replyContactNumber) return { callers: [], reply_contact: null };
  return { callers: [{ id: DEFAULT_ID, name: "Grandma-La", number: replyContactNumber }], reply_contact: DEFAULT_ID };
}

/**
 * Exact when both numbers have a country code: sameNumber alone takes Belgian
 * +32 2 555 1234 for US +1 322 555 1234. It decides only when one has no "+".
 */
function isCaller(listed: string, from: string): boolean {
  const [a, b] = [listed, from].map((s) => s.replace(/[^\d+]/g, "")) as [string, string];
  if (a.startsWith("+") && b.startsWith("+") && a !== b) return false;
  return sameNumber(a, b); // false when there are no digits
}

/** No number at all ("", "anonymous"), or one that stands for a hidden caller. */
export function isHidden(from: string): boolean {
  const digits = from.replace(/\D/g, "");
  return !digits || HIDDEN_NUMBERS.has("+" + digits);
}

export function findCaller(line: PhoneLine, from: string): Caller | null {
  if (isHidden(from)) return null;
  return line.callers.find((c) => isCaller(c.number, from)) ?? null;
}

/** Whose private link this is; `hash` is the SHA-256 of its secret, in hex. */
export function findByLink(line: PhoneLine, hash: string): Caller | null {
  return line.callers.find((c) => c.link === hash) ?? null;
}

export function replyContact(line: PhoneLine): Caller | null {
  return line.callers.find((c) => c.id === line.reply_contact) ?? null;
}
