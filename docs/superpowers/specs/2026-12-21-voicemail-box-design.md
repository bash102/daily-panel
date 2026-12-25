# Voicemail box: messages from family and friends

Date: 2026-12-21. Status: approved by the owner 2026-12-21. A builder check was run; its questions are answered below.

## Why

Today the phone line is for one person, Grandma-La: anyone with the shared PIN can leave the child a
message, the box holds one message at a time, and the child's reply goes back to Grandma-La. The owner
sees it as a voicemail box for the child: family, friends, and the parents of the child's friends calling for
their kid, each leaving the child a message. The child still sends messages to only one person.

## Goals (owner's decisions, 2026-12-20/21)

- **Allowlist by caller number.** Only listed numbers can leave a message. The list is editable.
- **Unknown numbers** hear: "This line is only for family and friends. Contact the child's
  caretakers for access." and the call ends.
- **Latest message per caller.** A new message from a caller replaces only that caller's older one.
- **Red button: one message per press, newest first.** After the last one, it cycles back through
  everyone's latest messages.
- **No reply prompt after a message** (today's "Say hi to Grandma-La!" + record step goes).
- **The child sends to one person** (the reply person), configurable. A **parent starts** the child's message
  from the dashboard ("Record a message"); the box then invites the child, beeps and records.
- Messages for other people: out of scope, to be designed later.

## Non-goals

- Replies to anyone but the reply person; group messages; per-caller replies.
- A hold/long-press gesture on the box (maybe later, when the child is older).
- Changing how the child's message is reviewed, published and texted (review delay, quiet-hours pause,
  SMS) beyond who receives it.

## Anti-goals

- A stranger reaching the child. The allowlist must be checked before anything is recorded.
- One busy caller hiding everyone else's messages.
- Accidental recordings by the child.
- Losing the Grandma-La line during the switch: the box's current data keeps working.

## Today (from the code, for the builder)

