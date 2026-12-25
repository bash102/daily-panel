# Parental Controls Implementation Plan

> **Done.** Changed since this was written: there is no `callers` kind. Callers' messages are held for each caller under Phone line, so seven kinds are left. The spec and `docs/SYNC.md` describe what was built.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A parent chooses which kinds of messages and content wait for their OK, holds single callers' messages, and limits how many messages each caller leaves in a day.

**Architecture:** One box setting, `holds`, lists the kinds that wait. It replaces the approval date. Held voice messages are recordings with a new status, `held`, that nothing plays or announces until a parent approves them. The daily limit is a field on each caller, sent to the phone line worker, which counts and refuses.

**Tech Stack:** Python 3.13 (SQLite, FastAPI/Jinja2, pytest), TypeScript Cloudflare Worker (D1, Twilio, vitest).

**Spec:** `docs/superpowers/specs/2026-12-24-parental-controls-design.md`

## Global Constraints

- Branch `feat/parental-controls`. Nobody pushes, deploys or runs a remote migration as part of a task.
- No new dependency. No box database migration: `recordings.status` has no CHECK, so `held` is only a new value.
- Kinds, in this order everywhere: `callers`, `child`, `story`, `letter`, `coloring`, `weather`, `phrase`, `soundboard`.
- `per_day` is null (no limit) or a whole number 1 to 20. `hold` is a boolean, default false.
- Both caller fields are optional when read, on the box and in the worker: a list saved before this change must still load. If it didn't, every caller would be locked out.
- Exact spoken copy: "You've already left your messages for today. Please call again tomorrow!" and "Thank you! Your message is saved. Goodbye!"
- The public repo gets no real names, numbers or places: samples use the default or "Ada", and 555 numbers. Logs never show a phone number or the phone line's contents.
- Comments only for warnings, follow-ups or tools. Docstrings must be true. No em dashes in copy or docs.
- Box tests: `~/Git/Personal/daily-panel/.venv/bin/python -m pytest -q -p no:cacheprovider <paths>` from the worktree root. Worker, in `cloud/worker`: `npm test` and `npm run typecheck`.

## Review Focus

- The box updates after the old approval date has passed: automatic approval stays on, but what already waits still waits (Task 1).
- A Settings page opened before the update is saved afterwards: no hold, caller field or limit is silently cleared (Tasks 1 and 2).
- Two held messages from one caller are approved newest first: the older one must not replace the newer one (Task 3).
- A held child's message is approved after many newer recordings: it is still announced to the cloud or marked replaced, never forgotten (Task 3).
- A call that starts before midnight and one just after: the limit counts by the box's local day, also on the days the clocks change (Task 5).

---

### Task 1: The `holds` setting replaces the approval date

**Files:**
- Modify: `zozobox/store/settings.py`, `zozobox/store/content.py`, `zozobox/store/store.py`, `zozobox/dashboard/{app,queries,templates}.py`, docstrings in `zozobox/content/{pipeline,evergreen,soundboard}.py`
- Modify docs: `SPEC.md`, `docs/PLAN.md`, `docs/DEPLOY.md`, `docs/BRINGUP.md` where they describe the first-month approval or its date
- Test: `tests/store/test_store_settings.py`, the store's content tests, `tests/dashboard/test_pages.py`

**Interfaces:**
- Produces: `HOLD_KINDS: tuple[str, ...]` in `settings.py` (the eight kinds, in order); setting `holds`, a tuple of kinds in that order, dumped as a list; property `Settings.holds`. Default: `("story", "letter", "coloring", "phrase", "soundboard")`.
- `ContentRepo.__init__` takes `held: Callable[[Kind], bool]` in place of `approval_required`; `Store` passes `lambda kind: kind.value in self.settings.holds`.
- Removes: `approval_required_until` from `SPECS` and as a property, `approval_required`, `APPROVAL_PERIOD_DAYS`, route `/approvals/extend` with its flash codes, and `approval_until`/`approval_unknown` in `queries.py`.

- [ ] **Step 1: Write failing store tests**
  - A new store holds the five default kinds.
  - `init_defaults` with a stored `approval_required_until` row (write it with SQL: the key is no longer a setting): a future date saves the default; today's or a past date, and a stored `null`, save `[]`. A second start after the date has passed changes nothing.
  - `holds` rejects a non-list and an unknown kind, drops duplicates, and returns the fixed order.
  - `content.add` gives `pending` for a held kind and `auto` for any other, weather included. An item that is pending stays pending after its kind is switched off.
  - `pending_approval()` leaves out weather whose `for_date` is before today's `weather_day`, and keeps today's.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** `init_defaults` checks and writes inside one `tx()`, because several processes open the store at once. It reads the old row directly and leaves it in the table, so an older version still works.
