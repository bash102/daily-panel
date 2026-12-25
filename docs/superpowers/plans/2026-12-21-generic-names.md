# Generic Names Implementation Plan

> **Done.** `<child>` stands for the child's real name, which was also the default when this was built. The default is now "the child", every name has a suffix in its media path, and the child's old names are no longer accepted.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace "grandma" and the child's name in code and stored names with `allowed_callers`, `reply_contact` and `child_user`, with no change in what the box or phone line does.

**Architecture:** The cloud worker changes first and accepts old and new names, so it can be deployed before the box. The box then migrates its own database and state on start and uses the new names. The child's name becomes a setting that defaults to "Buddy".

**Tech Stack:** TypeScript Cloudflare Worker (D1, R2, vitest), Python 3 (SQLite, FastAPI/Jinja2, pytest).

**Spec:** `docs/superpowers/specs/2026-12-21-voicemail-box-design.md`, section "Generic names".

## Global Constraints

- **Start only after PRs #14 to #20 are merged**, from an up-to-date `main`, on branch `refactor/generic-names`. #17, #18 and #20 change `builders.py`, `engine.py`, `sources.py` and `evergreen.py`.
- No behavior change: every spoken, printed, texted and displayed word stays the same with default settings.
- Unchanged: the product name `zozobox` (package, commands, `ZOZOBOX_*` variables, paths).
- New R2 prefixes: `recordings/allowed_callers/` and `recordings/child_user/`. Existing objects are not moved; old prefixes stay readable **and writable** (the box may have old uploads queued).
- Released migrations are never edited. Append only.
- Never print secrets. `~/.config/zozobox/env` may be sourced, never displayed.
- Box tests: `PYTHONPATH=$PWD ~/Git/Personal/daily-panel/.venv/bin/python -m pytest -q --no-header -p no:warnings`
- Worker tests, from `cloud/worker`: `npm ci` once, then `npm test && npm run typecheck`

| Old | New |
|---|---|
| `Slot.GRANDMA` = `grandma_message` | `Slot.ALLOWED_CALLERS` = `allowed_callers` |
| `Slot.<CHILD>` = `<child>_message` | `Slot.CHILD_USER` = `child_user` |
| `Role.GRANDMA` = `grandma` | `Role.MESSAGES` = `messages` |
| D1 `grandma_messages`, `<child>_messages` | `caller_messages`, `child_messages` |
| `/api/grandma/messages`, `/api/<child>/messages` | `/api/allowed_callers/messages`, `/api/child_user/messages` |
| `control/<child>/<id>.json`, `<id>-withhold.json` | `control/child_user/<id>.json`, `<id>-withhold.json` |
| secrets `GRANDMA_NUMBER`, `GRANDMA_PIN` | `REPLY_CONTACT_NUMBER`, `CALLER_PIN` |
| daily `grandma_heard` | `message_heard` |

## Review Focus

- Uploads and withholds queued by the old box before the upgrade: still accepted by the worker (Task 1), and a queued withhold still shows as pending on the dashboard (Task 3).
- A `box.toml` that still says `red = "grandma"`: the red button keeps working (Task 4).
- Old event-log entries with old slot values: archive pages still render (Task 2).
- `sync_state.json` written by the old box: the import position is kept, so no message is imported twice or played as new (Task 3).
- The worker deployed with only the old secrets set: calls and texts still work (Task 1).

---

### Task 1: Worker accepts and uses the generic names

**Files:**
- Create: `cloud/worker/migrations/0002_generic_names.sql`
- Modify: `cloud/worker/src/{repo,keys,control,api,ivr,cron,env,index,deps,pin}.ts`, `cloud/worker/package.json` (description)
- Test: `cloud/worker/test/{api,cron,index,ivr}.test.ts`, `helpers.ts`, `fakes.ts`