- Cloud: Cloudflare Worker + D1 + R2 in `cloud/worker`. Twilio voice webhook → `ivr.ts` (PIN
  prompt, menu 1 = hear the child's latest published reply, 2 = record up to 120 s) → `ingestRecording`
  copies audio to R2 `recordings/grandma/...` and inserts a `grandma_messages` row (no caller
  number; the caller lives only in `calls`, pruned after 24 h).
- Secrets: `GRANDMA_NUMBER` (SMS target + exemption from the line-wide PIN lock), `PARENT_NUMBER`
  (comma list, lockout texts), `GRANDMA_PIN`.
- The box pushes `control/config.json` (`quiet_hours`, `timezone`, `review_delay_s`) from
  `store.settings` through the sync outbox; the worker stores it in D1 `config` (`control.ts`).
- Pi: `SyncClient._import_grandma` downloads new messages into `store.recordings` slot
  `Slot.GRANDMA`; one live message, a new one supersedes the old. `build_grandma`
  (`engine/builders.py`) plays it, then `say_hi_grandma`, a beep, and records the child's reply into
  `Slot.<CHILD>`, which sync uploads; the worker publishes it after `review_delay_s` and texts
  `GRANDMA_NUMBER`.
- Dashboard: messages labelled "Grandma-La"; parents can withhold the child's reply.
- `PLAN.md` backlog already lists "More than one person can leave the child a message".

## Approaches considered

1. **Dashboard settings pushed to the cloud with the existing config push (chosen).** Fully
   editable from the dashboard, no redeploy, reuses a tested path.
2. Worker secrets (like `GRANDMA_NUMBER` today): least code, but every change is a redeploy.
3. Twilio console filtering: logic outside the repo, untestable, not on the dashboard.

## Design

### Generic names (owner, 2026-12-21)

Code stops naming real people. Three concepts replace "grandma" and the child's name:

| Concept | Name in code | Replaces |
|---|---|---|
| People who may leave messages, and the recording slot for their messages | `allowed_callers` (`Slot.ALLOWED_CALLERS`; owner's name) | `Slot.GRANDMA`, `grandma_messages`, `/api/grandma/messages` |
| The one number the child's messages go to | `reply_contact` | `GRANDMA_NUMBER`, `grandmaNumber` |
| The child, and the slot for their recordings | `child_user` (`Slot.CHILD_USER`) | `Slot.<CHILD>`, `<child>_messages`, `/api/<child>/messages`, `control/<child>/` |

The red button's role becomes `Role.MESSAGES` and `GRANDMA_PIN` becomes `CALLER_PIN` (my calls).

- **Names people see or hear come from data:** callers' names from the caller list, and the child's
  from a new `child_name` setting, default "Buddy" (my call). Spoken phrases, IVR and SMS wording,
  AI prompts and dashboard labels use it.
- **Unchanged:** the product name `zozobox` (package, commands, `ZOZOBOX_*` variables, paths).
- **The rename is its own first PR, with no behavior change** (my call), so the feature PRs are
  reviewable. This section uses the new names; "Today" above uses the current ones.
- **Stored data and the changeover (my calls):**
  - D1 and Pi database migrations rename the tables, slot values and daily-state keys in place.
  - New audio goes under `recordings/allowed_callers/` and `recordings/child_user/`. Existing R2
    objects are not moved; their rows keep the old keys, and the old prefixes stay readable.
  - The worker accepts the old and new API paths, control keys and secret names, so it can be
    deployed before the box. The old ones are removed with the PIN code.
  - `box.toml` accepts the old role name `grandma` as `messages`.

### Settings (box) and config push

- New settings spec `phone_line`: `{"callers": [{"id": str, "name": str, "number": E.164}],
  "reply_contact": caller id | null}`. The id is generated when a caller is added and never changes, so
  editing a number keeps the same person (and their messages) together. Up to 20 callers (my call). Names 1..30 chars; numbers normalized to E.164
  (US default, my call) and unique. `reply_contact` must be a listed caller (my call: the reply person
  is someone who can also call in, e.g. Grandma-La).
- The sync client adds `phone_line` to `control/config.json`. The worker validates it and stores it
  in D1 `config`.
- **Fallback (my call, builder check Q1):** an absent `phone_line` or an empty caller list means
  "use the secrets": `GRANDMA_NUMBER` is the only caller (named "Grandma-La") and the reply person.
  So Grandma-La's line keeps working until a parent saves a list, whatever the deploy order.
- **Re-push (my call):** each sync pass compares the worker's `GET /api/config` with the config
  last queued and re-queues `control/config.json` when they differ, so a config dropped by an older
  worker reaches the new one. DEPLOY.md says: deploy the worker first, then merge for the Pi.
- Dashboard settings page: a **Phone line** section with a row per caller (name, number) and a
  reply-person picker. Numbers are personal data; they already live in Cloudflare as secrets, and
  now also in the Pi's settings and the worker's D1 (documented in SPEC and DEPLOY).

### Cloud (worker)

- Incoming call: look up `From` (normalized, `sameNumber`) in the allowlist **before** any prompt.
  - Unknown or hidden number: `<Say>` the owner's sentence, `<Hangup>`. No PIN prompt. The worker
    records the attempt (number or "hidden", time) in a new D1 table `rejected_calls`, kept 90
    days (my call).
  - **Parents see unknown callers in the admin panel (owner, 2026-12-21):** a new authenticated
    `GET /api/phone/rejected?since=` returns them; the Pi's sync pass imports new ones as
    `phone_rejected` events; the dashboard shows recent ones (number, when, how many times) in the
    Phone line section.
  - Listed number: greet by name ("Hi Ava's mom!"), skip the PIN. The reply person gets the
    current menu (1 hear the child's latest message, 2 leave a message); everyone else goes straight to
    leaving a message (my call: only the reply person can hear the child's messages).
- **PIN: keep the code until a testing cycle has passed (owner, 2026-12-21).** Listed callers skip
  the PIN by default. The PIN prompt, lockouts and their tests stay behind a worker variable
  `REQUIRE_PIN` (default off, my call); turning it on asks listed callers for the PIN again.
  Unknown numbers are turned away either way. A follow-up PR deletes the PIN code after the owner
  signs off the testing cycle. Caller ID can be spoofed: accepted risk, mitigated by parents seeing
  every message on the dashboard and being able to withhold it.
- The `allowed_callers` messages table gains `caller` (E.164) and `caller_name` captured at ingest (migration). The
  API returns them. R2 keys follow "Generic names" above.
- The child's published message is texted to whoever is the reply person **when it is published**, and
  press 1 plays the newest published message (my call, builder check Q5: no recipient column).

### Box (Pi)

- Recordings: `Slot.ALLOWED_CALLERS` holds **one live message per caller** instead of one in all: a new
  message from a caller supersedes only that caller's previous one. Recording meta gains
  `caller` and `caller_name`. When the first caller list is saved, existing Grandma-La messages (no
  caller) are given for good to the caller named Grandma-La, else to the reply person. Any that are
  left or arrive later count as from the reply person, or "Grandma-La" if unset (migration rule, my
  call).
- Red button (`build_messages`, today's `build_grandma`):
  - Each press plays the next message, newest first: first the unheard ones, then it cycles
    through all callers' latest messages, newest first, and starts over.
  - Only callers on the current list are in the rotation; a removed caller's messages leave it
    (the archive keeps them). The cycle position resets to the newest message at the start of each
    box day (my calls, builder check Q4 and Q6).
  - Before each message the box says who it is from: "A message from <name>!" (a short TTS clip per
    caller, generated when the list is saved and approved like other phrases; my call). If the clip
    isn't ready, it plays the message without the announcement.
  - No reply step after the message.
  - LED: bright while any message is unheard (as today for Grandma-La's).
  - **While a message (or its announcement) plays (owner, 2026-12-21):**
    - a **press** skips to the next message;
    - a **hold** stops playback;
    - the next **press after a hold** starts from the beginning (unheard first, then newest).
    A message counts as heard once it has started playing.
  - Hold detection: `ButtonArbiter` already times a two-button hold for the parent chord; add a
    single-button hold for the red button (about 1 s, a `box.toml` setting, my call). While a
    message plays, the red button acts on **release**: released before the hold time is a press
    (skip), held past it is a hold (stop). This keeps a hold from also skipping. When nothing is
    playing, the red button keeps acting on press as today.
- **Parent-started message:** the dashboard gets a **Record a message for <reply name>** button.
  It writes a request to the store; the engine, which already checks the store every second, starts
  the "record a message" experience when idle and not in quiet hours: a short invite ("Let's send
  a message to <name>! Talk after the beep."), beep, record (existing reply recording, cap,
  saving into `Slot.CHILD_USER`). A request older than a few minutes, or made in quiet hours, is dropped
  with a message on the dashboard (my call: 5 minutes).
- `say_hi_grandma` and its variant are no longer used by the red button; the invite phrase replaces
  them.

### Dashboard

- Phone line settings (above), the Record button, the messages list showing each message's
  caller name instead of the fixed "Grandma-La", and the recent unknown callers.

### Docs and tests

- SPEC 7.2 rewritten (allowlist, PIN off by default, per-caller latest, red button, parent-started message);
  SYNC.md `control/config.json` schema; DEPLOY.md (the secrets that remain, the migration, the
  fallback to `GRANDMA_NUMBER`); cloud README; PLAN.md backlog item ticked.
- Worker tests: allowlist accept/reject before prompting, unknown-number wording, menu only for the
  reply person, ingest stores the caller, SMS goes to `reply_contact`, config validation and the
  secrets fallback.
- Box tests: per-caller supersede, press order and cycling, press-skips / hold-stops /
  press-after-hold-restarts, red acting on release only during playback, name announcement with and
  without a clip, the dashboard request (idle, busy, quiet hours, stale), settings validation,
  config push and re-push, rejected-call import and display.
- Worker tests also cover `rejected_calls` (recorded, pruned after 90 days, served by the API).

## Left to the builder

The exact phone wording other than the owner's unknown-number sentence, the dashboard layout, and
the SQL of the migrations.
