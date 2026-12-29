import { createHash } from "node:crypto";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { handleRequest } from "../src/app";
import { isMessageWav, MAX_WAV_BYTES, MAX_WEB_PER_DAY } from "../src/family";
import type { Caller } from "../src/phoneLine";
import { DEFAULT_CONFIG } from "../src/time";
import { makeWorld, type World } from "./fakes";
import { apiRequest, CALL, twilioPost } from "./helpers";

const NANA_SECRET = "n".repeat(43);
const BO_SECRET = "b".repeat(43);
const linkOf = (secret: string) => createHash("sha256").update(secret).digest("hex");
const NANA: Caller = { id: "nana", name: "Nana", number: "", link: linkOf(NANA_SECRET) };
const BO: Caller = { id: "bo", name: "Uncle Bo", number: "+15550005555", link: linkOf(BO_SECRET) };
const CHILD_KEY = "recordings/child_user/2026/11/25/a.wav";

let w: World;
let n = 0;

/** A web message's id; another one each time. */
const newId = () => `web_${(++n).toString(16).padStart(32, "0")}`;

function wav(audioBytes = 32000): Buffer {
  const b = Buffer.alloc(44 + audioBytes);
  b.write("RIFF", 0);
  b.writeUInt32LE(36 + audioBytes, 4);
  b.write("WAVEfmt ", 8);
  b.writeUInt32LE(16, 16);
  b.writeUInt16LE(1, 20);
  b.writeUInt16LE(1, 22);
  b.writeUInt32LE(16000, 24);
  b.writeUInt32LE(32000, 28);
  b.writeUInt16LE(2, 32);
  b.writeUInt16LE(16, 34);
  b.write("data", 36);
  b.writeUInt32LE(audioBytes, 40);
  return b;
}

const saveLine = (callers: Caller[], reply_contact: string | null = "nana") =>
  w.deps.repo.setConfig({ ...DEFAULT_CONFIG, child_name: "Ada", phone_line: { callers, reply_contact } }, "2026-11-25T00:00:00.000Z");

const get = (path: string, token: string | null = NANA_SECRET) => handleRequest(w.deps, apiRequest("GET", path, undefined, { token }));
const put = (id: string, body: Uint8Array = wav(), token: string | null = NANA_SECRET) =>
  handleRequest(w.deps, apiRequest("PUT", `/family/messages/${id}`, new Uint8Array(body), { token, contentType: "audio/wav" }));
const report = (body: string, token: string | null = NANA_SECRET) => handleRequest(w.deps, apiRequest("POST", "/family/log", body, { token }));
const rows = () => w.deps.repo.callerMessagesSince(null, 200);

async function publishChildMessage() {
  const at = "2026-11-25T14:00:00.000Z";
  await w.deps.repo.registerChildMessage({ rec_id: "m1", media_key: CHILD_KEY, recorded_at: at, duration_s: 5 }, at);
  await w.deps.repo.markChildPublished("m1", "2026-11-25T14:30:00.000Z");
}

beforeEach(async () => {
  w = makeWorld();
  await saveLine([NANA, BO]);
});

describe("a report from the page", () => {
  it("goes to the log with the caller's id, and never their link", async () => {
    const log = vi.spyOn(console, "log").mockImplementation(() => {});
    expect((await report('{"result":"silent"}')).status).toBe(200);
    expect((await report("x".repeat(2001))).status).toBe(413);
    expect((await get("/family/log")).status).toBe(405);
    expect(log.mock.calls).toEqual([[{ message_page: "nana", browser: null, report: '{"result":"silent"}' }]]);
    log.mockRestore();
  });
});

