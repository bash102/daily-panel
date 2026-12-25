# Personalization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let parents enter the child's caregivers, comfort things and places on the dashboard, and let stories and coloring pages use them now and then.

**Architecture:** Three validated settings hold the lists. A small `world.py` turns them into a prompt section and keeps names out of image prompts. The dashboard edits the lists, fills coordinates from the browser, and can ask Claude once for place ideas.

**Tech Stack:** Python 3 (SQLite settings, FastAPI/Jinja2, Anthropic and OpenAI clients behind fakes), plain JavaScript, pytest.

**Spec:** `docs/superpowers/specs/2026-12-20-personalization-design.md`. It predates the generic names: read `{child}` as `settings.child_name`, "the child's world" as "<child's name>'s world", and the prompt constants as today's functions of `child`.

## Global Constraints

- Branch `feat/personalization` (already merged with `main` after PR #21).
- With all three lists empty, every prompt is byte-identical to today's.
- Only story and coloring generation, and the reviews of those two, see the lists. Weather, letter words, phrases, soundboard and evergreen content do not change.
- Limits: `caregivers` up to 6 names, 1 to 30 characters; `comfort_things` up to 6 `{name, what}`, name 1 to 30, what 0 to 60; `places` up to 8 phrases, 1 to 40 characters.
- Comfort-thing and caregiver names never reach the image model. Coordinates go only to Open-Meteo. The town name goes to Claude only when Suggest places is pressed.
- Paid calls go through `SpendMeter` and respect the monthly cap.
- The dashboard's CSP is `script-src 'self'`: scripts live in `templates.JS`, no inline handlers.
- Tests use fakes; never call real services; never read or print `~/.config/zozobox/env`.
- Tests: `PYTHONPATH=$PWD ~/Git/Personal/daily-panel/.venv/bin/python -m pytest -q --no-header -p no:warnings <files>`. Run the full suite as four groups at the same time: `tests/test_*.py`; `tests/audio tests/content tests/mood tests/printer`; `tests/dashboard tests/engine`; `tests/store tests/sync tests/integration`.

## Review Focus

- A comfort thing named with an everyday word ("Bear") must not garble an image subject such as "a brown bear with a balloon" (Task 2).
- A comfort thing's description that contains a caregiver's name ("a quilt Nana made"): the caregiver's name still never reaches the image model (Task 2).
- "Mama" on the list fails review because the rules also forbid "real people": the rules must allow listed names in both places (Task 2).
- Suggest places is pressed while other settings are half edited: nothing typed is lost, and nothing is saved (Task 5).
- Other settings are saved from a page opened before the lists existed, without the new fields: the lists are kept (Task 4).

---

### Task 1: The three settings

**Files:**
- Modify: `zozobox/store/settings.py`
- Test: `tests/store/test_store_settings.py`

**Interfaces:**
- Produces: frozen dataclass `ComfortThing(name: str, what: str)`; settings `caregivers: tuple[str, ...]`, `comfort_things: tuple[ComfortThing, ...]`, `places: tuple[str, ...]`, default `()`; dumps are JSON lists (`[{"name", "what"}]` for comfort things); constants `MAX_CAREGIVERS = 6`, `MAX_COMFORT_THINGS = 6`, `MAX_PLACES = 8`.

- [ ] **Step 1: Write failing tests**
  - Defaults are `()`; each list survives save and reload; `as_dict()` gives plain JSON values.
  - `["  Mama ", "", "mama", "Grandma  La"]` saves as `("Mama", "Grandma La")`: trimmed, single spaces, NFC, empties and case-insensitive duplicates dropped (the first wins). Comfort things are duplicates when their names match.
  - The limits count what is left after that: 6 caregivers pass and 7 fail; the same for 6 and 7 comfort things, and 8 and 9 places. Each length limit passes at the limit and fails one above it.
  - A value containing a line break, a control character, `<`, `>`, `{`, `}` or `http` (any case) is rejected, in `what` too. Accents, apostrophes and emoji are accepted.
  - A non-list, or a comfort thing without a name, raises `SettingsError`.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement** one `_parse_phrase(v, name, lo, hi) -> str` used by all three, sharing the cleaning and character rules with `_parse_child_name`.
- [ ] **Step 4: Run the file.** Expected: pass.
- [ ] **Step 5: Commit** `feat(store): caregivers, comfort things and places`

### Task 2: The world section and name-free image subjects

**Files:**
- Create: `zozobox/content/world.py`
- Modify: `zozobox/content/prompts.py`
- Test: `tests/content/test_world.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `world_block(settings) -> str` (`""` when all lists are empty); `image_subject(subject: str, comfort_thing: str, settings) -> str`; `generation_system(child: str, world: str = "")`, `review_system(child: str, world: str = "")`, `content_rules(child: str, world: str = "")`; `story_prompt(..., world: str = "")`, `coloring_prompt(..., world: str = "")`; `COLORING_SCHEMA` with an optional string `comfort_thing`.

- [ ] **Step 1: Write failing tests**
  - Empty world: hashes of both system prompts, the story prompt and the coloring prompt, taken before the change, still match.
  - `world_block` has the title `<child>'s world` and lists each caregiver, each comfort thing as `Bunny: a gray stuffed rabbit` (only the name when `what` is empty) and each place. A missing list has no heading.
  - With a world, the rules contain exactly: `7. No personal details: only the first name "{child}" and the people, comfort things and places listed under {child}'s world. No surnames, street names, addresses, or other named people or specific real places. Everyday words such as "Mommy", "Grandpa", "a teddy bear", "the park" or "home" are fine.` Rule 6 says `real people other than those listed` instead of `real people`. Both system prompts end with the world block.
  - The story prompt contains: `You may include one caregiver, one comfort thing or one place from {child}'s world when it fits naturally. Most stories use one or none; never all of them.` The coloring prompt contains: `Now and then the subject can be one of {child}'s comfort things or places. If it is a comfort thing, put its name in comfort_thing and describe it in subject without its name.`
  - `image_subject`, with Bunny = "a gray stuffed rabbit", Bear = "a brown stuffed bear", Lovey = "" and Quilt = "a quilt Nana made", and caregivers Mama and Nana:

| subject | comfort_thing | result |
|---|---|---|
| `Bunny holding a balloon` | `""` | `a gray stuffed rabbit holding a balloon` |
| `the Bunny's birthday cake` | `""` | contains `a gray stuffed rabbit`, not `Bunny` |
| `a brown bear with a balloon` | `""` | unchanged |
| `a rabbit with a balloon` | `Bunny` | `a gray stuffed rabbit` |
| `Lovey on a chair` | `""` | `a soft toy on a chair` |
| `Mama and a big flower` | `""` | `a friendly grown-up and a big flower` |
| `Quilt on a bed` | `""` | contains neither `Quilt` nor `Nana` |
| `a happy turtle` | `Dragon` (not saved) | unchanged |

- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** If `comfort_thing` matches a saved name (ignoring case), start from its description. Then replace whole-word matches of each comfort thing's name, together with a directly preceding article or possessive (a, an, the, his, her, their, my) and a following `'s` or `’s`, with its description, or `a soft toy` if it has none. Replace caregivers' names last, with `a friendly grown-up`, so names inside descriptions go too. Match longer names first. Matching respects case as the parent typed it: that keeps "a brown bear" intact, and a lowercase "bunny" is an everyday word, not a name.
- [ ] **Step 4: Run the file and `tests/content`.** Expected: pass.
- [ ] **Step 5: Commit** `feat(content): the child's world in prompts`

### Task 3: Stories and coloring pages use the world

**Files:**
- Modify: `zozobox/content/pipeline.py`, `zozobox/content/claude.py` (canned coloring answer, if the fake needs it)
- Test: `tests/content/test_content_pipeline.py`

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces: `Pipeline.world` (property, read when used); `review_text(kind, text, world="")` and `review_image(kind, data, meant, world="")`; `_drawing(..., world="")`.

- [ ] **Step 1: Write failing tests**, with all three lists filled and recorded fake requests:
  - The story and coloring generation requests, their text reviews and the coloring image review contain the world block. Weather, letter and evergreen requests contain none of the entered names or places.
  - A coloring answer with `comfort_thing: "Bunny"` gives an image prompt with `a gray stuffed rabbit` and without `Bunny`. The title and spoken intro still say `Bunny`. The stored `subject` is the one sent to the image model.
  - No image request in a full nightly run contains a caregiver's or comfort thing's name, even when the fake Claude puts them in `subject` and leaves `comfort_thing` empty.
  - A coloring answer without `comfort_thing` works.
  - A settings change between two runs shows up in the second run.
  - With empty lists, all recorded requests equal those from before the change.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Only `job_story` and `job_coloring` pass `self.world`; `image_subject` runs before `_drawing`, and its result goes into `meta["subject"]`.
- [ ] **Step 4: Run the full suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat(content): stories and coloring pages use the child's world`

### Task 4: Dashboard fields and Use my location

**Files:**
- Modify: `zozobox/dashboard/{app,templates}.py`
- Test: `tests/dashboard/test_pages.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: form fields `caregivers`, `comfort_things`, `places` (textareas, one entry per line, comfort things as `Name: what it is`); element ids `ln`, `lat`, `lon` (existing), `places`, `use-location`, `use-location-msg`.

- [ ] **Step 1: Write failing tests**
  - Saving and reopening the page shows the same lines. `Bunny: a gray rabbit: very soft` splits at the first colon; `Lovey` alone has an empty description. Clearing a textarea clears the list.
  - A form without the three fields leaves the lists as they were.
  - Too many entries, or `<` in a name, shows an error with the field's label and keeps everything typed. HTML in a value is escaped.
  - The section is titled `<child>'s world`, sits under Weather location, and says: "Used now and then in stories and coloring pages. These lists are sent to Claude, and names in stories are sent to OpenAI to be spoken."
  - The `settings_changed` event lists the changed keys and no values (as today).
  - The page has a `type="button"` Use my location button, and no inline script or handler.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** In `templates.JS`: on click, call `navigator.geolocation.getCurrentPosition` with a 10 s timeout, write both coordinates with `toFixed(3)`, and leave Name alone. If location is missing, refused or times out, show "Couldn't get your location. You can type it in instead." and change nothing. If Name is empty afterwards, show "Now type the town's name."
- [ ] **Step 4: Run the full suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat(dashboard): the child's world and Use my location`

### Task 5: Suggest places

**Files:**
- Create: `zozobox/content/places.py`
- Modify: `zozobox/content/prompts.py`, `zozobox/dashboard/{app,templates}.py`
- Test: `tests/content/test_places.py`, `tests/dashboard/test_pages.py`

**Interfaces:**
- Consumes: Tasks 1 and 4; `Clients.from_env`, `SpendMeter`.
- Produces: `places_prompt(town: str) -> str`, `PLACES_SCHEMA`; `suggest_places(store, claude, town: str) -> list[str]`, spend purpose `place_suggest`; `create_app(..., claude_factory: Callable[[], ClaudeAPI] | None = None)`, by default built from the environment on first use; `POST /settings/suggest-places` (fields `csrf_token`, `town`) returning `{"places": [...]}` or `{"error": "..."}`.

- [ ] **Step 1: Write failing tests**
  - `places_prompt` contains the town and asks for: visible, cheerful things a toddler could see or ride; 1 to 5 words, lowercase, as a toddler would hear it, such as "the big orange bridge", not the official name; no hospitals, cemeteries, prisons, police, brands, sports teams or anything scary.
  - `suggest_places` returns at most 8. It drops, one by one, answers that the `places` setting would reject, and duplicates. The request contains the town but no coordinates, child's name or other setting. Spend is recorded, also when the call fails.
  - Endpoint: success; an empty `town` uses the saved location's name; neither gives 400 "Type the town's name first."; a town over 100 characters or with a line break gives 400; the spend cap gives 409 "This month's spending limit is reached."; a missing key or a Claude error gives 502 "Couldn't get ideas right now. Try again later." with no exception text or key. Without a login or CSRF token it is refused and Claude is not called. Settings are unchanged after every case.
  - The dashboard starts and all other pages work without an API key.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.** Use a plain `def` route so the call runs in the thread pool, with a 60 s client timeout and one retry. In `templates.JS`: the button `suggest-places` sends the current Name field with `fetch`, is disabled while waiting, appends the places not already in the textarea (ignoring case) up to 8 lines, and shows "Check the list, then press Save." or the error in `suggest-places-msg`, using `textContent`.
- [ ] **Step 4: Run the full suite.** Expected: pass.
- [ ] **Step 5: Check both buttons in a real browser** against a local dashboard with a temporary data folder and a fake Claude: location allowed and refused; suggestions added; other typed fields untouched; nothing saved until Save.
- [ ] **Step 6: Commit** `feat(dashboard): Suggest places`

### Task 6: Docs

**Files:**
- Modify: `docs/DEPLOY.md`, `docs/PLAN.md` (backlog, if listed), `SPEC.md` (7.1, if the code differs)

- [ ] **Step 1: Update DEPLOY.md:** the new fields and buttons, and a privacy paragraph saying what goes to Claude, to OpenAI (names inside spoken text; descriptions and places in drawings) and to Open-Meteo, and that the location button needs the `https` address or `localhost`.
- [ ] **Step 2: Check SPEC 7.1's Privacy line against the code** and correct it if needed.
- [ ] **Step 3: Run the full suite.** Expected: pass.
- [ ] **Step 4: Commit** `docs: personalization`, push the branch and open a PR.
