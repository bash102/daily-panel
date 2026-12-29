import { MAX_S, RATE, wavBytes } from "./wav.js";

const italianTo = (name) => `${/^a/i.test(name) ? "ad" : "a"} ${name}`;

const TEXT = {
  en: {
    title: "Voice messages",
    hello: (name) => `Hello, ${name}!`,
    record: "Record",
    stop: "Stop",
    again: "Record again",
    send: (child) => `Send to ${child}`,
    reload: "Try again",
    mine: "Your message",
    latest: (child) => `${child}'s latest message`,
    none: "No message yet.",
    loading: "One moment...",
    ready: (child) => `Press Record and talk to ${child}, for up to 2 minutes. Nothing is sent until you press Send.`,
    recording: "Recording. The bar moves when the phone hears you. Press Stop when you're done.",
    unsent: (text) => `Not sent yet! ${text}`,
    review: (child) => `Press Send so ${child} gets your message.`,
    cutShort: "Part of it may be missing. Please play it to check, or press Record again.",
    sending: "Sending. Please keep this page open.",
    sent: (child) => `Sent! It's on its way to ${child}'s box. If you send another one, it replaces this one.`,
    sentLast: (child) => `Sent! It's on its way to ${child}'s box. That was your last message for today. Please come back tomorrow!`,
    refused: "This link isn't working. If you just got it, wait a few minutes and press Try again. Otherwise, ask for a new one.",
    dead: "This link doesn't work any more. Please ask for a new one.",
    limit: "You've reached today's limit. Please come back tomorrow!",
    offline: "Check your connection and press Send again.",
    notSent: "Please wait a moment and press Send again.",
    notLoaded: "This didn't load. Please wait a moment and press Try again.",
    silent: "That recording is silent. Check that nothing covers the microphone, then press Record.",
    blocked: "The microphone is blocked. Allow it when asked, or open this link in Safari or Chrome.",
    unsupported: "This browser can't record. Open this link in Safari or Chrome.",
    unusable: "That recording can't be sent. Please record it again.",
    failed: "That didn't work. Please try again.",
  },
  it: {
    title: "Messaggi vocali",
    hello: (name) => `Ciao, ${name}!`,
    record: "Registra",
    stop: "Ferma",
    again: "Registra di nuovo",
    send: (child) => `Invia ${italianTo(child)}`,
    reload: "Riprova",
    mine: "Il tuo messaggio",
    latest: (child) => `L'ultimo messaggio di ${child}`,
    none: "Ancora nessun messaggio.",
    loading: "Un momento...",
    ready: (child) => `Premi Registra e lascia un messaggio per ${child}, fino a 2 minuti. Il messaggio parte solo quando premi Invia.`,
    recording: "Registrazione in corso. La barra si muove quando il telefono ti sente. Premi Ferma quando hai finito.",
    unsent: (text) => `Non ancora inviato! ${text}`,
    review: (child) => `Premi Invia per far arrivare il messaggio ${italianTo(child)}.`,
    cutShort: "Potrebbe mancarne una parte. Ascoltalo per controllare, oppure premi Registra di nuovo.",
    sending: "Invio in corso. Tieni aperta questa pagina.",
    sent: (child) => `Inviato! È in viaggio verso la scatola dei messaggi di ${child}. Se ne mandi un altro, sostituisce questo.`,
    sentLast: (child) => `Inviato! È in viaggio verso la scatola dei messaggi di ${child}. Per oggi hai già inviato i tuoi messaggi. Torna domani!`,
    refused: "Questo link non funziona. Se l'hai appena ricevuto, aspetta qualche minuto e premi Riprova. Altrimenti, chiedine uno nuovo.",
    dead: "Questo link non funziona più. Chiedine uno nuovo.",
    limit: "Hai raggiunto il limite di oggi. Torna domani!",
    offline: "Controlla la connessione e premi di nuovo Invia.",
    notSent: "Aspetta un momento e premi di nuovo Invia.",
    notLoaded: "Caricamento non riuscito. Aspetta un momento e premi Riprova.",
    silent: "Nella registrazione non si sente nulla. Controlla che niente copra il microfono, poi premi Registra.",
    blocked: "Il microfono è bloccato. Consentilo quando richiesto, oppure apri il link in Safari o Chrome.",
    unsupported: "Questo browser non può registrare. Apri il link in Safari o Chrome.",
    unusable: "Questa registrazione non può essere inviata. Registra di nuovo.",
    failed: "Non ha funzionato. Riprova.",
  },
};

