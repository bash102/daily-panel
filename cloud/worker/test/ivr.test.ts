import { beforeEach, describe, expect, it, vi } from "vitest";
import { handleRequest } from "../src/app";
import { runCron } from "../src/cron";
import { parseNumberList } from "../src/deps";
import { MAX_INGEST_ATTEMPTS } from "../src/ivr";
import { verifyMediaToken } from "../src/mediaToken";
import type { Caller } from "../src/phoneLine";
import type { IngestStatus } from "../src/repo";
import { DEFAULT_CONFIG } from "../src/time";
import { makeWorld, TEST_SETTINGS, type World } from "./fakes";
import { CALL, SID, twilioPost } from "./helpers";

let w: World;
const send = async (path: string, params: Record<string, string>, opts = {}) =>
  handleRequest(w.deps, await twilioPost(path, params, opts));
const text = async (path: string, params: Record<string, string>) => (await send(path, params)).text();

async function login(from = CALL.From, callSid = CALL.CallSid): Promise<string> {
  return text("/twilio/pin", { ...CALL, From: from, CallSid: callSid, Digits: TEST_SETTINGS.callerPin });
}

const GRANDMA: Caller = { id: "gran", name: "Grandma-La", number: CALL.From };
const AVA: Caller = { id: "ava", name: "Ava's mom", number: "+15550005555" };
const AVA_CALL = { ...CALL, From: AVA.number };
const HANGUP = '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>';

/** What the box sends when a parent saves the caller list. */
async function saveLine(callers: Caller[], reply_contact: string | null = "gran", child_name = "the child") {
  await w.deps.repo.setConfig(
    { ...DEFAULT_CONFIG, child_name, phone_line: { callers, reply_contact } },
    "2026-11-25T00:00:00.000Z",
  );
}

/** Grandma-La plus these numbers, so that they reach the PIN prompt. */
const listNumbers = (...numbers: string[]) =>
  saveLine([GRANDMA, ...numbers.map((number, i) => ({ id: `c${i}`, name: `Caller ${i}`, number }))]);

const breakConfig = (world: World) => {
  world.deps.repo.getConfig = async () => {
    throw new Error("D1 down");
  };
};

beforeEach(() => {
  w = makeWorld();
});

describe("signature enforcement", () => {
  it("rejects unsigned or badly signed Twilio requests", async () => {
    const r = await send("/twilio/voice", CALL, { badSig: true });
    expect(r.status).toBe(403);
    const unsigned = new Request("https://box.example.test/twilio/voice", {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams(CALL).toString(),
    });
    expect((await handleRequest(w.deps, unsigned)).status).toBe(403);
  });
  it("rejects a request signed with another account's token", async () => {
    expect((await send("/twilio/pin", { ...CALL, Digits: "4321" }, { token: "nope" })).status).toBe(403);
    expect(await w.deps.repo.authedCall(CALL.CallSid, "")).toBeNull();
  });
  it("404s unknown twilio paths and refuses GET", async () => {
    expect((await send("/twilio/nope", CALL)).status).toBe(404);
    const g = await handleRequest(w.deps, new Request("https://box.example.test/twilio/voice"));
    expect(g.status).toBe(405);
  });
});

