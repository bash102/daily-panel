# Pi ↔ cloud sync protocol (M8)

The sync protocol between the box (`zozobox/sync/`) and the Cloudflare Worker (`cloud/worker/`), and the routes the private message page uses. This file describes what both sides actually implement. The dashboard (M9) and anything else that talks to the cloud must follow it.

## Transport and auth

- **Base URL:** `ZOZOBOX_CLOUD_URL` on the Pi. It is the worker's `PUBLIC_BASE_URL`, for example `https://zozobox.example.workers.dev`.
- **Auth:** every `/api/*` request carries `Authorization: Bearer <BOX_TOKEN>`. On the Pi the token comes from `ZOZOBOX_BOX_TOKEN`. The worker compares it in constant time. A missing or wrong token gets `401 {"error":"unauthorized"}`.
- **Timestamps:** ISO 8601 with an explicit zone.
  - The Pi sends UTC with milliseconds, e.g. `2026-11-25T15:00:00.123Z` (`zozobox.sync.iso_utc`).
  - The worker accepts any offset and any number of fractional digits. It stores and returns `Date.toISOString()` form (UTC, milliseconds, `Z`).
- **Errors:** JSON `{"error": "..."}` with a status code:
  - 400: bad key or query
  - 401: auth
  - 404: no such object or route
  - 405: wrong method
  - 413: body over 50 MB
  - 422: invalid control command

## Keys

Archive keys are media-relative paths, the same strings the Pi's `Store` uses under `media/`. Examples:
- `recordings/child_user/2026/11/25/101500123-ab12cd34.wav`
- `prints/2026/11/25/101500123-letter.png`
- `content/story/2026/11/25/<id>/...`
- `content/index/<id>.json`
- `mood/...`

A valid key:
- is 1 to 512 characters from `[A-Za-z0-9._~+=@,-/]`
- does not start or end with `/`
- has no empty, `.` or `..` segments, and no backslashes

| Prefix | PUT (Pi writes) | GET (Pi reads) |
|---|---|---|
| `recordings/child_user/`, `prints/`, `mood/`, `content/`, `phrases/`, `events/`, `logs/`, `control/` | yes | yes |
| `recordings/allowed_callers/` | **no** (the worker writes these) | yes |
| `recordings/grandma/` (old, see below) | **no** | yes |

In the URL path the key is percent-encoded segment by segment (slashes kept), and the worker decodes it. An encoded `..` is still rejected.

## Old names

The box and the worker used to name these after people. Nothing already stored is moved, so these old names keep working:

| Old | New | Still accepted |
|---|---|---|
| `recordings/grandma/` | `recordings/allowed_callers/` | read only; the box still imports these keys. When nothing is stored under the old key, the worker serves the same key under the new prefix |
| `GET /api/grandma/messages` | `GET /api/allowed_callers/messages` | same rows, but keys under the new prefix are returned with the old one |
| `grandma_since`, `grandma_imported`, `grandma_skipped`, `grandma_failures` in `sync_state.json` | `caller_*` | read; the new names win |
| worker secrets `GRANDMA_NUMBER`, `GRANDMA_PIN` | `REPLY_CONTACT_NUMBER`, `CALLER_PIN` | used when the new one is unset |

A box from before the rename refuses `recordings/allowed_callers/` keys and would skip those messages for good. That is why the worker answers its old path with old keys and serves the audio under them: the old box imports messages the new worker recorded. The other way round, a new box keeps the child's recordings and their commands queued until an old worker is updated. Update the worker first all the same, in the order given in docs/DEPLOY.md, "Changing over to the generic names".

## Endpoints

### `PUT /api/objects/<key>`
The body is the raw bytes, and `Content-Type` is stored with the object. The call is idempotent: a repeated PUT overwrites the object with the same bytes.

Response `200 {"ok": true, "key": "...", "bytes": N}`.

For keys under `control/` the body must be JSON. It is validated first: an invalid command gets a 422 and is not stored. It is then stored in R2 like any other object **and** applied. The response is `200 {"ok": true, "key": "...", "applied": true|false, "result": "..."}`.

