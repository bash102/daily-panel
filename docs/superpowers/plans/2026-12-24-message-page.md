# Private Message Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A listed caller opens a private link from WhatsApp, records a message for the child, and, if they are the reply contact, hears the child's latest one.

**Architecture:** Each caller in the `phone_line` setting gets an optional `link`: the SHA-256 of a random secret. The box sends it to the phone line worker with the rest of the list. The worker serves a static page and three routes that find the caller by that hash. A web message is stored as a row in `caller_messages`, like a phone message, so the box imports, holds and announces it with the code it has.

**Tech Stack:** Python 3.13 (FastAPI/Jinja2, pytest), TypeScript Cloudflare Worker with static assets (D1, R2, vitest), plain JavaScript in the page.

**Spec:** `docs/superpowers/specs/2026-12-24-whatsapp-family-design.md`

## Global Constraints

- Branch `feat/message-page`. Nobody pushes, deploys or touches the Pi or the live worker as part of a task.
- No new dependency, no D1 migration, no box database migration.
- The Cloudflare account is on the free plan: 10 ms of CPU per request. The worker never loops over audio samples.
- The secret: 32 random bytes, base64url without padding (43 characters). `link` is its SHA-256 as 64 lowercase hex characters, or null. The box shows the secret once and never stores or logs it.
- The address: `<PUBLIC_BASE_URL>/messages/#<secret>`. The page sends the secret only as `Authorization: Bearer <secret>`, never in a URL.
- A web message's id is `web_` plus 32 lowercase hex characters, made by the page, so that a retry can't store it twice.
- Audio: WAV, PCM, mono, 16-bit, 16,000 Hz, at most 120 s, so at most 3,840,044 bytes.
- `MAX_WEB_PER_DAY = 20` for each caller; a lower `per_day` wins. A day is the box's local day, as for calls, and calls count toward `per_day` too.
- `link` and an empty `number` are optional when read, on the box and in the worker: a list saved before this change must still load. If it didn't, every caller would be locked out.
- The public repo gets no real names, numbers or places: samples use "Ada" for the child, "Nana" for a caller, and 555 numbers. Logs never show a secret, a link hash, a number or the phone line's contents.
- Comments only for warnings, follow-ups or tools. Docstrings must be true. No em dashes in copy or docs.
- Box tests: `~/Git/Personal/daily-panel/.venv/bin/python -m pytest -q -p no:cacheprovider <paths>` from the worktree root. Worker, in `cloud/worker`: `npm test` and `npm run typecheck`.

## Review Focus

- A Settings page opened before a link was created is saved afterwards: the link must not be silently cleared (Task 3).
- The connection drops after the upload arrived but before the answer: sending again must not store the message twice or use up another turn (Task 1).
- Two callers have no phone number: saving the list must not call them duplicates or swap their ids, and an unknown or hidden phone call must never match either of them (Tasks 1 and 3).
- The reply contact has no phone number: the child's message still publishes and no text is tried (Task 1).
- The link is turned off while the page is open: Send fails with a clear sentence, and the recording stays on the page (Task 2).

---

### Task 1: The worker accepts messages by link

**Files:**
- Create: `cloud/worker/src/family.ts`, `cloud/worker/test/family.test.ts`
- Modify: `cloud/worker/src/{phoneLine,control,repo,ivr,cron,api,app,crypto}.ts`
- Test: `cloud/worker/test/{phoneLine,cron,api,ivr}.test.ts`

**Interfaces:**
- Produces, in `phoneLine.ts`: `Caller.link?: string | null`; `findByLink(line: PhoneLine, hash: string): Caller | null`.
- Produces, in `crypto.ts`: `sha256Hex(s: string): Promise<string>`.
- Produces, in `repo.ts`: `messageTimesSince(callerId: string, since: string): Promise<string[]>`, which replaces `ingestTimesSince` and adds the caller's `web_` rows from `caller_messages`.
- Produces, in `ivr.ts`: `messagesToday(d: Deps, callerId: string, timezone: string): Promise<number>`, used by `atDailyLimit` and by the page's routes.
- Produces, in `family.ts`: `handleFamily(d: Deps, req: Request, path: string): Promise<Response>`, called by `app.ts` for paths starting with `/family/`.
- `GET /api/config` also returns `message_page`: `<PUBLIC_BASE_URL>/messages/`.

Routes. Each needs `Authorization: Bearer <secret>`; a missing or unknown one is `401 {"error": "link"}`. Every answer has `cache-control: no-store`.

| Route | Answer |
|---|---|
| `GET /family/me` | `{"name", "child", "can_send", "can_listen", "child_message_at"}`. `can_listen` is true for the reply contact only. `child_message_at` is the ISO time of the latest published message for them, else null |
| `PUT /family/messages/<id>` | WAV body. `201 {"ok": true}`; the same id again from the same caller is `200 {"ok": true}` and changes nothing; an id another caller used is `409`; a bad id or WAV is `400`; too large `413`; over the day's limit `429 {"error": "limit"}` |
| `GET /family/child-message` | The audio, `audio/wav`. `403` for anyone but the reply contact, `404` when there is none |