describe("call flow with the PIN on", () => {
  beforeEach(() => {
    w = makeWorld(undefined, { requirePin: true });
  });

  it("greets with a 4-digit PIN gather", async () => {
    const r = await send("/twilio/voice", CALL);
    expect(r.headers.get("content-type")).toContain("text/xml");
    const xml = await r.text();
    expect(xml).toContain('<Gather input="dtmf" numDigits="4"');
    expect(xml).toContain('action="/twilio/pin"');
    expect(xml).toContain('voice="Polly.Joanna"');
    expect(xml).toContain("four digit code");
  });

  it("right PIN opens the menu", async () => {
    const xml = await login();
    expect(xml).toContain('numDigits="1"');
    expect(xml).toContain('action="/twilio/menu"');
    expect(xml).toContain("press 1");
    expect(await w.deps.repo.authedCall(CALL.CallSid, "")).not.toBeNull();
  });

  it("wrong PIN asks again", async () => {
    const xml = await text("/twilio/pin", { ...CALL, Digits: "0000" });
    expect(xml).toContain("didn't work. Please try again");
    expect(xml.indexOf('numDigits="4"')).toBeLessThan(xml.indexOf("<Hangup/>")); // hang up only if no input
  });

  it("an empty PIN entry re-prompts without counting", async () => {
    await text("/twilio/pin", { ...CALL, Digits: "" });
    expect(await w.deps.repo.getCallerLock(CALL.From)).toBeNull();
  });

  it("menu needs an authenticated call", async () => {
    const xml = await text("/twilio/menu", { ...CALL, Digits: "1" });
    expect(xml).toBe('<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>');
  });

  it("press 1 with no published message says so", async () => {
    await login();
    const xml = await text("/twilio/menu", { ...CALL, Digits: "1" });
    expect(xml).toContain("no message from the child yet");
    expect(xml).not.toContain("<Play>");
  });

  it("press 1 plays the latest published message through a signed short-lived URL", async () => {
    const now = "2026-11-25T14:00:00.000Z";
    await w.deps.repo.registerChildMessage({ rec_id: "old", media_key: "recordings/child_user/2026/11/24/a.wav", recorded_at: "2026-11-24T14:00:00.000Z", duration_s: 3 }, now);
    await w.deps.repo.markChildPublished("old", now);
    await w.deps.repo.registerChildMessage({ rec_id: "new", media_key: "recordings/child_user/2026/11/25/b.wav", recorded_at: "2026-11-25T13:00:00.000Z", duration_s: 3 }, now);
    await w.deps.repo.markChildPublished("new", now);
    await w.r2.put("recordings/child_user/2026/11/25/b.wav", new Uint8Array([1, 2, 3]), { httpMetadata: { contentType: "audio/wav" } });
    await login();
    const xml = await text("/twilio/menu", { ...CALL, Digits: "1" });
    const m = /<Play>https:\/\/box\.example\.test\/media\/([^<]+)<\/Play>/.exec(xml);
    expect(m).not.toBeNull();
    const token = m![1]!;
    expect(await verifyMediaToken(token, TEST_SETTINGS.mediaSigningKey, w.clock.now().getTime())).toBe(
      "recordings/child_user/2026/11/25/b.wav",
    );
    expect(xml).toContain('<Redirect method="POST">/twilio/menu</Redirect>');

    const media = await handleRequest(w.deps, new Request(`https://box.example.test/media/${token}`));
    expect(media.status).toBe(200);
    expect(media.headers.get("content-type")).toBe("audio/wav");
    expect(new Uint8Array(await media.arrayBuffer())).toEqual(new Uint8Array([1, 2, 3]));

    // Withholding the newest falls back to the previous published one.
    await w.deps.repo.withholdChildMessage("new", now);
    const xml2 = await text("/twilio/menu", { ...CALL, Digits: "1" });
    const t2 = /\/media\/([^<]+)<\/Play>/.exec(xml2)![1]!;
    expect(await verifyMediaToken(t2, TEST_SETTINGS.mediaSigningKey, w.clock.now().getTime())).toBe(
      "recordings/child_user/2026/11/24/a.wav",
    );

    // Tokens expire and cannot be forged.
    w.clock.advance(11 * 60_000);
    expect((await handleRequest(w.deps, new Request(`https://box.example.test/media/${token}`))).status).toBe(403);
    expect((await handleRequest(w.deps, new Request(`https://box.example.test/media/abc.def`))).status).toBe(403);
  });

  it("press 2 records up to 120 s with a status callback", async () => {
    await login();
    const xml = await text("/twilio/menu", { ...CALL, Digits: "2" });
    expect(xml).toContain('maxLength="120"');
    expect(xml).toContain('finishOnKey="#"');
    expect(xml).toContain('recordingStatusCallback="https://box.example.test/twilio/recording-status"');
    expect(xml).toContain('action="/twilio/recorded"');
  });

  it("an unknown key or silence repeats the menu once, then says goodbye", async () => {
    await login();
    expect(await text("/twilio/menu", { ...CALL, Digits: "7" })).toContain("didn't get that");
    const first = await text("/twilio/menu", { ...CALL });
    expect(first).toContain("/twilio/menu?again=1");
    const again = await handleRequest(
      w.deps,
      await twilioPost("/twilio/menu?again=1", { ...CALL }),
    );
    const xml = await again.text();
    expect(xml).toContain("Goodbye");
    expect(xml).toContain("<Hangup/>");
  });

  it("after recording asks what to do with it, unless nothing was recorded", async () => {
    await login();
    const xml = await text("/twilio/recorded", { ...CALL, RecordingDuration: "12", RecordingSid: SID });
    expect(xml).toContain("To listen to your message, press 1.");
    const empty = await text("/twilio/recorded", { ...CALL, RecordingDuration: "0", RecordingSid: SID });
    expect(empty).toContain("didn't hear anything");
  });
});

describe("the child's name", () => {
  beforeEach(() => {
    w = makeWorld(undefined, { requirePin: true });
  });

  /** Everything a caller can hear, in order. */
  async function spoken(): Promise<string[]> {
    const xml = [
      await text("/twilio/voice", CALL),
      await login(),
      await text("/twilio/menu", { ...CALL, Digits: "1" }),
    ];
    const now = "2026-11-25T14:00:00.000Z";
    await w.deps.repo.registerChildMessage({ rec_id: "m", media_key: "recordings/child_user/2026/11/25/b.wav", recorded_at: now, duration_s: 3 }, now);
    await w.deps.repo.markChildPublished("m", now);
    xml.push(
      await text("/twilio/menu", { ...CALL, Digits: "1" }),
      await text("/twilio/menu", { ...CALL, Digits: "2" }),
      await text("/twilio/recorded", { ...CALL, RecordingDuration: "4" }),
    );
    return xml.flatMap((x) => [...x.matchAll(/<Say[^>]*>([^<]*)<\/Say>/g)].map((m) => m[1]!));
  }
  const lines = (name: string) => [
    `Hello! This is ${name}'s phone line. Please enter your four digit code.`,
    `To hear ${name}'s message, press 1. To record a message for ${name}, press 2.`,
    `There's no message from ${name} yet. Please check back soon!`,
    `Here's ${name}!`,
    `After the beep, say your message for ${name}. Press the pound key when you're done.`,
    "Thank you! Your message is saved. Goodbye!",
  ];

  it("uses the default name until the box sends another one", async () => {
    expect(await spoken()).toEqual(expect.arrayContaining(lines("the child")));
  });

  it("comes from the config and is escaped", async () => {
    await w.deps.repo.setConfig({ ...DEFAULT_CONFIG, child_name: "Ada <&>" }, "2026-11-25T00:00:00.000Z");
    const said = await spoken();
    expect(said).toEqual(expect.arrayContaining(lines("Ada &lt;&amp;&gt;")));
    expect(said.join()).not.toContain("the child");
  });
});

