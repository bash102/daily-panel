/**
 * The callers' phone line (SPEC 7.2). Only listed callers get in. The reply
 * contact gets a two-option menu; everyone else goes straight to recording.
 * A caller with a daily limit who has reached it is not recorded.
 * With REQUIRE_PIN on, listed callers enter the PIN first.
 *
 *   POST /twilio/voice             turn away | <Gather> 4-digit PIN | greeting + menu or <Record>
 *   POST /twilio/pin               check PIN -> menu or <Record> | retry | hang up
 *   POST /twilio/menu              reply contact: menu prompt; Digits=1 play, Digits=2 record
 *   POST /twilio/recorded          <Record> action: listen, send or delete?
 *   POST /twilio/review            Digits=1 listen, 2 send, 3 delete; no key sends it
 *   POST /twilio/recording-status  recordingStatusCallback: archive to R2, delete from Twilio
 *
 * Every request has already passed X-Twilio-Signature validation (app.ts).
 */

import type { Deps } from "./deps";
import { MEDIA_TOKEN_TTL_MS, signMediaToken } from "./mediaToken";
import { maskCaller } from "./pin";
import { effectiveLine, findCaller, isHidden, replyContact, type Caller } from "./phoneLine";
import type { CallRow, IngestRow } from "./repo";
import { iso, localDatePath, parseIso, type BoxConfig } from "./time";
import { gather, hangup, pause, play, record, redirect, say, twiml, twimlResponse } from "./twiml";

export const MAX_RECORD_S = 120;
export const CALL_AUTH_TTL_MS = 2 * 3600_000;
export const MAX_INGEST_ATTEMPTS = 12;
/** A caller who hung up while choosing: their message is sent this long after the last key. Longer than listening back takes. */
export const REVIEW_MS = 3 * 60_000;
/** Listening back waits this often, 2 s each, for Twilio to have the audio. */
const MAX_AUDIO_WAITS = 5;
/** Media tokens for Twilio's own copy of a recording: this, then its sid. */
export const TWILIO_MEDIA_PREFIX = "twilio/";

const LIMIT_REACHED = "You've already left your messages for today. Please call again tomorrow!";
/** Longer than any local day, the 25 hour one included. */
const DAY_LOOKBACK_MS = 26 * 3600_000;
const HEARD_NOTHING_GOODBYE = "I didn't hear anything. Thank you for calling. Goodbye!";
const RECORDING_SID_RE = /^RE[0-9a-fA-F]{32}$/;

function pinGather(d: Deps, prompt: string): string {
  const v = d.settings.voice;
  return twiml(
    gather(
      { input: "dtmf", numDigits: 4, timeout: 10, action: "/twilio/pin", method: "POST" },
      say(prompt, v),
    ),
    say("I didn't hear any numbers. Please call again soon. Goodbye!", v),
    hangup(),
  );
}

function goodbyeLocked(d: Deps): Response {
  return twimlResponse(
    twiml(say("Sorry, this line isn't available right now. Please try again later. Goodbye.", d.settings.voice), hangup()),
  );
}

interface Line {
  child: string;
  timezone: string;
  /** Who is calling; null when not listed. */
  caller: Caller | null;
  /** Only the reply contact hears the child's messages. */
  isReplyContact: boolean;
}

/**
 * Read on every step: the box can change the list during a call. When it
 * cannot be read nobody is let in, not even the secret's number.
 */
async function readLine(d: Deps, p: URLSearchParams): Promise<Line | Response> {
  let cfg: BoxConfig;
  try {
    cfg = await d.repo.getConfig({ strictLine: true });
  } catch (e) {
    d.log.error(`ivr: cannot read the caller list: ${String(e)}`);
    return goodbyeLocked(d);
  }
  const line = effectiveLine(cfg, d.settings.replyContactNumber);
  const caller = findCaller(line, p.get("From") ?? "");
  return { child: cfg.child_name, timezone: cfg.timezone, caller, isReplyContact: caller !== null && caller.id === replyContact(line)?.id };
}

async function turnAway(d: Deps, p: URLSearchParams): Promise<Response> {
  const from = p.get("From") ?? "";
  const number = isHidden(from) ? null : from;
  d.log.info(`ivr: turned away a call from ${maskCaller(number ?? "")}`);
  try {
    await d.repo.addRejectedCall(p.get("CallSid") ?? "", number, iso(d.now()));
  } catch (e) {
    d.log.error(`ivr: could not save a rejected call: ${String(e)}`);
  }
  return twimlResponse(
    twiml(
      say("This line is only for family and friends. Contact the child's caretakers for access.", d.settings.voice),
      hangup(),
    ),
  );
}

