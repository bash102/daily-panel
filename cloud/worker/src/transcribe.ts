/** Speech-to-text for mood answers, on Workers AI. Never log or store the clip or its text. */

import { bytesToBase64 } from "./crypto";

// Its price is in zozobox/mood/spend.py: change both, or the spend cap counts wrong.
const MODEL = "@cf/openai/whisper-large-v3-turbo";

const HINT =
  "A small child answers the question 'How are you feeling?'. " +
  "Likely words: happy, mad, sad, okay, fine, angry, grumpy.";

export async function transcribe(ai: Ai, wav: Uint8Array): Promise<string> {
  const r = await ai.run(MODEL, {
    audio: bytesToBase64(wav),
    language: "en",
    initial_prompt: HINT,
    // Without the filter Whisper invents words such as "Thank you." from noise.
    vad_filter: true,
  });
  if (typeof r.text !== "string") throw new Error("speech-to-text: no text in the reply");
  return r.text.trim();
}
