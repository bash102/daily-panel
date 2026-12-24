# Parental controls: design

Status: approved by the owner on 2026-12-24. The daily limit is for callers only, not for the child.

Changed by the owner on 2026-12-24 after seeing the panel: no switch for all callers, and the child's switch is called outgoing messages.

## Goal

A parent decides what waits for their OK before the child or the family hears it, and how many messages each caller can leave in a day.

## How it works today

- Callers' messages play as soon as the box downloads them. A parent can withhold one afterwards, and that can't be undone.
- The child's messages are published after the review delay, unless a parent withholds them first.
- Stories, letter cards, coloring pages, spoken phrases and computer-voice soundboard clips wait for approval until one date, the same for all of them. After it they are approved automatically. Weather never waits.
- Nothing limits how many messages a caller leaves. One call is one message, up to 120 seconds.

## What a parent sees

**Settings, new "Parental controls" card.** One switch per kind, "Wait for my OK":

| Kind | Starts as |
|---|---|
| The child's outgoing messages | off (the review delay still applies) |
| Stories | on while the current approval period lasts, otherwise off |
| Letter cards | same |
| Coloring pages | same |
| Spoken phrases and names | same |
| Soundboard clips made by the computer voice | same |
| Weather cards | off |

A new box has no approval period, so the five kinds in the middle start on.

Under the switches: "Messages from callers: choose for each person under Phone line."

The switches replace the "Automatic approval starts on" date. A kind stays held until a parent switches it off, instead of ending on a date nobody remembers.

**Settings, Phone line.** Each caller gets two more fields:

- "Their messages": "Play right away" (default) or "Wait for my OK".
- "Messages per day" (empty means no limit; 1 to 20).

**Approvals.** Held messages appear with who they are from or to, the time, a player, and Approve and Reject. They count in the number next to "Approvals". Rejecting works like withholding does now: the message never plays, and the archive keeps it.

## Rules

1. A held message changes nothing for the child: no pulsing light and no sound. The caller's previous message stays playable.
2. Approving makes it the caller's current message and starts the pulse, unless a newer one was already approved.
3. A switch affects messages and content that arrive after it is changed. What is already waiting stays on Approvals after a switch is turned off, and doesn't stop new items of that kind. The exception is a weather card: a newer card for the same day replaces it.
4. A held child's message is not published, however long it waits. Approving it publishes it without the review delay, but never during quiet hours.
5. The daily limit counts messages that were recorded, from midnight to midnight in the box's time zone. Hanging up without a message doesn't count.
6. A caller at the limit hears "You've already left your messages for today. Please call again tomorrow!" The one caller who can hear the child's messages still can.
7. A weather card leaves Approvals when its day is over.
8. Every caller hears "Thank you! Your message is saved. Goodbye!" instead of "will hear your message soon", which a hold would make untrue. They aren't told about a hold.

## Approaches

**Where to hold messages**

- **On the box (chosen).** The box alone decides what plays, so a hold works offline and needs no new state in the cloud. For the child's messages, the box waits to tell the cloud to publish.
- **In the cloud.** Would stop held audio from reaching the box, but parents listen to it on the box's own panel, so it has to get there anyway.

**Where to limit callers**

- **In the cloud (chosen).** Only the phone line can tell a caller before they record.
- **On the box.** Could only drop messages after someone had already spoken them.

## Build order

1. **Box:** a "held" state for recordings, set in the same step that saves a message, with approve and reject. Tests: the light stays off, the earlier message still plays, approving out of order, a message that arrives late.
2. **Box:** the per-kind switches, replacing the date. An update must not approve anything that is waiting.
3. **Phone line:** the two caller fields (optional, so lists saved earlier still load), the daily limit and the new wording.
4. **Panel:** the Settings card, the caller fields and held messages on Approvals.

Steps 1, 2 and 4 reach the box by merging. Step 3 also needs an update of the live phone line, which the owner approves separately. An older phone line ignores the new fields, so nothing breaks in either order. Until it is updated, the limit isn't enforced and an approved message still waits for the review delay, so update it first.

## Limits

- Parents have to open the panel to see that something is waiting. It sends no notification today, and this design adds none.
- Two calls at the same moment can go one over the limit.
- Removing a caller and adding them again starts their count over.
- Mood answers and imported soundboard clips are not held. The first need an answer right away; a parent added the second.
