import { beforeEach, describe, expect, it, vi } from "vitest";
import { MAX_CLIP_BYTES } from "../src/api";
import { handleRequest } from "../src/app";
import { canGet, canPut, isSafeKey, parseControlKey } from "../src/keys";
import { makeWorld, TEST_SETTINGS, type World } from "./fakes";
import { apiRequest } from "./helpers";

let w: World;
const NO_CALLER = { caller_id: null, caller: null, caller_name: null };
const call = (req: Request) => handleRequest(w.deps, req);
const putJson = (key: string, body: unknown, token?: string | null) =>
  call(apiRequest("PUT", `/api/objects/${key}`, JSON.stringify(body), { token, contentType: "application/json" }));

beforeEach(() => {
  w = makeWorld();
});

describe("auth", () => {
  it("requires the bearer token on every API route", async () => {
    for (const [m, p] of [
      ["GET", "/api/health"],
      ["GET", "/api/allowed_callers/messages"],
      ["GET", "/api/phone/rejected"],
      ["GET", "/api/objects/prints/a.png"],
      ["PUT", "/api/objects/prints/a.png"],
      ["POST", "/api/transcribe"],
    ] as const) {
      for (const token of [null, "wrong", "test-box-token-x"]) {
        expect((await call(apiRequest(m, p, m === "GET" ? undefined : "x", { token }))).status).toBe(401);
      }
    }
    const ok = await call(apiRequest("GET", "/api/health"));
    expect(ok.status).toBe(200);
    expect(await ok.json()).toEqual({ ok: true, now: "2026-11-25T15:00:00.000Z" });
  });

  it("rejects a non-Bearer scheme", async () => {
    const r = new Request("https://box.example.test/api/health", { headers: { authorization: "Basic test-box-token" } });
    expect((await call(r)).status).toBe(401);
  });

  it("refuses everything when BOX_TOKEN is unset", async () => {
    w = makeWorld(undefined, { boxToken: "" });
    expect((await call(apiRequest("GET", "/api/health", undefined, { token: "" }))).status).toBe(401);
  });
});

describe("key validation", () => {
  it("accepts media-relative keys under allowed prefixes", () => {
    for (const k of [
      "recordings/child_user/2026/11/25/123456789-abcd1234.wav",
      "prints/2026/11/25/101500123-letter.png",
      "mood/2026/11/25/x.wav",
      "content/index/abc.json",
      "control/config.json",
    ]) {
      expect(canPut(k), k).toBe(true);
    }
    expect(canGet("recordings/allowed_callers/2026/11/25/RE1.wav")).toBe(true);
    // old names still work
    expect(canGet("recordings/grandma/2026/11/25/RE1.wav")).toBe(true);
  });

  it("rejects traversal, absolute paths and unknown prefixes", () => {
    for (const k of [
      "",
      "/prints/a.png",
      "prints/../control/config.json",
      "prints/./a.png",
      "prints//a.png",
      "prints/a.png/",
      "prints\\a.png",
      "prints/a b.png",
      "prints/a%2e.png",
      "secret/a.png",
      "recordings/allowed_callers/2026/a.wav", // the Pi may not write the callers' slot
      "recordings/grandma/2026/a.wav",
      "x".repeat(600),
    ]) {
      expect(canPut(k), k).toBe(false);
    }
    expect(isSafeKey("a/../b")).toBe(false);
    expect(canGet("../etc/passwd")).toBe(false);
  });

  it("returns 400 over HTTP for bad keys, including encoded traversal", async () => {
    expect((await call(apiRequest("PUT", "/api/objects/prints%2F..%2F..%2Fx", "x"))).status).toBe(400);
    expect((await call(apiRequest("PUT", "/api/objects/other/x.png", "x"))).status).toBe(400);
    expect((await call(apiRequest("GET", "/api/objects/%E0%A4%A", undefined))).status).toBe(400);
    expect((await call(apiRequest("PUT", "/api/objects/recordings/allowed_callers/2026/11/25/x.wav", "x"))).status).toBe(400);
  });

  it("parses control keys", () => {
    expect(parseControlKey("control/config.json")).toEqual({ kind: "config" });
    expect(parseControlKey("control/child_user/abc123.json")).toEqual({ kind: "child_new", recId: "abc123" });
    expect(parseControlKey("control/child_user/abc123-withhold.json")).toEqual({ kind: "child_withhold", recId: "abc123" });
    expect(parseControlKey("control/other.json")).toEqual({ kind: "other" });
  });
});

