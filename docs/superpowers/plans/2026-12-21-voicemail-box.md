# Voicemail Box Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a parent-managed list of callers leave messages, keep the newest one per caller for the red button, and let a parent start the child's message to one reply contact.

**Architecture:** The caller list is a box setting pushed to the worker in `control/config.json`. The worker checks the caller before any prompt and stores who left each message. The box keeps one live message per caller, plays them in rotation, and takes "record a message" requests from the dashboard through its database.

**Tech Stack:** TypeScript Cloudflare Worker (D1, R2, Twilio, vitest), Python 3 (SQLite, FastAPI/Jinja2, gpiod buttons, pytest).

**Spec:** `docs/superpowers/specs/2026-12-21-voicemail-box-design.md`

## Global Constraints

- **Start only after `2026-12-21-generic-names.md` is merged.** All names here are its new names. Branch: `feat/voicemail-box`.
- Unknown or hidden callers hear exactly: "This line is only for family and friends. Contact the child's caretakers for access." Then the call ends. No PIN prompt, no recording.
- Up to 20 callers; names 1 to 30 characters; numbers stored as E.164, US default, unique. `reply_contact` is a listed caller's id or null.
- Only the reply contact can hear the child's messages.
- PIN code and its tests stay, behind worker variable `REQUIRE_PIN` (on only when exactly `"true"`; default off).
- Hold time 1.0 s; stale request 5 minutes; rejected calls kept 90 days.
- Logs mask phone numbers (`maskCaller`). Phone numbers never go to Claude or OpenAI.
- Test commands: as in the generic-names plan.

## Review Focus

- The first saved list leaves out Grandma-La: her calls are now rejected. The settings page says so before the first save (Task 10).
- A press meant to start playback is held for a second: playback must not stop (Task 7).
- Only one message exists and the child presses during it: it stops instead of restarting (Task 7).
- The reply contact is unset when a message is published: nobody is texted, then or later when someone is set (Task 3).
- A caller is removed while on the phone, or the red button is held while a message ends: nothing from a removed caller plays, and the button is not left stuck (Tasks 5 and 7).

---

### Task 1: The `phone_line` setting

**Files:**
- Create: `zozobox/phone_line.py`
- Modify: `zozobox/store/settings.py`
- Test: `tests/store/test_phone_line.py`

**Interfaces:**
- Produces: frozen dataclasses `Caller(id: str, name: str, number: str)` and `PhoneLine(callers: tuple[Caller, ...], reply_contact: str | None)`; `PhoneLine.caller(id) -> Caller | None`; `normalize_number(s: str) -> str` (raises `ValueError`); `parse_phone_line(v) -> PhoneLine`; `dump_phone_line(p) -> dict`; `new_caller_id() -> str` (`uuid4().hex`); `DEFAULT_ID = "default"`; `effective(p: PhoneLine) -> PhoneLine`, which turns an empty list into one caller `Caller("default", "Grandma-La", "")` who is also the reply contact. Setting `phone_line`, default an empty `PhoneLine`.

- [ ] **Step 1: Write failing tests**
  - `normalize_number`: `"(555) 123-4567"`, `"1 555 123 4567"` and `"+15551234567"` all give `"+15551234567"`; `"+442071838750"` is unchanged; `""`, `"12345"`, `"+0123456789"` and `"call me"` raise.
  - Twilio's hidden-caller numbers `+266696687`, `+7378742833`, `+2562533`, `+8656696` and `+86282452253` raise.
  - `parse_phone_line` rejects: 21 callers, two spellings of one number, duplicate ids, the id `"default"`, an empty or 31-character name, a `reply_contact` that isn't listed. It accepts `reply_contact: null`.
  - Save and reload through `store.settings` gives an equal value; `effective` of the default gives the Grandma-La line, and `effective` of a non-empty list returns it unchanged.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement** as above; register the setting in `SPECS`. Ids match `[A-Za-z0-9_]{1,64}`.