describe("the link", () => {
  const everyRoute = async (token: string | null) => [
    await get("/family/me", token),
    await get("/family/child-message", token),
    await put(newId(), wav(), token),
    await report("{}", token),
  ];
  const expectRefused = async (token: string | null) => {
    for (const r of await everyRoute(token)) {
      expect(r.status).toBe(401);
      expect(r.headers.get("cache-control")).toBe("no-store");
      expect(await r.json()).toEqual({ error: "link" });
    }
    expect(w.r2.objects.size).toBe(0);
    expect(await rows()).toEqual([]);
  };

  it("is needed on every route", async () => {
    await expectRefused(null);
    await expectRefused("x".repeat(43));
    await expectRefused(NANA.link!);
  });

  it("stops working when the caller is removed or the link is turned off", async () => {
    await saveLine([BO], null);
    await expectRefused(NANA_SECRET);
    await saveLine([{ ...NANA, link: null }, BO]);
    await expectRefused(NANA_SECRET);
    expect((await get("/family/me", BO_SECRET)).status).toBe(200);
  });

  it("opens nothing without a saved list", async () => {
    w = makeWorld();
    await expectRefused(NANA_SECRET);
  });

  it("a list that cannot be read is a 500, not a dead link", async () => {
    w.db.raw.exec("UPDATE config SET phone_line = '{broken'");
    const r = await get("/family/me");
    expect(r.status).toBe(500);
    expect(r.headers.get("cache-control")).toBe("no-store");
  });

  it("without a link, a list that cannot be read is still a 401", async () => {
    w.db.raw.exec("UPDATE config SET phone_line = '{broken'");
    for (const token of [null, "short", "n".repeat(44), "+".repeat(43)]) await expectRefused(token);
  });
});

describe("GET /family/me", () => {
  const me = async (token = NANA_SECRET) => {
    const r = await get("/family/me", token);
    expect(r.status).toBe(200);
    expect(r.headers.get("cache-control")).toBe("no-store");
    return r.json();
  };

  it("tells the reply contact when the child's latest message was recorded", async () => {
    const before = { name: "Nana", child: "Ada", can_send: true, can_listen: true, child_message_at: null };
    expect(await me()).toEqual(before);
    await publishChildMessage();
    expect(await me()).toEqual({ ...before, child_message_at: "2026-11-25T14:00:00.000Z" });
  });

  it("tells anyone else nothing about the child's messages", async () => {
    await publishChildMessage();
    expect(await me(BO_SECRET)).toEqual({ name: "Uncle Bo", child: "Ada", can_send: true, can_listen: false, child_message_at: null });
  });

  it("can_send is false at the day's limit", async () => {
    await saveLine([{ ...NANA, per_day: 1 }]);
    await put(newId());
    expect(await me()).toMatchObject({ can_send: false });
  });
});