export function menuTwiml(d: Deps, child: string, intro?: string, repeat = false): string {
  const v = d.settings.voice;
  const verbs: string[] = [];
  if (intro) verbs.push(say(intro, v));
  verbs.push(
    gather(
      { input: "dtmf", numDigits: 1, timeout: 8, action: "/twilio/menu", method: "POST" },
      say(`To hear ${child}'s message, press 1. To record a message for ${child}, press 2.`, v),
    ),
  );
  if (repeat) verbs.push(say("Thank you for calling. Goodbye!", v), hangup());
  else verbs.push(redirect("/twilio/menu?again=1"));
  return twiml(...verbs);
}

/** How many messages the caller has left since midnight in `timezone`, by phone and from the page. */
export async function messagesToday(d: Deps, callerId: string, timezone: string): Promise<number> {
  const now = d.now();
  const today = localDatePath(now, timezone);
  const times = await d.repo.messageTimesSince(callerId, iso(new Date(now.getTime() - DAY_LOOKBACK_MS)));
  return times.filter((t) => localDatePath(parseIso(t)!, timezone) === today).length;
}

/** Whether the caller has a daily limit and has reached it. */
async function atDailyLimit(d: Deps, { caller, timezone }: Line): Promise<boolean> {
  return !!caller?.per_day && (await messagesToday(d, caller.id, timezone)) >= caller.per_day;
}

/**
 * The only place that sends <Record>. After silence the reply contact goes back
 * to the menu; for anyone else the call ends. At the daily limit there is no
 * recording: the reply contact gets the menu, anyone else is hung up on.
 */
async function recordTwiml(d: Deps, line: Line, greeting = ""): Promise<string> {
  const v = d.settings.voice;
  if (await atDailyLimit(d, line)) {
    if (line.isReplyContact) return menuTwiml(d, line.child, LIMIT_REACHED);
    return twiml(say(greeting + LIMIT_REACHED, v), hangup());
  }
  return twiml(
    say(`${greeting}After the beep, say your message for ${line.child}. Press the pound key when you're done.`, v),
    record({
      maxLength: MAX_RECORD_S,
      finishOnKey: "#",
      playBeep: true,
      timeout: 10,
      action: "/twilio/recorded",
      method: "POST",
      recordingStatusCallback: `${d.settings.publicBaseUrl}/twilio/recording-status`,
      recordingStatusCallbackMethod: "POST",
      recordingStatusCallbackEvent: "completed",
    }),
    ...(line.isReplyContact
      ? [say("I didn't hear anything.", v), redirect("/twilio/menu")]
      : [say(HEARD_NOTHING_GOODBYE, v), hangup()]),
  );
}

/** Let the call in and greet the caller by name. */
async function welcome(d: Deps, p: URLSearchParams, line: Line, caller: Caller): Promise<Response> {
  await d.repo.markCallAuthed(p.get("CallSid") ?? "", p.get("From") ?? "", caller, iso(d.now()));
  const hi = `Hi ${caller.name}!`;
  return twimlResponse(
    line.isReplyContact ? menuTwiml(d, line.child, `${hi} Welcome.`) : await recordTwiml(d, line, `${hi} `),
  );
}

export async function handleVoice(d: Deps, p: URLSearchParams): Promise<Response> {
  const line = await readLine(d, p);
  if (line instanceof Response) return line;
  if (!line.caller) return turnAway(d, p);
  if (!d.settings.requirePin) return welcome(d, p, line, line.caller);
  const from = p.get("From") ?? "";
  if ((await d.pin.status(from)) !== "ok") {
    d.log.info(`ivr: locked-out call from ${maskCaller(from)}`);
    return goodbyeLocked(d);
  }
  return twimlResponse(pinGather(d, `Hello! This is ${line.child}'s phone line. Please enter your four digit code.`));
}

