# Personalization: the child's people, comfort things and places

Date: 2026-12-20. Status: approved by the owner 2026-12-21. A builder check was run; its questions are answered below.

## Why

The nightly stories and coloring pages are generic: they know only the child's name. The owner
wants them to feel like the child's own world: the people who look after the child, the stuffed animals
and blanket the child loves, and the places the child can see (the ocean, a lake, the mountains, the
train, a special building in town). A two-year-old lights up at "Mama", "Bunny" and "the
big bridge".

## Goals

- Parents enter, on the dashboard settings page:
  - **Caregivers**: names as the child says them ("Mama", "Baba", "Grandma La").
  - **Comfort things**: a name and what it is ("Bunny: a gray stuffed rabbit", "Blankie: a
    soft yellow blanket"), so stories say the name and drawings show the right thing.
  - **The child's places**: short phrases for local features ("the ocean", "the red streetcar").
- A **Use my location** button fills the weather location's latitude and longitude from the
  browser.
- A **Suggest places** button sends the town name to Claude once and adds suggested local
  features to the places field. The parent edits the list before saving. (Owner chose this:
  "Claude suggests, I choose".)
- Stories and coloring pages draw on these lists, now and then, where they fit.

## Non-goals

- No reverse geocoding or map service: the parent types the town name (one field already
  exists: the location's Name).
- Weather stays plain and direct (owner feedback on PR #19); it does not use the lists.
- Letter words, the fixed phrases and the soundboard do not change.
- No tracking of how often each person or thing has appeared (see "Frequency" below).

## Anti-goals (a failure even if it works)

- Every story about Mama and Bunny. The details should feel like a treat, not a template.
- Content that sounds like surveillance: street names, addresses, "your house on ...".
- A suggested place that is not cheerful for a toddler (a hospital, cemetery, prison, police
  station) or one that carries a brand or logo.
- Loosening the safety rules beyond exactly the names and places the parent entered.

## Constraints found in the code

- `CONTENT_RULES` rule 7 (zozobox/content/prompts.py) says "only the first name {child}. No
  surnames, places or addresses", and the independent safety reviewer (`REVIEW_SYSTEM`) enforces
  the same rules. Today a story naming "Mama" or "the ocean" can fail review. Both system
  prompts are module constants built at import, so they must become functions of the settings.
- Privacy today: per SPEC.md 7.1, AI providers only get the child's first name and the age range, only
  coordinates go to Open-Meteo, and Claude never sees the location (pipeline.job_weather
  comment). The owner accepted (2026-12-20) that after this change:
  - caregiver names, comfort things and places go to Claude with every nightly generation
    and review;
  - they also reach OpenAI: story chunks and coloring intros are spoken by OpenAI TTS, and a
    place used as a coloring subject goes to the OpenAI image model;
  - a comfort thing's name never goes to the image model, only its description (enforced in
    code, see Coloring below);
  - the town name goes to Claude only when the parent presses Suggest places;
  - coordinates still go only to Open-Meteo.
  SPEC.md 7.1 "Privacy" and docs/DEPLOY.md must say this (SPEC updated with this design).
- Settings are typed specs in `zozobox/store/settings.py` (`SPECS`, parse + dump, validated
  on write), edited on the dashboard settings page (`settings_form` / `settings_submit` in
  zozobox/dashboard/app.py, template in templates.py).
- The dashboard's CSP is `script-src 'self'`: scripts must live in the static `app.js`
  (templates.JS), no inline handlers.
- Browsers share location only on a secure origin. The dashboard is reached at
  `https://raspberryfly.tailaba449.ts.net:8792` (secure) or through an SSH tunnel at
  `http://localhost:8791` (also secure). If `navigator.geolocation` is missing or refused,
  the button shows a short message and the fields stay as they were.
- The dashboard process gets `~/.config/zozobox/env` like the rest of the unit, so it can
  build the content `Clients` and call Claude. Spend goes through the same spend meter
  (purpose `place_suggest`) and respects the monthly cap.

## Approaches considered

- **A. Parent types the places.** Full control, no extra calls; parent does all the typing.
- **B. Claude picks places from the town every night.** No typing, but it sends the town
  nightly and may name places the child has never seen or get them wrong.
- **C. Claude suggests once, parent chooses (chosen by the owner).** Uses the location without
  nightly guessing; the nightly content sees only the saved list.

## Design

### Settings (zozobox/store/settings.py)

Three new specs, defaults empty:
- `caregivers`: list of up to 6 names, each 1 to 30 characters.
- `comfort_things`: list of up to 6 `{name, what}`; name 1 to 30 characters, what 0 to 60.
- `places`: list of up to 8 phrases, each 1 to 40 characters.

Validation (my call): trim, drop empties and duplicates, reject newlines and anything with
`<`, `>`, `{`, `}` or `http`, since the values go into prompts and HTML. Over the limits is a
`SettingsError` shown on the form like the other settings.

### Dashboard settings page

A new section **The child's world** under Weather location (my call on layout, builder may refine):
- Caregivers: a textarea, one name per line.
- Comfort things: a textarea, one per line as `Name: what it is`.
- The child's places: a textarea, one per line, with a **Suggest places** button beside it.
- Short helper text: what these are used for, and that they are sent to Claude when content
  is written.

Weather location section gains a **Use my location** button: fills latitude and longitude
(rounded to 3 decimals, about 100 m; my call) and leaves the Name for the parent.

**Suggest places**: `app.js` POSTs to a new authed, CSRF-checked endpoint
`/settings/suggest-places` with the town name currently in the Name field (the saved name if
the field is empty). The server calls Claude with a new `places_prompt(town)` (JSON schema:
`{"places": [string]}`) and returns up to 8 phrases. The page appends the ones not already in
the textarea. Nothing is saved until the parent presses Save. Errors (no town, no API key,
spend cap, Claude down) come back as a short message by the button.

`places_prompt` asks for visible, cheerful things a toddler in that town could see or ride:
natural features, trains and boats, parks, bridges, towers, a zoo or aquarium. Each 1 to 5
words, lowercase, written as a toddler would hear it ("the big orange bridge", not the
official name, my call). No hospitals, cemeteries, prisons, police, brands, sports teams or
anything scary. The suggestions are not safety-reviewed: the parent reads them before saving,
and nightly content using them is reviewed as usual.

### Content generation (zozobox/content/prompts.py, pipeline.py)

- A `world_block(settings)` helper renders the three lists as a short "the child's world" section
  (empty string when all three are empty, so behaviour is unchanged for boxes without them).
- `generation_system(world)` and `review_system(world)` replace the constants. Rule 7 becomes:
  "No personal details: only the first name {child} and the people, comfort things and places
  listed under the child's world. No surnames, street names, addresses, or other named people or
  specific real places." The reviewer gets the same list.
- Reviewer strictness (my call, from the builder check): only proper names and specific real
  places that are not on the list fail. Everyday words stay allowed as today: "Mommy",
  "Grandpa", "a teddy bear", "the park", "home", "the garden".
- **Story** prompt: "You may include one caregiver, one comfort thing or one place from the child's
  world when it fits naturally. Most stories use one or none; never all of them."
- **Coloring** theme prompt: "Now and then the subject can be one of the child's comfort things or
  places." `COLORING_SCHEMA` gains an optional `comfort_thing` field (the name of the comfort
  thing used, or empty). When it names a saved comfort thing, the code writes the image
  subject from that thing's stored description ("a gray stuffed rabbit"), and the title and
  intro may use its name ("Bunny"). Whatever the field says, the code also checks the image
  subject and replaces any comfort-thing or caregiver name in it with the description (or
  drops a caregiver name), so names never reach the image model. Places may appear in the
  subject as written ("the big orange bridge").
- Weather, letter words, phrases and soundboard: unchanged.

### Frequency (my call)

No per-item tracking. The prompts ask for "one or none", and the story prompt already lists
recent titles and themes to avoid. If the owner finds Mama or Bunny in too many stories, the
next step is to pass the last few stories' use of the lists as "avoid", like recent titles.

### Docs and tests

- docs/DEPLOY.md: the privacy paragraph above; the settings page fields.
- Tests: settings parse and limits; dashboard form round trip; suggest endpoint with a fake
  Claude (success, no town, spend cap); prompts include the world block only when set; the
  review prompt lists exactly the allowed names; generation unchanged when the lists are empty.

## Left to the builder

Exact UI copy and layout, the textarea parsing details, module placement of the new helpers,
and how `app.js` shows the button states.
