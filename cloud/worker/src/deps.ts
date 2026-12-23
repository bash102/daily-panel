/** Everything a handler needs, injected (fakes in tests, bindings in index.ts). */

import { PinGuard, type PinOptions } from "./pin";
import { Repo } from "./repo";
import { TwilioRest, type TwilioApi } from "./twilioApi";
import type { Clock, FetchFn, Logger, ObjectStore, SqlDb, Transcribe } from "./types";

export interface Settings {
  publicBaseUrl: string;
  voice: string;
  callerPin: string;
  /** Ask listed callers for the PIN too. */
  requirePin: boolean;
  boxToken: string;
  mediaSigningKey: string;
  twilioAuthToken: string;
  fromNumber: string;
  replyContactNumber: string;
  /** Every parent's number (E.164); PARENT_NUMBER may list several, comma-separated. */
  parentNumbers: string[];
  pin: Partial<PinOptions>;
}

export interface Deps {
  repo: Repo;
  archive: ObjectStore;
  twilio: TwilioApi;
  pin: PinGuard;
  transcribe: Transcribe;
  now: Clock;
  log: Logger;
  settings: Settings;
}

/** "+1555..., +1555..." -> ["+1555...", "+1555..."] (trimmed, empties dropped). */
export function parseNumberList(s: string): string[] {
  return s.split(",").map((n) => n.trim()).filter((n) => n !== "");
}

export const DEFAULT_VOICE = "Polly.Joanna";

export interface DepsInput {
  db: SqlDb;
  archive: ObjectStore;
  transcribe: Transcribe;
  settings: Settings;
  twilioAccountSid: string;
  now?: Clock;
  fetchFn?: FetchFn;
  log?: Logger;
  twilio?: TwilioApi;
}

export function makeDeps(i: DepsInput): Deps {
  const now = i.now ?? (() => new Date());
  const log = i.log ?? console;
  const repo = new Repo(i.db, log);
  const twilio =
    i.twilio ?? new TwilioRest(i.twilioAccountSid, i.settings.twilioAuthToken, i.settings.fromNumber, i.fetchFn);
  const notifyParent = async (body: string) => {
    if (i.settings.parentNumbers.length === 0) {
      log.warn("pin: PARENT_NUMBER not set; not texting");
      return;
    }
    // One text per parent; a failure for one number must not skip the others.
    const results = await Promise.allSettled(i.settings.parentNumbers.map((n) => twilio.sendSms(n, body)));
    results.forEach((r, k) => {
      if (r.status === "rejected") log.error(`pin: could not text parent #${k + 1}: ${String(r.reason)}`);
    });
  };
  const pin = new PinGuard(repo, i.settings.callerPin, notifyParent, now, i.settings.pin, log, [
    i.settings.replyContactNumber,
  ]);
  return { repo, archive: i.archive, twilio, pin, transcribe: i.transcribe, now, log, settings: i.settings };
}