### `GET /api/objects/<key>`
The object's bytes with their stored `Content-Type`. `404` if it is missing.

### `GET /api/allowed_callers/messages?since=<ISO>&limit=<n>`
The callers' archived messages with `recorded_at >= since`. The bound is **inclusive**. With no `since`, it returns all of them.

The response is ordered oldest first (newest last), up to `limit` messages: the default is 50 and the maximum 200. The id is Twilio's RecordingSid, or `web_` and 32 hex characters for a message from the [message page](#the-message-page).

```json
[{"id": "RE…", "key": "recordings/allowed_callers/2026/11/25/RE….wav", "recorded_at": "2026-11-25T14:59:45.000Z", "duration_s": 15,
  "caller_id": "3f2a…", "caller": "+15555550123", "caller_name": "Grandma-La"}]
```

`caller_id`, `caller` (E.164) and `caller_name` say who left it, as listed when the call or upload was let in. All three are `null` on messages from before the caller list. `caller` is also `null` for a caller without a number. While no list is saved, `caller_id` is `default`.

The audio is WAV: 8 kHz as Twilio recorded it, or 16 kHz from the message page. Download it with `GET /api/objects/<key>`.

**Archive format (SPEC 7.3: WAV in v1).** The archive keeps voice audio as WAV: callers' as they arrived (`audio/wav`: Twilio's 8 kHz original, or the page's 16 kHz upload), the child's as the engine saves it. Twilio's `<Play>` cannot play Opus, the worker cannot transcode (there is no ffmpeg in Workers), and the messages are short, so storage stays well within R2's free tier.

### `GET /api/child_user/messages`
The worker's view of the child's replies, at most the last 50:

```json
[{"rec_id", "status", "recorded_at", "publish_at", "published_at", "withheld_at", "sms_sent_at"}]
```

`status` is one of `pending`, `published`, `withheld` or `superseded`.

### `GET /api/phone/rejected?since=<ISO>&limit=<n>`
Calls that were turned away because the number is not listed. `since` (inclusive), `limit` and the order work as for the callers' messages. The id is Twilio's CallSid, and `caller` is `null` for a hidden number. The worker deletes rows after 90 days.

```json
[{"id": "CA…", "caller": "+15555550199", "called_at": "2026-12-21T15:00:00.000Z"}]
```

### `POST /api/transcribe`
The body is a WAV clip of up to 5 MB. The answer is `{"text": "I'm happy."}`, with an empty `text` when nobody speaks. The worker runs Whisper on it and keeps neither the clip nor the text. An empty body is `400`, one over 5 MB `413`, and `500` means the model failed.

### `GET /api/config`, `GET /api/health`
- `/api/config` returns the config the worker is using (the defaults until the Pi pushes one), `phone_number`, the number callers dial (`TWILIO_FROM_NUMBER`), and `message_page`, the message page's address (`<PUBLIC_BASE_URL>/messages/`). The dashboard shows the number, and puts a new link's secret after the address: `<message_page>#<secret>`. A worker without the page sends no `message_page`.
- `/api/health` returns `{"ok": true, "now": "<ISO>"}`.

## Control commands (`PUT /api/objects/control/...`)

| Key | Body | Effect |
|---|---|---|
| `control/config.json` | `{"quiet_hours": {"start": "HH:MM", "end": "HH:MM"}, "timezone": "<IANA>", "review_delay_s": <int 0..604800>, "child_name": "<name>", "phone_line": {"callers": [{"id", "name", "number", "hold", "per_day", "link"}], "reply_contact": "<id>" or null}}` | Replaces the worker's config. `child_name` and `phone_line` are optional (see below). Defaults until the first push: 19:00–07:00, `America/New_York`, 3600, `the child`. |
| `control/child_user/<rec_id>.json` | `{"action": "new", "rec_id", "media_key", "recorded_at", "duration_s", "approved"}` | Registers a pending message from the child. `approved` is optional: the box sends `true` for a message a parent approved on the box and omits it otherwise. An `approved` that is not a boolean is refused with 422, and a worker from before the field ignores it. `rec_id` must match the key and be `[A-Za-z0-9_]{1,100}` (the store uses uuid hex). `media_key` must be under `recordings/child_user/`. `duration_s` is a number or null. |
| `control/child_user/<rec_id>-withhold.json` | `{"action": "withhold", "rec_id"}` | Never publish it. If it is already published, unpublish it. Final. |
| any other `control/...` | any JSON | Stored, not applied (`applied: false`). |

