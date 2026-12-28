# zozobox worker

Cloudflare Worker for the button box (SPEC 7.0, 7.2, 7.3; PLAN M8):

- **The caller line**: a Twilio voice webhook. Only callers on the parents' list get in; anyone else hears one sentence and the call ends. Listed callers record a message for the child (up to 120 s), and can listen back, send it or delete it. The reply contact first gets a menu: press 1 to hear the child's latest published message, or press 2 to record.
- **The message page**: a listed caller with a private link records a message in their phone's browser, without calling. The reply contact also hears the child's latest published message there.
- **Review timer**: The child's replies publish `review_delay_s` (default 1 hour) after recording. The review clock pauses during quiet hours. A message a parent approved on the box has no delay. A cron every 5 minutes publishes due messages and texts the reply contact, if they have a number, once for each one.
- **Archive**: R2 bucket `ARCHIVE` is the primary copy. Callers' recordings are copied from Twilio into R2, then deleted from Twilio.
- **Speech-to-text**: turns the child's mood answers into words with Whisper on Workers AI. The clips and the words are not stored or logged.
- **Pi sync API**: the box uploads its outbox and downloads the callers' messages. The protocol is in [docs/SYNC.md](../../docs/SYNC.md).

State lives in D1 (`DB`). The schema is in `migrations/`.

## Layout