describe("objects", () => {
  it("PUT stores raw bytes with the content type and is idempotent; GET downloads", async () => {
    const bytes = new Uint8Array([0, 1, 2, 250]);
    const key = "recordings/child_user/2026/11/25/101500123-abcd1234.wav";
    for (let i = 0; i < 2; i++) {
      const r = await call(apiRequest("PUT", `/api/objects/${key}`, bytes, { contentType: "audio/wav" }));
      expect(r.status).toBe(200);
      expect(await r.json()).toEqual({ ok: true, key, bytes: 4 });
    }
    expect(w.r2.objects.size).toBe(1);
    expect(w.r2.objects.get(key)?.contentType).toBe("audio/wav");
    const g = await call(apiRequest("GET", `/api/objects/${key}`));
    expect(g.status).toBe(200);
    expect(g.headers.get("content-type")).toBe("audio/wav");
    expect(new Uint8Array(await g.arrayBuffer())).toEqual(bytes);
    expect((await call(apiRequest("GET", "/api/objects/prints/missing.png"))).status).toBe(404);
  });
});

describe("control commands", () => {
  const NEW = {
    action: "new",
    rec_id: "r1",
    media_key: "recordings/child_user/2026/11/25/101500123-abcd1234.wav",
    recorded_at: "2026-11-25T15:15:00.123456+00:00",
    duration_s: 4.5,
  };

  it("config is validated, stored in R2 and applied", async () => {
    const cfg = { quiet_hours: { start: "20:00", end: "06:30" }, timezone: "Europe/Berlin", review_delay_s: 1800, child_name: "Zoë", phone_line: null };
    const { phone_line: _, ...sent } = cfg; // an older box sends no phone_line
    const r = await putJson("control/config.json", sent);
    expect(r.status).toBe(200);
    expect(await r.json()).toMatchObject({ ok: true, applied: true, result: "config" });
    expect(JSON.parse(w.r2.text("control/config.json")!)).toEqual(sent);
    expect(await w.deps.repo.getConfig()).toEqual(cfg);
    const g = await call(apiRequest("GET", "/api/config"));
    expect(await g.json()).toEqual({
      ...cfg,
      phone_number: TEST_SETTINGS.fromNumber,
      message_page: "https://box.example.test/messages/",
    });
  });

  it("config from an older box has no child_name: the child", async () => {
    const old = { quiet_hours: { start: "20:00", end: "06:30" }, timezone: "UTC", review_delay_s: 1800 };
    expect((await putJson("control/config.json", old)).status).toBe(200);
    expect((await w.deps.repo.getConfig()).child_name).toBe("the child");
  });

  it("child_name is limited like on the box: 1 to 30 characters, trimmed, no control characters", async () => {
    const cfg = { quiet_hours: { start: "20:00", end: "06:30" }, timezone: "UTC", review_delay_s: 1800 };
    for (const bad of [null, 5, {}, "", "  ", "x".repeat(31), "A\nB", "A\u007fB", "A\u2028B"]) {
      expect((await putJson("control/config.json", { ...cfg, child_name: bad })).status, JSON.stringify(bad)).toBe(422);
    }
    expect(w.r2.objects.size).toBe(0);
    const ducks = "🦆".repeat(30); // counted in characters, as Python does
    for (const [sent, kept] of [[" Ada ", "Ada"], [ducks, ducks]]) {
      expect((await putJson("control/config.json", { ...cfg, child_name: sent })).status).toBe(200);
      expect((await w.deps.repo.getConfig()).child_name).toBe(kept);
    }
  });

  describe("phone_line", () => {
    const cfg = { quiet_hours: { start: "20:00", end: "06:30" }, timezone: "UTC", review_delay_s: 1800, child_name: "the child" };
    const caller = (i: number, extra: object = {}) => ({ id: `c_${i}`, name: `Caller ${i}`, number: `+1555123${1000 + i}`, ...extra });
    const callers = (n: number) => Array.from({ length: n }, (_, i) => caller(i));
    const put = (phone_line: unknown) => putJson("control/config.json", { ...cfg, phone_line });
    const served = async () => ((await (await call(apiRequest("GET", "/api/config"))).json()) as { phone_line: unknown }).phone_line;

    it("is returned exactly as sent", async () => {
      for (const line of [
        { callers: [caller(1, { name: "Ava's mom" }), caller(2, { number: "+442071838750" })], reply_contact: "c_2" },
        { callers: callers(20), reply_contact: null },
        { callers: [caller(1, { id: "x".repeat(64), name: "🦆".repeat(30) })], reply_contact: null },
        { callers: [], reply_contact: null },
        { callers: [caller(1, { per_day: 1 }), caller(2, { per_day: 20 }), caller(3, { per_day: null })], reply_contact: null },
        { callers: [caller(1, { number: "", link: "0a".repeat(32) }), caller(2, { number: "", link: null })], reply_contact: "c_1" },
      ]) {
        expect((await put(line)).status).toBe(200);
        expect(await served()).toEqual(line);
      }
    });

    it("ignores the box's hold", async () => {
      await put({ callers: [caller(1, { hold: true, per_day: 3 })], reply_contact: null });
      expect(await served()).toEqual({ callers: [caller(1, { per_day: 3 })], reply_contact: null });
    });

    it("is cleared by a box that sends none", async () => {
      await put({ callers: [caller(1)], reply_contact: "c_1" });
      expect((await putJson("control/config.json", cfg)).status).toBe(200);
      expect(await served()).toBeNull();
    });

    it("a bad one fails the whole upload with 422 and changes nothing", async () => {
      const good = { callers: [caller(1)], reply_contact: "c_1" };
      await put(good);
      const stored = w.r2.text("control/config.json");
      const one = (extra: object) => ({ callers: [caller(1, extra)], reply_contact: null });
      const bad: [string, unknown][] = [
        ["null", null],
        ["a list", []],
        ["no callers", { reply_contact: null }],
        ["21 callers", { callers: callers(21), reply_contact: null }],
        ["caller not an object", { callers: ["+15551234567"], reply_contact: null }],
        ...["5551234567", "+0551234567", "+155512", "+1234567890123456", "+1 555 123 4567", "+15551234567\n", null, 15551234567,
          // Twilio's stand-ins for hidden callers
          "+266696687", "+7378742833", "+2562533", "+8656696", "+86282452253"].map(
          (number): [string, unknown] => [`number ${number}`, one({ number })],
        ),
        ...["", "a-b", "x".repeat(65), null, "default"].map((id): [string, unknown] => [`id ${id}`, one({ id })]),
        ...["", " ", "x".repeat(31), "A\nB", undefined].map((name): [string, unknown] => [`name ${name}`, one({ name })]),
        ["duplicate numbers", { callers: [caller(1), caller(2, { number: caller(1).number })], reply_contact: null }],
        ["duplicate ids", { callers: [caller(1), caller(2, { id: "c_1" })], reply_contact: null }],
        ["unlisted reply_contact", { callers: [caller(1)], reply_contact: "c_2" }],
        ["no reply_contact", { callers: [caller(1)] }],
        ...[0, 21, 2.5, "3", true].map((per_day): [string, unknown] => [`per_day ${per_day}`, one({ per_day })]),
      ];
      for (const [what, line] of bad) {
        const res = await putJson("control/config.json", { ...cfg, timezone: "Europe/Berlin", phone_line: line });
        expect(res.status, what).toBe(422);
        expect(await res.text(), what).not.toMatch(/\d{5}/); // the box may log it
      }
      expect(await w.deps.repo.getConfig()).toEqual({ ...cfg, phone_line: good });
      expect(w.r2.text("control/config.json")).toBe(stored);
    });

    it("a stored one that no longer parses is null, logged without the number", async () => {
      const warn = vi.spyOn(w.deps.log, "warn");
      await put({ callers: [caller(1)], reply_contact: null });
      for (const text of ['{"callers": [{"number": "+15551234567"}]}', "+15551234567 {not json"]) {
        warn.mockClear();
        w.db.raw.prepare("UPDATE config SET phone_line = ?").run(text);
        expect(await w.deps.repo.getConfig()).toEqual({ ...cfg, phone_line: null });
        expect(warn).toHaveBeenCalledTimes(1);
        expect(JSON.stringify(warn.mock.calls)).toContain("phone_line");
        expect(JSON.stringify(warn.mock.calls)).not.toContain("555");
      }
    });
  });

  it("bad config is refused with 422 and not stored", async () => {
    for (const bad of [
      { quiet_hours: { start: "25:00", end: "06:00" }, timezone: "UTC", review_delay_s: 1 },
      { quiet_hours: { start: "20:00", end: "06:00" }, timezone: "Mars/Olympus", review_delay_s: 1 },
      { quiet_hours: { start: "20:00", end: "06:00" }, timezone: "UTC", review_delay_s: -1 },
      { quiet_hours: { start: "20:00", end: "06:00" }, timezone: "UTC", review_delay_s: 1.5 },
      [],
    ]) {
      expect((await putJson("control/config.json", bad)).status).toBe(422);
    }
    const r = await call(apiRequest("PUT", "/api/objects/control/config.json", "{not json", { contentType: "application/json" }));
    expect(r.status).toBe(422);
    expect(w.r2.objects.size).toBe(0);
  });

  it("new registers a pending message; repeating it is idempotent", async () => {
    const r = await putJson("control/child_user/r1.json", NEW);
    expect(await r.json()).toMatchObject({ applied: true, result: "registered" });
    expect(await (await putJson("control/child_user/r1.json", NEW)).json()).toMatchObject({ result: "exists" });
    const row = await w.deps.repo.getChildMessage("r1");
    expect(row).toMatchObject({ status: "pending", recorded_at: "2026-11-25T15:15:00.123Z", duration_s: 4.5 });
    expect(w.r2.objects.has("control/child_user/r1.json")).toBe(true);
  });

  it("new is validated", async () => {
    expect((await putJson("control/child_user/r1.json", { ...NEW, rec_id: "other" })).status).toBe(422);
    expect((await putJson("control/child_user/r1.json", { ...NEW, action: "withhold" })).status).toBe(422);
    expect((await putJson("control/child_user/r1.json", { ...NEW, media_key: "prints/a.png" })).status).toBe(422);
    expect((await putJson("control/child_user/r1.json", { ...NEW, media_key: "recordings/child_user/../x.wav" })).status).toBe(422);
    for (const media_key of ["recordings/allowed_callers/a.wav", "recordings/grandma/a.wav"]) {
      expect((await putJson("control/child_user/r1.json", { ...NEW, media_key })).status, media_key).toBe(422);
    }
    expect((await putJson("control/child_user/r1.json", { ...NEW, recorded_at: "2026-11-25T15:15:00" })).status).toBe(422);
    expect((await putJson("control/child_user/r1-withhold.json", { ...NEW })).status).toBe(422);
    for (const approved of ["true", 1, null]) {
      expect((await putJson("control/child_user/r1.json", { ...NEW, approved })).status, JSON.stringify(approved)).toBe(422);
    }
  });

  it("remembers a parent's approval, also when repeated, and a withhold still wins", async () => {
    const approved = async (id: string) => await w.deps.repo.getChildMessage(id);
    for (const result of ["registered", "exists"]) {
      const res = await putJson("control/child_user/r1.json", { ...NEW, approved: true });
      expect(await res.json()).toMatchObject({ result });
    }
    expect(await approved("r1")).toMatchObject({ approved: 1, status: "pending" });

    await putJson("control/child_user/r2-withhold.json", { action: "withhold", rec_id: "r2" });
    const late = await putJson("control/child_user/r2.json", { ...NEW, rec_id: "r2", approved: true });
    expect(await late.json()).toMatchObject({ result: "withheld" });
    expect((await approved("r2"))?.status).toBe("withheld");

    await putJson("control/child_user/r3.json", { ...NEW, rec_id: "r3" });
    const again = await putJson("control/child_user/r3.json", { ...NEW, rec_id: "r3", approved: true });
    expect(await again.json()).toMatchObject({ result: "exists" });
    expect(await approved("r3")).toMatchObject({ approved: 0, status: "pending" });
  });

  it("withhold works before or after new", async () => {
    await putJson("control/child_user/r1.json", NEW);
    const r = await putJson("control/child_user/r1-withhold.json", { action: "withhold", rec_id: "r1" });
    expect(await r.json()).toMatchObject({ applied: true, result: "withheld" });
    expect((await w.deps.repo.getChildMessage("r1"))?.status).toBe("withheld");

    await putJson("control/child_user/r2-withhold.json", { action: "withhold", rec_id: "r2" });
    const late = await putJson("control/child_user/r2.json", { ...NEW, rec_id: "r2" });
    expect(await late.json()).toMatchObject({ result: "withheld" });
    expect(await w.deps.repo.getChildMessage("r2")).toMatchObject({ status: "withheld", media_key: NEW.media_key });
  });

  it("a newer message supersedes an older pending one; an older one arrives superseded", async () => {
    await putJson("control/child_user/a.json", { ...NEW, rec_id: "a", recorded_at: "2026-11-25T10:00:00Z" });
    await putJson("control/child_user/b.json", { ...NEW, rec_id: "b", recorded_at: "2026-11-25T11:00:00Z" });
    expect((await w.deps.repo.getChildMessage("a"))?.status).toBe("superseded");
    expect((await w.deps.repo.getChildMessage("b"))?.status).toBe("pending");
    const r = await putJson("control/child_user/c.json", { ...NEW, rec_id: "c", recorded_at: "2026-11-25T09:00:00Z" });
    expect(await r.json()).toMatchObject({ result: "superseded" });
  });

  it("other control keys are stored but not applied", async () => {
    const r = await putJson("control/notes.json", { hello: 1 });
    expect(await r.json()).toMatchObject({ ok: true, applied: false });
  });
});

