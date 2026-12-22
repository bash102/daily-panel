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

export function findCaller(line: PhoneLine, from: string): Caller | null {
  return line.callers.find((c) => sameNumber(c.number, from)) ?? null;
}

export function replyContact(line: PhoneLine): Caller | null {
  return line.callers.find((c) => c.id === line.reply_contact) ?? null;
}