| File | What it does |
|---|---|
| `src/index.ts` | Worker entry (`fetch`, `scheduled`). Maps the bindings to `Deps`. |
| `src/app.ts` | Router. Checks the Twilio signature on `/twilio/*` and serves `/media/<token>`, `/api/*` and `/family/*`. |
| `src/family.ts` | The message page's routes (`/family/*`), their limits and the upload's WAV check. |
| `public/messages/` | The message page, served as static assets at `/messages/`. `public/_headers` sets its security headers. |
| `src/ivr.ts` | TwiML for the call flow, plus recording ingest (Twilio to R2 and D1, then deleting Twilio's copy). |
| `src/phoneLine.ts` | Who may call and who the reply contact is: the saved list, or `REPLY_CONTACT_NUMBER` without one. |
| `src/pin.ts` | PIN check, per-caller lockout and the line-wide brute-force limit. Used only with `REQUIRE_PIN` on. |
| `src/api.ts`, `src/control.ts`, `src/keys.ts` | Pi API, the `control/` commands and key validation. |
| `src/cron.ts` | Publishing, the reply contact's texts and retries. |
| `src/time.ts` | Quiet hours in an IANA timezone and `computePublishAt` (review clock with the quiet-hours pause). |
| `src/twilioSignature.ts`, `src/mediaToken.ts`, `src/crypto.ts` | HMAC-SHA1 request validation, signed media URLs and a constant-time compare (WebCrypto). |
| `src/twilioApi.ts` | Twilio REST calls (SMS, download recording, delete recording) over an injected `fetch`. |
| `src/repo.ts` | All the SQL. |
| `test/` | vitest. D1 is faked with `node:sqlite` running the real migrations, and R2 with a Map. Twilio is a fake, or a mocked `fetch`. No network. |

## Develop

```bash
npm install
npm test            # vitest
npm run typecheck   # tsc --noEmit (worker types + test types)
npx wrangler dev    # local; put secrets in .dev.vars (git-ignored)
```

Needs Node 22 or later. The tests use `node:sqlite`, which may print an ExperimentalWarning.

## Deploy

1. Log in: `npx wrangler login`.
2. Create the D1 database: `npx wrangler d1 create zozobox`. Copy the `database_id` it prints into `wrangler.toml`.
3. Apply the migrations: `npx wrangler d1 migrations apply zozobox --remote`.
4. Create the R2 bucket: `npx wrangler r2 bucket create zozobox-archive`.
5. Set `PUBLIC_BASE_URL` in `wrangler.toml` to the worker's public https origin, for example `https://zozobox.<account>.workers.dev` or a custom domain. Use no trailing path. Twilio's webhook URLs must start with exactly this origin.
6. Set the secrets. Each command prompts for the value, so it never goes into a file or your shell history.
   ```bash
   for s in TWILIO_ACCOUNT_SID TWILIO_AUTH_TOKEN TWILIO_FROM_NUMBER REPLY_CONTACT_NUMBER \
            PARENT_NUMBER CALLER_PIN BOX_TOKEN MEDIA_SIGNING_KEY; do
     npx wrangler secret put "$s"
   done
   ```
   - Phone numbers are in E.164 form, for example `+15551234567`.
   - `PARENT_NUMBER` may list several parents, comma-separated: `+15551234567,+15557654321`. Each one gets every lockout text (only sent with `REQUIRE_PIN` on); a failed send to one does not stop the others.
   - `TWILIO_FROM_NUMBER` is the Twilio number callers dial.
   - `REPLY_CONTACT_NUMBER` is the only number that can call, and the one that gets the texts, until a parent saves a caller list on the dashboard. The list then decides both.
   - `CALLER_PIN` is exactly 4 digits. It is only asked for with `REQUIRE_PIN` on.
   - These two were called `GRANDMA_NUMBER` and `GRANDMA_PIN`. The old names still work while the new ones are unset.
   - `BOX_TOKEN` and `MEDIA_SIGNING_KEY` are long random strings, for example from `openssl rand -base64 32`. They must be different from each other. Put the same `BOX_TOKEN` on the Pi as `ZOZOBOX_BOX_TOKEN`.
7. Deploy: `npx wrangler deploy`. The cron trigger (`*/5 * * * *`) and the message page (`[assets]` in `wrangler.toml`) are deployed with the worker.
8. In the Twilio console, under Phone Numbers, open the number and set:
   - **A call comes in**: Webhook, `POST https://<PUBLIC_BASE_URL host>/twilio/voice`.
   - Leave the SMS webhook empty. The worker only sends texts.
   - The other URLs (`/twilio/pin`, `/twilio/menu`, `/twilio/recorded`, `/twilio/review`, `/twilio/recording-status`) are set by the TwiML itself.
9. On the Pi, set `ZOZOBOX_CLOUD_URL=<PUBLIC_BASE_URL>` and `ZOZOBOX_BOX_TOKEN`, then run `python -m zozobox.sync run`.
10. Smoke test: `curl -H "Authorization: Bearer $BOX_TOKEN" $PUBLIC_BASE_URL/api/health`. Then call the number.

Optional vars:
- `REQUIRE_PIN`: off by default. Exactly `"true"` makes listed callers enter `CALLER_PIN` too. To switch it on, uncomment it in `wrangler.toml` and run `npm run deploy`. Callers who are not listed are turned away either way. The PIN code stays until the owner signs off the testing cycle ([docs/BRINGUP.md](../../docs/BRINGUP.md), step 9), and is then removed.
- `TWILIO_VOICE`: the `<Say>` voice. The default is `Polly.Joanna`.
- `GLOBAL_PIN_FAILURE_LIMIT`: only with `REQUIRE_PIN` on. Wrong PINs from all callers in one hour before the line locks for an hour, for every number except `REPLY_CONTACT_NUMBER`. The default is 10, and `0` turns the line lock off. See docs/SYNC.md, "The caller line: PIN lockouts".

## Upgrading a worker from before the generic names

`migrations/0002` renames the D1 tables, and the old worker cannot use the renamed tables. Do this upgrade from commit `a158458`: in later versions `0002` fails on a database that has only `0001`, and the worker refuses the old box's paths for the child's messages. Run the migrations and the deploy back to back, and calls that arrive in between fail:

```bash
git checkout a158458
npm ci
npm run migrate:remote
npm run deploy
```

For the rest (box backup, checks, order and the way back), follow [docs/DEPLOY.md, "Changing over to the generic names"](../../docs/DEPLOY.md#changing-over-to-the-generic-names). When the box runs the new code, go on to the next section to reach the latest version.

## Upgrading a worker from before the caller list

`migrations/0004` and `0005` only add columns and a table, so the old worker keeps working on the migrated database. The new worker needs both: apply them first. Follow [docs/DEPLOY.md, "Changing over to the caller list"](../../docs/DEPLOY.md#changing-over-to-the-caller-list), which starts with a check that no recording is waiting.

## Upgrading a worker from before the daily limit and approvals

`migrations/0006` only adds a column with a default, so the old worker keeps working on the migrated database. Apply it first, then deploy. See [docs/DEPLOY.md, "Updating the phone line for parental controls"](../../docs/DEPLOY.md#updating-the-phone-line-for-parental-controls).

## Upgrading a worker from before private links

No migration: deploy it, before the box gets the new version. See [docs/DEPLOY.md, "Updating the phone line for private links"](../../docs/DEPLOY.md#updating-the-phone-line-for-private-links), which also says what to do before going back.

## Upgrading a worker from before listening back

`migrations/0007` only adds a table, so the old worker keeps working on the migrated database. The new worker needs it: apply it first, then deploy. See [docs/DEPLOY.md, "Updating the phone line for listening back"](../../docs/DEPLOY.md#updating-the-phone-line-for-listening-back).

## Behavior notes

**Who can call**
- The number is checked before any prompt. A number that is not listed, or a hidden one, hears "This line is only for family and friends. Contact the child's caretakers for access." and the call ends. The attempt goes into `rejected_calls` (no number for a hidden caller) and is deleted after 90 days.
- The list comes from the box in `control/config.json`. While it is empty or missing, `REPLY_CONTACT_NUMBER` is the only caller, named Grandma-La.
- Two numbers with a country code must match exactly.
- The list is read again at every step, so a caller who is removed during a call is cut off at the next step. A recording already started is still stored, but the box does not play it.
- If the stored list cannot be read, nobody gets in until the box sends a good one.
- Logs show at most the last 4 digits of a number.

**Security**
- Every `/twilio/*` request must carry a valid `X-Twilio-Signature`: HMAC-SHA1 with the auth token, over the full URL plus the sorted POST params. Anything else gets a 403.
- The signature is checked against the URL the worker received, and against the same path and query under `PUBLIC_BASE_URL`.
- The menu, the recording and the recording callback also require a call SID that was let in within the last 2 hours.
- A recording from a call that was not let in is deleted from Twilio and not archived.

**PIN lockout** (only with `REQUIRE_PIN` on)
- Three wrong PINs from one caller within an hour hang up the call and lock that caller out for 1 hour. Every number in `PARENT_NUMBER` gets one text per lockout.
- The line-wide limit locks the line for every number except `REPLY_CONTACT_NUMBER`, and also sends one text.

**Daily limit**
- A caller with `per_day` in the list can leave that many messages between midnights in the configured timezone, by phone and from the message page together. Empty, rejected, failed and deleted recordings don't count. Only messages stored within moments of each other, or a call that was already recording, can go over. The page has its own limit for a caller without `per_day` ([docs/SYNC.md, "The message page"](../../docs/SYNC.md#the-message-page)).

**Listening back**
- After recording, a caller presses 1 to listen, 2 to send or 3 to delete. No key sends it, and so does hanging up. The choice is in `recording_reviews`.
- The recording stays at Twilio until then: it is not in R2, and the box does not see it. A deleted one is only deleted from Twilio.
- Twilio does not say when someone hangs up while choosing. The cron sends their message 3 minutes after their last key (`REVIEW_MS`), so it can take up to 8 minutes. Hanging up while still recording, or pressing 2, sends it at once.

**Message page**
- Each `/family/*` request needs the secret from a private link. It is checked against the hashes in the list, read at that moment. Turning a link off takes effect when the box's config arrives. The routes are in [docs/SYNC.md, "The message page"](../../docs/SYNC.md#the-message-page).
- Uploads go straight to R2 and D1. Logs show the message id only.

**Playback**
- Only the reply contact can hear the child's messages, by phone or on their message page: the newest published one that has not been withheld. Someone newly chosen as the reply contact hears it too.
- `<Play>` uses `/media/<token>`. The token is HMAC-SHA256 signed and expires after 10 minutes, and only keys under `recordings/`, and a caller's own new recording at Twilio (`twilio/<sid>`), can be played.

**Publishing**
- The review clock runs only outside quiet hours. Quiet hours are local wall-clock times in the configured timezone and may span midnight.
- A message recorded during quiet hours starts its clock when they end. A window that runs out exactly when quiet hours start waits until they end.
- Nothing publishes while it is quiet.
- A message whose audio has not reached R2 yet waits for it.
- A message sent with `approved` has no review delay. Quiet hours still apply.
- A newer reply from the child supersedes older pending ones, so only one is published (the single live slot, SPEC 2.2). A withhold is final.
- The reply contact's text is retried up to 5 times. When nobody is the reply contact at publishing, or one without a number, nobody is texted, then or later.

**Ingest**
- On `recordingStatusCallback`, the recording is downloaded as WAV with Basic auth. Downloads are only made from `api.twilio.com`, so the credentials never go anywhere else.
- It is stored at `recordings/allowed_callers/YYYY/MM/DD/<RecordingSid>.wav`, using the box's local date, and registered in D1 with the caller's id, number and name. Only then is Twilio's copy deleted.
- Failures are retried by the cron, up to 12 attempts.