describe("parent numbers", () => {
  const P1 = "+15550003333";
  const P2 = "+15550004444";
  const lockOut = async (world: World) => {
    for (const d of ["1111", "2222", "3333"]) await handleRequest(world.deps, await twilioPost("/twilio/pin", { ...CALL, Digits: d }));
  };

  it("parses PARENT_NUMBER as a comma-separated list", () => {
    expect(parseNumberList(" +15550003333, +15550004444 ,,")).toEqual([P1, P2]);
    expect(parseNumberList("+15550003333")).toEqual([P1]);
    expect(parseNumberList("")).toEqual([]);
  });

  it("texts every parent on a lockout", async () => {
    const two = makeWorld(undefined, { requirePin: true, parentNumbers: [P1, P2] });
    await lockOut(two);
    expect(two.twilio.sms.map((s) => s.to)).toEqual([P1, P2]);
  });

  it("still texts the other parent when one send fails", async () => {
    const two = makeWorld(undefined, { requirePin: true, parentNumbers: [P1, P2] });
    const real = two.twilio.sendSms.bind(two.twilio);
    two.twilio.sendSms = async (to, body) => {
      if (to === P1) throw new Error("bad number");
      return real(to, body);
    };
    await lockOut(two);
    expect(two.twilio.sms.map((s) => s.to)).toEqual([P2]);
  });
});

describe("PIN lockout", () => {
  const tenNumbers = Array.from({ length: 10 }, (_, i) => `+1555000${1000 + i}`);

  beforeEach(() => {
    w = makeWorld(undefined, { requirePin: true });
  });

  it("3 wrong tries hang up, lock the caller for an hour and text the parent once", async () => {
    await listNumbers("+15559998888");
    expect(await text("/twilio/pin", { ...CALL, Digits: "1111" })).toContain("try again");
    expect(await text("/twilio/pin", { ...CALL, Digits: "2222" })).toContain("try again");
    const third = await text("/twilio/pin", { ...CALL, Digits: "3333" });
    expect(third).toContain("<Hangup/>");
    expect(w.twilio.sms).toHaveLength(1);
    expect(w.twilio.sms[0]!.to).toBe(TEST_SETTINGS.parentNumbers[0]);
    expect(w.twilio.sms[0]!.body).toContain("locked out for 1 hour");

    // Locked: even the right PIN is refused, the greeting hangs up, no more texts.
    expect(await login()).toContain("<Hangup/>");
    const voice = await text("/twilio/voice", CALL);
    expect(voice).toContain("<Hangup/>");
    expect(voice).not.toContain("<Gather");
    expect(w.twilio.sms).toHaveLength(1);

    // Other callers are unaffected.
    expect(await login("+15559998888", "CA" + "2".repeat(32))).toContain("<Record");

    // After an hour the caller may try again.
    w.clock.advance(3600_000 + 1000);
    expect(await login()).toContain("press 1");
  });

  it("a right PIN resets the count", async () => {
    await text("/twilio/pin", { ...CALL, Digits: "1111" });
    await text("/twilio/pin", { ...CALL, Digits: "2222" });
    await login();
    expect(await text("/twilio/pin", { ...CALL, Digits: "1111" })).toContain("try again");
    expect(w.twilio.sms).toHaveLength(0);
  });

  it("wrong tries older than an hour do not count", async () => {
    await text("/twilio/pin", { ...CALL, Digits: "1111" });
    await text("/twilio/pin", { ...CALL, Digits: "2222" });
    w.clock.advance(2 * 3600_000);
    expect(await text("/twilio/pin", { ...CALL, Digits: "3333" })).toContain("try again");
  });

  it("the line-wide limit locks every other caller and texts once", async () => {
    await listNumbers(...tenNumbers, "+15550008888");
    // 10 wrong PINs from 10 different numbers (2 each from 5 numbers would be the same).
    for (let i = 0; i < 9; i++) {
      await text("/twilio/pin", { ...CALL, From: tenNumbers[i]!, Digits: "0000" });
    }
    expect(w.twilio.sms).toHaveLength(0);
    const last = await text("/twilio/pin", { ...CALL, From: tenNumbers[9]!, Digits: "0000" });
    expect(last).toContain("<Hangup/>");
    expect(w.twilio.sms).toHaveLength(1);
    expect(w.twilio.sms[0]!.body).toContain("line is locked");
    // Another number is refused while the line is locked ...
    const other = { ...CALL, From: "+15550008888", CallSid: "CA" + "8".repeat(32) };
    expect(await text("/twilio/voice", other)).not.toContain("<Gather");
    expect(await login(other.From, other.CallSid)).toContain("<Hangup/>");
    w.clock.advance(3600_000 + 1000);
    expect(await login(other.From, other.CallSid)).toContain("<Record");
    expect(w.twilio.sms).toHaveLength(1);
  });

  it("other callers cannot lock the reply contact's own number out of the line", async () => {
    await listNumbers(...tenNumbers);
    for (let i = 0; i < 10; i++) {
      await text("/twilio/pin", { ...CALL, From: tenNumbers[i]!, Digits: "0000" });
    }
    expect(w.twilio.sms[0]!.body).toContain("line is locked");
    // Grandma (REPLY_CONTACT_NUMBER, also without the +1) still gets in.
    expect(await text("/twilio/voice", CALL)).toContain("<Gather");
    expect(await login()).toContain("press 1");
    expect(await login("5550002222", "CA" + "7".repeat(32))).toContain("press 1");
  });

  it("the reply contact's number keeps its own 3-try lock during a line lock", async () => {
    await listNumbers(...tenNumbers);
    for (let i = 0; i < 10; i++) {
      await text("/twilio/pin", { ...CALL, From: tenNumbers[i]!, Digits: "0000" });
    }
    expect(await text("/twilio/pin", { ...CALL, Digits: "0000" })).toContain("try again");
    expect(await text("/twilio/pin", { ...CALL, Digits: "1111" })).toContain("try again");
    expect(await text("/twilio/pin", { ...CALL, Digits: "2222" })).toContain("<Hangup/>");
    expect(await login()).toContain("<Hangup/>");
  });

  it("globalLimit 0 turns the line-wide lock off", async () => {
    w = makeWorld(undefined, { requirePin: true, pin: { globalLimit: 0 } });
    await listNumbers(...tenNumbers, "+15550008888");
    // Two tries each: under every number's own limit, over the default line limit.
    for (const From of [...tenNumbers, ...tenNumbers]) {
      await text("/twilio/pin", { ...CALL, From, Digits: "0000" });
    }
    expect(w.twilio.sms).toHaveLength(0);
    const other = { ...CALL, From: "+15550008888", CallSid: "CA" + "8".repeat(32) };
    expect(await login(other.From, other.CallSid)).toContain("<Record");
  });

  it("a failing SMS does not break the call", async () => {
    w.twilio.failSms = true;
    for (const d of ["1", "2", "3"]) await text("/twilio/pin", { ...CALL, Digits: d.repeat(4) });
    expect((await w.deps.repo.getCallerLock(CALL.From))?.locked_until).not.toBeNull();
  });

  it("an unset or malformed PIN never matches", async () => {
    w = makeWorld(undefined, { requirePin: true, callerPin: "" });
    expect(await text("/twilio/pin", { ...CALL, Digits: "" + "" })).toContain("four digit code");
    expect(await text("/twilio/pin", { ...CALL, Digits: "0000" })).toContain("try again");
    w = makeWorld(undefined, { requirePin: true, callerPin: "12" });
    expect(await text("/twilio/pin", { ...CALL, Digits: "12" })).toContain("try again");
  });
});