- [ ] **Step 4: Run the full box suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat(store): phone_line setting`

### Task 2: Worker stores the caller list and message callers

**Files:**
- Create: `cloud/worker/migrations/0004_voicemail.sql`, `cloud/worker/src/phoneLine.ts`
- Modify: `cloud/worker/src/{time,control,repo,api}.ts`
- Test: `cloud/worker/test/{api,phoneLine}.test.ts`

**Interfaces:**
- Consumes: `sameNumber` from `pin.ts`.
- Produces: `interface PhoneLine { callers: {id: string; name: string; number: string}[]; reply_contact: string | null }`; `BoxConfig.phone_line: PhoneLine | null`; `effectiveLine(cfg: BoxConfig, replyContactNumber: string): PhoneLine`, whose fallback caller is `{id: "default", name: "Grandma-La"}`; `findCaller(line, from: string)`; `replyContact(line)`; `CallerMessageRow` and `/api/allowed_callers/messages` rows gain `caller_id`, `caller`, `caller_name` (null on old rows).

- [ ] **Step 1: Write failing tests**
  - PUT `control/config.json` with a `phone_line`, then `GET /api/config` returns it exactly. Without one, `phone_line` is `null` in the response (the key is present).
  - 422 for: 21 callers, a number not matching `^\+[1-9]\d{6,14}$`, duplicate numbers, an unlisted `reply_contact`.
  - `effectiveLine`: null or empty callers gives the secret's number; an empty secret gives no callers.
  - The old path `/api/grandma/messages` still returns keys under `recordings/grandma/`, and they still download, now that rows have the caller fields.
  - `findCaller`: matches with and without `+1`; `""`, `"anonymous"` and `"+266696687"` match nobody.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Write the migration and code**

```sql
ALTER TABLE config ADD COLUMN phone_line TEXT;
ALTER TABLE caller_messages ADD COLUMN caller_id TEXT;
ALTER TABLE caller_messages ADD COLUMN caller TEXT;
ALTER TABLE caller_messages ADD COLUMN caller_name TEXT;
ALTER TABLE twilio_ingest ADD COLUMN caller_id TEXT;
ALTER TABLE twilio_ingest ADD COLUMN caller TEXT;
ALTER TABLE twilio_ingest ADD COLUMN caller_name TEXT;
CREATE TABLE rejected_calls (
  call_sid TEXT PRIMARY KEY,
  caller TEXT,
  called_at TEXT NOT NULL
);
CREATE INDEX rejected_called ON rejected_calls(called_at);
```

  Keep the old-path key handling in `api.ts` (marked `// old name: remove with the PIN code`) when the rows gain the caller fields: without it an old box skips new messages for good.

- [ ] **Step 4: Run `npm test && npm run typecheck`.** Expected: pass.
- [ ] **Step 5: Commit** `feat(worker): caller list in config`

### Task 3: Worker call flow

**Files:**
- Modify: `cloud/worker/src/{ivr,cron,repo,env,index,deps,api}.ts`
- Test: `cloud/worker/test/{ivr,cron,api}.test.ts`

**Interfaces:**
- Consumes: Task 2.
- Produces: `Settings.requirePin: boolean`; `Repo.addRejectedCall(callSid, caller: string | null, now)`, `rejectedSince(since, limit)`, `pruneRejected(before)`; `GET /api/phone/rejected?since=<ISO>&limit=` returning `[{id, caller, called_at}]`, oldest first, `since` inclusive, `caller: null` when hidden.

- [ ] **Step 1: Write failing tests**
  - Unknown and hidden numbers: the response has the exact sentence and `<Hangup/>`, with no `<Gather>` or `<Record>`; one `rejected_calls` row (Twilio retrying the same `CallSid` adds none); the call is not authenticated, so a menu request hangs up and a recording callback only deletes the recording.
  - A listed caller who isn't the reply contact: "Hi Ava's mom!", then `<Record>`, with no menu and no PIN. A forged `Digits=1` to `/twilio/menu` never returns `<Play>`.
  - The reply contact gets the current two-option menu.
  - `REQUIRE_PIN="true"`: a listed caller gets the PIN prompt, then their own flow; an unknown number is still turned away. `"1"`, `"false"` and unset mean off.
  - Ingest saves `caller_id`, `caller` and `caller_name` as they were at the call, even if the list changes before a retry.
  - A name such as `A&B <x>` is escaped in the TwiML.
  - Cron: the text goes to the reply contact's number. With `reply_contact: null`, the message is published, nobody is texted, and setting a reply contact afterwards still sends nothing for it.
  - `rejected_calls` rows older than 90 days are pruned; the API returns newer ones and needs the box token.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Look up the caller in `handleVoice` before anything else. `/twilio/menu` finds the caller from the signed `From` field and re-checks `replyContact`. The recording callback has no `From`, so it reads the caller from `calls` by `CallSid`. With no reply contact at publish time, set `sms_attempts` to `MAX_SMS_ATTEMPTS`. Keep Task 2's old-path key handling in `api.ts` and its tests.