`child_name` is what the phone line and the text call the child. When it is absent (a box from before the setting) the name is `the child`, which is also what the box sends while no name is saved. When present it must be a string of 1 to 30 characters after trimming, with no control characters or line breaks, or the whole config is refused with a 422. The Pi also normalizes it to Unicode NFC and collapses runs of spaces before saving it.

`phone_line` is who may call and who hears the child's messages:
- At most 20 `callers`. An `id` is `[A-Za-z0-9_]{1,64}` and never `default`. A `name` follows the rules of `child_name`. A `number` is E.164 (`+` and 7 to 15 digits) and not one of the numbers Twilio reports for hidden callers, or `""` for a caller without one, who can't call. Ids are unique, and so are numbers that are not empty.
- `link` is the SHA-256 of the secret in the caller's private link, as 64 lowercase hex characters, or `null`. It is optional and unique. The secret itself is never part of the config.
- The box also sends each caller's `hold` (a boolean: their messages wait for a parent's OK) and `per_day` (a whole number 1 to 20, or `null` for no limit). The worker ignores `hold`. It keeps `per_day`, returns it on `GET /api/config`, and refuses a config with any other value with a 422; a caller without the field has no limit. Messages from the message page count too. At the limit the worker takes no more from that caller, by phone or page, until the next day in `timezone`.
- `reply_contact` is a listed caller's id, or `null` for nobody.
- Anything else, an explicit `"phone_line": null` included, refuses the whole config with a 422. The error never quotes a number.
- When it is absent (a box from before the caller list) or the list is empty, the worker uses `REPLY_CONTACT_NUMBER` as the only caller and the reply contact, under the name Grandma-La.
- A stored list that no longer parses closes the line and the message page, and stops publishing and texting, until the box sends a good one. `GET /api/config` then shows `null`, so the box sends its list again.

### Registering a message ("new")
- Repeating a "new" is a no-op (`result: "exists"`).
- If a withhold for that id arrived first, the message stays withheld (`result: "withheld"`).
- **Single live slot:** a newer message marks older *pending* ones `superseded`. A message recorded before an existing pending or published one is registered as `superseded` straight away. Superseded messages are never published.

### Review and publish (worker cron, every 5 minutes)
- `publish_at` = `recorded_at` + `review_delay_s` of review clock. The review clock only runs **outside quiet hours**, which are evaluated in `timezone` and may span midnight (start inclusive, end exclusive; start = end means never quiet).
  - A message recorded during quiet hours starts its clock when they end.
  - A window that runs out exactly at the start of quiet hours publishes when they end.
- `publish_at` is recomputed on every run, so a config change applies to messages still pending.
- A message registered with `"approved": true` has a review delay of 0: it is due at once, and still never publishes during quiet hours.
- A message publishes when all of these hold:
  - `now >= publish_at`
  - it is not quiet hours now
  - its `media_key` object exists in R2. The "new" command may arrive before the audio; the message then waits for it.
- On publishing, the worker texts the reply contact "New message from <child_name>! Call <TWILIO_FROM_NUMBER> to listen." once per published message (retried up to 5 times on failure, to whoever is the reply contact by then). With no reply contact at that moment, or one without a number, nobody is texted about that message, then or later.
- The reply contact's "press 1", and their message page, play the newest (by `recorded_at`) published, non-withheld message. After a withhold, they hear the previous published one. The worker doesn't know whom a message was for. The box withholds the earlier ones when someone else becomes the reply contact (see "Dashboard (M9) obligations").