describe("who may call", () => {
  const REFUSED =
    '<?xml version="1.0" encoding="UTF-8"?><Response><Say voice="Polly.Joanna">This line is only for family and friends. ' +
    "Contact the child's caretakers for access.</Say><Hangup/></Response>";
  const rejected = () => w.deps.repo.rejectedSince(null, 10);
  const publish = async () => {
    const now = "2026-11-25T14:00:00.000Z";
    await w.deps.repo.registerChildMessage({ rec_id: "m", media_key: "recordings/child_user/2026/11/25/b.wav", recorded_at: now, duration_s: 3 }, now);
    await w.deps.repo.markChildPublished("m", now);
  };

  for (const requirePin of [false, true]) {
    it(`turns unknown and hidden numbers away and remembers each call once (PIN ${requirePin ? "on" : "off"})`, async () => {
      w = makeWorld(undefined, { requirePin });
      await saveLine([GRANDMA, AVA]);
      const froms = ["+15557778888", "+266696687", "anonymous", ""];
      for (const [i, From] of froms.entries()) {
        const call = { ...CALL, From, CallSid: "CA" + String(i).repeat(32) };
        expect(await text("/twilio/voice", call), From).toBe(REFUSED);
        expect(await text("/twilio/voice", call), From).toBe(REFUSED); // Twilio retrying
        w.clock.advance(1000);
      }
      expect(await rejected()).toEqual([
        { id: "CA" + "0".repeat(32), caller: "+15557778888", called_at: "2026-11-25T15:00:00.000Z" },
        { id: "CA" + "1".repeat(32), caller: null, called_at: "2026-11-25T15:00:01.000Z" },
        { id: "CA" + "2".repeat(32), caller: null, called_at: "2026-11-25T15:00:02.000Z" },
        { id: "CA" + "3".repeat(32), caller: null, called_at: "2026-11-25T15:00:03.000Z" },
      ]);
    });
  }

  it("an unknown caller gets nothing from the later steps, and a recording is only deleted", async () => {
    await publish();
    const stranger = { ...CALL, From: "+15557778888" };
    await text("/twilio/voice", stranger);
    for (const Digits of ["", "1", "2"]) expect(await text("/twilio/menu", { ...stranger, Digits })).toBe(HANGUP);
    expect(await text("/twilio/pin", { ...stranger, Digits: TEST_SETTINGS.callerPin })).toBe(HANGUP);
    expect(await text("/twilio/recorded", { ...stranger, RecordingDuration: "5" })).toBe(HANGUP);
    await send("/twilio/recording-status", {
      CallSid: CALL.CallSid,
      RecordingSid: SID,
      RecordingUrl: "https://api.twilio.com/x",
      RecordingStatus: "completed",
      RecordingDuration: "5",
    });
    expect(w.twilio.deleted).toEqual([SID]);
    expect(w.r2.objects.size).toBe(0);
    expect(await w.deps.repo.callerMessagesSince(null, 10)).toEqual([]);
  });

  it("still turns the caller away, with the number masked in the log, when the attempt cannot be saved", async () => {
    const error = vi.spyOn(w.deps.log, "error");
    const info = vi.spyOn(w.deps.log, "info");
    w.db.raw.exec("DROP TABLE rejected_calls");
    expect(await text("/twilio/voice", { ...CALL, From: "+15557778888" })).toBe(REFUSED);
    expect(error).toHaveBeenCalledOnce();
    const logged = JSON.stringify([...error.mock.calls, ...info.mock.calls]);
    expect(logged).toContain("8888");
    expect(logged).not.toContain("5557778888");
  });

  it("a listed caller is greeted by name and goes straight to recording", async () => {
    await saveLine([GRANDMA, AVA]);
    const xml = await text("/twilio/voice", AVA_CALL);
    expect(xml).toContain("Hi Ava's mom! After the beep, say your message for the child. Press the pound key when you're done.");
    expect(xml).toContain('<Record maxLength="120"');
    expect(xml).not.toContain("<Gather");
    expect(xml).not.toContain("press 1");
    // Silence ends the call; there is no menu to go back to.
    expect(xml).not.toContain("<Redirect");
    expect(xml).toMatch(/<Hangup\/><\/Response>$/);
    expect(await text("/twilio/recorded", { ...AVA_CALL, RecordingDuration: "12" })).toContain("Thank you! Your message is saved. Goodbye!");
    const empty = await text("/twilio/recorded", { ...AVA_CALL, RecordingDuration: "0" });
    expect(empty).toContain("didn't hear anything");
    expect(empty).not.toContain("<Gather");
    expect(await rejected()).toEqual([]);
  });

  it("a forged menu press never plays the child's message to anyone but the reply contact", async () => {
    await publish();
    await saveLine([GRANDMA, AVA]);
    await text("/twilio/voice", AVA_CALL);
    for (const Digits of ["1", "2", "7", ""]) {
      const xml = await text("/twilio/menu", { ...AVA_CALL, Digits });
      expect(xml, Digits).not.toContain("<Play>");
      expect(xml, Digits).not.toContain("press 1");
      expect(xml, Digits).toContain("<Record");
    }
  });

  it("the reply contact gets the menu without a PIN, until someone else is chosen", async () => {
    await publish();
    await saveLine([GRANDMA, AVA]);
    const xml = await text("/twilio/voice", CALL);
    expect(xml).toContain("Hi Grandma-La! Welcome.");
    expect(xml).toContain("To hear the child's message, press 1. To record a message for the child, press 2.");
    expect(xml).not.toContain("four digit code");
    expect(await text("/twilio/menu", { ...CALL, Digits: "1" })).toContain("<Play>");
    await saveLine([GRANDMA, AVA], "ava");
    expect(await text("/twilio/menu", { ...CALL, Digits: "1" })).not.toContain("<Play>");
  });

  it("before a list is saved, only the secret's number may call, as Grandma-La", async () => {
    expect(await text("/twilio/voice", CALL)).toContain("Hi Grandma-La! Welcome.");
    expect(await text("/twilio/voice", { ...AVA_CALL, CallSid: "CA" + "2".repeat(32) })).toBe(REFUSED);
  });

  it("a saved list without the secret's number turns it away", async () => {
    await saveLine([AVA], null);
    expect(await text("/twilio/voice", CALL)).toBe(REFUSED);
  });

  it("with the PIN on, each listed caller enters it and then gets their own flow", async () => {
    w = makeWorld(undefined, { requirePin: true });
    await saveLine([GRANDMA, AVA]);
    const prompt = await text("/twilio/voice", AVA_CALL);
    expect(prompt).toContain('numDigits="4"');
    expect(prompt).not.toContain("<Record");
    expect(await text("/twilio/menu", { ...AVA_CALL, Digits: "2" })).toBe(HANGUP); // no PIN yet
    const xml = await login(AVA.number);
    expect(xml).toContain("Hi Ava's mom!");
    expect(xml).toContain("<Record");
    expect(xml).not.toContain("<Gather");
    expect(await login(CALL.From, "CA" + "2".repeat(32))).toContain("press 1");
  });

  it("escapes names", async () => {
    await saveLine([GRANDMA, { ...AVA, name: "A&B <x>" }]);
    expect(await text("/twilio/voice", AVA_CALL)).toContain("Hi A&amp;B &lt;x&gt;!");
  });

  describe("when the config cannot be read", () => {
    const breaks: Record<string, () => void> = {
      "the query fails": () => breakConfig(w),
      "the saved list is unreadable": () => w.db.raw.exec("UPDATE config SET phone_line = '{broken'"),
    };
    for (const [why, breakIt] of Object.entries(breaks)) {
      it(`every step apologises and hangs up: ${why}`, async () => {
        await publish();
        await saveLine([GRANDMA]);
        await text("/twilio/voice", CALL);
        breakIt();
        for (const [path, extra] of [
          ["/twilio/voice", {}],
          ["/twilio/pin", { Digits: TEST_SETTINGS.callerPin }],
          ["/twilio/menu", { Digits: "1" }],
          ["/twilio/menu", { Digits: "2" }],
          ["/twilio/recorded", { RecordingDuration: "5" }],
        ] as [string, Record<string, string>][]) {
          const r = await send(path, { ...CALL, ...extra });
          expect(r.status, path).toBe(200);
          expect(await r.text(), path).toBe(
            '<?xml version="1.0" encoding="UTF-8"?><Response><Say voice="Polly.Joanna">Sorry, this line isn\'t available right now. ' +
              "Please try again later. Goodbye.</Say><Hangup/></Response>",
          );
        }
        expect(await rejected()).toEqual([]);
      });
    }
  });
});