describe("PUT /family/messages/<id>", () => {
  it("stores the audio and who left it", async () => {
    w.clock.set("2026-11-26T03:00:00.000Z");
    const id = newId();
    const body = wav(48000);
    const r = await put(id, body);
    expect(r.status).toBe(201);
    expect(r.headers.get("cache-control")).toBe("no-store");
    expect(await r.json()).toEqual({ ok: true });
    const key = `recordings/allowed_callers/2026/11/25/${id}.wav`;
    expect(await rows()).toEqual([
      {
        id,
        key,
        recorded_at: "2026-11-26T03:00:00.000Z",
        duration_s: 1.5,
        call_sid: null,
        created_at: "2026-11-26T03:00:00.000Z",
        caller_id: "nana",
        caller: null,
        caller_name: "Nana",
      },
    ]);
    expect(w.r2.objects.get(key)?.contentType).toBe("audio/wav");
    expect(Buffer.from(w.r2.objects.get(key)!.data).equals(body)).toBe(true);
  });

  it("saves the number of a caller who has one", async () => {
    await put(newId(), wav(), BO_SECRET);
    expect(await rows()).toMatchObject([{ caller_id: "bo", caller: "+15550005555", caller_name: "Uncle Bo" }]);
  });

  it("the same id again changes nothing, even at the limit", async () => {
    await saveLine([{ ...NANA, per_day: 1 }]);
    const id = newId();
    await put(id);
    const [saved, objects] = [await rows(), new Map(w.r2.objects)];
    w.clock.advance(60_000);
    const r = await put(id, wav(64000));
    expect(r.status).toBe(200);
    expect(await r.json()).toEqual({ ok: true });
    expect(await rows()).toEqual(saved);
    expect(w.r2.objects).toEqual(objects);
  });

  it("another caller's id is refused", async () => {
    const id = newId();
    await put(id);
    const [saved, objects] = [await rows(), new Map(w.r2.objects)];
    expect((await put(id, wav(64000), BO_SECRET)).status).toBe(409);
    expect(await rows()).toEqual(saved);
    expect(w.r2.objects).toEqual(objects);
  });

  it("refuses a bad id", async () => {
    for (const id of ["", "web_", "a".repeat(32), `web_${"a".repeat(31)}`, `web_${"a".repeat(33)}`, `web_${"A".repeat(32)}`, `web_${"a".repeat(32)}/x`, `web_${"a".repeat(32)}%0A`]) {
      expect((await put(id)).status, id).toBe(400);
    }
    expect(w.r2.objects.size).toBe(0);
  });

  it("refuses anything but a whole WAV of the right kind", async () => {
    const ok = wav();
    expect(isMessageWav(new Uint8Array(ok).buffer)).toBe(true);
    const bad: Uint8Array[] = [0, 4, 8, 12, 16, 20, 22, 24, 28, 32, 34, 36, 40].map((at) => {
      const b = Buffer.from(ok);
      b[at]! ^= 1;
      return b;
    });
    bad.push(Buffer.alloc(0), ok.subarray(0, 43), ok.subarray(0, 20000), Buffer.concat([ok, Buffer.alloc(2)]), wav(0), wav(31999));
    for (const [i, body] of bad.entries()) expect((await put(newId(), body)).status, `bad WAV ${i}`).toBe(400);
    expect(w.r2.objects.size).toBe(0);
    expect(await rows()).toEqual([]);
  });

  it("takes 120 seconds and not a sample more", async () => {
    expect(MAX_WAV_BYTES).toBe(3_840_044);
    expect((await put(newId(), wav(MAX_WAV_BYTES - 44 + 2))).status).toBe(413);
    expect(w.r2.objects.size).toBe(0);
    expect((await put(newId(), wav(MAX_WAV_BYTES - 44))).status).toBe(201);
    expect((await rows())[0]!.duration_s).toBe(120);
  });

  it("writes the audio before the row, and no row when the audio fails", async () => {
    const insert = vi.spyOn(w.deps.repo, "insertCallerMessage").mockRejectedValueOnce(new Error("D1 down"));
    expect((await put(newId())).status).toBe(500);
    expect(w.r2.objects.size).toBe(1);
    insert.mockClear();
    vi.spyOn(w.r2, "put").mockRejectedValueOnce(new Error("R2 down"));
    const r = await put(newId());
    expect(r.status).toBe(500);
    expect(r.headers.get("cache-control")).toBe("no-store");
    expect(insert).not.toHaveBeenCalled();
    expect(await rows()).toEqual([]);
  });

  it("calls and web messages share per_day", async () => {
    await saveLine([NANA, { ...BO, per_day: 3 }]);
    const callIn = async () => {
      const r = await handleRequest(w.deps, await twilioPost("/twilio/voice", { ...CALL, From: BO.number }));
      return r.text();
    };
    for (const c of ["1", "2"]) {
      await callIn();
      await w.deps.repo.setReview("RE" + c.repeat(32), CALL.CallSid, "keep", w.clock.now().toISOString());
      await handleRequest(
        w.deps,
        await twilioPost("/twilio/recording-status", {
          ...CALL,
          From: BO.number,
          RecordingSid: "RE" + c.repeat(32),
          RecordingUrl: "https://api.twilio.com/x",
          RecordingStatus: "completed",
          RecordingDuration: "4",
        }),
      );
    }
    expect(await rows()).toHaveLength(2);
    expect(await callIn()).toContain("<Record");
    expect((await put(newId(), wav(), BO_SECRET)).status).toBe(201);
    expect(await callIn()).not.toContain("<Record");
    const r = await put(newId(), wav(), BO_SECRET);
    expect(r.status).toBe(429);
    expect(await r.json()).toEqual({ error: "limit" });
    expect(await rows()).toHaveLength(3);
    expect((await put(newId())).status).toBe(201);
  });

  it("checks again once an upload has arrived", async () => {
    await saveLine([{ ...NANA, per_day: 1 }]);
    const slowPut = (id: string) => {
      let arrive!: () => void;
      const body = new Promise<ArrayBuffer>((done) => (arrive = () => done(new Uint8Array(wav()).buffer)));
      const req = apiRequest("PUT", `/family/messages/${id}`, new Uint8Array(wav()), { token: NANA_SECRET });
      const reading = new Promise<void>((started) => {
        vi.spyOn(req, "arrayBuffer").mockImplementation(() => (started(), body));
      });
      return { answer: handleRequest(w.deps, req), reading, arrive };
    };
    const [id, other] = [newId(), newId()];
    const [first, sameAgain, second] = [slowPut(id), slowPut(id), slowPut(other)];
    await Promise.all([first.reading, sameAgain.reading, second.reading]);
    first.arrive();
    expect((await first.answer).status).toBe(201);
    second.arrive();
    const late = await second.answer;
    expect(late.status).toBe(429);
    expect(await late.json()).toEqual({ error: "limit" });
    sameAgain.arrive();
    expect((await sameAgain.answer).status).toBe(200);
    expect(await rows()).toMatchObject([{ id }]);
    expect(w.r2.objects.size).toBe(1);
  });

  it("without per_day, takes 20 a day until midnight in the box's time zone; calls go on", async () => {
    w.clock.set("2026-11-26T04:59:00.000Z");
    for (let i = 0; i < MAX_WEB_PER_DAY; i++) expect((await put(newId(), wav(), BO_SECRET)).status).toBe(201);
    expect(await rows()).toHaveLength(20);
    expect((await put(newId(), wav(), BO_SECRET)).status).toBe(429);
    const xml = await handleRequest(w.deps, await twilioPost("/twilio/voice", { ...CALL, From: BO.number }));
    expect(await xml.text()).toContain("<Record");
    w.clock.set("2026-11-26T05:00:01.000Z");
    expect((await put(newId(), wav(), BO_SECRET)).status).toBe(201);
  });
});

describe("GET /family/child-message", () => {
  it("plays the latest published message to the reply contact only", async () => {
    await publishChildMessage();
    await w.r2.put(CHILD_KEY, new Uint8Array([1, 2, 3]));
    const r = await get("/family/child-message");
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toBe("audio/wav");
    expect(r.headers.get("cache-control")).toBe("no-store");
    expect(new Uint8Array(await r.arrayBuffer())).toEqual(new Uint8Array([1, 2, 3]));
    expect((await get("/family/child-message", BO_SECRET)).status).toBe(403);
  });

  it("is 404 when there is none", async () => {
    expect((await get("/family/child-message")).status).toBe(404);
    await publishChildMessage();
    expect((await get("/family/child-message")).status).toBe(404);
  });
});

it("other paths are 404 and other methods 405", async () => {
  expect((await get("/family/other")).status).toBe(404);
  expect((await get(`/family/messages/${newId()}`)).status).toBe(405);
  for (const path of ["/family/me", "/family/child-message"]) {
    expect((await handleRequest(w.deps, apiRequest("POST", path, "", { token: NANA_SECRET }))).status, path).toBe(405);
  }
});
