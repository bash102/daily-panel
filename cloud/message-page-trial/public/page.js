"use strict";
const MAX_S = 120;
const RATE = 16000;
const $ = (id) => document.getElementById(id);
const button = $("rec");
let recorder = null;
let timer = 0;

function log(line) {
  $("log").textContent += line + "\n";
}

function say(en, it) {
  const span = document.createElement("span");
  span.lang = "it";
  span.textContent = it;
  $("status").replaceChildren(en, span);
}

function label(en, it, on) {
  const span = document.createElement("span");
  span.lang = "it";
  span.textContent = it;
  button.replaceChildren(en, span);
  button.classList.toggle("on", on);
}

/** Any recording the browser can decode, as 16 kHz mono 16-bit WAV. */
async function toWav(blob) {
  const audio = await new OfflineAudioContext(1, 1, RATE).decodeAudioData(await blob.arrayBuffer());
  const channels = Array.from({ length: audio.numberOfChannels }, (_, i) => audio.getChannelData(i));
  const view = new DataView(new ArrayBuffer(44 + audio.length * 2));
  const text = (at, s) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF");
  view.setUint32(4, 36 + audio.length * 2, true);
  text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, RATE, true);
  view.setUint32(28, RATE * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, "data");
  view.setUint32(40, audio.length * 2, true);
  let peak = 0;
  for (let i = 0; i < audio.length; i++) {
    const sum = channels.reduce((t, c) => t + c[i], 0) / channels.length;
    const v = Math.max(-1, Math.min(1, sum));
    peak = Math.max(peak, Math.abs(v));
    view.setInt16(44 + i * 2, Math.round(v * 32767), true);
  }
  return { wav: new Blob([view], { type: "audio/wav" }), seconds: audio.duration, peak };
}

async function finish(chunks, type) {
  try {
    const raw = new Blob(chunks, { type });
    log(`recorded: ${type || "unknown format"}, ${Math.round(raw.size / 1024)} KB`);
    const { wav, seconds, peak } = await toWav(raw);
    log(`converted: ${seconds.toFixed(1)} s, ${Math.round(wav.size / 1024)} KB, loudest ${Math.round(peak * 100)}%`);
    const player = $("player");
    if (player.src) URL.revokeObjectURL(player.src);
    player.src = URL.createObjectURL(wav);
    $("listen").hidden = false;
    if (peak < 0.01) say("The recording is silent. Please send a screenshot.", "La registrazione è muta. Manda una foto dello schermo.");
    else say("Now press play and listen.", "Ora premi play e ascolta.");
  } catch (e) {
    fail(e);
  }
  label("Record again", "Registra di nuovo", false);
  button.disabled = false;
}

function fail(e) {
  log(`problem: ${e.name || "Error"}: ${e.message || e}`);
  if (e.name === "NotAllowedError") {
    say("The microphone is blocked. Allow it when asked, or open this link in Safari or Chrome.",
      "Il microfono è bloccato. Consentilo quando richiesto, oppure apri il link in Safari o Chrome.");
  } else {
    say("That didn't work. Please send a screenshot.", "Non ha funzionato. Manda una foto dello schermo.");
  }
}

async function start() {
  button.disabled = true;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    log("microphone: allowed");
    const chunks = [];
    recorder = new MediaRecorder(stream);
    const type = () => recorder.mimeType;
    recorder.ondataavailable = (e) => chunks.push(e.data);
    recorder.onstop = () => {
      clearInterval(timer);
      stream.getTracks().forEach((t) => t.stop());
      const recorded = type();
      recorder = null;
      finish(chunks, recorded);
    };
    recorder.start();
    const began = Date.now();
    const tick = () => {
      const s = Math.floor((Date.now() - began) / 1000);
      say(`Recording: ${s} s`, `Registrazione: ${s} s`);
      if (s >= MAX_S) stop();
    };
    tick();
    timer = setInterval(tick, 500);
    label("Stop", "Ferma", true);
    button.disabled = false;
  } catch (e) {
    clearInterval(timer);
    stream?.getTracks().forEach((t) => t.stop());
    recorder = null;
    fail(e);
    button.disabled = false;
  }
}

function stop() {
  if (recorder?.state !== "recording") return;
  button.disabled = true;
  recorder.stop();
}

button.addEventListener("click", () => (recorder ? stop() : start()));

log(`browser: ${navigator.userAgent}`);
if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder || !window.OfflineAudioContext) {
  log("problem: this browser can't record");
  say("This browser can't record. Open this link in Safari or Chrome.", "Questo browser non può registrare. Apri il link in Safari o Chrome.");
  button.disabled = true;
}
