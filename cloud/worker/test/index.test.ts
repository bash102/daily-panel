import { describe, expect, it } from "vitest";
import worker, { depsFromEnv } from "../src/index";
import { FakeD1, FakeR2 } from "./fakes";

function env(extra: Record<string, unknown> = {}) {
  return {
    ARCHIVE: new FakeR2(),
    DB: new FakeD1(),
    TWILIO_ACCOUNT_SID: "AC" + "0".repeat(32),
    TWILIO_AUTH_TOKEN: "tok",
    TWILIO_FROM_NUMBER: "+15550001111",
    REPLY_CONTACT_NUMBER: "+15550002222",
    PARENT_NUMBER: "+15550003333",
    CALLER_PIN: "1234",
    BOX_TOKEN: "box",
    MEDIA_SIGNING_KEY: "media",
    PUBLIC_BASE_URL: "https://box.example.test",
    ...extra,
  } as never;
}

describe("worker entry", () => {
  it("maps env to deps", () => {
    const d = depsFromEnv(env({ GLOBAL_PIN_FAILURE_LIMIT: "5" }));
    expect(depsFromEnv(env({ PUBLIC_BASE_URL: "https://box.example.test/" })).settings.publicBaseUrl).toBe("https://box.example.test");
    expect(d.settings.voice).toBe("Polly.Joanna");
    expect(d.pin.opts.globalLimit).toBe(5);
    expect(d.pin.isExempt("+15550002222")).toBe(true);
    expect(depsFromEnv(env({ GLOBAL_PIN_FAILURE_LIMIT: "0" })).pin.opts.globalLimit).toBe(0);
    expect(depsFromEnv(env({ GLOBAL_PIN_FAILURE_LIMIT: "" })).pin.opts.globalLimit).toBe(10);
    expect(depsFromEnv(env({ GLOBAL_PIN_FAILURE_LIMIT: "x" })).pin.opts.globalLimit).toBe(10);
    expect(depsFromEnv(env({ TWILIO_VOICE: "alice" })).settings.voice).toBe("alice");
  });

  it("sends the clip to Whisper with the speech filter on", async () => {
    const wav = Uint8Array.from({ length: 20_000 }, (_, i) => i % 256);
    const runs: [string, Record<string, unknown>][] = [];
    let reply: unknown = { text: " Mad. " };
    const AI = { run: async (m: string, i: Record<string, unknown>) => (runs.push([m, i]), reply) };
    const d = depsFromEnv(env({ AI }));
    expect(await d.transcribe(wav)).toBe("Mad.");
    const [model, input] = runs[0]!;
    expect(model).toBe("@cf/openai/whisper-large-v3-turbo");
    expect(input).toMatchObject({ language: "en", vad_filter: true });
    expect(Uint8Array.from(atob(input.audio as string), (c) => c.charCodeAt(0))).toEqual(wav);
    reply = {};
    await expect(d.transcribe(wav)).rejects.toThrow("no text");
  });

  it("REQUIRE_PIN is on only when exactly \"true\"", () => {
    expect(depsFromEnv(env({ REQUIRE_PIN: "true" })).settings.requirePin).toBe(true);
    for (const off of ["1", "false", "TRUE", "", undefined]) {
      expect(depsFromEnv(env({ REQUIRE_PIN: off })).settings.requirePin, String(off)).toBe(false);
    }
  });

  it("old secret names still work, and a non-empty new one wins", () => {
    const old = { GRANDMA_NUMBER: "+15550004444", GRANDMA_PIN: "5678" };
    for (const unset of [undefined, ""]) {
      const d = depsFromEnv(env({ ...old, REPLY_CONTACT_NUMBER: unset, CALLER_PIN: unset }));
      expect(d.settings).toMatchObject({ replyContactNumber: "+15550004444", callerPin: "5678" });
      expect(d.pin.isExempt("+15550004444")).toBe(true);
    }
    expect(depsFromEnv(env(old)).settings).toMatchObject({ replyContactNumber: "+15550002222", callerPin: "1234" });
  });

  it("serves the API and 404s elsewhere", async () => {
    const e = env();
    const ok = await worker.fetch(new Request("https://box.example.test/api/health", { headers: { authorization: "Bearer box" } }), e);
    expect(ok.status).toBe(200);
    expect((await worker.fetch(new Request("https://box.example.test/"), e)).status).toBe(404);
  });

  it("runs the cron through waitUntil", async () => {
    const waits: Promise<unknown>[] = [];
    await worker.scheduled({} as never, env(), { waitUntil: (p: Promise<unknown>) => waits.push(p) } as never);
    expect(waits).toHaveLength(1);
    await Promise.all(waits);
  });
});