- [ ] **Step 4: Run `npm test && npm run typecheck`.** Expected: pass.
- [ ] **Step 5: Commit** `feat(worker): only listed callers, per-caller messages`

### Task 4: Sync the list, the callers and the rejected calls

**Files:**
- Modify: `zozobox/sync/{api,client,state,fake}.py`, `zozobox/store/events.py`
- Test: `tests/sync/test_sync_client.py`

**Interfaces:**
- Consumes: Tasks 1 to 3.
- Produces: `config_record(store)["phone_line"]`; `CallerMessage.caller_id/caller/caller_name: str | None`; recording `meta` gains the same three keys; `CloudApi.config()`, `CloudApi.rejected_calls(since, limit)`; event type `phone_rejected` with payload `{"call_id", "caller", "called_at"}`; `SyncState.rejected_since`, `rejected_imported`.

- [ ] **Step 1: Write failing tests**
  - Changing the list queues one config upload; an unchanged pass queues none.
  - Re-push: the worker reports a config that differs from the box's in any field (`child_name` included, not only `phone_line`), so config is queued again; not while a config upload is already pending; not when the worker's response has no `phone_line` key (that is an older worker, which would otherwise be sent it on every pass).
  - An empty list and the worker's `null` count as equal.
  - Imported messages carry the caller fields; rows without them import with `None`.
  - Rejected calls become one event each, including when the same call is returned twice; a 404 from an older worker is ignored without failing the pass.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Compare parsed values, not raw JSON.
- [ ] **Step 4: Run the full box suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat(sync): caller list, callers and rejected calls`

### Task 5: One live message per caller, and the play order

**Files:**
- Modify: `zozobox/store/{db,recordings,daily}.py`
- Test: `tests/store/test_store_recordings.py`, `tests/store/test_store_daily.py`

**Interfaces:**
- Consumes: `PhoneLine`, `effective` (Task 1).
- Produces: column `recordings.caller_id TEXT` (null on old rows); `RecordingSlots.put(..., caller_id: str | None = None)`; `caller_messages(line: PhoneLine) -> list[tuple[Recording, Caller]]`, newest first; `next_message(messages, cursor: str | None)`, returning one pair or `None`; `DailyState.message_cursor: str | None` and `set_message_cursor(rec_id | None)`.

- [ ] **Step 1: Write failing tests**
  - A new message from A supersedes only A's; B's stays live. A late, older message from A arrives as superseded. `CHILD_USER` still keeps one live recording.
  - `caller_messages`: rows with `caller_id` null or `"default"` belong to the reply contact; if none is set, they stay in the list as "Grandma-La". If the reply contact also has a newer message, only the newest is listed. Removed callers are absent and come back when re-added. Names come from the current list.
  - `next_message` with messages C, B, A (newest first): the unheard one comes first, newest first; with all heard, cursor C gives B, B gives A, A gives C; no cursor or an unknown one gives C. If the only unheard message is the cursor (skipped during its announcement), another message is chosen.
  - The cursor is `None` on a new box day.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Append a migration adding the column. `next_message` is a pure function in `recordings.py`:

```python
def next_message(messages, cursor):
    ids = [r.id for r, _ in messages]
    for pair in messages:
        if pair[0].heard_at is None and pair[0].id != cursor:
            return pair
    if not messages:
        return None
    return messages[(ids.index(cursor) + 1) % len(ids) if cursor in ids else 0]
```

  Remove the default argument of `has_unheard`; the red light uses `caller_messages` instead (Task 7).
- [ ] **Step 4: Run the full box suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat(store): newest message per caller`

### Task 6: Voiced caller names

**Files:**
- Modify: `zozobox/phone_line.py`, `zozobox/content/{evergreen,pipeline}.py`, `zozobox/engine/{engine,sources}.py`
- Test: `tests/content/test_content_pipeline.py`, `tests/store/test_phone_line.py`