- [ ] **Step 1: Write failing tests for the list.** `parsePhoneLine` keeps `link` when it is 64 lowercase hex or null and leaves it out when absent; any other `link`, or the same hash on two callers, is a `ControlError` that quotes neither. `number: ""` is accepted, twice in one list too. `findCaller` returns null for a caller with `number: ""` for these `from` values: `""`, `"anonymous"`, `"+266696687"`, `"+15555550123"`. A saved list with neither field still parses.
- [ ] **Step 2: Write failing tests for the routes**, one for each cell of the table above, plus:
  - the stored row has `key = recordings/allowed_callers/<local date path>/<id>.wav`, `caller_id`, `caller_name`, `caller` (the number, or null when empty), `call_sid` null, and `duration_s = (bytes - 44) / 32000`;
  - R2 is written before the row, and when R2 fails there is no row and the answer is 500;
  - two calls plus one web message reach `per_day: 3`, and then both a call and an upload are refused;
  - with no `per_day`, upload 21 of the day is `429`, and one just after local midnight is accepted;
  - the link of a caller who was removed, or whose `link` is now null, is `401`;
  - with no saved list, every secret is `401`.
- [ ] **Step 3: Write failing tests for the rest.** `cron.test.ts`: with a reply contact whose number is `""`, the message publishes and `sendSms` is not called. `api.test.ts`: `/api/config` has `message_page`.
- [ ] **Step 4: Run** `npm test`. Expected: the new tests fail, the others pass.
- [ ] **Step 5: Implement.** Check the WAV by its 44 header bytes and the total size only. Look the id up before counting the limit, so a retry always gets its `200`.
- [ ] **Step 6: Run** `npm test && npm run typecheck`. Expected: all pass, no type errors.
- [ ] **Step 7: Commit** `feat: the phone line worker accepts messages from a private link`.

### Task 2: The page

**Files:**
- Create: `cloud/worker/public/_headers`, `cloud/worker/public/messages/{index.html,style.css,page.js,wav.js}`, `cloud/worker/test/wav.test.ts`
- Modify: `cloud/worker/wrangler.toml` (`[assets] directory = "./public"`)
- Delete: nothing. Start from the trial that worked: `git show origin/feat/message-page-trial:cloud/message-page-trial/public/page.js`, and the same for `index.html`, `style.css` and `_headers`.

**Interfaces:**
- Consumes: the three routes of Task 1.
- Produces: `wav.js` exports `wavBytes(samples: Float32Array): { bytes: ArrayBuffer, peak: number }`, cut to 120 s.

What the relative sees, in this order: "Hello, Nana!", **Record**, then the player with **Send** and **Record again**, then "Sent! Ada will hear it on the box." For the reply contact there is also a **Listen** part: "Ada's latest message", its date, and a player, or "No message yet." A small "English / Italiano" switch is at the bottom.

- `Content-Security-Policy` as in the trial, with `connect-src 'self'`; `Referrer-Policy: no-referrer`; `X-Robots-Tag: noindex`. They apply to `/messages/*` only.
- The title and the page without a link name nobody, since WhatsApp's preview reads them: "Voice messages".
- Language: Italian when `navigator.language` starts with `it`, else English. The switch is remembered in `localStorage`. Set `<html lang>` to match.
- Sentences for: no link or `401` ("This link doesn't work any more. Please ask for a new one."), `429` ("You've already sent your messages for today. Please come back tomorrow!"), no connection ("That didn't send. Check your connection and press Send again."), a silent recording (peak under 0.01: say so and offer no Send), a blocked microphone and a browser that can't record (as in the trial). Each has an Italian version.
- One recording keeps one id through every retry. Record again makes a new id.
- Names go in with `textContent`, never as HTML.

- [ ] **Step 1: Write the failing test** `wav.test.ts`: one second of a 0.5 tone gives 32,044 bytes, a header with 1 channel, 16,000 Hz and 16 bits, and a peak near 0.5; 121 s is cut to 3,840,044 bytes; samples beyond 1 and -1 are clipped; and Task 1's WAV check accepts the result.
- [ ] **Step 2: Run** `npm test`. Expected: FAIL, no `wav.js`.
- [ ] **Step 3: Build the page.**
- [ ] **Step 4: Check it in a browser** at 390 px with `npx wrangler dev`, a local D1 with a made-up list, and a stand-in microphone made from an oscillator that has run for two seconds: send and see the row; send with the network off, then again with it on, and see one row; a wrong link; a link turned off while the page is open; the limit; Listen for the reply contact and not for anyone else; both languages; light and dark; no sideways scroll; keyboard only.
- [ ] **Step 5: Run** `npm test && npm run typecheck`, stop `wrangler dev`, delete its `.wrangler` folder.
- [ ] **Step 6: Commit** `feat: the private message page`.

### Task 3: The box keeps the links

