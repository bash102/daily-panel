/** Archive key rules for the Pi object API. */

/** Prefixes the Pi may write (PUT /api/objects/<key>). */
export const PUT_PREFIXES: readonly string[] = [
  "recordings/zozo/", // old name: stop writing it with the PIN code, but keep it in GET_PREFIXES: old rows use it
  "recordings/child_user/",
  "prints/",
  "mood/",
  "content/",
  "phrases/",
  "events/",
  "logs/",
  "control/",
];

/** Prefixes the Pi may read (GET /api/objects/<key>): its own plus callers' messages. */
export const GET_PREFIXES: readonly string[] = [
  ...PUT_PREFIXES,
  "recordings/grandma/", // old name, keep: old rows use it
  "recordings/allowed_callers/",
];

export const MAX_KEY_LENGTH = 512;

const SAFE_CHARS = /^[A-Za-z0-9._~+=@,\-\/]+$/;

/** A relative, normalized key: no "..", no ".", no empty segments, no
 * absolute path, no backslashes or control characters, safe characters only. */
export function isSafeKey(key: string): boolean {
  if (!key || key.length > MAX_KEY_LENGTH) return false;
  if (key.startsWith("/") || key.endsWith("/")) return false;
  if (!SAFE_CHARS.test(key)) return false;
  for (const seg of key.split("/")) {
    if (seg === "" || seg === "." || seg === "..") return false;
  }
  return true;
}

export function hasPrefix(key: string, prefixes: readonly string[]): boolean {
  return prefixes.some((p) => key.startsWith(p));
}

export function canPut(key: string): boolean {
  return isSafeKey(key) && hasPrefix(key, PUT_PREFIXES);
}

export function canGet(key: string): boolean {
  return isSafeKey(key) && hasPrefix(key, GET_PREFIXES);
}

export const REC_ID_RE = /^[A-Za-z0-9_]{1,100}$/;

export type ControlKey =
  | { kind: "config" }
  | { kind: "child_new"; recId: string }
  | { kind: "child_withhold"; recId: string }
  | { kind: "other" };

export function parseControlKey(key: string): ControlKey {
  if (key === "control/config.json") return { kind: "config" };
  // "zozo" is the old name: remove with the PIN code
  const m = /^control\/(?:zozo|child_user)\/([A-Za-z0-9_]{1,100})(-withhold)?\.json$/.exec(key);
  if (m) return m[2] ? { kind: "child_withhold", recId: m[1]! } : { kind: "child_new", recId: m[1]! };
  return { kind: "other" };
}