## The message page

The worker serves a page at `/messages/` (the files in `cloud/worker/public/messages/`), where a caller leaves a message without calling, and the reply contact also hears the child's. A private link is `<message_page>#<secret>`. The secret is 32 random bytes as 43 base64url characters; the box makes it and saves only its hash (`link`). Browsers don't send the part after `#`, and the page sends the secret only as `Authorization: Bearer <secret>`. No PIN is asked, even with `REQUIRE_PIN` on.

A missing or unknown secret gets `401 {"error":"link"}` on every route. A stored list that no longer parses gets a `500`.

| Route | Answer |
|---|---|
| `GET /family/me` | `{"name", "child", "can_send", "can_listen", "child_message_at"}`. `can_send` is false at the daily limit. `can_listen` is true for the reply contact. `child_message_at` is when the child's latest published message was recorded, and `null` when there is none or `can_listen` is false. |
| `PUT /family/messages/<id>` | `201` when the message is stored, `200` when this caller already stored that id. |
| `GET /family/child-message` | The child's latest published message as `audio/wav`. `403` for anyone but the reply contact, `404` when there is none. |
| `POST /family/log` | How a recording went on the caller's phone, up to 2,000 bytes of JSON: its result, times in seconds and how loud it was. Never its sound. It goes only to the worker's log, with the caller's id and browser. |

An upload:
- The id is `web_` and 32 lowercase hex characters, else `400`. The page makes one for each recording, so sending again can't store it twice. An id another caller used gets `409`.
- The body is a PCM WAV, mono, 16-bit, 16,000 Hz, with a plain 44-byte header. Over 3,840,044 bytes (120 s) gets `413`, anything else that doesn't match `400`.
- A caller can send `per_day` messages a day, or 20 without a `per_day`. Calls and page messages both count, and midnight is in `timezone`. At the limit the answer is `429 {"error":"limit"}`. Without a `per_day`, calls themselves have no limit. An upload is checked when it starts and again when it has arrived, so only messages stored within moments of each other, or a call that was already recording, can go over.
- It is stored as `recordings/allowed_callers/YYYY/MM/DD/<id>.wav`, using the box's local date, and listed with the callers' messages. The box imports it like a call.

## What the Pi sync client does (`zozobox/sync/`)

`SyncClient(store, base_url, token, clock=None, *, transport=None, normalizer="auto", ...)`. `run_once()` makes one pass and returns a `SyncReport`. `run(stop)` loops: a pass every 30 s. While offline or failing, the interval doubles up to 600 s (the exponent is capped, so the loop runs forever).

The Store must be opened with `recover_outbox=True` in this process, and only in this process.

Each pass:

1. **Config.** `{quiet_hours, timezone, review_delay_s, child_name, phone_line}` from `store.settings`. When it differs from the config last queued, the client queues `control/config.json` in the outbox. The last one queued is kept in `sync_state.json`, so a restart does not queue it again; without that file the first pass does. The log names only the settings that changed, never their values.
2. **Announce.** Each new **live** recording in the `child_user` slot gets a `control/child_user/<rec_id>.json` "new" command queued in the outbox:
   - `media_key` is the recording's media path, which the engine already queued for upload.
   - `recorded_at` is the recording's `created_at`.
   - Superseded or withheld recordings are not announced.
   - A held recording (`child` in the `holds` setting) is not announced either, but its audio still uploads for the archive. Once a parent approves it, the next pass announces it with `"approved": true`, however old it is by then, unless a newer one is live or was itself replaced.
   - Each id is announced once (tracked in `sync_state.json`).