**Interfaces:**
- Produces: `Settings.replyContactNumber: string`, `Settings.callerPin: string`; control kinds `child_new`, `child_withhold`; types `ChildRow`, `CallerMessageRow`; Repo methods `getChildMessage`, `registerChildMessage`, `withholdChildMessage`, `pendingChildMessages`, `markChildPublished`, `childMessagesNeedingSms`, `latestPublishedChildMessage`, `listChildMessages`, `insertCallerMessage`, `callerMessagesSince` (signatures as today's `<Child>`/`Grandma` methods); `replyContactSmsBody(fromNumber)`.

- [ ] **Step 1: Write failing tests**
  - `api.test.ts` "old and new message paths return the same rows": insert one caller message and one child message; `GET /api/grandma/messages` equals `GET /api/allowed_callers/messages`, and `GET /api/<child>/messages` equals `GET /api/child_user/messages`; both non-empty.
  - `api.test.ts` "old control keys still apply": PUT `control/<child>/r1.json` with `media_key: "recordings/<child>/2026/12/20/a.wav"`, then `control/<child>/r1-withhold.json`; `r1` is `withheld`. Repeat with `control/child_user/r2.json` and `recordings/child_user/...`.
  - `api.test.ts` "a withhold under the new key stops a message registered under the old key".
  - `index.test.ts` "old secret names still work": an env with only `GRANDMA_NUMBER` and `GRANDMA_PIN` gives settings with those values; when both old and new are set, the new one wins.
  - `ivr.test.ts`: an ingested recording's key starts with `recordings/allowed_callers/`.
- [ ] **Step 2: Run `npm test`.** Expected: the new tests fail.
- [ ] **Step 3: Write the migration**

```sql
ALTER TABLE <child>_messages RENAME TO child_messages;
ALTER TABLE grandma_messages RENAME TO caller_messages;
DROP INDEX <child>_status;
DROP INDEX grandma_recorded;
CREATE INDEX child_status ON child_messages(status, recorded_at);
CREATE INDEX caller_recorded ON caller_messages(recorded_at);
```

  `FakeD1` must apply every file in `migrations/` in order.
- [ ] **Step 4: Rename the code** using the table and interfaces above. `PUT_PREFIXES` keeps `recordings/<child>/` and adds `recordings/child_user/`; `GET_PREFIXES` also has both caller prefixes; the control key pattern is `^control\/(?:<child>|child_user)\/([A-Za-z0-9_]{1,100})(-withhold)?\.json$`. Mark each old name `// old name: remove with the PIN code`.
- [ ] **Step 5: Run `npm test && npm run typecheck`.** Expected: pass.
- [ ] **Step 6: Commit** `refactor(worker): generic names, old ones still accepted`

### Task 2: Box store names and migration

**Files:**
- Modify: `zozobox/store/{recordings,db,daily}.py` and every `Slot.GRANDMA` / `Slot.<CHILD>` user in `zozobox/`
- Test: `tests/store/test_store_{db,recordings,daily}.py`

**Interfaces:**
- Produces: `Slot.ALLOWED_CALLERS`, `Slot.CHILD_USER`; `Slot("grandma_message")` and `Slot("<child>_message")` still resolve to them; `DaySnapshot.message_heard`, `DailyState.message_heard`, `DailyState.mark_message_heard()`.

- [ ] **Step 1: Write failing tests**
  - `test_migration_renames_slots`: build a database with `MIGRATIONS[:1]`, insert live rows with slots `grandma_message` and `<child>_message`, open it with all migrations; `live(Slot.ALLOWED_CALLERS)` and `live(Slot.CHILD_USER)` return them with `heard_at` and `media` unchanged.
  - `test_old_slot_values_resolve`: both old strings map to the new members; `Slot("nope")` raises `ValueError`.
  - `test_old_daily_flag_is_read`: a daily row `{"grandma_heard": true}` gives `message_heard is True`; after `mark_message_heard()` the saved JSON has `message_heard` and no `grandma_heard`.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Append one migration with two `UPDATE recordings SET slot=... WHERE slot=...` statements. Resolve old values in `Slot._missing_`. Convert the daily key in `DailyState._load`.
- [ ] **Step 4: Run the full box suite.** Expected: pass.
- [ ] **Step 5: Commit** `refactor(store): generic recording slots with migration`

### Task 3: Box sync names

**Files:**
- Modify: `zozobox/sync/{api,client,state,fake,__main__}.py`, `zozobox/dashboard/{app,queries}.py` (withhold keys), `zozobox/engine/builders.py` (`new_media_rel` prefix)
- Test: `tests/sync/test_sync_client.py`, `tests/dashboard/test_pages.py`

**Interfaces:**
- Consumes: Task 1 paths and keys, Task 2 slots.
- Produces: `CallerMessage` (was `GrandmaMessage`), `ChildMessageStatus` (was `<Child>Status`), `CloudApi.caller_messages(since, limit)`, `CloudApi.child_messages()`; `SyncState.caller_since`, `caller_imported`, `caller_skipped`, `caller_failures`; constants `CALLER_PREFIXES`, `CHILD_PREFIXES`, `WITHHOLD_PREFIXES`, each a tuple with the new prefix first and the old one second.

- [ ] **Step 1: Write failing tests**
  - `test_old_sync_state_is_kept`: a state file with `grandma_since`, `grandma_imported=["RE1"]`, `grandma_skipped`, `grandma_failures` loads into the new fields, and a pass whose cloud returns `RE1` imports nothing.
  - `test_imports_old_and_new_keys`: messages keyed `recordings/grandma/...` and `recordings/allowed_callers/...` both import.
  - `test_announces_recording_with_old_media_path`: a live child recording at `recordings/<child>/...` is announced under `control/child_user/<id>.json` with its media key unchanged.
  - `test_old_queued_withhold_sent_first`: a pending `control/<child>/x-withhold.json` outbox item is sent before other uploads.
  - `test_old_withhold_shows_as_pending` (dashboard): the same item is reported for recording `x`.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement** with the constants above. Queries match both withhold prefixes; the recording id is the key's last path part minus `-withhold.json`.
- [ ] **Step 4: Run the full box suite.** Expected: pass.
- [ ] **Step 5: Commit** `refactor(sync): generic names, old keys and state still read`

### Task 4: Engine, roles and dashboard names

**Files:**
- Modify: `zozobox/config.py`, `boxconfig.py`, `app.py`, `run.py`, `assets.py`, `engine/{builders,engine,sources,steps}.py`, `mood/labeler.py`, `dashboard/{app,queries,templates,__main__}.py`, `deploy/box.toml.example`
- Rename: `tests/engine/test_engine_grandma.py` to `tests/engine/test_engine_messages.py`
- Test: `tests/test_boxconfig.py`

**Interfaces:**
- Produces: `Role.MESSAGES`, `builders.build_messages(eng, btn)`; test helper `Box.add_caller_message(name="g1")` (was `add_grandma`).

- [ ] **Step 1: Write failing tests** in `test_boxconfig.py`: `red = "messages"` and `red = "grandma"` both give `Role.MESSAGES`; a file naming both on two buttons is rejected as a duplicate role.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Only the `box.toml` parser accepts the old role name. The phrase key `say_hi_grandma` stays: its approved audio is stored under it, and the voicemail plan removes it. Flash codes, template variables and `--fake` key names change; displayed words do not.
- [ ] **Step 4: Run the full box suite.** Expected: pass.
- [ ] **Step 5: Commit** `refactor(engine): messages role and generic names`

### Task 5: The child's name is a setting

**Files:**
- Modify: `zozobox/store/settings.py`, `content/{prompts,pipeline,evergreen}.py`, `dashboard/{app,templates}.py`, `sync/client.py` (`config_record`); worker `time.ts` (`BoxConfig`), `control.ts`, `repo.ts`, `ivr.ts`, `cron.ts`
- Create: `cloud/worker/migrations/0003_child_name.sql`: `ALTER TABLE config ADD COLUMN child_name TEXT;`
- Test: `tests/store/test_store_settings.py`, `tests/content/test_content_pipeline.py`, `tests/dashboard/test_pages.py`, `tests/sync/test_sync_client.py`, worker `ivr`, `cron` and `api` tests

**Interfaces:**
- Produces: setting `child_name: str` (default `"Buddy"`, trimmed, 1 to 30 characters, no control characters or line breaks); prompt functions and constants that used `CHILD` take `child: str`; `config_record` includes `child_name`; worker `BoxConfig.child_name: string`, defaulting to `"Buddy"` when absent.

- [ ] **Step 1: Write failing tests**
  - Settings: default `"Buddy"`; `"  Ada "` saves as `"Ada"`; `""`, 31 characters and `"A\nB"` are rejected.
  - Pipeline: with `child_name="Ada"`, the story prompt and both system prompts contain `Ada` and not `Buddy`; with the default of the time they are byte-identical to today's (compare with text captured before the change).
  - Evergreen: with the default name, media paths are unchanged; with `Ada`, story text and path differ, so new audio is made and the old audio is not reused.
  - Dashboard: the settings page saves the name, and pages show `Ada` where they showed the child's name.
  - Worker: a config without `child_name` is accepted and calls say "Buddy"; with `"Ada"` the greeting, menu and text message say "Ada". A non-string or over-long value gives 422.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Evergreen texts use a `{child}` placeholder. The media path gains a suffix from the name only when it isn't the default. Escape the name in TwiML with the existing `say` helper.
- [ ] **Step 4: Run both suites.** Expected: pass.
- [ ] **Step 5: Commit** `feat: child's name is a setting`

### Task 6: Docs, leftovers and changeover

**Files:**
- Modify: `SPEC.md`, `README.md`, `docs/{SYNC,ENGINE,DEPLOY}.md`, `cloud/worker/README.md`, `deploy/host-setup.sh`

- [ ] **Step 1: Update the docs** to the new code names. Dated logs (`BRINGUP.md`, finished `PLAN.md` items) stay as written.
- [ ] **Step 2: Write the changeover in DEPLOY.md:** back up `~/.local/share/zozobox` on the Pi; in `cloud/worker` run `npm run migrate:remote` and then `npm run deploy` straight away (between the two, calls can fail, though Twilio recordings are retried); check `/api/health`; merge the PR so the Pi updates. Old secrets keep working and can be renamed later. Rolling the box back means restoring the backup.
- [ ] **Step 3: Check leftovers:** `git grep -niE "grandma|<child>" -- zozobox cloud/worker/src deploy`. Expected: only old-name compatibility lines, the default name `"Buddy"`, the displayed "Grandma-La" and the `say_hi_grandma` phrase. List them in the PR description.
- [ ] **Step 4: Run both suites.** Expected: pass.
- [ ] **Step 5: Commit** `docs: generic names and changeover steps`, push the branch and open a PR.
