/**
 * Pi sync API (docs/SYNC.md). Every request needs
 * "Authorization: Bearer <BOX_TOKEN>" (constant-time check).
 *
 *   PUT  /api/objects/<key>                    store bytes in R2 (control/ keys are also applied)
 *   GET  /api/objects/<key>                    download
 *   GET  /api/allowed_callers/messages?since=  callers' messages, oldest first
 *   GET  /api/child_user/messages              review/publish state of the child's messages
 *   GET  /api/phone/rejected?since=            calls that were turned away, oldest first
 *   POST /api/transcribe                       the words in a WAV clip, which is not stored
 *   GET  /api/config                           the config the worker is using, the number callers dial and the message page
 *   GET  /api/health                           auth + liveness check
 */

import { ControlError, applyControl, validateControl } from "./control";
import { timingSafeEqual } from "./crypto";
import type { Deps } from "./deps";
import { base } from "./ivr";
import { canGet, canPut } from "./keys";
import { iso, parseIso } from "./time";

const CALLER_PREFIX = "recordings/allowed_callers/";
const OLD_CALLER_PREFIX = "recordings/grandma/";

export const MAX_OBJECT_BYTES = 50 * 1024 * 1024;
export const MAX_CLIP_BYTES = 5 * 1024 * 1024;

export function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

function err(status: number, message: string): Response {
  return json({ error: message }, status);
}

export async function authorized(req: Request, boxToken: string): Promise<boolean> {
  const h = req.headers.get("authorization") ?? "";
  const m = /^Bearer (.+)$/.exec(h);
  if (!m || !boxToken) return false;
  return timingSafeEqual(m[1]!, boxToken);
}

function objectKey(pathname: string): string | null {
  const raw = pathname.slice("/api/objects/".length);
  try {
    return decodeURIComponent(raw);
  } catch {
    return null;
  }
}

/** ?since= (inclusive) and ?limit= of a list, or the error to answer with. */
function listRange(url: URL): { since: string | null; limit: number } | Response {
  const s = url.searchParams.get("since");
  const t = s ? parseIso(s) : null;
  if (s && !t) return err(400, "since must be ISO 8601 with a zone");
  const limit = Math.min(Math.max(Number(url.searchParams.get("limit") ?? "50") || 50, 1), 200);
  return { since: t && iso(t), limit };
}

export async function handleApi(d: Deps, req: Request, url: URL): Promise<Response> {
  if (!(await authorized(req, d.settings.boxToken))) return err(401, "unauthorized");
  const path = url.pathname;

  if (path.startsWith("/api/objects/")) {
    const key = objectKey(path);
    if (req.method === "PUT") {
      if (key === null || !canPut(key)) return err(400, "bad key");
      return putObject(d, req, key);
    }
    if (req.method === "GET" || req.method === "HEAD") {
      if (key === null || !canGet(key)) return err(400, "bad key");
      let obj = await d.archive.get(key);
      // old name: remove with the PIN code
      if (!obj && key.startsWith(OLD_CALLER_PREFIX)) {
        obj = await d.archive.get(CALLER_PREFIX + key.slice(OLD_CALLER_PREFIX.length));
      }
      if (!obj) return err(404, "not found");
      return new Response(req.method === "HEAD" ? null : obj.body, {
        headers: {
          "content-type": obj.httpMetadata?.contentType ?? "application/octet-stream",
          "content-length": String(obj.size),
          "cache-control": "no-store",
        },
      });
    }
    return err(405, "method not allowed");
  }

  if (path === "/api/transcribe" && req.method === "POST") {
    const clip = await readBody(req, MAX_CLIP_BYTES);
    if (!clip) return err(413, "too large");
    if (clip.byteLength === 0) return err(400, "no audio");
    return json({ text: await d.transcribe(new Uint8Array(clip)) });
  }

  if (req.method !== "GET") return err(405, "method not allowed");

  // /api/grandma is the old name: remove with the PIN code
  if (path === "/api/allowed_callers/messages" || path === "/api/grandma/messages") {
    const range = listRange(url);
    if (range instanceof Response) return range;
    const rows = await d.repo.callerMessagesSince(range.since, range.limit);
    // old name: remove with the PIN code. An old box skips keys under the new prefix for good.
    const oldPath = path === "/api/grandma/messages";
    const keyFor = (key: string) =>
      oldPath && key.startsWith(CALLER_PREFIX) ? OLD_CALLER_PREFIX + key.slice(CALLER_PREFIX.length) : key;
    return json(
      rows.map((r) => ({
        id: r.id,
        key: keyFor(r.key),
        recorded_at: r.recorded_at,
        duration_s: r.duration_s,
        caller_id: r.caller_id,
        caller: r.caller,
        caller_name: r.caller_name,
      })),
    );
  }

  if (path === "/api/child_user/messages") {
    const rows = await d.repo.listChildMessages(50);
    return json(
      rows.map((r) => ({
        rec_id: r.rec_id,
        status: r.status,
        recorded_at: r.recorded_at,
        publish_at: r.publish_at,
        published_at: r.published_at,
        withheld_at: r.withheld_at,
        sms_sent_at: r.sms_sent_at,
      })),
    );
  }

  if (path === "/api/phone/rejected") {
    const range = listRange(url);
    if (range instanceof Response) return range;
    return json(await d.repo.rejectedSince(range.since, range.limit));
  }

  if (path === "/api/config") {
    return json({
      ...(await d.repo.getConfig()),
      phone_number: d.settings.fromNumber,
      message_page: `${base(d)}/messages/`,
    });
  }
  if (path === "/api/health") return json({ ok: true, now: iso(d.now()) });
  return err(404, "not found");
}

/** The body, or null when it is over `max` bytes. */
export async function readBody(req: Request, max: number): Promise<ArrayBuffer | null> {
  if (Number(req.headers.get("content-length") ?? "0") > max) return null;
  const data = await req.arrayBuffer();
  return data.byteLength > max ? null : data;
}

async function putObject(d: Deps, req: Request, key: string): Promise<Response> {
  const data = await readBody(req, MAX_OBJECT_BYTES);
  if (!data) return err(413, "too large");
  const contentType = req.headers.get("content-type") ?? "application/octet-stream";

  let control: unknown = undefined;
  if (key.startsWith("control/")) {
    try {
      control = JSON.parse(new TextDecoder().decode(data));
      validateControl(key, control);
    } catch (e) {
      const msg = e instanceof ControlError ? e.message : "body is not valid JSON";
      return err(422, msg);
    }
  }

  await d.archive.put(key, data, { httpMetadata: { contentType } });

  if (control !== undefined) {
    const outcome = await applyControl(d.repo, key, control, d.now());
    return json({ ok: true, key, ...outcome });
  }
  return json({ ok: true, key, bytes: data.byteLength });
}