export async function handlePin(d: Deps, p: URLSearchParams): Promise<Response> {
  const line = await readLine(d, p);
  if (line instanceof Response) return line;
  if (!line.caller) return twimlResponse(twiml(hangup()));
  const from = p.get("From") ?? "";
  const digits = p.get("Digits") ?? "";
  if (!digits) {
    if ((await d.pin.status(from)) !== "ok") return goodbyeLocked(d);
    return twimlResponse(pinGather(d, "Please enter your four digit code."));
  }
  const result = await d.pin.check(from, digits);
  if (result === "ok") return welcome(d, p, line, line.caller);
  if (result === "retry") {
    return twimlResponse(pinGather(d, "Hmm, that code didn't work. Please try again."));
  }
  return twimlResponse(
    twiml(say("Sorry, that code didn't work. Goodbye.", d.settings.voice), hangup()),
  );
}

/** The call, if it was let in: a listed caller, and the right PIN when that is on. */
async function authedCall(d: Deps, p: URLSearchParams): Promise<CallRow | null> {
  const notBefore = iso(new Date(d.now().getTime() - CALL_AUTH_TTL_MS));
  return d.repo.authedCall(p.get("CallSid") ?? "", notBefore);
}

/** For the steps after the greeting: the line, or a hangup unless the call was let in and its caller is still listed. */
async function requireListed(d: Deps, p: URLSearchParams): Promise<Line | Response> {
  const line = await readLine(d, p);
  if (line instanceof Response) return line;
  if (line.caller && (await authedCall(d, p))) return line;
  d.log.warn("ivr: request from a call that was not let in, or whose caller was removed");
  return twimlResponse(twiml(hangup()));
}

export async function handleMenu(d: Deps, p: URLSearchParams, url: URL): Promise<Response> {
  const v = d.settings.voice;
  const line = await requireListed(d, p);
  if (line instanceof Response) return line;
  // No menu for anyone else, whatever they press.
  if (!line.isReplyContact) return twimlResponse(await recordTwiml(d, line));
  const { child } = line;
  const digit = p.get("Digits") ?? "";
  if (digit === "1") {
    const msg = await d.repo.latestPublishedChildMessage();
    if (!msg || !msg.media_key) {
      return twimlResponse(menuTwiml(d, child, `There's no message from ${child} yet. Please check back soon!`));
    }
    const token = await signMediaToken(
      msg.media_key,
      d.now().getTime() + MEDIA_TOKEN_TTL_MS,
      d.settings.mediaSigningKey,
    );
    return twimlResponse(
      twiml(
        say(`Here's ${child}!`, v),
        play(`${d.settings.publicBaseUrl}/media/${token}`),
        pause(1),
        redirect("/twilio/menu"),
      ),
    );
  }
  if (digit === "2") return twimlResponse(await recordTwiml(d, line));
  const again = url.searchParams.get("again") === "1" && !digit;
  return twimlResponse(menuTwiml(d, child, digit ? "Sorry, I didn't get that." : undefined, again));
}

export async function handleRecorded(d: Deps, p: URLSearchParams): Promise<Response> {
  const v = d.settings.voice;
  const line = await requireListed(d, p);
  if (line instanceof Response) return line;
  const { child } = line;
  const dur = Number(p.get("RecordingDuration") ?? "0");
  if (!(dur > 0)) {
    return twimlResponse(
      line.isReplyContact
        ? menuTwiml(d, child, "I didn't hear anything.")
        : twiml(say(HEARD_NOTHING_GOODBYE, v), hangup()),
    );
  }
  const sid = p.get("RecordingSid") ?? "";
  if (!RECORDING_SID_RE.test(sid)) return saved(d);
  const hungUp = p.get("Digits") === "hangup";
  const open = await d.repo.setReview(sid, p.get("CallSid") ?? "", hungUp ? "keep" : "open", iso(d.now()));
  if (open && !hungUp) return twimlResponse(reviewTwiml(d, sid));
  await settleQueued(d, sid);
  return saved(d);
}

function saved(d: Deps): Response {
  return twimlResponse(twiml(say("Thank you! Your message is saved. Goodbye!", d.settings.voice), hangup()));
}

/** `before` plays inside the <Gather>, so a key works at any time. */
function reviewTwiml(d: Deps, sid: string, before = ""): string {
  const action = `/twilio/review?sid=${sid}`;
  return twiml(
    gather(
      { input: "dtmf", numDigits: 1, timeout: 10, action, method: "POST" },
      before,
      say("To listen to your message, press 1. To send it, press 2, or just hang up. To delete it, press 3.", d.settings.voice),
    ),
    redirect(action),
  );
}

/** Before the status callback there is nothing to settle; it does so itself. */
async function settleQueued(d: Deps, sid: string): Promise<void> {
  const row = await d.repo.getIngest(sid);
  if (row) await settleRecording(d, row);
}