const $ = (id) => document.getElementById(id);
const secret = location.hash.slice(1);
const wellFormed = /^[A-Za-z0-9_-]{43}$/.test(secret);
const canRecord = Boolean(navigator.mediaDevices?.getUserMedia && window.AudioWorkletNode && window.OfflineAudioContext);

let lang = savedLanguage() ?? (navigator.language.startsWith("it") ? "it" : "en");
let me = null;
let refused = false;
let statusKey = wellFormed ? "loading" : "dead";
let childStatusKey = "loading";
let childAt = null;
let recorder = null;
let unsent = null;
let busy = 0;

function savedLanguage() {
  try {
    const saved = localStorage.getItem("language");
    return saved in TEXT ? saved : null;
  } catch {
    return null;
  }
}

function setText(id, text) {
  if ($(id).textContent !== text) $(id).textContent = text;
}

function render() {
  const t = TEXT[lang];
  const say = (key) => (typeof t[key] === "function" ? t[key](me.child) : t[key]);
  const open = me !== null;
  document.documentElement.lang = lang;
  document.title = t.title;
  setText("title", open ? t.hello(me.name) : t.title);
  const shown = refused ? "refused" : statusKey === "review" && unsent?.cutShort ? "cutShort" : statusKey;
  const waiting = unsent && shown !== "loading" && shown !== "sending";
  setText("status", waiting ? t.unsent(say(shown)) : say(shown));
  $("status").className = waiting ? "unsent" : shown === "sent" || shown === "sentLast" ? "sent" : "";
  $("reload").hidden = !refused && statusKey !== "notLoaded";
  setText("reload", t.reload);

  $("speak").hidden = !canRecord || !(me?.can_send || recorder || unsent);
  $("timer").hidden = $("level").hidden = !recorder;
  $("review").hidden = !unsent;
  setText("mine-title", t.mine);
  $("send").hidden = !open;
  if (open) setText("send", t.send(me.child));
  setText("record", recorder ? t.stop : unsent ? t.again : t.record);
  $("record").hidden = !recorder && !me?.can_send;
  $("record").className = recorder ? "stop" : unsent ? "quiet" : "";
  for (const id of ["reload", "send", "record"]) $(id).setAttribute("aria-disabled", String(busy > 0));

  $("listen").hidden = !me?.can_listen;
  if (open) {
    const at = me.child_message_at && childAt;
    setText("latest", t.latest(me.child));
    setText("when", at ? new Intl.DateTimeFormat(lang, { dateStyle: "long", timeStyle: "short" }).format(new Date(at)) : t.none);
    setText("child-status", at && childStatusKey ? t[childStatusKey] : "");
    $("child").hidden = !at || childStatusKey !== null;
    $("child-reload").hidden = !at || childStatusKey !== "notLoaded";
    setText("child-reload", t.reload);
  }
  for (const id of ["en", "it"]) $(id).setAttribute("aria-pressed", String(id === lang));
  // A hidden player would go on playing, with nothing to stop it.
  for (const audio of document.querySelectorAll("audio")) if (!audio.offsetParent) audio.pause();
}

function show(key) {
  statusKey = key;
  render();
}

/** Runs one step with the buttons off, for at least 600 ms so that a double tap counts once. */
async function step(act) {
  busy++;
  render();
  await Promise.all([act(), new Promise((done) => setTimeout(done, 600))]);
  busy--;
  render();
}

function onPress(id, act) {
  $(id).addEventListener("click", async () => {
    if (busy) return;
    await step(act);
    if (!$(id).offsetParent) focusMain();
  });
}

const focusMain = () => $($("record").offsetParent ? "record" : "title").focus();

/** The answer's status, and its content or the worker's own error. Status 0 is no connection. */
async function call(path, read, init = {}) {
  try {
    const r = await fetch(path, { ...init, headers: { authorization: `Bearer ${secret}` } });
    if (r.ok) return { status: r.status, content: await read(r) };
    const body = await r.json().catch(() => null);
    if (r.status === 401) refuse();
    return { status: r.status, error: body?.error };
  } catch {
    return { status: 0 };
  }
}

const askMe = () => call("/family/me", (r) => r.json(), { signal: AbortSignal.timeout?.(30_000) });

/** The worker doesn't know this link, or not yet. A running recording ends and is kept. */
function refuse() {
  refused = true;
  me = null;
  stop();
  render();
}

