# Build Plan and Sequence

The source of truth for behavior is [SPEC.md](../SPEC.md). This file covers *order of work* and *module contracts*.

## Principles
- **Hardware at the edges.** Every hardware or cloud dependency sits behind a small backend class with a `Fake*` twin, so all logic is unit-tested off-Pi. Backends that need real hardware or the network live in `zozobox/hw/` or are imported lazily.
- **Inject time.** Anything timing-based takes a `clock` callable (and, where it sleeps, a way to advance it in tests).
- **Never crash the box.** Background threads log and continue. Hardware and cloud errors degrade gracefully, as in SPEC §7.4.
- **Python 3.11+** (Raspberry Pi OS Bookworm). Package `zozobox/`, tests in `tests/`, run with `python -m pytest`. Cloud code lives in `cloud/`.

## Milestones

| # | Milestone | Depends on | Status |
|---|---|---|---|
| M0 | Repo skeleton, config, test tooling | — | done |
| M1 | Buttons (debounce, lockout, chord) and LEDs (PCA9685, states, gamma) + bench tool | M0 | done |
| M2 | Audio: dual-output playback, chimes, recording with cap, stop and silence detection, loudness | M0 | done |
| M3 | Printer: card rendering (letter, weather, mood faces, coloring page) + Brother QL-800 backend | M0 | done |
| M4 | Local store: SQLite index, settings, content cache, daily state, event and print log, upload outbox | M0 | done |
| M5 | Interaction engine: the button state machine from SPEC §2–§6 | M1–M4 | done (see docs/ENGINE.md) |
| M6 | Nightly content pipeline: Claude, OpenAI images and TTS, safety review, approval gate, evergreen fallback, spend tracking | M4 | done |
| M7 | Mood speech-to-text + classification, with offline queue | M4 | done |
| M8 | Cloud: Cloudflare Worker (Twilio IVR + PIN, R2, review timer, SMS, Pi sync API) + Pi sync client | M4 | done |
| M9 | Parent dashboard (FastAPI): settings, approvals, archive, mood log, stats, reprint, review/delete, spend | M4, M5 | done |
| M10 | App wiring (`zozobox.app`), ALSA config, deployment via pi-ops (`deploy/pi.toml`, the `zozobox.run` supervisor, `deploy/host-setup.sh`), Tailscale-only dashboard | all | done (see docs/DEPLOY.md) |
| M11 | Hardware bring-up and end-to-end test on the real box (owner) | M10 | pending (owner; checklist in docs/BRINGUP.md) |

**Sequence:**
1. M0 → M1.
2. **M2, M3 and M4 in parallel.**
3. M5.
4. **M6, M7, M8 and M9 in parallel.**
5. M10, then M11.

### M11: what is left

Done so far on `raspberryfly` (see the bring-up log at the end of docs/BRINGUP.md):
- deployed through pi-ops, with the GitHub webhook
- host-setup run
- handset and speaker routing, and the by-ear levels
- the Cloudflare Worker, R2, D1 and the Twilio line (a real call reached the Pi)
- content bootstrap, re-recorded in the chosen voice (marin)
- spend prices verified

Remaining:

**Hardware**
- [ ] **New Pi case.** The Flirc case does not fit a 40-pin ribbon cable, so the GPIO breakout cannot be used with it; a replacement case is on order. When it arrives: check that the ribbon (or the jumpers) reaches the header, update the case row in docs/BOM.md (name and link), and move the Pi over.
- [ ] Bridge the button LED resistors; wire the buttons, the PCA9685 and the LEDs (BRINGUP 1). `sudo i2cdetect -y 1` shows `40`.
- [ ] `bench buttons`, `bench leds`: invert, flicker, balance/`trim` (BRINGUP 2-3). Put the measured Vf and current values in the BRINGUP 1.3 table.
- [ ] Printer: Editor Lite off, udev rule, `bench print all` (BRINGUP 7).

**Audio**
- [ ] dBA ceiling with a meter: handset (`max_fraction 0.84`) and speaker (taped amp knob) at most 80 dBA (BRINGUP 5).
- [ ] Mic threshold with Zozo's real voice (BRINGUP 6).

**Phone line and sync**
- [ ] Lockout test from a third phone: 3 wrong PINs, both parents get one text (BRINGUP 9).
- [ ] Publish test: Zozo's reply publishes and Grandma-La gets the text (temporarily put your number in `GRANDMA_NUMBER`; needs the buttons).
- [ ] Sync test: 10 minutes offline, then the outbox drains (BRINGUP 10).

**Content and dashboard**
- [ ] Approve the re-recorded phrases, soundboard and evergreen items; set both dashboard volumes to 1.
- [ ] Listen to an evergreen story; decide whether stories need a calmer style than the cheers.
- [ ] After the first nightly run: check the output, its spend and `MemoryPeak` (450M cap, at least 25% headroom; DEPLOY.md "Memory").