describe("caller messages", () => {
  beforeEach(async () => {
    for (const [id, t] of [
      ["RE2", "2026-11-25T12:00:00.000Z"],
      ["RE1", "2026-11-24T12:00:00.000Z"],
      ["RE3", "2026-11-25T13:00:00.000Z"],
    ] as const) {
      await w.deps.repo.insertCallerMessage(
        { id, key: `recordings/allowed_callers/x/${id}.wav`, recorded_at: t, duration_s: 10, call_sid: "CA", ...NO_CALLER },
        t,
      );
    }
  });

  it("lists all, oldest first (newest last)", async () => {
    const r = await call(apiRequest("GET", "/api/allowed_callers/messages"));
    const list = (await r.json()) as { id: string }[];
    expect(list.map((m) => m.id)).toEqual(["RE1", "RE2", "RE3"]);
    expect(list[0]).toEqual({ id: "RE1", key: "recordings/allowed_callers/x/RE1.wav", recorded_at: "2026-11-24T12:00:00.000Z", duration_s: 10, ...NO_CALLER });
  });

  it("says who left each message", async () => {
    const who = { caller_id: "a_1", caller: "+15551234567", caller_name: "Aunt Jo" };
    const row = { id: "RE4", key: "recordings/allowed_callers/x/RE4.wav", recorded_at: "2026-11-26T12:00:00.000Z", duration_s: 10, ...who };
    await w.deps.repo.insertCallerMessage({ ...row, call_sid: "CA" }, row.recorded_at);
    const r = await call(apiRequest("GET", "/api/allowed_callers/messages?since=2026-11-26T00:00:00Z"));
    expect(await r.json()).toEqual([row]);
  });

  it("filters by since (inclusive), in any ISO offset", async () => {
    const r = await call(apiRequest("GET", "/api/allowed_callers/messages?since=" + encodeURIComponent("2026-11-25T07:00:00-05:00")));
    expect(((await r.json()) as { id: string }[]).map((m) => m.id)).toEqual(["RE2", "RE3"]);
    expect((await call(apiRequest("GET", "/api/allowed_callers/messages?since=yesterday"))).status).toBe(400);
  });
});

