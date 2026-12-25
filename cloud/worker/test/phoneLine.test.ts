import { describe, expect, it } from "vitest";
import { ControlError, parsePhoneLine } from "../src/control";
import { effectiveLine, findByLink, findCaller, replyContact, type PhoneLine } from "../src/phoneLine";
import { DEFAULT_CONFIG } from "../src/time";

const JO = { id: "a_1", name: "Aunt Jo", number: "+15551234567" };
const BO = { id: "b_2", name: "Uncle Bo", number: "+442071838750" };
const LINE: PhoneLine = { callers: [JO, BO], reply_contact: "b_2" };
const SECRET = "+15550002222";

describe("effectiveLine", () => {
  it("uses the saved list, and only that", () => {
    expect(effectiveLine({ ...DEFAULT_CONFIG, phone_line: LINE }, SECRET)).toEqual(LINE);
  });

  it("falls back to the secret's number when there is no list or an empty one", () => {
    for (const phone_line of [null, { callers: [], reply_contact: null }]) {
      expect(effectiveLine({ ...DEFAULT_CONFIG, phone_line }, SECRET)).toEqual({
        callers: [{ id: "default", name: "Grandma-La", number: SECRET }],
        reply_contact: "default",
      });
    }
  });

  it("has no callers when the secret is empty too", () => {
    expect(effectiveLine(DEFAULT_CONFIG, "")).toEqual({ callers: [], reply_contact: null });
  });
});

describe("findCaller", () => {
  it("matches with and without +1", () => {
    for (const from of ["+15551234567", "15551234567", "5551234567"]) expect(findCaller(LINE, from), from).toEqual(JO);
    expect(findCaller(LINE, "+442071838750")).toEqual(BO);
  });

  const listed = (number: string): PhoneLine => ({ callers: [{ ...JO, number }], reply_contact: null });

  it("never matches a foreign number to a US one with the same ten digits", () => {
    expect(findCaller(listed("+13225551234"), "+3225551234")).toBeNull();
    expect(findCaller(listed("+3225551234"), "+13225551234")).toBeNull();
    expect(findCaller(listed("+3225551234"), "+3225551234")).not.toBeNull();
  });

  it("matches a secret stored with punctuation or without a country code", () => {
    for (const number of ["+1 (555) 123-4567", "(+1) 555-123-4567", "(555) 123-4567", "1 555 123 4567"]) {
      expect(findCaller(listed(number), "+15551234567"), number).not.toBeNull();
      expect(findCaller(listed(number), "+15551234568"), number).toBeNull();
    }
  });

  it("a hidden caller matches nobody, whatever is listed", () => {
    for (const hidden of ["+266696687", "+7378742833", "+2562533", "+8656696", "+86282452253"]) {
      for (const from of [hidden, hidden.slice(1)]) expect(findCaller(listed(hidden), from), from).toBeNull();
    }
    const secret = effectiveLine(DEFAULT_CONFIG, "(737) 874-2833");
    expect(findCaller(secret, "+7378742833")).toBeNull();
    expect(findCaller(secret, "+17378742833")).not.toBeNull(); // the real US number
  });

  it("an empty listed number matches nobody", () => {
    for (const number of ["", " ", "+"]) {
      for (const from of ["", "+", "anonymous", "+15551234567"]) {
        expect(findCaller(listed(number), from), `${number}|${from}`).toBeNull();
      }
    }
  });

  it("matches nobody for hidden and unlisted numbers", () => {
    for (const from of ["", "anonymous", "+266696687", "+15559999999"]) {
      expect(findCaller(LINE, from), from).toBeNull();
      expect(findCaller(effectiveLine(DEFAULT_CONFIG, ""), from), from).toBeNull();
    }
  });
});

describe("replyContact", () => {
  it("is the chosen caller, or null when none is chosen", () => {
    expect(replyContact(LINE)).toEqual(BO);
    expect(replyContact({ ...LINE, reply_contact: null })).toBeNull();
  });
});

describe("private links", () => {
  const HASH = "0123456789abcdef".repeat(4);
  const parse = (...callers: object[]) => parsePhoneLine({ callers, reply_contact: null }).callers;

  it("keeps link as sent, and a list from before links still parses", () => {
    expect(parse({ ...JO, link: HASH }, { ...BO, link: null })).toStrictEqual([{ ...JO, link: HASH }, { ...BO, link: null }]);
    expect(parse(JO, BO)).toStrictEqual([JO, BO]);
  });

  it("refuses any other link, or one used twice, without quoting it", () => {
    for (const link of ["", HASH.slice(1), HASH + "0", HASH.toUpperCase(), HASH + "\n", "g".repeat(64), 5, true, {}]) {
      expect(() => parse({ ...JO, link }), String(link)).toThrow(new ControlError("phone_line caller 1: link must be 64 lowercase hex characters or null"));
    }
    expect(() => parse({ ...JO, link: HASH }, { ...BO, link: HASH })).toThrow(new ControlError("phone_line caller 2: same link as another caller"));
    expect(parse({ ...JO, link: null }, { ...BO, link: null })).toHaveLength(2);
  });

  it("callers may have no number, and then no call is theirs", () => {
    const callers = parse({ ...JO, number: "" }, { ...BO, number: "" });
    expect(callers.map((c) => c.number)).toEqual(["", ""]);
    for (const from of ["", "anonymous", "+266696687", "+15555550123"]) {
      expect(findCaller({ callers, reply_contact: null }, from), from).toBeNull();
    }
  });

  it("findByLink finds the caller, and nobody for an unknown link", () => {
    const line: PhoneLine = { callers: [JO, { ...BO, link: HASH }], reply_contact: null };
    expect(findByLink(line, HASH)?.id).toBe("b_2");
    expect(findByLink(line, "f".repeat(64))).toBeNull();
    expect(findByLink({ callers: [JO, { ...BO, link: null }], reply_contact: null }, HASH)).toBeNull();
  });
});