**Robustness**
- [ ] Quiet hours, slap test, power-pull test (BRINGUP 12-13).

**Docs and ops**
- [ ] BOM (docs/BOM.md): purchase links for the parts that still have none: Pi 3B+, the replacement Pi case, microSD, power supply, hook-up wire, resistors, heat-shrink and cable ties, USB-C adapter, amp, 3.5 mm cable, QL-800, DK-2205 paper, M2.5 standoffs, hot glue gun, soldering iron, multimeter. Add more parts as they are chosen.
- [ ] Record the calibration and test results in the BRINGUP bring-up log.
- [ ] Document the Wi-Fi setup for a rebuild: the USB adapter's NetworkManager profiles and the watchdog live only on the Pi, not in pi-ops.
- [ ] `ssh pi` (Tailscale SSH) times out; `ssh bash102@raspberryfly.local` works. Fix it or note it.
- [ ] Flaky test: `tests/integration/test_app_process.py::test_fake_app_stops_cleanly_on_signal` sometimes fails when the machine is slow (seen at 62 s suite runs instead of 32 s), and passes on rerun. Make its shutdown timing robust.
- [ ] Remove the bring-up scratch files from the Pi's `/tmp`: the audition and helper scripts, `/tmp/aud`, the test tones, `rerecord.log`, and `/tmp/mic.wav` (a voice recording). A reboot also clears them.

## Module contracts
These signatures are what parallel milestones build against. Implementations may add helpers, but must not change these without updating this file.

### M2 `zozobox/audio/`
```python
class Output(Enum): BOTH, SPEAKER          # BOTH = handset earpiece + box speaker
class Playback:                             # handle for one sound
    def stop(self) -> None; def wait(self, timeout=None) -> bool; done: bool
class AudioOut(Protocol):
    def play(self, path: Path, output: Output = Output.BOTH) -> Playback  # non-blocking
    def stop_all(self) -> None
    def set_volume(self, handset: float, speaker: float) -> None   # 0..1 each, always under the fixed ceiling
@dataclass class Recording: path: Path; duration_s: float; silent: bool
class AudioIn(Protocol):
    def record(self, path: Path, max_s: float, stop: threading.Event) -> Recording  # blocking
```
- While `record` runs, the box speaker is muted (echo and feedback).
- `silent` = no speech above the threshold, so the caller discards the recording (SPEC §2.2).
- Provide `FakeAudioOut` and `FakeAudioIn`.

### M3 `zozobox/printer/`
```python
WIDTH_PX = 696  # 62 mm continuous paper on the QL-800 at 300 dpi
def render_letter_card(letter: str, words: list[str], drawing: Image | None) -> Image
def render_weather_card(summary: str, icon: str, hi_c: float, lo_c: float) -> Image
def render_mood_card(mood: str | None) -> Image      # None = all four faces
def render_coloring_page(art: Image) -> Image
class Printer(Protocol): def print_image(self, img: Image) -> None   # raises PrinterError
```
- Output is 1-bit and WIDTH_PX wide.
- `FakePrinter` saves PNGs.

### M4 `zozobox/store/`
```python
class Store:  # SQLite at <data_dir>/zozobox.db; media under <data_dir>/media/
    settings: Settings        # quiet_hours, location, rec_cap_s (<=300), handset_volume, speaker_volume, spend_cap_usd, review_delay_s, ...
    content: ContentRepo      # items by kind (story/letter/weather/coloring/phrase), served/approved/safety state
    daily: DailyState         # printed-today per item, rotation index, heard flags; resets at morning time
    events: EventLog          # every press, play, print (with a PNG copy), recording, mood
    outbox: Outbox            # files and records waiting to upload to R2
```

### M5 `zozobox/engine/`
- Consumes `buttons.Event`s and drives `AudioOut`, `AudioIn`, `Printer`, `LedController` and `Store`.
- Each experience is a sequence of steps.
- Implements skip, switch, the print-only-after-completion rule, the Print re-press rule, LED rules, quiet hours and the record cap.
- Fully tested with fakes and a fake clock.

### M6–M9
The M6 content contract and the M7 classifier contract are in [ENGINE.md](ENGINE.md).

## Testing this repo
```bash
python -m pytest
python -m zozobox.bench leds --fake --hold 0.05
python -m zozobox.app --fake            # engine with fake hardware; r/g/b/y + Enter
```
On the Pi: deployed by pi-ops (`git-deploy install daily-panel`, docs/DEPLOY.md), then `zozobox-bench leds`, `buttons`, `audio` and `print` with the unit stopped (docs/BRINGUP.md).