describe("recording ingest", () => {
  // Every caller here keeps what they recorded; review.test.ts has the choice.
  beforeEach(async () => {
    await w.deps.repo.setReview(SID, CALL.CallSid, "keep", w.clock.now().toISOString());
  });

  const status = (extra: Record<string, string> = {}) => ({
    ...CALL,
    RecordingSid: SID,
    RecordingUrl: `https://api.twilio.com/2010-04-01/Accounts/AC${"0".repeat(32)}/Recordings/${SID}`,
    RecordingStatus: "completed",
    RecordingDuration: "15",
    ...extra,
  });

  it("archives to R2 under recordings/allowed_callers/YYYY/MM/DD, registers it, then deletes Twilio's copy", async () => {
    await text("/twilio/voice", CALL);
    const r = await send("/twilio/recording-status", status());
    expect(r.status).toBe(200);
    // 15:00Z is 10:00 in New York (default timezone); started 15 s earlier.
    const key = `recordings/allowed_callers/2026/11/25/${SID}.wav`;
    expect(w.r2.objects.get(key)?.contentType).toBe("audio/wav");
    expect(w.twilio.deleted).toEqual([SID]);
    const rows = await w.deps.repo.callerMessagesSince(null, 10);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ id: SID, key, recorded_at: "2026-11-25T14:59:45.000Z", duration_s: 15 });
    expect((await w.deps.repo.getIngest(SID))?.status).toBe("done");

    // A repeated callback is harmless.
    await send("/twilio/recording-status", status());
    expect(await w.deps.repo.callerMessagesSince(null, 10)).toHaveLength(1);
  });

  it("keeps Twilio's copy when the download fails and the cron retries", async () => {
    await text("/twilio/voice", CALL);
    w.twilio.failFetch = true;
    await send("/twilio/recording-status", status());
    expect(w.twilio.deleted).toEqual([]);
    const row = await w.deps.repo.getIngest(SID);
    expect(row).toMatchObject({ status: "pending", attempts: 1 });
    w.twilio.failFetch = false;
    const rep = await runCron(w.deps);
    expect(rep.ingestsRetried).toBe(1);
    expect(w.twilio.deleted).toEqual([SID]);
    expect(await w.deps.repo.callerMessagesSince(null, 10)).toHaveLength(1);
  });

  it("keeps Twilio's copy when the callback is repeated after the last retry failed", async () => {
    await text("/twilio/voice", CALL);
    w.twilio.failFetch = true;
    await send("/twilio/recording-status", status());
    for (let i = 1; i < MAX_INGEST_ATTEMPTS; i++) await runCron(w.deps);
    expect(await w.deps.repo.getIngest(SID)).toMatchObject({ status: "failed", attempts: MAX_INGEST_ATTEMPTS });
    w.twilio.failFetch = false;
    expect((await send("/twilio/recording-status", status())).status).toBe(200);
    expect(w.twilio.deleted).toEqual([]);
    expect(await w.deps.repo.getIngest(SID)).toMatchObject({ status: "failed", attempts: MAX_INGEST_ATTEMPTS });
  });

  it("only deletes recordings from calls that never entered the PIN", async () => {
    w = makeWorld(undefined, { requirePin: true });
    await text("/twilio/voice", CALL);
    await send("/twilio/recording-status", status());
    expect(w.r2.objects.size).toBe(0);
    expect(w.twilio.deleted).toEqual([SID]);
    expect(await w.deps.repo.callerMessagesSince(null, 10)).toHaveLength(0);
  });

  it("saves who left it as they were at the call, even if the list changes before a retry", async () => {
    await saveLine([GRANDMA, AVA]);
    await text("/twilio/voice", AVA_CALL);
    w.twilio.failFetch = true;
    await send("/twilio/recording-status", status({ From: "" }));
    await saveLine([GRANDMA, { ...AVA, name: "Someone else" }]);
    w.twilio.failFetch = false;
    await runCron(w.deps);
    const who = { caller_id: "ava", caller: AVA.number, caller_name: "Ava's mom" };
    expect(await w.deps.repo.getIngest(SID)).toMatchObject({ status: "done", ...who });
    expect(await w.deps.repo.callerMessagesSince(null, 10)).toMatchObject([{ id: SID, ...who }]);
  });

  it("the fallback caller's message has the default id and her name", async () => {
    await text("/twilio/voice", CALL);
    await send("/twilio/recording-status", status());
    expect(await w.deps.repo.callerMessagesSince(null, 10)).toMatchObject([
      { caller_id: "default", caller: CALL.From, caller_name: "Grandma-La" },
    ]);
  });

  it("keeps the recording a caller was making when they were removed, and gives them nothing more", async () => {
    await saveLine([GRANDMA, AVA]);
    expect(await text("/twilio/voice", AVA_CALL)).toContain("<Record");
    await saveLine([GRANDMA]);
    expect(await text("/twilio/recorded", { ...AVA_CALL, RecordingDuration: "12" })).toBe(HANGUP);
    expect(await text("/twilio/menu", { ...AVA_CALL, Digits: "2" })).toBe(HANGUP);
    await send("/twilio/recording-status", status());
    expect(await w.deps.repo.callerMessagesSince(null, 10)).toMatchObject([{ id: SID, caller_id: "ava" }]);
  });

  describe("a call the old worker let in, saved without who it was", () => {
    const oldCall = (from: string) =>
      w.db.raw.prepare("INSERT INTO calls(call_sid, caller, authed_at) VALUES (?, ?, ?)").run(CALL.CallSid, from, w.clock.now().toISOString());
    const ava = { caller_id: "ava", caller: AVA.number, caller_name: "Ava's mom" };
    const breakList = () => w.db.raw.exec("UPDATE config SET phone_line = '{broken'");

    it("keeps a listed caller's recording under their id, even if the list changes before a retry", async () => {
      await saveLine([GRANDMA, AVA]);
      oldCall(AVA.number);
      w.twilio.failFetch = true;
      await send("/twilio/recording-status", status());
      await saveLine([GRANDMA]);
      w.twilio.failFetch = false;
      await runCron(w.deps);
      expect(await w.deps.repo.getIngest(SID)).toMatchObject({ status: "done", ...ava });
      expect(await w.deps.repo.callerMessagesSince(null, 10)).toMatchObject([{ id: SID, ...ava }]);
    });

    it("only deletes an unlisted caller's recording, and stays rejected while Twilio is down", async () => {
      await saveLine([GRANDMA, AVA]);
      oldCall("+15557778888");
      const deleteRecording = vi.spyOn(w.twilio, "deleteRecording").mockRejectedValueOnce(new Error("twilio down"));
      await send("/twilio/recording-status", status());
      expect((await w.deps.repo.getIngest(SID))?.status).toBe("rejected");
      await runCron(w.deps);
      expect(deleteRecording).toHaveBeenCalledTimes(2);
      expect(w.twilio.deleted).toEqual([SID]);
      expect(w.twilio.fetched).toEqual([]);
      expect(w.r2.objects.size).toBe(0);
      expect(await w.deps.repo.callerMessagesSince(null, 10)).toEqual([]);
    });

    it("waits, storing and deleting nothing, while the list cannot be read", async () => {
      await saveLine([GRANDMA, AVA]);
      oldCall(AVA.number);
      breakList();
      await send("/twilio/recording-status", status());
      expect(await w.deps.repo.getIngest(SID)).toMatchObject({ status: "pending", attempts: 1 });
      expect(w.twilio.fetched).toEqual([]);
      expect(w.twilio.deleted).toEqual([]);
      await saveLine([GRANDMA, AVA]);
      await runCron(w.deps);
      expect(await w.deps.repo.callerMessagesSince(null, 10)).toMatchObject([{ id: SID, ...ava }]);
    });

    it.each([
      ["listed", AVA.number, [ava]],
      ["unlisted", "+15557778888", []],
    ])("checks a recording the old worker had already queued: %s", async (_, from, kept) => {
      await saveLine([GRANDMA, AVA]);
      oldCall(from);
      w.db.raw
        .prepare("INSERT INTO twilio_ingest(recording_sid, recording_url, call_sid, recorded_at, status, updated_at) VALUES (?, 'https://x', ?, ?, 'pending', '')")
        .run(SID, CALL.CallSid, w.clock.now().toISOString());
      await runCron(w.deps);
      expect(await w.deps.repo.callerMessagesSince(null, 10)).toMatchObject(kept);
      expect(w.twilio.deleted).toEqual([SID]);
    });
  });

  it("ignores non-completed statuses and bad sids", async () => {
    await text("/twilio/voice", CALL);
    await send("/twilio/recording-status", status({ RecordingStatus: "in-progress" }));
    await send("/twilio/recording-status", status({ RecordingSid: "RE123" }));
    expect(w.twilio.fetched).toEqual([]);
  });
});

