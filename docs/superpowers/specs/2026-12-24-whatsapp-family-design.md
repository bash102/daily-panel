# Messages from family who use WhatsApp: plan

Status: the owner accepted the link on 2026-12-24, as long as it works from WhatsApp abroad. The trial page (step 1) worked on the relative's own Android phone the same day, and the sound was good. The parental controls are live. The plan is `docs/superpowers/plans/2026-12-24-message-page.md`.

## Goal

A relative who lives abroad and uses WhatsApp for everything can leave the child a message, and hear the child's messages, without paying for an international call.

## Why not a WhatsApp number

A program can only answer WhatsApp through the WhatsApp Business Platform. Two things rule it out here:

- **The terms.** Since September 23, 2026 they require using it "solely for business, commercial, and authorized purposes, and not for personal use" ([section 3](https://www.whatsapp.com/legal/WhatsApp-Terms-for-WhatsApp-Business-Platform)). A family line is personal use.
- **Calls need a bigger account.** [Calling](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling) needs a limit of at least 2,000 different people a day; new accounts start at 250 and usually grow by verifying a business ([Meta](https://developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits)).

Unofficial WhatsApp libraries break the terms too and can get the person's own account [banned](https://faq.whatsapp.com/1217634902127718).

## Approaches

| | What the relative does | Cost | Drawback |
|---|---|---|---|
| **A. Private message page (recommended)** | Taps a link kept in the WhatsApp chat, then Record or Listen | No per-minute fee | A web page, not a WhatsApp call |
| B. Phone call from a web page | Taps the same kind of link and gets today's phone menu | Twilio, $0.004 a minute | Drops if they leave the page; menu needs an on-screen keypad |
| C. Wi-Fi calling | Calls the current number over Wi-Fi | Depends on their carrier | Only if their phone plan supports it; check the bill after one call |
| D. WhatsApp voice notes | Sends a voice note | Small per-message fees | Only with a real business behind the number |

C needs no work and can be tried today, if they have a US phone plan.

## Plan for A

**For the relative**

- Each allowed caller can have a private link. It opens a page that greets them by name.
- **Record:** up to 120 seconds, listen back, then send or try again.
- **Listen:** the child's latest message, only for the person who may hear them (the reply contact).
- The page is in English or Italian. It follows the phone's language, with a switch on the page.

**For parents**

- In Settings, each saved caller gets "Create link" and "Turn off link". A new link is shown once, with "Share link" (the phone's share menu, so WhatsApp works) and "Copy". Creating another one replaces it.
- The caller list needs no phone number for someone who only uses a link.
- Messages arrive as they do from a phone call. Holds and daily limits from the parental controls apply, because they belong to the caller.

**Safety**

- The link works like a password, so it is long and random, and only a scrambled copy is stored. The secret part comes after a `#`, which browsers don't send, so it stays out of the server's logs. Turning it off, or removing the caller, stops it with the next sync, normally within a minute while the box is online.
- The page has no other data: no caller list and no history.
- An upload must be a WAV file of at most 120 seconds. Each caller can send at most 20 a day, or their own daily limit if that is lower. Failed tries aren't counted: the secret is 32 random bytes, too long to guess.
- The recordings go to the family's own Cloudflare account. Neither Twilio nor Meta receives the audio.

**How**

- The page and its three routes live in the existing phone line worker.
- The browser turns the recording into WAV before sending, so the storage, the box and the archive stay as they are.

**Build order**

1. **Trial page**, not connected to the box: record, convert, play back. Done, and it worked.
2. The links: create, share, turn off, and callers without a phone number.
3. Sending and listening, with the limits.
4. The buttons in Settings.

Each update of the live phone line needs the owner's approval.

## Not checked yet

- An iPhone. The trial ran on Android only.
- How they learn about a new message from the child. The first version has no alert: a parent can send the link again in WhatsApp.
