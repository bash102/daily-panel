/** Cloudflare Worker entry: maps bindings to Deps and dispatches. */

import { handleRequest } from "./app";
import { runCron } from "./cron";
import { DEFAULT_VOICE, makeDeps, parseNumberList, type Deps } from "./deps";
import type { Env } from "./env";
import { transcribe } from "./transcribe";
import type { ObjectStore, SqlDb } from "./types";

export function depsFromEnv(env: Env): Deps {
  const limit = Number(env.GLOBAL_PIN_FAILURE_LIMIT ?? "");
  return makeDeps({
    db: env.DB as unknown as SqlDb,
    archive: env.ARCHIVE as unknown as ObjectStore,
    transcribe: (wav) => transcribe(env.AI, wav),
    twilioAccountSid: env.TWILIO_ACCOUNT_SID,
    settings: {
      publicBaseUrl: (env.PUBLIC_BASE_URL ?? "").replace(/\/+$/, ""),
      voice: env.TWILIO_VOICE || DEFAULT_VOICE,
      // || so that an empty new secret falls back to the old one
      callerPin: env.CALLER_PIN || env.GRANDMA_PIN || "", // old name: remove with the PIN code
      requirePin: env.REQUIRE_PIN === "true",
      boxToken: env.BOX_TOKEN ?? "",
      mediaSigningKey: env.MEDIA_SIGNING_KEY ?? "",
      twilioAuthToken: env.TWILIO_AUTH_TOKEN ?? "",
      fromNumber: env.TWILIO_FROM_NUMBER ?? "",
      replyContactNumber: env.REPLY_CONTACT_NUMBER || env.GRANDMA_NUMBER || "", // old name: remove with the PIN code
      parentNumbers: parseNumberList(env.PARENT_NUMBER ?? ""),
      pin: Number.isInteger(limit) && limit >= 0 && (env.GLOBAL_PIN_FAILURE_LIMIT ?? "").trim() !== "" ? { globalLimit: limit } : {},
    },
  });
}

export default {
  async fetch(req: Request, env: Env): Promise<Response> {
    return handleRequest(depsFromEnv(env), req);
  },

  async scheduled(_event: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(
      runCron(depsFromEnv(env)).then(
        (r) => console.log(`cron: ${JSON.stringify(r)}`),
        (e) => console.error(`cron failed: ${String(e)}`),
      ),
    );
  },
} satisfies ExportedHandler<Env>;