## Hardware notes from M2–M4 (check during M11 bring-up)
**Audio**
- ALSA card names and mixer controls are placeholders. The handset is `Phone`, the speaker DAC is `Device`, and the controls are `PCM` and `Mic`. Confirm them with `aplay -l`, `arecord -l` and `amixer -c CARD scontrols`, then set them in `~/.config/zozobox/box.toml` (`[audio.*]`, see deploy/box.toml.example).
- The volume ceilings (`max_fraction`) are placeholders: handset 0.5, speaker 0.7. Calibrate them with a sound level meter to about 75–80 dBA. M10 also installs an `asound.conf` softvol cap as the backstop.
- If a ceiling can't be applied, that output refuses to play (`refuse_uncapped=True`). This is deliberate: a wrong control name means silence, not loud audio.
- Production wiring is `create_alsa_audio()`, which mutes the speaker while recording.
- M10 installed `deploy/asound.conf` (softvol hard cap + dmix per output). `box.toml` points `[audio.handset|speaker].alsa_pcm` at it. Card names in both files are still placeholders.

**Printer**
- `brother_ql==0.9.4` (pip) and `libusb-1.0-0` (apt).
- Add a udev rule for USB device `04f9:209b`. The QL-800 product ID comes from Brother's USB IDs and isn't in brother_ql's device list. (M10: `deploy/udev/99-zozobox-ql800.rules`.)
- Turn off the QL-800's Editor Lite mode (hold its button until the light goes out).

**Store**
- The database and media live in the data dir, `~/.local/share/zozobox` on the box, never inside the pi-ops clone. (The read-only overlay root was dropped with the move to pi-ops; see the M10 notes.)
- Only the sync process opens the store with `recover_outbox=True`.

## Notes from M6–M9
- **First-month approval covers everything**, including the 16 fixed phrases and the evergreen copies. Until a parent approves the phrase items on the dashboard, the box plays no spoken phrases (clicks and beeps still work). Approve them right after bootstrap.
- **Archive audio is WAV** (SPEC 7.3, decided at M10).
- **Content `status()`** reports `phrases_pending`. Weather items may carry `meta.source="template"` when Claude is unavailable twice.
- **The Worker's quiet-hours pause** is mirrored in the dashboard's review-countdown display. The DST edge cases are covered by unit tests only.

