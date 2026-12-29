import { beforeEach, describe, expect, it } from "vitest";
import { handleRequest } from "../src/app";
import { runCron } from "../src/cron";
import { REVIEW_MS } from "../src/ivr";
import type { Caller } from "../src/phoneLine";
import { DEFAULT_CONFIG } from "../src/time";
import { makeWorld, type World } from "./fakes";
import { CALL, SID, twilioPost } from "./helpers";

const GRANDMA: Caller = { id: "gran", name: "Grandma-La", number: CALL.From };
const AVA: Caller = { id: "ava", name: "Ava's mom", number: "+15550005555" };
const AVA_CALL = { ...CALL, From: AVA.number };
const HANGUP = '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>';
const SAVED = "Thank you! Your message is saved. Goodbye!";
const REVIEW = `/twilio/review?sid=${SID}`;
const RECORDING_URL = `https://api.twilio.com/2010-04-01/Accounts/AC${"0".repeat(32)}/Recordings/${SID}`;

let w: World;
const text = async (path: string, params: Record<string, string> = {}, call = AVA_CALL) =>
  (await handleRequest(w.deps, await twilioPost(path, { ...call, ...params }))).text();
/** The caller finishes recording: with "#", or by hanging up. */
const recorded = (Digits = "#", call = AVA_CALL) =>
  text("/twilio/recorded", { RecordingSid: SID, RecordingUrl: RECORDING_URL, RecordingDuration: "12", Digits }, call);
/** Twilio has the audio ready. */
const ready = () =>
  text("/twilio/recording-status", {
    RecordingSid: SID,
    RecordingUrl: RECORDING_URL,
    RecordingStatus: "completed",
    RecordingDuration: "12",
  });
const press = (Digits: string, call = AVA_CALL) => text(REVIEW, { Digits }, call);
const kept = async () => (await w.deps.repo.callerMessagesSince(null, 10)).map((m) => m.id);

async function saveLine(callers: Caller[]) {
  await w.deps.repo.setConfig(
    { ...DEFAULT_CONFIG, phone_line: { callers, reply_contact: "gran" } },
    "2026-11-25T00:00:00.000Z",
  );
}

beforeEach(async () => {
  w = makeWorld();
  await saveLine([GRANDMA, AVA]);
  await text("/twilio/voice");
});

describe("after recording", () => {
  it("offers to listen, send or delete, and holds the message back meanwhile", async () => {
    const xml = await recorded();
    expect(xml).toContain("To listen to your message, press 1. To send it, press 2, or just hang up. To delete it, press 3.");
    expect(xml).toContain(`<Gather input="dtmf" numDigits="1" timeout="10" action="${REVIEW}" method="POST">`);
    expect(xml).toMatch(new RegExp(`<Redirect method="POST">${REVIEW.replace("?", "\\?")}</Redirect></Response>$`));
    await ready();
    await runCron(w.deps);
    expect(await kept()).toEqual([]);
    expect(w.twilio.deleted).toEqual([]);
  });

  it("holds the message back too when the audio is ready before the caller is asked", async () => {
    await ready();
    expect(await kept()).toEqual([]);
    await recorded();
    expect(await press("2")).toContain(SAVED);
    expect(await kept()).toEqual([SID]);
  });

  for (const [how, digit] of [["2", "2"], ["no key", ""]] as const) {
    it(`${how} sends it`, async () => {
      await recorded();
      await ready();
      const xml = await press(digit);
      expect(xml).toContain(SAVED);
      expect(xml).toMatch(/<Hangup\/><\/Response>$/);
      expect(await kept()).toEqual([SID]);
      expect(w.twilio.deleted).toEqual([SID]);
    });
  }

  it("sends it as soon as the audio is ready when the caller was quicker", async () => {
    await recorded();
    await press("2");
    expect(w.twilio.fetched).toEqual([]);
    await ready();
    expect(await kept()).toEqual([SID]);
  });

  it("hanging up instead of pressing pound sends it without delay", async () => {
    await recorded("hangup");
    await ready();
    expect(await kept()).toEqual([SID]);
  });

  it("hanging up during the choice sends it too, once the time is up", async () => {
    await recorded();
    await ready();
    w.clock.advance(REVIEW_MS - 1000);
    await runCron(w.deps);
    expect(await kept()).toEqual([]);
    w.clock.advance(1000);
    await runCron(w.deps);
    expect(await kept()).toEqual([SID]);
  });

  it("another key asks again", async () => {
    await recorded();
    const xml = await press("7");
    expect(xml).toContain("Sorry, I didn't get that.");
    expect(xml).toContain("To listen to your message, press 1.");
  });
});

