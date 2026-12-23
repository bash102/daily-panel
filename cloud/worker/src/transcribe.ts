/** Speech-to-text for mood answers, on Workers AI. Never log or store the clip or its text. */

const MODEL = "@cf/openai/whisper-large-v3-turbo";

const HINT =
  "A small child answers the question 'How are you feeling?'. " +
  "Likely words: happy, mad, sad, okay, fine, angry, grumpy.";

function base64(data: Uint8Array): string {
  let s = "";
  for (let i = 0; i < data.length; i += 8192) s += String.fromCharCode(...data.subarray(i, i + 8192));
  return btoa(s);
}

export async function transcribe(ai: Ai, wav: Uint8Array): Promise<string> {
  const r = await ai.run(MODEL, {
    audio: base64(wav),
    language: "en",
    initial_prompt: HINT,
    // Without the filter Whisper invents words such as "Thank you." from noise.
    vad_filter: true,
  });
  if (typeof r.text !== "string") throw new Error("speech-to-text: no text in the reply");
  return r.text.trim();
}