- [ ] **Step 4: Write failing page tests**
  - Settings shows a "Parental controls" card with one checkbox per kind, named `hold_<kind>`, under "Wait for my OK". Labels: "Messages from callers", "Messages from <child name>", "Stories", "Letter cards", "Coloring pages", "Weather cards", "Spoken phrases and names", "Soundboard clips made by the computer voice".
  - Saving with two boxes ticked stores exactly those two; with none ticked stores `[]`; a form without the hidden field `holds_shown` keeps the saved value.
  - Approvals names the kinds that wait, or says "Nothing waits for approval right now." with a link to Settings. Home no longer mentions an end date.
- [ ] **Step 5: Implement the pages.** The card sits in the main settings form, next to "Review delay". Help text: "A switch affects what arrives after you save. Anything already waiting stays on Approvals."
- [ ] **Step 6: Update the docs, run all box tests.** Expected: pass. `git grep -n "approval_required\|APPROVAL_PERIOD"` finds only the old row's key in `init_defaults` and its tests, and dated plans or specs.
- [ ] **Step 7: Commit** `feat: choose which kinds wait for approval`

### Task 2: "Hold" and "Messages per day" for each caller

**Files:**
- Modify: `zozobox/phone_line.py`, `zozobox/dashboard/{app,templates}.py`
- Test: `tests/store/test_phone_line.py`, `tests/dashboard/test_pages.py`

**Interfaces:**
- Produces: `Caller(id, name, number, hold: bool = False, per_day: int | None = None)`; `MAX_PER_DAY = 20`; `dump_phone_line` includes both fields; `parse_phone_form` rows become `(id, name, number, hold, per_day)`, all strings.

- [ ] **Step 1: Write failing tests**
  - `parse_phone_line` accepts entries without the fields (false, null). It rejects a `hold` that isn't a boolean, and `per_day` of 0, 21, 2.5, `true` and `"3"`, with an error naming the caller's position and never a number.
  - Saving the form stores both fields; an empty "Messages per day" stores null; "0", "21" and "abc" show "Caller 2: messages per day must be 1 to 20, or empty" and keep what was typed.
  - Removing the first of three callers leaves the others' hold and limit with the right people. Renaming a caller keeps their id.
  - A page from before the update (no `caller_hold`/`caller_per_day` in the form) is refused as outdated or keeps the saved values: nothing is cleared, and no 500.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** In `caller_row`, "Their messages" is a `<select name="caller_hold">` with "Play right away" (empty value) and "Wait for my OK" (`1`): unlike a checkbox it always posts, so the rows stay aligned. "Messages per day" is `<input type="number" name="caller_per_day" min="1" max="20" placeholder="No limit">`. Each field has a visible label. New rows from the template get both.
- [ ] **Step 4: Run all box tests.** Expected: pass.
- [ ] **Step 5: Commit** `feat: hold and daily limit settings for each caller`

### Task 3: Held voice messages in the store, engine and sync

**Files:**
- Modify: `zozobox/store/recordings.py`, `zozobox/store/store.py`, `zozobox/engine/builders.py`, `zozobox/sync/client.py`, `docs/SYNC.md`
- Test: the store's recordings tests, `tests/sync/test_sync_client.py`, the engine tests that record the child's message and light the red button

**Interfaces:**
- Consumes: `Settings.holds` (Task 1), `Caller.hold` (Task 2).
- Produces: `RecStatus.HELD = "held"`; `RecordingSlots.put(..., held: bool = False)`; `RecordingSlots.approve(rec_id) -> Recording` (raises `StoreError` unless it is held); `RecordingSlots.held() -> list[Recording]`, oldest first; `Store.holds_caller(caller_id: str | None) -> bool`; the `child_new` record gets `"approved": true` for a message that was held, and no such key otherwise.