describe("listening back", () => {
  it("plays Twilio's copy through a signed URL, and offers the choice again", async () => {
    await recorded();
    await ready();
    const xml = await press("1");
    // Inside <Gather>, so that a key works during the playback.
    const token = /<Gather[^>]*><Play>https:\/\/box\.example\.test\/media\/([^<]+)<\/Play><Say/.exec(xml)?.[1];
    expect(token).toBeDefined();
    expect(xml).toContain("To delete it, press 3.");
    const media = await handleRequest(w.deps, new Request(`https://box.example.test/media/${token}`));
    expect(media.status).toBe(200);
    expect(media.headers.get("cache-control")).toBe("private, no-store");
    expect(new Uint8Array(await media.arrayBuffer())).toEqual(w.twilio.audio);
    expect(w.twilio.fetched).toEqual([RECORDING_URL]);
    expect(await kept()).toEqual([]);
  });

  it("gives the caller the full time again", async () => {
    await recorded();
    await ready();
    w.clock.advance(REVIEW_MS - 1000);
    await press("1");
    w.clock.advance(REVIEW_MS - 1000);
    await runCron(w.deps);
    expect(await kept()).toEqual([]);
  });

  it("waits for the audio, but not for ever", async () => {
    await recorded();
    let xml = await press("1");
    let next = "";
    let waits = 0;
    while ((next = /<Pause length="2"\/><Redirect method="POST">([^<]+)</.exec(xml)?.[1] ?? "")) {
      expect(++waits).toBeLessThan(10);
      xml = await text(next.replace(/&amp;/g, "&"));
    }
    expect(waits).toBe(5);
    expect(xml).toContain("Sorry, I can't play it right now.");
    expect(xml).toContain("To send it, press 2");
    await press("1");
    await ready();
    expect(await text(`${REVIEW}&wait=1`)).toContain("<Play>");
  });
});

describe("deleting", () => {
  it("never reaches the box or the archive, and a new one can be recorded", async () => {
    await recorded();
    await ready();
    const xml = await press("3");
    expect(xml).toContain("Your message is deleted.");
    expect(xml).toContain("To record a new one, press 1.");
    expect(xml).toMatch(/Goodbye!<\/Say><Hangup\/><\/Response>$/);
    expect(w.twilio.deleted).toEqual([SID]);
    w.clock.advance(REVIEW_MS * 2);
    await runCron(w.deps);
    expect(await kept()).toEqual([]);
    expect(w.r2.objects.size).toBe(0);
    expect(await text("/twilio/menu", { Digits: "1" })).toContain("<Record");
  });

  it("works before the audio is ready, and when Twilio is down at first", async () => {
    await recorded();
    await press("3");
    const real = w.twilio.deleteRecording.bind(w.twilio);
    w.twilio.deleteRecording = async () => {
      throw new Error("twilio down");
    };
    await ready();
    w.twilio.deleteRecording = real;
    w.clock.advance(REVIEW_MS * 2);
    await runCron(w.deps);
    expect(w.twilio.deleted).toEqual([SID]);
    expect(await kept()).toEqual([]);
  });

  it("does not use up the daily limit", async () => {
    await saveLine([GRANDMA, { ...AVA, per_day: 1 }]);
    await recorded();
    await ready();
    expect(await text("/twilio/voice")).not.toContain("<Record");
    await press("3");
    expect(await text("/twilio/menu", { Digits: "1" })).toContain("<Record");
  });

  it("brings the reply contact back to the menu", async () => {
    await text("/twilio/voice", {}, CALL);
    await recorded("#", CALL);
    const xml = await press("3", CALL);
    expect(xml).toContain("Your message is deleted.");
    expect(xml).toContain("To record a message for the child, press 2.");
  });

  it("says so when the message has already gone", async () => {
    await recorded();
    await ready();
    w.clock.advance(REVIEW_MS);
    await runCron(w.deps);
    const xml = await press("3");
    expect(xml).toContain("already been sent");
    expect(xml).not.toContain("deleted");
    expect(await kept()).toEqual([SID]);
  });
});

describe("a key at the moment the time runs out", () => {
  beforeEach(async () => {
    await recorded();
    await ready();
    w.clock.advance(REVIEW_MS);
  });

  it("deletes nothing, and says so, when the message is already being sent", async () => {
    const real = w.twilio.fetchRecording.bind(w.twilio);
    let xml = "";
    w.twilio.fetchRecording = async (url) => {
      xml = await press("3");
      return real(url);
    };
    await runCron(w.deps);
    expect(xml).toContain("already been sent");
    expect(xml).not.toContain("deleted");
    expect(await kept()).toEqual([SID]);
  });

  for (const [what, digit] of [["deletes it", "3"], ["holds it back", "1"]] as const) {
    it(`${what} when the key came first`, async () => {
      // The cron has read the old choice, and the key arrives before it acts on it.
      const real = w.deps.repo.getReview.bind(w.deps.repo);
      w.deps.repo.getReview = async (sid) => {
        w.deps.repo.getReview = real;
        const stale = await real(sid);
        await press(digit);
        return stale;
      };
      await runCron(w.deps);
      expect(await kept()).toEqual([]);
      expect(w.r2.objects.size).toBe(0);
    });
  }
});

describe("who may review", () => {
  it("nobody from a call that was not let in, or a caller removed meanwhile, whose message is kept", async () => {
    await recorded();
    await ready();
    expect(await press("3", { ...AVA_CALL, CallSid: "CA" + "9".repeat(32) })).toBe(HANGUP);
    await saveLine([GRANDMA]);
    expect(await press("3")).toBe(HANGUP);
    w.clock.advance(REVIEW_MS);
    await runCron(w.deps);
    expect(await kept()).toEqual([SID]);
  });

  it("only the recording's own call", async () => {
    await recorded();
    await ready();
    const other = { ...CALL, CallSid: "CA" + "9".repeat(32) };
    await text("/twilio/voice", {}, other);
    for (const d of ["1", "2", "3"]) expect(await press(d, other), d).toBe(HANGUP);
    expect(await text("/twilio/review?sid=RE123", { Digits: "3" })).toBe(HANGUP);
    expect(await kept()).toEqual([]);
    expect(w.twilio.deleted).toEqual([]);
  });
});