function pauseAll() {
  for (const audio of document.querySelectorAll("audio")) audio.pause();
}

/** Asks the phone to keep its screen on. The answer is a function that ends it. */
function stayAwake() {
  const lock = navigator.wakeLock?.request("screen").catch(() => null);
  return () => lock?.then((l) => l?.release());
}

const idle = () => !busy && !recorder && !(me && unsent);

async function load() {
  refused = false;
  show("loading");
  await refresh();
  if (!me) show("notLoaded");
}

/** Asks who this is and what is new. An open page that is in use, or no answer, stays as it was. */
async function refresh() {
  const { content } = await askMe();
  if (!content || (me && !idle())) return;
  const could = me?.can_send;
  me = content;
  refused = false;
  forgetWithheld();
  if (me.can_send !== could) statusKey = !me.can_send ? "limit" : unsent ? "review" : canRecord ? "ready" : "unsupported";
  render();
  if (me.child_message_at && me.child_message_at !== childAt) loadChildMessage();
}

/** Forgets the loaded message when it was withheld: the latest one is older, or there is none. */
function forgetWithheld() {
  if (!childAt || me.child_message_at >= childAt) return;
  childAt = null;
  childStatusKey = "loading";
}

/** Loads the child's latest message. One that can already be played stays until the new one is here. */
async function loadChildMessage() {
  const at = me.child_message_at;
  const player = $("child");
  if (childStatusKey) {
    childAt = at;
    childStatusKey = "loading";
    render();
  }
  const { status, content, error } = await call("/family/child-message", (r) => r.blob(), { signal: AbortSignal.timeout?.(600_000) });
  // Withheld or replaced while it loaded: showing it now would undo the withholding.
  if (me && me.child_message_at !== at) return render();
  if (error === "forbidden" && me) me.can_listen = false;
  if (status === 404 && me) {
    me.child_message_at = null;
    forgetWithheld();
  }
  if (status === 200 && player.paused) {
    URL.revokeObjectURL(player.src);
    player.src = URL.createObjectURL(content);
    childAt = at;
    childStatusKey = null;
  } else if (childStatusKey) {
    childStatusKey = "notLoaded";
    if (!me?.can_listen) childAt = null;
  }
  render();
}

function keep(bytes) {
  if (unsent) URL.revokeObjectURL(unsent.url);
  unsent = null;
  if (!bytes) return;
  const random = crypto.getRandomValues(new Uint8Array(16));
  const id = "web_" + Array.from(random, (b) => b.toString(16).padStart(2, "0")).join("");
  unsent = { id, bytes, url: URL.createObjectURL(new Blob([bytes], { type: "audio/wav" })) };
  $("mine").src = unsent.url;
}

/** Tells the worker's log how a recording went. Never its sound. */
const report = (facts) =>
  fetch("/family/log", { method: "POST", keepalive: true, headers: { authorization: `Bearer ${secret}` }, body: JSON.stringify(facts) }).catch(() => {});

async function start() {
  pauseAll();
  // Not MediaRecorder: on iOS 27 the microphone goes silent when one starts after the tap (WebKit bug 325916).
  let context;
  let stream;
  const release = () => {
    stream?.getTracks().forEach((track) => track.stop());
    context?.close();
  };
  try {
    // Made before any await, so that the tap still counts: without it, iPhones keep the context suspended.
    context = new AudioContext();
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    // A call or another app can hold the phone's sound, and then resume() never answers.
    const late = new Promise((_, fail) => setTimeout(() => fail(new Error(`not ready: ${context.state}`)), 8000));
    await Promise.race([Promise.all([context.audioWorklet.addModule("recorder.js"), context.resume()]), late]);
    if (!me) return release();
    const [track] = stream.getAudioTracks();
    if (track.readyState === "ended") throw new Error("the microphone ended");
    const rate = context.sampleRate;
    const slices = [];
    let length = 0;
    let heard = 0;
    let loud = 0;
    let clock = 0;
    const node = new AudioWorkletNode(context, "recorder", { channelCount: 1, channelCountMode: "explicit" });
    node.port.onmessage = ({ data }) => {
      slices.push(data);
      length += data.length;
      const peak = data.reduce((most, v) => Math.max(most, Math.abs(v)), 0);
      if (peak) heard = length;
      loud = Math.max(loud, peak);
    };
    // Its output is silence, but a node that leads nowhere may not run.
    context.createMediaStreamSource(stream).connect(node).connect(context.destination);

    const began = Date.now();
    const sleep = stayAwake();
    const tick = () => {
      clock = Math.min(MAX_S, Math.floor((Date.now() - began) / 1000));
      setText("timer", `${Math.floor(clock / 60)}:${String(clock % 60).padStart(2, "0")} / ${MAX_S / 60}:00`);
      $("level").firstElementChild.style.width = `${Math.sqrt(loud) * 100}%`;
      loud = 0;
      if (clock >= MAX_S) stop();
    };
    const timer = setInterval(tick, 100);
    recorder = {
      stop() {
        recorder = null;
        clearInterval(timer);
        sleep();
        const facts = { clock, saved: length / rate, heard: heard / rate, rate, context: context.state, track: track.readyState, muted: track.muted };
        release();
        step(() => finish(slices, length, facts));
      },
    };
    // A call, Siri or an alarm takes the microphone away. What was said before it is kept.
    track.onended = stop;
    context.onstatechange = () => {
      if (context.state !== "running" && context.state !== "closed") stop();
    };
    keep(null);
    tick();
    show("recording");
  } catch (e) {
    release();
    show(e.name === "NotAllowedError" ? "blocked" : "failed");
    report({ result: statusKey, error: String(e) });
  }
}