- [ ] **Step 1: Write failing tests**
  - `put(held=True)` stores `held`; the same person's live message stays live, unheard and in `caller_messages`; `next_message` never returns the held one.
  - `approve`: becomes live and supersedes the older live one. With a newer live one it becomes superseded by that one. Approving two held messages newest first ends with the newest live. Approving a live, withheld or unknown one raises.
  - `withhold` on a held message makes it withheld.
  - `holds_caller`: true for everyone when `callers` is held; otherwise the caller's own `hold`; a null or `"default"` id counts as the reply contact; someone not on the list is false.
  - Sync imports a message as held or live by that rule, and an import that is repeated changes nothing.
  - The engine saves the child's message as held when `child` is held, and its upload to the archive is unchanged.
  - Sync neither announces a held child's message nor marks it as announced. After approval the next sync queues `new` with `"approved": true`, also when 25 newer recordings exist. A held message that was withheld is never announced as new.
  - With only a held message waiting, the red button does not pulse.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** `put` and `approve` share the code that makes one recording live and supersedes another. Remember that a message was held in `meta["held"] = true`, so sync can add `approved`.
- [ ] **Step 4: Run all box tests.** Expected: pass.
- [ ] **Step 5: Commit** `feat: hold voice messages until a parent approves them`

### Task 4: Held messages on Approvals

**Files:**
- Modify: `zozobox/dashboard/{app,queries,templates}.py`, `docs/DEPLOY.md`
- Test: `tests/dashboard/test_pages.py`

**Interfaces:**
- Consumes: `RecordingSlots.held()`, `.approve()`, `withhold_recording(store, rec_id)`.
- Produces: `Q.held_messages(store)`; `Q.waiting_count(store) -> int`, used by the menu and Home; routes `POST /recordings/{id}/approve` and `POST /recordings/{id}/reject`, both behind `authed_csrf`, both returning to `/approvals`.

- [ ] **Step 1: Write failing tests**
  - Approvals lists held messages before generated content: "From <name>" or "From <child name> to <reply name>", the local time, a player, Approve and Reject. A caller who was removed shows the name saved with the message.
  - The menu count and Home's "waiting for approval" include them.
  - Approve makes the message live and logs `dashboard_approve` with `rec_id` and `slot`; Reject withholds it. Both without a session or CSRF token are refused. A second click on either, or an unknown id, returns to Approvals with "not found" and changes nothing.
  - Recordings and the Archive label it "waiting for approval" and link to Approvals.
  - A child's message approved before its review delay is over does not show a review countdown.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Reject reuses `withhold_recording`. In DEPLOY.md's part about returning to an older version, add: approve or reject every held message first, because older versions can't read them.
- [ ] **Step 4: Run all box tests.** Expected: pass.
- [ ] **Step 5: Commit** `feat: approve or reject held messages on the panel`

### Task 5: The phone line counts messages and publishes approved ones

**Files:**
- Create: `cloud/worker/migrations/<next number>_child_approved.sql`
- Modify: `cloud/worker/src/{phoneLine,control,ivr,repo,cron}.ts`, `docs/SYNC.md`, `SPEC.md`, `docs/DEPLOY.md`, `docs/BRINGUP.md`
- Test: `cloud/worker/test/{api,ivr,cron,phoneLine}.test.ts` and `fakes.ts` as needed

**Interfaces:**
- Consumes: `per_day` in `phone_line.callers[]` and `approved` in the `child_new` record.
- Produces: `Caller.per_day?: number | null`; `repo.ingestTimesSince(callerId: string, since: string): Promise<string[]>`; column `child_messages.approved INTEGER NOT NULL DEFAULT 0`.

- [ ] **Step 1: Write failing tests**
  - A caller list without `per_day` still parses and lets callers in. `0`, `21`, `2.5` and `"3"` are refused.
  - With `per_day: 2` and two messages today, a caller hears their greeting and the limit sentence, and the call ends without `<Record>`. With one message today, or two yesterday, they can record.
  - The reply contact at the limit still gets the menu and the child's message; pressing 2 gives the limit sentence and then the menu.
  - Another caller's messages, `rejected` and `failed` ones, and ones of zero length don't count.
  - The day changes at midnight in the box's time zone: tests on both sides of it, and on a day the clocks change.
  - After recording, every caller hears the new thank-you sentence.
  - `child_new` with `approved: true` publishes on the next run although the review delay isn't over; during quiet hours it waits; without the field nothing changes.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Count by reading the caller's times from the last 26 hours and comparing `localDatePath` with today's, so no start-of-day arithmetic is needed. Check at every place that would send `<Record>`. If the count can't be read, let the error through: don't record.
- [ ] **Step 4: Run** `npm test` and `npm run typecheck`. Expected: pass.
- [ ] **Step 5: Docs.** DEPLOY.md: the migration runs before the worker is deployed, and limits work only after that. BRINGUP.md: add to the phone checklist one held message (approve it, then hear it) and one caller at their limit.
- [ ] **Step 6: Commit** `feat(worker): daily message limit and publishing approved messages`