3. **Upload.**
   - **Withholds first.** Every pending `control/child_user/<id>-withhold.json` is sent before anything else, ignoring its backoff. A withhold must reach the cloud before the review window can end (SPEC 2.2.4), even right after a long outage. While the withhold of a newer (or purged) message from the child is unconfirmed, an older one is not announced to the cloud: it would be filed as superseded for good.
   - **Stale "new" commands are dropped.** Just before a `control/child_user/<id>.json` "new" command is sent, the client looks the recording up. Only the current live reply can be announced. Replaced, withheld and purged replies are dropped on retry. Audio uploads for archival are separate.
   - Then the client claims outbox batches:
   - File items are sent with `PUT` as raw bytes, with the item's `content_type`, or a type guessed from the file name.
   - JSON records are sent with `PUT` as JSON (`application/json`).
   - A 2xx answer normally means `mark_done`. Withhold commands also require the matching key, `ok: true`, `applied: true` and `result: "withheld"`. "New" commands require `applied: true`, with any `result`: a worker from before the rename stores the new key without applying it. Without that confirmation the command stays queued: a withhold is sent again on the next pass, a "new" after the normal backoff.
   - When the box is offline, only the item that was actually tried is marked failed. The rest of the batch goes back to the queue, due now, with its attempt count unchanged, and the pass skips its remaining network steps.
   - A 401/403 stops the batch the same way.
   - A file that no longer exists locally is closed out with a warning, because it can never upload.
