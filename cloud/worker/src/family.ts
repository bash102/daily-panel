/**
 * The message page's routes: a listed caller leaves a message, or the reply
 * contact hears the child's, without calling. Every request needs
 * "Authorization: Bearer <secret>", the secret from the caller's private link.
 *
 *   GET /family/me              who the link belongs to and what they can do
 *   PUT /family/messages/<id>   store a WAV message; safe to repeat with the same id
 *   GET /family/child-message   the child's latest published message (reply contact only)
 */

import { json, readBody } from "./api";
import { sha256Hex } from "./crypto";
import type { Deps } from "./deps";
import { MAX_RECORD_S, messagesToday } from "./ivr";
import { effectiveLine, findByLink, replyContact, type Caller } from "./phoneLine";
import { iso, localDatePath } from "./time";

/** For a caller without per_day; phone calls have no such limit. */
export const MAX_WEB_PER_DAY = 20;

const WAV_HEADER_BYTES = 44;
const WAV_BYTES_PER_S = 32000;
export const MAX_WAV_BYTES = WAV_HEADER_BYTES + MAX_RECORD_S * WAV_BYTES_PER_S;

const MESSAGE_PATH = "/family/messages/";
const MESSAGE_ID_RE = /^web_[0-9a-f]{32}$/;

/** Whether this is a non-empty PCM WAV, mono, 16-bit, 16 kHz, with a plain 44-byte header. Never reads the samples. */
export function isMessageWav(data: ArrayBuffer): boolean {
  const size = data.byteLength;
  if (size <= WAV_HEADER_BYTES || size % 2) return false;
  const v = new DataView(data);
  const text = (at: number) => String.fromCharCode(...new Uint8Array(data, at, 4));
  return (
    text(0) === "RIFF" &&
    v.getUint32(4, true) === size - 8 &&
    text(8) === "WAVE" &&
    text(12) === "fmt " &&
    v.getUint32(16, true) === 16 &&
    v.getUint16(20, true) === 1 &&
    v.getUint16(22, true) === 1 &&
    v.getUint32(24, true) === 16000 &&
    v.getUint32(28, true) === WAV_BYTES_PER_S &&
    v.getUint16(32, true) === 2 &&
    v.getUint16(34, true) === 16 &&
    text(36) === "data" &&
    v.getUint32(40, true) === size - WAV_HEADER_BYTES
  );
}

async function atWebLimit(d: Deps, caller: Caller, timezone: string): Promise<boolean> {
  return (await messagesToday(d, caller.id, timezone)) >= (caller.per_day ?? MAX_WEB_PER_DAY);
}

export async function handleFamily(d: Deps, req: Request, path: string): Promise<Response> {
  const secret = /^Bearer ([A-Za-z0-9_-]{43})$/.exec(req.headers.get("authorization") ?? "")?.[1];
  if (!secret) return json({ error: "link" }, 401);
  // Strict: an unreadable list is a 500 to retry, not a link that looks turned off.
  const cfg = await d.repo.getConfig({ strictLine: true });
  const line = effectiveLine(cfg, d.settings.replyContactNumber);
  const caller = findByLink(line, await sha256Hex(secret));
  if (!caller) return json({ error: "link" }, 401);
  const isReplyContact = caller.id === replyContact(line)?.id;

  if (path.startsWith(MESSAGE_PATH)) {
    if (req.method !== "PUT") return json({ error: "method not allowed" }, 405);
    return putMessage(d, req, path.slice(MESSAGE_PATH.length), caller, cfg.timezone);
  }
  if (path !== "/family/me" && path !== "/family/child-message") return json({ error: "not found" }, 404);
  if (req.method !== "GET") return json({ error: "method not allowed" }, 405);

  if (path === "/family/me") {
    const latest = isReplyContact ? await d.repo.latestPublishedChildMessage() : null;
    return json({
      name: caller.name,
      child: cfg.child_name,
      can_send: !(await atWebLimit(d, caller, cfg.timezone)),
      can_listen: isReplyContact,
      child_message_at: latest?.recorded_at ?? null,
    });
  }

  if (!isReplyContact) return json({ error: "forbidden" }, 403);
  const key = (await d.repo.latestPublishedChildMessage())?.media_key;
  const audio = key ? await d.archive.get(key) : null;
  if (!audio) return json({ error: "not found" }, 404);
  return new Response(audio.body, {
    headers: { "content-type": "audio/wav", "content-length": String(audio.size), "cache-control": "no-store" },
  });
}

/** The answer to an upload that is already stored or over the day's limit, else null. */
async function answerWithoutStoring(d: Deps, id: string, caller: Caller, timezone: string): Promise<Response | null> {
  // Before the limit: a retry of the day's last message must still get its 200.
  const saved = await d.repo.getCallerMessage(id);
  if (saved) return saved.caller_id === caller.id ? json({ ok: true }) : json({ error: "id already used" }, 409);
  return (await atWebLimit(d, caller, timezone)) ? json({ error: "limit" }, 429) : null;
}

async function putMessage(d: Deps, req: Request, id: string, caller: Caller, timezone: string): Promise<Response> {
  if (!MESSAGE_ID_RE.test(id)) return json({ error: "bad id" }, 400);
  const early = await answerWithoutStoring(d, id, caller, timezone);
  if (early) return early;
  const data = await readBody(req, MAX_WAV_BYTES);
  if (!data) return json({ error: "too large" }, 413);
  if (!isMessageWav(data)) return json({ error: "bad audio" }, 400);
  // Again: other uploads may have been stored while this one arrived.
  const late = await answerWithoutStoring(d, id, caller, timezone);
  if (late) return late;

  const now = d.now();
  const key = `recordings/allowed_callers/${localDatePath(now, timezone)}/${id}.wav`;
  await d.archive.put(key, data, { httpMetadata: { contentType: "audio/wav" } });
  await d.repo.insertCallerMessage(
    {
      id,
      key,
      recorded_at: iso(now),
      duration_s: (data.byteLength - WAV_HEADER_BYTES) / WAV_BYTES_PER_S,
      call_sid: null,
      caller_id: caller.id,
      caller: caller.number || null,
      caller_name: caller.name,
    },
    iso(now),
  );
  d.log.info(`family: archived web message ${id}`);
  return json({ ok: true }, 201);
}
