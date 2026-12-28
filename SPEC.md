# Button Box: Specification (v1)

> **Name:** The child's grandmother is called **Grandma-La**. Everything the box, the phone line, the texts and the dashboard say or show uses that name. Code, file paths, config keys and secrets use role names instead (`messages`, `allowed_callers`, `child_user`, `REPLY_CONTACT_NUMBER`, `CALLER_PIN`; old names still accepted are listed in [docs/SYNC.md](docs/SYNC.md)). The child's name is a setting, empty until a parent enters it (section 8).

Interactive button box for a toddler, age 2–3, running on a Raspberry Pi 3.
Design principle: every interaction is a single press, and the box must survive slapping.

## 1. Hardware

| Part | Decision |
|---|---|
| Computer | Raspberry Pi 3 |
| Buttons | 4 illuminated arcade buttons: red, green, blue, yellow. Wired straight to Pi GPIO using internal pull-ups (no MCP23017). |
| Button LEDs | Reworked from 12V to 5V (swap or bypass the built-in resistors), PWM dimmed. |
| LED driver | **Adafruit PCA9685 16-channel 12-bit PWM breakout (#815)**, https://www.adafruit.com/product/815. Talks to the Pi over I2C (address 0x40) using `adafruit-circuitpython-pca9685` via Blinka. Generates its own PWM, so the Pi's 2 hardware PWM channels (shared with the 3.5mm jack) stay free. A breakout rather than a HAT, so the GPIO header stays free for the buttons (and an optional future hook switch). See the wiring below. |
| Handset | **Native Union POP Phone (USB-C)**, purchased. Earpiece and mic in one USB audio device. Connects to the Pi 3 through a USB-C(female) to USB-A(male) adapter. **No hook switch in v1**: the box can't tell whether the handset is lifted, so speech always plays on both the handset and the box speaker. Its 3.2m coiled cord must be shortened, or held inside the box, to the ≤30cm limit. Its pick-up/hang-up button may show up in Linux as an input key; that's unverified, and if it does it will be ignored or used as a parent shortcut. Optional later upgrade: an Adafruit magnetic contact switch (#375, ~$4) under the handset rest, with a magnet on the handset, on one GPIO input. |
| Box speaker | Secondary speaker used as speakerphone and for chimes. Driven from the Pi's 3.5mm jack (ALSA card `Headphones`) into an externally powered amp; a USB DAC is the optional upgrade if hiss is a problem (docs/BRINGUP.md). |
| Parts list | [docs/BOM.md](docs/BOM.md). |
| Printer | Brother QL-800, continuous 62mm paper (no stickers). Driven with `brother_ql`. |
| Power | One 5.1V 3–4A supply for the Pi and LED driver; the printer uses its own adapter. No read-only overlay root (it would discard pi-ops' deploy state on reboot); pulling the plug is made safe by SQLite WAL and atomic writes, with an optional separate data partition (docs/DEPLOY.md). |
| Enclosure | Wall-mounted. Printer inside the box behind a ~5mm finger-proof slot with a parent-access lid and ventilation. Handset on a coiled cord no longer than 30cm, with strain relief. |

### 1.1 LED driver wiring (PCA9685)
- **VCC (logic) → Pi 3.3V.** The board's I2C pull-ups then go to 3.3V, which is safe for the Pi.
- **V+ and the LED anodes → 5V rail.** Do not power the logic from 5V.
- **Each LED cathode → a PWM pin (channels 0–3).** The pins sink current. The outputs tolerate 5.5V and sink up to 25mA each.
- **Outputs in open-drain mode** (OUTDRV = 0 in the MODE2 register). In the default totem-pole mode, an "off" pin drives 3.3V, which leaves ~1.7V across the LED and can make it glow faintly. Check the OUTDRV/INVRT table in the NXP datasheet. If brightness comes out inverted, fix the duty cycle in software.
- **LED current:** keep it at ~10–20mA. Each output already has a 220Ω resistor on the board, so size the reworked LED resistors with that included: R_total = (5V − Vf) / I.
- **PWM frequency:** ≥ 1kHz to avoid visible flicker (the PCA9685 goes up to ~1.5kHz).
- **Why not the AW9523:** its LED supply has to match its logic supply. On the Pi that means 3.3V, which leaves blue LEDs (Vf ~3.0–3.2V) with too little headroom.

## 2. Buttons

### 2.1 Print — rotation: Letter → Weather → Mood → Coloring page → (loop)
Each item is a multi-step audio sequence that ends in a print.
- **Letter of the day:** announce the letter → repeat-after-me vocabulary ("B… ball! Can you say ball?"; prompt + pause, no speech recognition) → print a letter card with a drawing to color.
- **Weather:** spoken summary ("Sunny and cold, wear your jacket") → print a weather icon. The location is set on the dashboard.
- **Mood:** "How are you feeling?" → record until the child stops talking (or for 5 s if they say nothing) → cloud speech-to-text matches the answer to one of **happy, mad, sad, neutral**.
  - Recognized: "You feel happy!" → print that face.
  - Spoke but not recognized: ask once more → print all four faces, log `unknown`.
  - Silent: print all four faces.
  - Print pressed while the box listens or works out the answer: print all four faces right away. Anything said is recognized later.
  - Offline: queue the audio, recognize it later, keep the original timestamp.
  - Every run is logged with its audio, transcript, label and source. The first mood of the day counts as "today's mood".
- **Coloring page:** a generated line-art page.

**Print rules**
- Pressing Print while an item is playing does nothing, except to skip the wait for a mood answer. The next press after the item finishes moves to the next item. An item prints only if its sequence completed.
- Each item prints at most **once per day**. After that the item still plays its audio, as often as he likes, and skips the print.
- The rotation restarts at Letter each morning.
- Reprints from the parent dashboard are unlimited, don't count toward the daily limit, and are archived as separate print events.

### 2.2 Messages (red button): voicemail
1. A press plays one message, after "A message from <name>!". Messages not heard yet come first, newest first. After those, each press plays the next caller's message, newest first, and then starts over. Each box day starts from the newest again.
   - The box keeps one message per caller. A new one replaces only that caller's older one.
   - Without a recorded or approved clip of the name, the message plays without the announcement.
   - With no messages, a press only clicks.
2. While a message or its announcement plays, red acts when it is let go:
   - A **press** skips to the next message. If there is no other message, it stops.
   - A **hold** of 1s stops. The next press starts over: unheard messages first, then the newest.
3. Playing messages never starts a recording. The box records a message from the child when the child **holds red for 3s**, or when a parent asks with "Record a message" on the dashboard:
   - Red held for 3s stops a message that is playing. If that press had just started it, it stays unheard. The press that ends the child's recording or declines the invite doesn't start another one. In quiet hours, while the microphone or speaker is still busy, or with nobody chosen to hear the child's messages, holding red records nothing, and the box says why.
   - It says "Let's send a message to <name>! Talk after the beep.", beeps and records. Without a clip of that sentence it only beeps.
   - Red during the invite cancels. Red during the recording stops and saves. Another button cancels the invite, or saves the recording, and then does its own thing. Recording also stops at the dashboard-set cap (default 30s, max 5 min).
   - An empty or silent recording is discarded and the previous message is kept.
   - The box says how it went: saved, saved in place of the last one, nothing heard, failed, or cancelled with red.
   - If the box is busy, a parent's request waits, for at most 5 minutes. If the child holds red meanwhile, that recording is the one the parent asked for. It is dropped in quiet hours, when nobody is chosen to hear the child's messages, when the box restarts, and when the parent buttons (red and yellow) are held.
4. The child's new message replaces the old one in the single live slot. After a **1-hour** review window, measured from recording time, it is published to the phone line and the reply contact's private page (7.2), and the reply contact gets a text if they have a number. A parent can delete it during the window. The cloud enforces the window. A message a parent approved on the box, when the child's messages wait for approval, has no window; quiet hours still apply.
5. Callers' messages play without review, unless a parent has set that caller to **Wait for my OK**. Parents can withhold them on the dashboard.

### 2.3 Soundboard
- Plays a random clip from a bundled starter pack (CC0 animal sounds, silly voices, songs).
- Avoids repeating recent clips.
- Pressing again plays the next clip.

### 2.4 Story
- A ~60s story with the child as the main character, generated overnight.
- Pressing again skips to the next chunk.
- Today's story replays as often as he likes.
- **Content rules:** age appropriate for 2–3, teaches good values, never scary, focused on positive experiences.

## 3. Interaction rules (slap-proofing)
- 20ms debounce.
- When several buttons are hit at once, the first one wins.
- All buttons are ignored for about 1s after an action starts, except that a press still counts once its button alone has been held for 3s. Within that limit, pressing a different button switches to it, subject to the rules above.
- Repeated presses of the same button skip at most about once per second, except on Print (see 2.1).
- Every accepted press plays a short click on the box speaker.
- One bell rings on the box speaker when a caller's new message can be played, so after a parent's OK if it needs one. Several that arrive together ring once. While the box plays or records, the bell waits. Messages that reach the box in quiet hours don't ring, also not later or when a parent approves them: red pulses for them.
- Red waits for the release while a caller's message plays, so that a hold can stop it, and red held for 3s records (see 2.2). Everything else acts on the press.
- Holding red and yellow for 5s is a hidden parent gesture for safe shutdown and a network-status chime.

## 4. LEDs
| State | Meaning |
|---|---|
| Gentle pulse, the slowest | Something new: a caller's message not heard yet, unheard story, a Print item not yet printed today. |
| Dim steady | Available. Soundboard is always dim. |
| Slow pulse | Playing |
| Fast pulse | Recording |
| Off | Quiet hours |

Pulse times: `LedConfig` in `zozobox/config.py`.

## 5. Audio
- Speech plays on both the handset earpiece and the box speaker. Chimes play on the box speaker only.
- The box speaker mutes while the mic is recording, to avoid echo and feedback.
- All audio is loudness-normalized to -16 LUFS.
- Each output has a fixed hardware/ALSA volume ceiling that is hearing-safe (about 75–80 dBA at the earpiece). The dashboard has one volume per output (handset, speaker); each adjusts only below its ceiling.

## 6. Quiet hours
- Set on the dashboard.
- LEDs off, no printing, Story blocked.
- A press plays one soft "Shh, the box is sleeping" clip, at most once every 5 minutes. Holding red for 3s plays it each time. Presses are logged.
- A parent's request to record a message is dropped, not kept for later.
- The review window of the child's message pauses during quiet hours.

## 7. Backend

### 7.0 Cloud services (decided)
| Job | Service | Notes |
|---|---|---|
| Story text, letter vocabulary, weather phrasing, mood classification | **Anthropic Claude API**, `claude-opus-5-5` | Python `anthropic` SDK. Adaptive thinking. Mood labels come back through structured output as an enum: happy, mad, sad, neutral, unknown. Enable server-side refusal fallbacks (`fallbacks: "default"`). The nightly job can go through the Message Batches API at half price. |
| Safety check on text **and images** | **Claude** (`claude-opus-5-5`, vision) | An independent second call that reviews each story and each generated image against the content rules in 2.4 and 7.1. A different vendor from the image generator, so one model's blind spots aren't checked by the same model. |
| Coloring pages and letter-card drawings | **OpenRouter** (currently Microsoft's `mai-image-2.7-flash`; `ZOZOBOX_IMAGE_MODEL` changes it) | Prompted for thick black line art on a white background. The Pi converts the result to 1-bit at the QL-800's 62mm / 300 dpi width with Pillow. Claude can't generate images. Read "Data retention" below before changing the model. |
| Text-to-speech (stories, prompts, fixed phrases) | **Azure Speech** HD voice (currently Tiana) | Use one fixed warm, gentle voice everywhere so the child hears one consistent "box voice". Fixed phrases ("Shh, the box is sleeping", "A message from <name>!") are generated once and cached permanently. |
| Speech-to-text (mood answers) | **Whisper** (`whisper-large-v3-turbo`) on Cloudflare Workers AI, through the box's own worker (~$0.0005/min) | The transcript goes to Claude for the mood label. Toddler speech will often fail; the `unknown` path in 2.1 covers that. |
| Archive | **Cloudflare R2** | See 7.3. |
| Twilio relay, review timer, SMS | **Cloudflare Workers** (with R2) | Handles the Twilio webhooks, the private message page (7.2), the caller list, the 1-hour publish timer and the SMS. Works while the Pi is offline. |
| Weather | A free weather API (e.g. Open-Meteo, no key needed) | Fetched daily; Claude turns it into toddler-friendly phrasing. |

**Keys:** reuse the existing Anthropic account (already on the Pi for another project), but create a **separate API key** for the button box in its own Anthropic Console workspace, and set a spend limit there. Give the OpenRouter key a credit limit too. That makes the $30/month cap (7.5) enforceable and the bill traceable.

**Where the nightly job runs:** on the Pi, as a scheduled Python job using the keys above. Generation needs the internet anyway. The Worker only handles Twilio, the message page, R2, timers and speech-to-text.

**Data retention:** Anthropic keeps API data for a limited time for abuse monitoring by default, and doesn't train on it. True zero retention needs its approval. Cloudflare [says](https://developers.cloudflare.com/workers-ai/platform/data-usage/) Workers AI keeps the audio and the text of mood answers only as long as it takes to answer, and doesn't train on them. Drawing requests ask OpenRouter for [zero data retention](https://openrouter.ai/docs/guides/features/zdr), which excludes only content flagged as possible child abuse material and any storage turned on in the account. Unless the account is set to **ZDR only**, OpenRouter also counts providers that keep requests for abuse checks. The Microsoft model is not one of them; Google's are, and may keep flagged requests for up to 90 days. Microsoft [says](https://learn.microsoft.com/en-us/azure/foundry/responsible-ai/speech-service/text-to-speech/data-privacy-security) it doesn't store the text or audio of real-time speech. From the family, only the child's name, the age range, mood clips and their transcripts, and what 7.1 (Privacy) lists are sent.

**Estimated monthly cost:**
- Claude: ~$3–6
- Drawings: about $1 (about 2 per day, $0.01 each)
- TTS: about $1
- Speech-to-text: free tier
- Twilio: ~$2–3
- R2 and Workers: free tier

Total about $8–12/month, under the $30 cap.

### 7.1 Content generation (cloud AI, nightly)
- Pre-generates the story (text + text-to-speech), line art, letter vocabulary and audio. The Pi only plays and prints cached files.
- **Only regenerate what was served.** An unserved story, letter or coloring page carries over unchanged and keeps its "new" LED. One that waits for approval doesn't stop new ones once its kind no longer waits.
- Weather is an inexpensive API call, not generation, so it is refreshed every night or morning regardless.
- **Safety gate:**
  - A fixed safety system prompt.
  - A second AI moderation pass on text and a check of each image for safety, borders and misdrawn subjects.
  - Retry once on failure, then fall back to pre-vetted evergreen content.
  - Failures are flagged on the dashboard.
  - **A parent chooses which kinds wait for approval on the dashboard** before they can be served. A new box holds stories, letter cards, coloring pages, spoken phrases and computer-voice soundboard clips until a parent switches each off; weather cards are not held (they are short, fact-based and still safety-reviewed). Parents can still flag or delete items.
- **Privacy:** AI providers (Claude for writing and review, Microsoft Azure for speech, Microsoft through OpenRouter for drawings) get the child's name and the age range and, for stories and coloring pages only, the caregiver names, comfort things and places a parent enters on the dashboard. The names of the child's friends are used for stories only, which have no drawings. Claude gets the lists; Azure gets what is used from them in the text it speaks, and Microsoft, through OpenRouter, gets what is used in the drawing request. Saved caregiver and comfort-thing names are taken out of drawing requests as they were typed, or with more capitals; part of a name, a plural or a different spelling can slip through, and an everyday lowercase word that is part of its own description ("blanket": "a soft blue blanket") stays. The town name goes to Claude only when a parent presses Suggest places. Coordinates go only to the weather service. The Cloudflare archive (R2) keeps finished stories and coloring pages, with any names and places in them; the lists themselves are not uploaded, and deleting an item on the dashboard does not delete the archive's copy. The callers' names go to Azure, which speaks them. Nothing from the caller list goes to Claude (see 7.2). The AI providers' data retention is in 7.0.

### 7.2 Phone line (Twilio, fully in the cloud)
- A US local number (~$1.15/mo). It works even when the Pi is offline.
- **Only people on the list can leave a message**, by phone from a listed number or with their private link (below). Parents keep the list on the dashboard: up to 20 callers, each with a name (1 to 30 characters) and a phone number, which someone who only uses a link doesn't need. On a call, the number is checked before anything else.
- Anyone else, hidden numbers included, hears "This line is only for family and friends. Contact the child's caretakers for access." and the call ends. Nothing is recorded. The attempt shows on the dashboard.
- Until a parent saves a list, and again when the list is emptied, only the number set up with the worker (`REPLY_CONTACT_NUMBER`) can call. It counts as Grandma-La.
- Callers are greeted by name and leave a message of up to 120s. Then they can listen to it (1), send it (2) or delete it (3) and record a new one. Only deleting loses it: hanging up at any point, or pressing nothing, sends it. It ends with "Thank you! Your message is saved. Goodbye!" The box gets nothing while the caller is choosing.
- Parents can give a caller a daily limit of 1 to 20 messages, counted from midnight to midnight in the box's time zone. Hanging up without a message, or deleting it, doesn't count. Calls and messages from a private link both count. A caller at the limit who calls hears "You've already left your messages for today. Please call again tomorrow!" The reply contact still gets the menu and can hear the child's message.
- A caller is known by name: a new name is a new person. Recordings stay with the old name in the archive, and stop playing on the box and on the phone line. A new number for the same name changes nothing else. The same goes for what the child recorded: only the person it was recorded for can hear it.
- One listed caller, or nobody, is the **reply contact**. Only they get the menu (press 1 to hear the child's latest published message, press 2 to record a new one) and the text when a message is published, if they have a number. With nobody chosen, messages are still published but nobody is texted, then or later.
- **No PIN by default.** With the worker's `REQUIRE_PIN` on, listed callers must also enter a 4-digit PIN; after 3 wrong tries the line hangs up, locks that number out and texts the parents. The PIN code stays until the owner signs off the testing cycle (docs/BRINGUP.md, step 9).
- Accepted risk: caller ID can be faked. Parents see every message on the dashboard and can withhold it.
- Names and numbers are stored on the box and in the family's own Cloudflare account. Names also go to Twilio (greetings) and Microsoft Azure (voice), and numbers to Twilio. A private link's audio doesn't go through Twilio. docs/DEPLOY.md, "Phone line", has the full list.
- The Pi syncs with the cloud in both directions. Twilio's copies are deleted once they are confirmed archived.

**Private message page**, for family who would rather not call, such as relatives abroad who use WhatsApp. It needs no app and no account.
- A parent creates a link for a saved caller in Settings and sends it to that person. They open it in their phone's browser, where the page greets them by name, in English or Italian.
- They record up to 2 minutes, can listen back, and nothing is sent until they press Send. The message reaches the box like a phone message, with the same hold and daily limit. Without a daily limit, at most 20 messages a day can be sent from the page, calls counted.
- The reply contact also hears the child's latest published message there. Nobody else can.
- The link works like a password: whoever has it can use it, without a PIN. It can be replaced or turned off, and it stops when the caller is removed or gets a new name. Each change takes effect at the box's next sync, within about a minute while the box is online. Only a hash of its secret is stored.
- The recordings go from the phone to the family's own Cloudflare account. Neither Twilio nor Meta receives the audio. The protocol and limits are in docs/SYNC.md, "The message page".

### 7.3 Archive (cloud is the primary copy)
- A permanent record of every story, caller's message, recording by the child, mood entry and log event, plus a copy of every print (the rendered image).
- **Cloudflare R2** (the owner's existing account) is the source of truth. The Pi caches recent items and queues uploads while offline.
- Audio is stored as **WAV in v1** (decided at M10). Twilio's `<Play>` cannot play Opus, and the child's messages must stay playable on the phone line straight from the archive (the Worker cannot transcode). At this volume (short voice clips) the R2 free tier covers years of storage. The index keeps metadata. Revisit only if storage grows well beyond that.
- Deleting or overwriting only stops publishing. The archive keeps the item with flags and timestamps, including callers' messages he never heard. **Purge permanently** is a separate action that needs confirmation.

### 7.4 Offline behavior
- The box runs from its cache, uploads wait in a queue, and mood answers are recognized later. The phone line and the message page keep working in the cloud.

### 7.5 Spend cap
- About **$30/month** across AI, speech-to-text, Twilio and storage.
- When it's reached, nightly generation pauses and he gets cached and evergreen content. The dashboard alerts you.

## 8. Parent dashboard
- Hosted on the Pi. Reachable **over Tailscale only** (access limited to parent devices), published with `tailscale serve` by the pi-ops deployment; the dashboard itself listens on localhost. Not reachable on the home network: pi-ops serves apps to the tailnet only, Tailscale gives HTTPS with a real certificate and device-level access control for free, and nothing on the LAN (guests' devices, IoT gadgets) can reach the login or first-run setup page. Parents' phones and laptops run Tailscale. Password required.
- Accepted risk (pi-ops): the whole box, the dashboard included, runs as the pi-ops service user `bash102`, which has passwordless `sudo systemctl` for git-deploy, so it is effectively root, and pi-ops' unit has no sandboxing. A code-execution bug in the dashboard would be root on the Pi. Tailscale-only access, the password and the login limits (per parent, keyed on the Tailscale identity) are what keep it out of reach; the old dedicated, sandboxed `zozobox` user is not available under unmodified pi-ops.
- Features:
  - See what the box prints and says today, before it happens.
  - See the number people call, print a card with it and the child's name, and share it from a phone as a contact file, where the number is labeled "Voicemail". The card isn't archived and doesn't count as one of the day's prints.
  - Listen to every sound the soundboard button can play.
  - Reprint anything.
  - Browse and play the archive.
  - Statistics and the mood log.
  - Review or delete his message, see who left each message, and withhold callers' messages.
  - Ask the box to record a message, and see what became of the request.
  - Approve generated content of the kinds that wait.
- Settings:
  - The child's name (up to 30 characters). Stories, spoken lines, the phone line, texts and the dashboard use it. While it is empty, the dashboard says "your child" and everything else says "the child".
  - The child's last name (optional, up to 30 characters). Only the contact file uses it. It is never sent to the cloud or the AI services, or logged.
  - Phone line: who can call, who hears the child's messages, and each saved caller's private link: create, share, replace, turn off (7.2). A new name, a removal or a new listener asks first. It also shows recent unknown callers.
  - Parental controls: which kinds wait for a parent's approval (7.1).
  - Quiet hours.
  - Weather location.
  - Imperial or metric temperatures on the weather card (default metric).
  - Recording cap (max 5 min).
  - Handset volume and speaker volume (each below its ceiling).
  - Spend cap.
- Shows disk use, sync status and safety-check flags.

## 9. Open items
1. ~~LED driver part selection~~ → decided: Adafruit PCA9685 (#815).
2. ~~Handset~~ → decided: Native Union POP Phone (USB-C), no hook switch in v1. Still to do: confirm Linux detects it as USB audio (`aplay -l`, `arecord -l`) and check whether its button shows up as an input key (`evtest`).
3. ~~Cloud services~~ → decided (see 7.0). At build time: confirm the current OpenRouter image and Workers AI speech-to-text model names and prices.