function deletedTwiml(d: Deps, line: Line): string {
  const v = d.settings.voice;
  const deleted = "Your message is deleted.";
  if (line.isReplyContact) return menuTwiml(d, line.child, deleted);
  return twiml(
    gather(
      { input: "dtmf", numDigits: 1, timeout: 8, action: "/twilio/menu", method: "POST" },
      say(`${deleted} To record a new one, press 1.`, v),
    ),
    say("Thank you for calling. Goodbye!", v),
    hangup(),
  );
}

/** Only deleting loses the message: silence and hanging up keep it. */
export async function handleReview(d: Deps, p: URLSearchParams, url: URL): Promise<Response> {
  const v = d.settings.voice;
  const line = await requireListed(d, p);
  if (line instanceof Response) return line;
  const sid = url.searchParams.get("sid") ?? "";
  const callSid = p.get("CallSid") ?? "";
  const review = await d.repo.getReview(sid);
  if (!review || review.call_sid !== callSid) return twimlResponse(twiml(hangup()));
  const waits = Number(url.searchParams.get("wait") ?? "0");
  const digit = p.get("Digits") || (waits > 0 ? "1" : "");
  const choice = digit === "" || digit === "2" ? "keep" : digit === "3" ? "delete" : "open";
  if (!(await d.repo.setReview(sid, callSid, choice, iso(d.now())))) {
    // Sent or deleted before this key came.
    if ((await d.repo.getReview(sid))?.choice === "delete") return twimlResponse(deletedTwiml(d, line));
    return twimlResponse(twiml(say("Your message has already been sent. Goodbye!", v), hangup()));
  }
  if (choice !== "open") {
    await settleQueued(d, sid);
    return choice === "keep" ? saved(d) : twimlResponse(deletedTwiml(d, line));
  }
  if (digit !== "1") return twimlResponse(reviewTwiml(d, sid, say("Sorry, I didn't get that.", v)));
  const row = await d.repo.getIngest(sid);
  if (!row) {
    // The status callback, which says that the audio is ready, has not come yet.
    if (waits >= MAX_AUDIO_WAITS) return twimlResponse(reviewTwiml(d, sid, say("Sorry, I can't play it right now.", v)));
    return twimlResponse(twiml(pause(2), redirect(`/twilio/review?sid=${sid}&wait=${waits + 1}`)));
  }
  const token = await signMediaToken(
    TWILIO_MEDIA_PREFIX + sid,
    d.now().getTime() + MEDIA_TOKEN_TTL_MS,
    d.settings.mediaSigningKey,
  );
  return twimlResponse(reviewTwiml(d, sid, play(`${d.settings.publicBaseUrl}/media/${token}`)));
}

/**
 * recordingStatusCallback: queue the ingest, then settle it right away. It has no
 * From, so the caller comes from the call as it was let in. The list is not
 * checked again: <Record> is only sent to a listed caller, and the one message
 * it takes is kept under their id even if they are removed meanwhile. Calls the
 * old worker let in are the exception: see identifyOldCall.
 */
export async function handleRecordingStatus(d: Deps, p: URLSearchParams): Promise<Response> {
  const sid = p.get("RecordingSid") ?? "";
  const url = p.get("RecordingUrl") ?? "";
  const status = p.get("RecordingStatus") ?? "";
  if (status !== "completed" || !RECORDING_SID_RE.test(sid) || !url) {
    return new Response("ignored", { status: 200 });
  }
  const now = d.now();
  const call = await authedCall(d, p);
  const dur = Number(p.get("RecordingDuration") ?? "");
  await d.repo.insertIngest(
    {
      recording_sid: sid,
      recording_url: url,
      call_sid: p.get("CallSid"),
      duration_s: Number.isFinite(dur) ? dur : null,
      // The callback comes when the recording ends; it started `dur` seconds earlier.
      recorded_at: iso(new Date(now.getTime() - (Number.isFinite(dur) ? dur * 1000 : 0))),
      // A recording from a call that was not let in is only deleted.
      status: call ? "pending" : "rejected",
      caller_id: call?.caller_id ?? null,
      caller: call?.caller ?? null,
      caller_name: call?.caller_name ?? null,
    },
    iso(now),
  );
  const row = await d.repo.getIngest(sid);
  if (row) await settleRecording(d, row);
  return new Response("ok", { status: 200 });
}