**Interfaces:**
- Produces: `announce_key(name: str) -> str` = `"message_from_" + sha256(name)[:10]` and `invite_key(name)` = `"send_to_" + sha256(name)[:10]`; `caller_phrases(line: PhoneLine) -> dict[str, str]`, giving `"A message from <name>!"` for each caller and `"Let's send a message to <name>! Talk after the beep."` for the reply contact. `Engine.phrase_path` accepts these keys.

- [ ] **Step 1: Write failing tests**
  - Bootstrap makes `PHRASE_TEXTS` plus `caller_phrases(effective(...))`, pending approval as other phrases are.
  - `phrases_missing` lists a new caller's phrase, so the existing supervisor check voices it. Renaming a caller lists the new name. Two callers with the same name share one phrase.
  - Only the name is sent to the voice service: no recorded request contains the phone number.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement** one `phrase_texts(store) -> dict[str, str]` in `pipeline.py`, used by both `bootstrap_phrases` and `phrases_missing`. Remove `say_hi_grandma` and its variant from the phrase lists. A new caller's name clip can wait up to 12 hours: it is voiced by the bootstrap job, which runs at most once every 12 hours.
- [ ] **Step 4: Run the full box suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat(content): voice the callers' names`

### Task 7: Red button plays the rotation; press skips, hold stops

**Files:**
- Modify: `zozobox/{buttons,config,boxconfig}.py`, `zozobox/engine/{builders,engine}.py`, `deploy/box.toml.example`
- Test: `tests/test_buttons.py`, `tests/test_boxconfig.py`, `tests/engine/test_engine_messages.py`, `tests/engine/test_engine_quiet_leds.py`

**Interfaces:**
- Consumes: Tasks 5 and 6.
- Produces: events `Hold(button: Btn, t: float)` and `Release(button: Btn, t: float)`, sent only for a press that was accepted; `ButtonConfig.hold_s: float = 1.0` (`box.toml` `[buttons] hold_s`, 0.3 to 5.0); `build_messages(eng, btn)` returns an experience named `"messages"`, or `None` if there is nothing to play.

- [ ] **Step 1: Write failing button tests:** a press released at 0.4 s gives `Press, Release`; held for 1.0 s it gives `Press, Hold`, then `Release`, with one `Hold` only; a press ignored by the lockout gives none of the three; the red and yellow chord still fires at 5 s.
- [ ] **Step 2: Write failing engine tests**
  - Three callers: presses play the announcement and message in `next_message` order, and wrap. A message is marked heard when its own audio starts, not its announcement.
  - No approved announcement clip: the message plays alone.
  - During playback, `Press` alone changes nothing; `Release` skips to the next message; `Hold` stops, and the following `Release` does nothing. The next press after a hold plays unheard messages first, then the newest.
  - Holding the press that **started** playback neither stops nor skips it.
  - With one message, a press during it stops playback; the next press plays it again.
  - The message ends while red is down: the release starts the next message. If another button started something meanwhile, the release does nothing.
  - No reply is recorded after a message.
  - No messages: the press clicks and nothing plays.
  - The red light is bright only while a listed caller has an unheard message.
- [ ] **Step 3: Run them.** Expected: fail.
- [ ] **Step 4: Implement.** In `Engine._on_press`, a red press during `"messages"` only sets `_red_waiting = True`. `Hold` and `Release` act only when it is set, then clear it; starting any other experience also clears it. Skipping uses the normal build path with the cursor on the skipped message. A hold sets the cursor to `None`. Missing audio files are left out before choosing.
- [ ] **Step 5: Run the full box suite.** Expected: pass.
- [ ] **Step 6: Commit** `feat(engine): red button message rotation`

### Task 8: Parent-started recording

**Files:**
- Create: `zozobox/store/requests.py`
- Modify: `zozobox/store/{db,__init__}.py`, `zozobox/engine/{builders,engine}.py`
- Test: `tests/store/test_store_requests.py`, `tests/engine/test_engine_messages.py`