function stop() {
  recorder?.stop();
}

/** Turns the slices into the WAV to send. `facts` are times in seconds, and how the phone's sound was at the end. */
async function finish(slices, length, facts) {
  show("loading");
  let peak = 0;
  let error;
  try {
    if (!facts.heard) return show("silent");
    const whole = new Float32Array(length);
    let at = 0;
    for (const slice of slices) {
      whole.set(slice, at);
      at += slice.length;
    }
    // decodeAudioData filters as it lowers the rate. Playing the sound into a 16 kHz context doesn't, and makes an "s" harsh.
    const lowered = await new OfflineAudioContext(1, 1, RATE).decodeAudioData(wavBytes(whole, facts.rate).bytes);
    const wav = wavBytes(lowered.getChannelData(0));
    peak = wav.peak;
    if (peak < 0.01) return show("silent");
    keep(wav.bytes);
    // Pure silence at the end is most likely a microphone that stopped, but some headsets send it in a pause.
    unsent.cutShort = facts.saved < facts.clock - 1 || facts.heard < Math.max(facts.clock - 3, facts.clock / 2);
    show("review");
  } catch (e) {
    error = String(e);
    show("failed");
  } finally {
    report({ result: unsent?.cutShort ? "cutShort" : statusKey, ...facts, peak, error });
  }
}

async function send() {
  pauseAll();
  show("sending");
  const sleep = stayAwake();
  const { status, error } = await call(`/family/messages/${unsent.id}`, () => null, {
    method: "PUT",
    body: unsent.bytes,
    signal: AbortSignal.timeout?.(600_000),
  });
  sleep();
  if (status === 200 || status === 201) {
    keep(null);
    show("sent");
    const now = await askMe();
    if (me && now.content) {
      me.can_send = now.content.can_send;
      if (!me.can_send) show("sentLast");
    }
  } else if (error === "limit") {
    if (me) me.can_send = false;
    show("limit");
  } else if (error === "bad audio" || error === "too large") {
    keep(null);
    show("unusable");
  } else {
    show(status === 0 ? "offline" : "notSent");
  }
}

function useLanguage(next) {
  lang = next;
  try {
    localStorage.setItem("language", next);
  } catch {}
  render();
}

onPress("reload", load);
onPress("send", send);
onPress("record", async () => (recorder ? stop() : start()));
// Not onPress: Stop must work while this loads.
$("child-reload").addEventListener("click", () => {
  loadChildMessage();
  focusMain();
});
$("en").addEventListener("click", () => useLanguage("en"));
$("it").addEventListener("click", () => useLanguage("it"));

addEventListener("hashchange", () => location.reload());
addEventListener("pagehide", stop);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && wellFormed && idle()) refresh();
});
addEventListener("beforeunload", (e) => {
  if (!recorder && !unsent) return;
  e.preventDefault();
  e.returnValue = true; // still needed by browsers from before 2024
});

// Kept by the browser, so that Record works without a connection too.
if (canRecord) fetch("recorder.js").catch(() => {});
if (wellFormed) load();
else render();