describe("daily message limit", () => {
  const LIMIT = "You've already left your messages for today. Please call again tomorrow!";
  const AVA2: Caller = { ...AVA, per_day: 2 };
  const GRANDMA1: Caller = { ...GRANDMA, per_day: 1 };
  let n = 0;

  /** A recording as the status callback queues it. The clock starts at 10:00 on Nov 25 in New York. */
  async function left(caller_id: string, recorded_at: string, extra: { status?: IngestStatus; duration_s?: number } = {}) {
    await w.deps.repo.insertIngest(
      {
        recording_sid: `RE${String(++n).padStart(32, "0")}`,
        recording_url: "https://api.twilio.com/x",
        call_sid: null,
        duration_s: 5,
        status: "done",
        caller: null,
        caller_name: null,
        ...extra,
        caller_id,
        recorded_at,
      },
      recorded_at,
    );
  }
  const call = () => text("/twilio/voice", AVA_CALL);

  beforeEach(async () => {
    await saveLine([GRANDMA1, AVA2]);
  });

  it("a caller at the limit hears so, and the call ends without recording", async () => {
    await left("ava", "2026-11-25T13:00:00.000Z");
    await left("ava", "2026-11-25T14:00:00.000Z");
    const xml = await call();
    expect(xml).toContain(`Hi Ava's mom! ${LIMIT}`);
    expect(xml).toMatch(/<\/Say><Hangup\/><\/Response>$/);
    expect(xml).not.toContain("<Record");
    expect(await text("/twilio/menu", { ...AVA_CALL, Digits: "2" })).not.toContain("<Record");
  });

  it("can record with one message today, or two yesterday", async () => {
    await left("ava", "2026-11-25T14:00:00.000Z");
    await left("ava", "2026-11-24T14:00:00.000Z");
    await left("ava", "2026-11-24T15:00:00.000Z");
    expect(await call()).toContain("<Record");
  });

  it("counts what the status callback saves", async () => {
    await saveLine([GRANDMA, { ...AVA, per_day: 1 }]);
    expect(await call()).toContain("<Record");
    await send("/twilio/recording-status", {
      ...AVA_CALL,
      RecordingSid: SID,
      RecordingUrl: "https://api.twilio.com/2010-04-01/Recordings/" + SID,
      RecordingStatus: "completed",
      RecordingDuration: "4",
    });
    expect(await call()).toContain(LIMIT);
  });

  it("does not count others' messages, rejected or failed ones, or empty ones", async () => {
    const at = "2026-11-25T14:00:00.000Z";
    await left("ava", at);
    await left("gran", at);
    await left("ava", at, { status: "rejected" });
    await left("ava", at, { status: "failed" });
    await left("ava", at, { duration_s: 0 });
    expect(await call()).toContain("<Record");
    await left("ava", at, { status: "pending" });
    expect(await call()).toContain(LIMIT);
  });

  it("the day changes at midnight in the box's time zone", async () => {
    await left("ava", "2026-11-26T04:58:00.000Z");
    await left("ava", "2026-11-26T04:58:30.000Z");
    w.clock.set("2026-11-26T04:59:59.000Z");
    expect(await call()).toContain(LIMIT);
    w.clock.set("2026-11-26T05:00:00.000Z");
    expect(await call()).toContain("<Record");
  });

  it("counts the whole 25-hour day when the clocks go back", async () => {
    await left("ava", "2026-11-01T04:00:00.000Z");
    await left("ava", "2026-11-01T04:00:30.000Z");
    w.clock.set("2026-11-02T04:59:00.000Z");
    expect(await call()).toContain(LIMIT);
  });

  it("starts the next day on time when the clocks go forward", async () => {
    await left("ava", "2027-03-15T03:58:00.000Z");
    await left("ava", "2027-03-15T03:59:00.000Z");
    w.clock.set("2027-03-15T04:00:00.000Z");
    expect(await call()).toContain("<Record");
  });

  it("the reply contact keeps the menu and can still hear the child", async () => {
    const now = "2026-11-25T14:00:00.000Z";
    await w.deps.repo.registerChildMessage({ rec_id: "m", media_key: "recordings/child_user/2026/11/25/b.wav", recorded_at: now, duration_s: 3 }, now);
    await w.deps.repo.markChildPublished("m", now);
    await left("gran", now);
    expect(await text("/twilio/voice", CALL)).toContain("press 1");
    expect(await text("/twilio/menu", { ...CALL, Digits: "1" })).toContain("<Play>");
    const xml = await text("/twilio/menu", { ...CALL, Digits: "2" });
    expect(xml).toContain(`${LIMIT}</Say><Gather`);
    expect(xml).toContain("press 1");
    expect(xml).not.toContain("<Record");
  });

  it("applies after the PIN too", async () => {
    w = makeWorld(undefined, { requirePin: true });
    await saveLine([GRANDMA, AVA2]);
    await left("ava", "2026-11-25T13:00:00.000Z");
    await left("ava", "2026-11-25T14:00:00.000Z");
    const xml = await login(AVA.number);
    expect(xml).toContain(LIMIT);
    expect(xml).not.toContain("<Record");
  });

  it("does not record when the count cannot be read", async () => {
    w.deps.repo.messageTimesSince = async () => {
      throw new Error("D1 down");
    };
    const res = await send("/twilio/voice", AVA_CALL);
    expect(res.status).toBe(500);
    expect(await res.text()).not.toContain("<Record");
  });
});