/**
 * Do what the caller chose. While they are still choosing, or before the call
 * has got that far, the recording waits here; the cron sends it once REVIEW_MS
 * have passed.
 */
export async function settleRecording(d: Deps, row: IngestRow): Promise<void> {
  if (row.status === "pending") {
    const review = await d.repo.getReview(row.recording_sid);
    if (review?.choice === "delete") {
      row = { ...row, status: "rejected" };
      await d.repo.updateIngest(row.recording_sid, "rejected", iso(d.now()));
    } else if (review?.choice !== "keep") {
      const now = d.now();
      const before = new Date(now.getTime() - REVIEW_MS);
      const since = parseIso(review?.updated_at ?? row.updated_at);
      if (since && since > before) return;
      // Claimed before the download: a key pressed from here on comes too late to delete it.
      if (!(await d.repo.keepUnanswered(row.recording_sid, row.call_sid ?? "", iso(before), iso(now)))) return;
    }
  }
  await ingestRecording(d, row);
}

/**
 * The worker from before the caller list let in anyone with the PIN and did not
 * save who they were. Look the number up now, and reject the recording unless
 * it is listed. Throws when the list cannot be read, so the ingest is retried.
 */
async function identifyOldCall(d: Deps, row: IngestRow): Promise<IngestRow> {
  const sid = row.recording_sid;
  const cfg = await d.repo.getConfig({ strictLine: true });
  // A recording it had already queued has no number either; the call does.
  const from = row.caller ?? (await d.repo.authedCall(row.call_sid ?? "", ""))?.caller ?? "";
  const who = findCaller(effectiveLine(cfg, d.settings.replyContactNumber), from);
  if (!who) {
    await d.repo.updateIngest(sid, "rejected", iso(d.now()));
    return { ...row, status: "rejected" };
  }
  await d.repo.setIngestCaller(sid, from, who);
  return { ...row, caller_id: who.id, caller: from, caller_name: who.name };
}

/**
 * Copy one Twilio recording into R2 + D1, then delete Twilio's copy.
 * Resumable: 'pending' -> 'stored' -> 'done'. Failures are retried by the cron
 * up to MAX_INGEST_ATTEMPTS; then it is 'failed' and Twilio keeps what may be
 * the only copy, also when the callback is repeated. Never throws.
 */
export async function ingestRecording(d: Deps, row: IngestRow): Promise<void> {
  if (row.status === "failed") return;
  const sid = row.recording_sid;
  try {
    if (row.status === "pending" && row.caller_id === null) row = await identifyOldCall(d, row);
    if (row.status === "rejected") {
      await d.twilio.deleteRecording(sid);
      await d.repo.updateIngest(sid, "done", iso(d.now()), { error: "rejected: call not let in, or deleted by the caller" });
      return;
    }
    if (row.status === "pending") {
      const cfg = await d.repo.getConfig();
      const recordedAt = parseIso(row.recorded_at) ?? d.now();
      const key = `recordings/allowed_callers/${localDatePath(recordedAt, cfg.timezone)}/${sid}.wav`;
      const { data } = await d.twilio.fetchRecording(row.recording_url);
      await d.archive.put(key, data, {
        httpMetadata: { contentType: "audio/wav" },
        customMetadata: { recording_sid: sid, recorded_at: iso(recordedAt) },
      });
      await d.repo.insertCallerMessage(
        {
          id: sid,
          key,
          recorded_at: iso(recordedAt),
          duration_s: row.duration_s,
          call_sid: row.call_sid,
          caller_id: row.caller_id,
          caller: row.caller,
          caller_name: row.caller_name,
        },
        iso(d.now()),
      );
      await d.repo.updateIngest(sid, "stored", iso(d.now()));
      d.log.info(`ivr: archived caller message ${sid} at ${key}`);
    }
    // Twilio's copy goes only once ours is confirmed archived (SPEC 7.2).
    await d.twilio.deleteRecording(sid);
    await d.repo.updateIngest(sid, "done", iso(d.now()));
  } catch (e) {
    const fresh = await d.repo.getIngest(sid);
    const attempts = (fresh?.attempts ?? row.attempts) + 1;
    const status = attempts >= MAX_INGEST_ATTEMPTS ? "failed" : (fresh?.status ?? row.status);
    d.log.error(`ivr: ingest of ${sid} failed (attempt ${attempts}): ${String(e)}`);
    await d.repo.updateIngest(sid, status, iso(d.now()), { error: String(e).slice(0, 500), bump: true });
  }
}