## Notes from M10
- **Deployment via pi-ops.** The box's Pi runs the repo under the owner's pi-ops: `git-deploy` clones it to `~/apps/daily-panel`, tracks GitHub `main` (only merges deploy), reinstalls when `pyproject.toml` or `deploy/pi.toml` changes, and renders a single unit, `app-zozobox.service`, from `deploy/pi.toml` (service user, no hardening, `Restart=on-failure`, `MemoryMax=450M`, health `http://127.0.0.1:8791/healthz`, `tailscale serve --https=8792`). The earlier standalone path (an install script and eight `zozobox-*` units and timers, with code, config and data in system directories) was removed; DEPLOY.md explains how to move a box over.
- **`python -m zozobox.run`** (console script `zozobox-run`) is that unit's one process, a supervisor. It starts the engine, the dashboard (bound to `127.0.0.1:8791`) and sync as children through their existing CLIs, restarts a crashed child with exponential backoff (capped at 60 s), and retries a child that exited with its config-error status (engine/dashboard 2, sync 3) only every 5 minutes. It schedules the nightly content run (about 02:30 box-local, with catch-up after the Pi was off, last run kept in `<data dir>/supervisor-state.json`), the hourly mood reprocess, and the content bootstrap whenever fixed phrases are missing (at most every 12 h; content runs never overlap). Missing secrets skip only the parts that need them. Because pi-ops' unit has one `MemoryMax=` and systemd's default `OOMPolicy=stop` (one OOM kill stops the whole unit), the heavy jobs (nightly, bootstrap, mood) never overlap, get `RLIMIT_DATA` (`ZOZOBOX_JOB_MEMORY_MB`, 256), deadlines (2 h / 2 h / 30 min) with SIGTERM then SIGKILL, and run at nice 10 / IO idle; a job started twice without finishing is held back for its slot, so an OOM cannot become a restart loop. Wall-clock decisions wait for NTP sync (no RTC), and once git-deploy has changed the clone's HEAD under a running supervisor (install running or failed) no new jobs start. SIGTERM/SIGINT are forwarded, stragglers are killed after 25 s, and the exit status is 0. Tests: `tests/test_run.py`.
- **Paths.** Defaults come from `zozobox/paths.py`: data in `~/.local/share/zozobox`, config in `~/.config/zozobox/box.toml`, secrets in the pi-ops `env_file` `~/.config/zozobox/env`. Children run with the data dir as their working directory and `LG_WD`, so nothing is written into the clone; `.gitignore` covers `.venv/` and build artifacts so git-deploy never sees local changes.
- **`deploy/host-setup.sh`** is the one-time root part git-deploy cannot do: apt packages, I2C, groups (and udev rules on plain Debian), the QL-800 rule, `asound.conf`, the poweroff sudoers rule for the service user, and `~/.config/zozobox`.
- **No read-only overlay root.** Every pi-ops deploy writes `~/apps`, git-deploy's state and the unit in `/etc/systemd/system`, which an overlay would discard at reboot. Power-cut safety rests on SQLite WAL with fsync and temp-file-and-rename writes (SPEC 1 still mentions the overlay).
- **`python -m zozobox.app`** (console script `zozobox-engine`) is the engine process. Static config comes from `~/.config/zozobox/box.toml` (`zozobox/boxconfig.py`, template `deploy/box.toml.example`). Unknown keys are errors; check with `--check-config`. `--fake` runs everything with fakes.
- **Hardware is optional at runtime.** A part that fails to start is logged and replaced by an inert stand-in, and an `error` event `hw_init_failed` is recorded. Buttons and LEDs are retried every 30 s (`zozobox/hw/supervised.py`, `[app].hw_retry_s`; a `hw_recovered` event when they come up), the printer every 60 s (`SupervisedPrinter`). The store is the one hard requirement. A `box.toml` error exits 2, and the supervisor does not hot-restart the engine or dashboard on it (it retries every 5 minutes).
- **Dashboard first-run setup** needs a one-time token (`<data dir>/dashboard-setup-token`, also in the journal), so nobody else on the tailnet can choose the parent password. The dashboard is reachable over Tailscale only (SPEC 8). The dashboard reads `box.toml` for reprints (`[printer]`, `[app].printer_*`).
- **Sync refuses placeholder or non-https cloud settings** (`check_cloud_config`), so the box token is never sent to a template host.
- **One printer lock for both processes.** The engine and the dashboard (`--printer brother`) print through `LockedPrinter`, an `fcntl` lock on `<data dir>/.printer.lock`. A lock busy for more than 30 s fails that print with `PrinterError` ("printer busy").
- **Parent chord.** It plays a network-status chime (two beeps if a sync pass reached the cloud in the last 5 minutes, one if not), blinks the LEDs, then runs `sudo -n /usr/bin/systemctl poweroff`. `deploy/sudoers/zozobox-poweroff` (a template, installed for the pi-ops service user by `host-setup.sh`) allows only that command. The pi-ops unit sets no `NoNewPrivileges`, so sudo works. docs/DEPLOY.md describes a polkit alternative.
- **Bundled assets.** The click and beep are generated deterministically (`zozobox/assets.py`) into `<data dir>/chimes/` at start-up. The bootstrap step TTS-generates the soundboard starter pack, 16 hand-reviewed clips in `zozobox/content/soundboard.py`, as content items of kind `soundboard` (media `soundboard/<slug>-<id>.wav`). Like the phrases they need first-month approval; the engine's `StoreSoundboard` plays only servable ones. `zozobox-import-clip` adds owner-chosen CC0 clips to `[app].soundboard_dir` (no approval). The TTS pack stands in for SPEC 2.3's bundled CC0 pack, which can't be redistributed from the repo. Fallback phrase WAVs can be dropped into `<data dir>/assets/phrases/<name>.wav`.
- **Integration tests** (`tests/integration/`) run a whole simulated day against an in-process fake worker over localhost HTTP, and start `python -m zozobox.app --fake` as a real process to check a clean SIGTERM/SIGINT shutdown.

## Later (not scheduled)

- [ ] **WhatsApp for the grandma line and parent alerts.** Today grandma calls a Twilio voice number and parents get SMS. Twilio's WhatsApp channel (a WhatsApp Business sender, Meta-approved message templates for anything sent outside the 24 h customer window, and `whatsapp:+1...` addresses) could carry: grandma's published-message notice, the parents' lockout alerts, and possibly voice-note messages from grandma instead of a call. Open questions: whether grandma would use it, template approval, how voice notes map onto `recordings/grandma/` and the PIN (WhatsApp already authenticates the sender's number), and cost. Raised at bring-up, 2026-11-28.
- [ ] **More than one person can leave Zozo a message.** Today there is one caller (Grandma-La): one PIN, one `GRANDMA_NUMBER` (the publish text, the line-lock exemption), one live slot for her messages (`recordings/grandma/`), one Grandma button and LED, and one "Say hi to Grandma-La!" phrase. Extending it needs: a caller list (name, number, own PIN or a PIN per person) in the worker, `from` on each message so the box can say who it is ("A message from Grandma-La!" / "...from Uncle X!"), several live messages, or a queue on the one button (play the newest, then the next), Zozo's reply addressed to the person who called (who gets the publish text?), and the dashboard showing who sent each message. The single live slot (SPEC 2.2) and the internal `grandma` names stay until then. Raised at bring-up, 2026-11-28.

