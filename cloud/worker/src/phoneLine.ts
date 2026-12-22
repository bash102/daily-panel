/** Who may call the line, and who hears the child's messages. */

import { sameNumber } from "./pin";
import type { BoxConfig } from "./time";

export interface Caller {
  id: string;
  name: string;
  number: string; // E.164
}

export interface PhoneLine {
  callers: Caller[];
  reply_contact: string | null; // a listed caller's id
}

/** The saved list, or the secret's number alone until a parent saves one. */
export function effectiveLine(cfg: BoxConfig, replyContactNumber: string): PhoneLine {
  if (cfg.phone_line?.callers.length) return cfg.phone_line;
  if (!replyContactNumber) return { callers: [], reply_contact: null };
  return { callers: [{ id: "default", name: "Grandma-La", number: replyContactNumber }], reply_contact: "default" };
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

export function findCaller(line: PhoneLine, from: string): Caller | null {
  return line.callers.find((c) => isCaller(c.number, from)) ?? null;
}

export function replyContact(line: PhoneLine): Caller | null {
  return line.callers.find((c) => c.id === line.reply_contact) ?? null;
}