describe("rejected calls", () => {
  const list = async (query = "") => (await call(apiRequest("GET", "/api/phone/rejected" + query))).json();
  const A = { id: "CA1", caller: "+15557778888", called_at: "2026-11-25T10:00:00.000Z" };
  const B = { id: "CA2", caller: null, called_at: "2026-11-25T11:00:00.000Z" };

  beforeEach(async () => {
    for (const r of [B, A]) await w.deps.repo.addRejectedCall(r.id, r.caller, r.called_at);
  });

  it("lists them oldest first, a hidden number as null", async () => {
    expect(await list()).toEqual([A, B]);
    expect(await list("?limit=1")).toEqual([A]);
  });

  it("filters by since (inclusive), in any ISO offset", async () => {
    expect(await list("?since=" + encodeURIComponent("2026-11-25T06:00:00-05:00"))).toEqual([B]);
    expect(await list("?since=2026-11-25T11:00:00.001Z")).toEqual([]);
    expect((await call(apiRequest("GET", "/api/phone/rejected?since=yesterday"))).status).toBe(400);
  });
});

describe("old names from a box that has not upgraded", () => {
  const at = "2026-11-25T12:00:00.000Z";

  const listed = async (path: string) => (await call(apiRequest("GET", path))).json();
  const WHO = { caller_id: "a_1", caller: "+15551234567", caller_name: "Aunt Jo" };
  const store = async (id: string, key: string, text: string) => {
    await w.r2.put(key, text, { httpMetadata: { contentType: "audio/wav" } });
    await w.deps.repo.insertCallerMessage({ id, key, recorded_at: at, duration_s: 10, call_sid: "CA", ...WHO }, at);
  };

  it("a new caller message is listed on the old path with an old key that downloads", async () => {
    await store("RE1", "recordings/allowed_callers/x/RE1.wav", "new bytes");
    const row = { id: "RE1", recorded_at: at, duration_s: 10, ...WHO };
    expect(await listed("/api/grandma/messages")).toEqual([{ ...row, key: "recordings/grandma/x/RE1.wav" }]);
    expect(await listed("/api/allowed_callers/messages")).toEqual([
      { ...row, key: "recordings/allowed_callers/x/RE1.wav" },
    ]);
    const got = await call(apiRequest("GET", "/api/objects/recordings/grandma/x/RE1.wav"));
    expect(got.status).toBe(200);
    expect(got.headers.get("content-type")).toBe("audio/wav");
    expect(await got.text()).toBe("new bytes");
    const head = await call(apiRequest("HEAD", "/api/objects/recordings/grandma/x/RE1.wav"));
    expect([head.status, head.headers.get("content-length")]).toEqual([200, "9"]);
  });

  it("a caller message really stored under the old prefix is still served", async () => {
    await store("RE0", "recordings/grandma/x/RE0.wav", "old bytes");
    await w.r2.put("recordings/allowed_callers/x/RE0.wav", "other bytes");
    for (const path of ["/api/grandma/messages", "/api/allowed_callers/messages"]) {
      expect(await listed(path), path).toMatchObject([{ key: "recordings/grandma/x/RE0.wav" }]);
    }
    const got = await call(apiRequest("GET", "/api/objects/recordings/grandma/x/RE0.wav"));
    expect(await got.text()).toBe("old bytes");
  });

  it("an old caller key missing in both places is 404, and writing one is refused", async () => {
    const path = "/api/objects/recordings/grandma/x/RE9.wav";
    expect((await call(apiRequest("GET", path))).status).toBe(404);
    expect((await call(apiRequest("PUT", path, "x"))).status).toBe(400);
  });
});

describe("speech-to-text", () => {
  const post = (body: BodyInit) => call(apiRequest("POST", "/api/transcribe", body, { contentType: "audio/wav" }));

  it("answers with the words and stores nothing", async () => {
    const put = vi.spyOn(w.r2, "put");
    const r = await post("RIFFclip");
    expect(r.status).toBe(200);
    expect(await r.json()).toEqual({ text: "I'm happy." });
    expect(w.clips.map((c) => new TextDecoder().decode(c))).toEqual(["RIFFclip"]);
    expect(put).not.toHaveBeenCalled();
  });

  it("refuses an empty or oversized clip without running the model", async () => {
    expect((await post("")).status).toBe(400);
    expect((await post(new Uint8Array(MAX_CLIP_BYTES + 1))).status).toBe(413);
    expect(w.clips).toEqual([]);
  });

  it("answers 500 when the model fails, and 405 to a GET-only method", async () => {
    w.deps.transcribe = async () => {
      throw new Error("out of capacity");
    };
    expect((await post("RIFFclip")).status).toBe(500);
    expect((await call(apiRequest("PUT", "/api/transcribe", "x"))).status).toBe(405);
  });
});