**Files:**
- Modify: `zozobox/phone_line.py`, `zozobox/dashboard/app.py` (`parse_phone_form`, `_with_saved_ids`), `zozobox/sync/{client,state}.py`, `zozobox/dashboard/queries.py` (`sync_info`)
- Test: `tests/store/test_phone_line.py`, `tests/dashboard/test_pages.py`, `tests/sync/test_sync_client.py`

**Interfaces:**
- Produces: `Caller.link: str | None = field(default=None, repr=False)`; `new_link() -> tuple[str, str]` returning `(secret, link)`; `SyncState.status.message_page: str | None`, also on `sync_info`.

- [ ] **Step 1: Write failing tests.**
  - `phone_line`: `new_link()` gives a 43-character secret whose SHA-256 is `link`, and two calls differ. `parse_phone_line` accepts `number: ""`, twice in one list; accepts a list without `link`; and refuses a `link` that isn't 64 lowercase hex, or one used twice, without quoting it. `repr` of a caller shows neither the number nor the link.
  - Form: a row with a name and no number saves. Saving a form keeps each caller's `link`, also after a rename or a new number. Two callers without numbers keep their own ids and links when their rows are saved unchanged, and when one is renamed. A row whose name and number both change is someone else: new id, no link. That includes a row that had no number and now has one, with another name.
  - Sync: `config_record` carries `link`. `message_page` is saved to the status, and cleared when an older worker sends none. A `web_` message with `caller: null` is imported, and one from a caller on "Wait for my OK" is held.
- [ ] **Step 2: Run** the three files. Expected: the new tests fail.
- [ ] **Step 3: Implement.** In `_with_saved_ids`, an empty number never matches in the last pass, the one that looks for a saved id by number. With the posted id, a caller without a number who gets a new name is a rename, so they keep their id and link.
- [ ] **Step 4: Run** all of `tests`. Expected: pass. Existing tests that require a number change to the new rule; list them in the report.
- [ ] **Step 5: Commit** `feat: callers can have a private link and no phone number`.

### Task 4: Links in Settings

**Files:**
- Modify: `zozobox/dashboard/{app,templates}.py`
- Test: `tests/dashboard/test_pages.py`

**Interfaces:**
- Consumes: `new_link()`, `sync_info(store).message_page`.
- Produces: `POST /settings/phone-line/{caller_id}/link` (form field `action`: `create` or `off`).

A "Private links" section after the Phone line form, with one row for each saved caller: the name, "Link on" or "No link", **Create link** (or **Replace link**) and **Turn off link**. Text above it: "A private link lets someone leave a message from their phone's browser, without calling. Send it only to that person: anyone who has it can leave a message as them." When `message_page` is empty, the section says "Update the phone line to use private links." and has no buttons.

- `create` saves the new hash and answers with the Settings page itself, not a redirect, showing once: the full address, **Share link** (`navigator.share` with `url`), **Copy**, and "It starts working within a minute or so. This link is shown only now. You can send it again from the chat, or create a new one." If the caller already had a link, it adds "The old link stops working within a minute or so."
- `off` saves null and redirects with a flash: "The link is off. It stops working within a minute or so."
- The events log gets `settings_changed` with key `phone_line` and nothing else.
- An unknown caller id redirects with the existing `not_found` flash.

- [ ] **Step 1: Write failing tests:** each bullet above; the address's secret hashes to the saved `link`; the secret is in no later page, in no event and in no log line; both posts need a login and the form token; a list with no saved callers shows no rows; names are escaped.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** Change the phone line's own text where it says only the numbers can call, and where it says how to remove someone: clearing the row is the way, because typing a new name over a caller keeps their link.
- [ ] **Step 4: Run** all of `tests`, then check the section in a browser at 390 px: no sideways scroll, Share and Copy, both themes.
- [ ] **Step 5: Commit** `feat: create, share and turn off private links in Settings`.

### Task 5: Documents

**Files:**
- Modify: `docs/SYNC.md`, `SPEC.md` (7.1, 7.2, the Settings list), `docs/DEPLOY.md`, `docs/BRINGUP.md`, `cloud/worker/README.md`

- [ ] **Step 1: SYNC.md:** the three routes, `link`, the empty `number`, `message_page`, `web_` ids and the limits.
- [ ] **Step 2: SPEC.md:** what the page does, who can use it, and where the audio goes (the family's Cloudflare account, not Twilio).
- [ ] **Step 3: DEPLOY.md:** update the worker before the merge, because the old one refuses a list with an empty number. No migration. Before going back to an older box version, give every caller a number or remove them: the old version can't read a list with an empty one, and would then let only Grandma-La in. Before going back to an older worker, do the same.
- [ ] **Step 4: BRINGUP.md:** a check from a real phone: create a link, share it in WhatsApp, send a message, hear it on the box, hear the child's message, turn the link off and see it refused.
- [ ] **Step 5: Commit** `docs: private message links`.

## After the tasks

A whole-branch review, the review gauntlet and a draft pull request. The owner approves the update of the live worker, which comes before the merge. Then delete the trial site (`message-page-trial`) and its branch.