**Interfaces:**
- Produces: table `box_requests(id INTEGER PRIMARY KEY, kind TEXT, created_at TEXT, status TEXT, finished_at TEXT)`; `store.requests.add("record_message")`, which returns the already pending request if there is one; `pending(kind)`, `latest(kind)`, `finish(id, status)`; statuses `pending`, `started`, `dropped_quiet`, `dropped_stale`, `dropped_no_contact`; `REQUEST_MAX_AGE_S = 300`; `builders.build_record_message(eng, btn)`, an experience named `"record_message"`.

- [ ] **Step 1: Write failing tests**
  - Idle: the box plays the invite, then the beep, then records into `Slot.CHILD_USER` and queues the upload. Without an approved invite clip it goes straight to the beep.
  - Busy: it waits, then starts when idle. After more than 300 s it becomes `dropped_stale` and never records. In quiet hours it becomes `dropped_quiet`. With no reply contact it becomes `dropped_no_contact`.
  - A request is marked `started` before recording begins, so an engine restart does not record twice.
  - A red press while recording ends and saves it at once; silent recordings are thrown away, as today.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Check in `Engine._periodic` at the existing `state_poll_s` interval. Reuse the current reply `RecordStep` and its save function.
- [ ] **Step 4: Run the full box suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat(engine): record a message when a parent asks`

### Task 9: Dashboard messages page

**Files:**
- Modify: `zozobox/dashboard/{app,queries,templates}.py`
- Test: `tests/dashboard/test_pages.py`

**Interfaces:**
- Consumes: Tasks 5 and 8.
- Produces: `POST /recordings/request`.

- [ ] **Step 1: Write failing tests**
  - Each message shows its caller's current name, or the stored name for a removed caller, or "Grandma-La" for old messages.
  - "Record a message for <reply name>" adds one request; the page then shows waiting, started, or why it was dropped. With no reply contact, the button is replaced by a link to settings. A request without the CSRF token or a login is refused.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement** as a plain form post, like the withhold action.
- [ ] **Step 4: Run the full box suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat(dashboard): callers' names and record button`

### Task 10: Dashboard phone line settings

**Files:**
- Modify: `zozobox/dashboard/{app,queries,templates}.py`
- Test: `tests/dashboard/test_pages.py`

**Interfaces:**
- Consumes: Tasks 1 and 4.
- Produces: `POST /settings/phone-line`, with repeated fields `caller_id`, `caller_name`, `caller_number` and one `reply_contact` (a row's position, or empty). It is a separate form, so saving other settings never touches the list.

- [ ] **Step 1: Write failing tests**
  - Add, rename, change a number and remove; ids stay the same through a rename or number change, and a new row gets a new id. Fully empty rows are ignored; a half-filled row is an error that keeps what was typed.
  - While the list is empty, the page says: "Once you save a list, only these numbers can call. Include Grandma-La."
  - Recent unknown callers show number (or "Hidden number"), last call time and count, newest first, for 90 days.
  - A caller's name with HTML in it is shown escaped.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement** with server-rendered rows: the saved callers plus three blank ones, up to 20.
- [ ] **Step 4: Run the full box suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat(dashboard): phone line settings`

### Task 11: Docs and the testing cycle

**Files:**
- Modify: `SPEC.md` (7.2 and the button table), `docs/{SYNC,ENGINE,DEPLOY,PLAN,BRINGUP}.md`, `cloud/worker/README.md`, `cloud/worker/wrangler.toml` (`REQUIRE_PIN`)

- [ ] **Step 1: Update the docs** listed in the spec's "Docs and tests" section, including where phone numbers are stored (box settings, D1, R2 `control/config.json`).
- [ ] **Step 2: Add the testing cycle to BRINGUP.md** as unticked checks: a listed caller leaves a message without a PIN; an unlisted and a hidden number hear the sentence and appear on the dashboard; two callers' messages rotate; press skips; hold stops; the next press restarts; a parent starts a recording; the reply contact gets the text and hears the message; a removed caller is turned away. **The PIN code is deleted only after the owner signs this off.**
- [ ] **Step 3: Write the rollout in DEPLOY.md:** worker migration and deploy first, then merge for the Pi, then save the caller list, then approve the new name clips.
- [ ] **Step 4: Run both suites.** Expected: pass.
- [ ] **Step 5: Commit** `docs: voicemail box`, push the branch and open a PR.