4. **Config check.** `GET /api/config`. The client keeps `phone_number` and `message_page` for the dashboard. When the worker reports another config than the box's (a caller's `hold` doesn't count, because only the box uses it), the client queues it again: never while one is still waiting to upload, and at most once an hour. A worker that does not report `phone_line` is too old to store it, so the check is skipped.
5. **Caller messages.** `GET /api/allowed_callers/messages?since=<watermark minus 2 hours>`, in pages of 50. `recorded_at` is when a call's recording started, or when a page message arrived, so a long call, or one the worker had to copy again (it retries for about an hour), can appear after a newer one. Such a message is still imported: it goes live, or is archived as superseded when a newer message from the same caller is live. A message is skipped when its id was imported before. The client checks, in order: the `caller_imported` ids in `sync_state.json`, the store, and the `recording` events with `source: "cloud"` in the store's event log. Events survive a purge, so a message the parent purged never comes back, even when `sync_state.json` is lost. Each new message is handled like this:
   - The client downloads it and loudness-normalizes it to -16 LUFS, 48 kHz mono WAV (`zozobox.audio.loudness.normalize`, when ffmpeg is present). If normalizing fails, it keeps the original audio.
   - It writes the audio to `media/<key>`, i.e. `media/recordings/allowed_callers/YYYY/MM/DD/<id>.wav`.
   - It calls `store.recordings.put(Slot.ALLOWED_CALLERS, key, rec_id=id, created_at=recorded_at, duration_s=..., caller_id=..., meta={"source": "cloud", "key": key, "caller_id": ..., "caller": ..., "caller_name": ...})`. The new message is live and supersedes that caller's previous one only, and the messages (red) button's LED shows it as unheard. A message older than that caller's live one is archived as superseded. No `caller_id` and `default` count as the same caller. When that caller's messages are held (the caller's `hold`; no `caller_id` and `default` could be anyone, so they are held if any listed caller is), it is stored as `held` instead: it changes nothing on the box until a parent approves it.
   - It logs a `recording` event.
   - The watermark is the newest `recorded_at` handled. It advances per message and never goes back, so a failed download is retried next pass.
   - Offline, 408, 429 and 5xx errors are retried forever. A failure that retrying cannot fix (another 4xx such as a 404 for a missing object, a key outside `recordings/allowed_callers/` and `recordings/grandma/`, an empty body) is retried for 3 passes. After that the message is recorded in `caller_skipped`, reported once as an error, and the watermark moves past it, so newer messages still arrive.
6. **Rejected calls.** `GET /api/phone/rejected?since=<watermark>`, in pages of 50 and at most 4 pages a pass. Each new call becomes a `phone_rejected` event `{call_id, caller, called_at}`, at most 200 per box day. A 404 (a worker from before the caller list) is ignored.
7. **Status.** `GET /api/child_user/messages`. When the Worker still lists a locally replaced reply as pending, the client requests withholding in the same pass. This covers a replacement that was itself withheld before sync. A previously uploaded reply can still publish before the Worker receives the cancellation. An acknowledgement cannot undo earlier playback or SMS. For each `published` reply, the client calls `store.recordings.mark_published(rec_id, at=published_at)`.

`zozobox.sync.load_status(data_dir)` returns the last pass's summary for the dashboard: `last_run_at`, `last_ok_at`, `online`, `last_error`, totals, `phone_number` (from the config check; the last one stays when the worker sends none) and `message_page` (from the same check; `null` when the worker sends none).

### Dashboard (M9) obligations

- **Withholding the child's reply.** Do both:
  1. call `store.recordings.withhold(rec_id)`
  2. queue the command in the outbox: `zozobox.sync.enqueue_withhold(store, rec_id)`, which is `store.outbox.enqueue("control/child_user/<rec_id>-withhold.json", record={"action": "withhold", "rec_id": rec_id}, content_type="application/json")`
- Never call the worker directly. The sync client uploads the command.
- Deleting a caller's message is local only (`store.recordings.withhold`). The archive keeps it.
- Settings changes, the caller list included, need no action. The next pass notices them and pushes `control/config.json`.
- Keep a caller's `id` and `link` while the name stays the same, also when the number changes. The messages belong to the id. A new name is someone new: a new id and no link.
- The child's recordings carry `to` and `to_id` in their `meta`: who they were recorded for. When the reply contact becomes someone else, withhold every earlier one with both steps above, not only the newest: the cloud plays the newest published message that isn't withheld. Queue this in the transaction that saves the list, because each pass sends withholds before the new `control/config.json`. A withhold that fails doesn't hold the config back, or a removed caller or a link that was turned off would keep working. It is tried again on every pass.
- Creating, replacing or turning off a link changes the caller's `link` in `phone_line`, so the next pass pushes it. Show a new secret once, and never store or log it.
- The dashboard reads rejected calls from the `phone_rejected` events, not from the worker.
- Phone numbers and names in `phone_line`, message `meta` and `phone_rejected` events must not reach a log. Nor may a link's secret or hash.

## The caller line: PIN lockouts

**This applies only while the worker's `REQUIRE_PIN` is exactly `"true"`.** It is off by default: listed callers are let in without a PIN. Callers who are not listed are turned away before the PIN either way.

- SPEC 7.2: 3 wrong PINs from one number within an hour lock that number out for an hour, and the parent gets one text.
- Beyond the SPEC, a line-wide limit guards against guessing from many numbers: `GLOBAL_PIN_FAILURE_LIMIT` (default 10) wrong PINs from anyone in an hour lock the line for an hour and text the parent.
- The line lock **never applies to `REPLY_CONTACT_NUMBER`** (the secret, not the reply contact chosen on the dashboard; compared by digits, with or without +1). Other callers therefore cannot lock that number out of the line. That number still has its own 3-try lock.
- Trade-off: caller ID can be spoofed. A caller spoofing that number gets only that number's 3 tries per hour. They can also lock that number for an hour, which SPEC 7.2's per-number rule allows anyway.
- `GLOBAL_PIN_FAILURE_LIMIT=0` turns the line-wide lock off.

## Running it

```bash
export ZOZOBOX_CLOUD_URL=https://zozobox.example.workers.dev
export ZOZOBOX_BOX_TOKEN=...            # = the worker's BOX_TOKEN secret
export ZOZOBOX_DATA_DIR=~/.local/share/zozobox   # the default when unset
python -m zozobox.sync once -v          # one pass; exit 0 ok, 2 errors (still queued), 3 config/store error
python -m zozobox.sync run              # loop until SIGTERM/SIGINT (--interval, --max-backoff)
```

On the box, the supervisor (`python -m zozobox.run`, the pi-ops unit `app-zozobox`) runs `sync run` with the env file's values and skips it while they are missing or placeholders (docs/DEPLOY.md).
