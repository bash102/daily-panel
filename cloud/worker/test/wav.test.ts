import { describe, expect, it } from "vitest";
import { wavBytes } from "../public/messages/wav.js";
import { isMessageWav, MAX_WAV_BYTES } from "../src/family";

const RATE = 16000;

describe("wavBytes", () => {
  it("writes 16 kHz mono 16-bit WAV that the worker accepts", () => {
    const { bytes, peak } = wavBytes(Float32Array.from({ length: RATE }, (_, i) => 0.5 * Math.sin((2 * Math.PI * 440 * i) / RATE)));
    expect(bytes.byteLength).toBe(32_044);
    const v = new DataView(bytes);
    expect([v.getUint16(22, true), v.getUint32(24, true), v.getUint16(34, true)]).toEqual([1, RATE, 16]);
    expect(peak).toBeCloseTo(0.5, 2);
    expect(isMessageWav(bytes)).toBe(true);
  });

  it("cuts to 120 seconds", () => {
    const { bytes } = wavBytes(new Float32Array(121 * RATE));
    expect(bytes.byteLength).toBe(MAX_WAV_BYTES);
    expect(bytes.byteLength).toBe(3_840_044);
    expect(isMessageWav(bytes)).toBe(true);
  });

  it("clips samples beyond 1 and -1", () => {
    const { bytes, peak } = wavBytes(new Float32Array([2, -2, 0]));
    expect([...new Int16Array(bytes, 44)]).toEqual([32767, -32767, 0]);
    expect(peak).toBe(1);
  });
});
