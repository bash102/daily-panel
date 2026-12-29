/**
 * Every-5-minutes job: publish the child's messages whose review window is over
 * or that a parent approved (never during quiet hours),
 * text the reply contact, if they have a number, once per published message, retry recording ingests, prune.
 * An unreadable caller list stops publishing and texting until the box sends a good one.
 */

import type { Deps } from "./deps";
import { MAX_INGEST_ATTEMPTS, settleRecording } from "./ivr";
import { effectiveLine, replyContact } from "./phoneLine";
import { computePublishAt, iso, isQuiet, parseIso } from "./time";

export const MAX_SMS_ATTEMPTS = 5;
const DAY_MS = 86400_000;
const REJECTED_CALLS_KEPT_MS = 90 * DAY_MS;

export interface CronReport {
  published: string[];
  texted: string[];
  waitingForMedia: string[];
  ingestsRetried: number;
}

export function replyContactSmsBody(fromNumber: string, child: string): string {
  return `New message from ${child}! Call ${fromNumber} to listen.`;
}

export async function publishDue(d: Deps, report: CronReport): Promise<void> {
  const cfg = await d.repo.getConfig({ strictLine: true });
  // Nobody to text when it is published: nobody is texted later either.
  const smsAttempts = replyContact(effectiveLine(cfg, d.settings.replyContactNumber))?.number ? 0 : MAX_SMS_ATTEMPTS;
  const now = d.now();
  const quietNow = isQuiet(now, cfg);
  for (const m of await d.repo.pendingChildMessages()) {
    try {
      const recordedAt = parseIso(m.recorded_at);
      if (!recordedAt || !m.media_key) continue;
      // Recomputed every run, so a config change applies to pending messages.
      const publishAt = computePublishAt(recordedAt, m.approved ? { ...cfg, review_delay_s: 0 } : cfg);
      if (m.publish_at !== iso(publishAt)) await d.repo.setPublishAt(m.rec_id, iso(publishAt));
      if (quietNow || now.getTime() < publishAt.getTime()) continue;
      if (!(await d.archive.head(m.media_key))) {
        // The "new" command can arrive before the audio upload; wait for it.
        report.waitingForMedia.push(m.rec_id);
        continue;
      }
      if (await d.repo.markChildPublished(m.rec_id, iso(now), smsAttempts)) {
        report.published.push(m.rec_id);
        d.log.info(`cron: published child message ${m.rec_id}`);
      }
    } catch (e) {
      d.log.error(`cron: publishing ${m.rec_id} failed: ${String(e)}`);
    }
  }
}

export async function sendReplyContactTexts(d: Deps, report: CronReport): Promise<void> {
  const cfg = await d.repo.getConfig({ strictLine: true });
  const contact = replyContact(effectiveLine(cfg, d.settings.replyContactNumber));
  if (!contact?.number) return;
  for (const m of await d.repo.childMessagesNeedingSms(MAX_SMS_ATTEMPTS)) {
    try {
      await d.twilio.sendSms(contact.number, replyContactSmsBody(d.settings.fromNumber, cfg.child_name));
      await d.repo.markSmsSent(m.rec_id, iso(d.now()));
      report.texted.push(m.rec_id);
    } catch (e) {
      d.log.error(`cron: texting the reply contact about ${m.rec_id} failed: ${String(e)}`);
      await d.repo.bumpSmsAttempt(m.rec_id, iso(d.now()));
    }
  }
}

export async function runCron(d: Deps): Promise<CronReport> {
  const report: CronReport = { published: [], texted: [], waitingForMedia: [], ingestsRetried: 0 };
  const steps: [string, () => Promise<void>][] = [
    ["publish", () => publishDue(d, report)],
    ["sms", () => sendReplyContactTexts(d, report)],
    [
      "ingest",
      async () => {
        for (const row of await d.repo.ingestsToRetry(MAX_INGEST_ATTEMPTS)) {
          report.ingestsRetried++;
          await settleRecording(d, row);
        }
      },
    ],
    ["prune", () => d.repo.pruneCalls(iso(new Date(d.now().getTime() - DAY_MS)))],
    // Two days: a deleted message must not count for the daily limit (ivr.ts, DAY_LOOKBACK_MS).
    ["prune reviews", () => d.repo.pruneReviews(iso(new Date(d.now().getTime() - 2 * DAY_MS)))],
    ["prune rejected", () => d.repo.pruneRejected(iso(new Date(d.now().getTime() - REJECTED_CALLS_KEPT_MS)))],
  ];
  for (const [name, step] of steps) {
    try {
      await step();
    } catch (e) {
      d.log.error(`cron: ${name} step failed: ${String(e)}`);
    }
  }
  return report;
}
