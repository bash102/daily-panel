export const RATE = 16000;
export const MAX_S = 120;

/**
 * Mono samples as a 16-bit WAV file, cut to 120 seconds, and how loud the
 * loudest sample is, from 0 to 1.
 * @param {Float32Array} samples
 * @param {number} [rate] samples per second
 * @returns {{ bytes: ArrayBuffer, peak: number }}
 */
export function wavBytes(samples, rate = RATE) {
  const length = Math.min(samples.length, MAX_S * rate);
  const bytes = new ArrayBuffer(44 + length * 2);
  const view = new DataView(bytes);
  /** @type {(at: number, s: string) => void} */
  const text = (at, s) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF");
  view.setUint32(4, 36 + length * 2, true);
  text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, "data");
  view.setUint32(40, length * 2, true);
  let peak = 0;
  for (let i = 0; i < length; i++) {
    const v = Math.max(-1, Math.min(1, samples[i]));
    peak = Math.max(peak, Math.abs(v));
    view.setInt16(44 + i * 2, Math.round(v * 32767), true);
  }
  return { bytes, peak };
}
