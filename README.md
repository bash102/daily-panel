# Button box

The button box is a wall-mounted toddler box running on a Raspberry Pi 3. It has four big illuminated arcade buttons, a retro phone handset, a speaker and a label printer:

- **Print** prints something new each press: the letter of the day, the weather, a mood card ("How are you feeling?") or a coloring page.
- **Messages** works like voicemail. Family and friends on a list the parents keep call a Twilio number and leave a message, or leave one from a private web page without calling, and each press plays one. When the child holds the red button for 3 seconds, or a parent asks for it on the dashboard, the box records a message from the child for one of them.
- **Story** plays a short story, generated each night, with the child as the hero. The child's name is a setting on the dashboard; until one is saved, the dashboard says "your child" and callers hear "the child".
- **Soundboard** plays silly sounds.

The box is built to survive slapping: every interaction is a single press, and presses are debounced and locked out. A parent dashboard on the Pi handles approvals, settings, the archive and reprints. The archive lives in Cloudflare R2.

The behavior spec is [SPEC.md](SPEC.md). The build plan and module contracts are in [docs/PLAN.md](docs/PLAN.md).

## Repo layout

| Path | What |
|---|---|
| `zozobox/app.py` | The engine process (`python -m zozobox.app`). It wires the hardware to the engine. |
| `zozobox/run.py` | The supervisor (`python -m zozobox.run`), the one process pi-ops runs: engine, dashboard, sync, and the nightly, mood and bootstrap jobs. |
| `zozobox/boxconfig.py` | Loads `~/.config/zozobox/box.toml`: pins, LED channels, roles, ALSA cards, volume ceilings, printer. |
| `zozobox/buttons.py`, `leds.py`, `hw/pi.py` | Slap-proof button input, PCA9685 LED control, and the Pi backends. |
| `zozobox/audio/` | ALSA playback on two outputs, recording, loudness normalization. |
| `zozobox/printer/` | Card rendering, the Brother QL-800 backend, and the cross-process printer lock. |
| `zozobox/store/` | SQLite store: settings, content cache, daily state, event log, upload outbox. |
| `zozobox/engine/` | The button state machine (see [docs/ENGINE.md](docs/ENGINE.md)). |
| `zozobox/content/` | The nightly content pipeline (Claude, OpenRouter drawings, Azure speech, safety gate) and the soundboard starter pack. |
| `zozobox/mood/` | Mood speech-to-text and classification, with an offline queue. |
| `zozobox/sync/` | The Pi side of cloud sync (see [docs/SYNC.md](docs/SYNC.md)). |
| `zozobox/dashboard/` | The parent dashboard (FastAPI). |
| `zozobox/assets.py`, `import_clip.py` | Generated click, beep and bell chimes, and the `zozobox-import-clip` command. |
| `cloud/worker/` | The Cloudflare Worker: the phone line (Twilio) with its caller list and an optional PIN, the private message page, review timer, SMS, R2 and the sync API ([README](cloud/worker/README.md)). |
| `deploy/` | `pi.toml` (the pi-ops manifest), `host-setup.sh` (one-time root setup), the `box.toml` and `env` templates, `asound.conf`, the udev rules and the sudoers template. |
| `tests/` | pytest (fakes for all hardware and cloud). `tests/integration/` runs a whole simulated day. |

## Developer quickstart

You need Python 3.11 or later. ffmpeg is optional and only used by the loudness tests.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
python -m pytest -q                       # the whole suite; no network, no hardware

python -m zozobox.app --fake              # the engine with fake hardware; type r/g/b/y + Enter
python -m zozobox.bench leds --fake --hold 0.05
python -m zozobox.dashboard --data-dir ~/.zozobox-fake --printer fake:/tmp/prints --host 127.0.0.1

cd cloud/worker && npm install && npm test   # the worker (vitest, Node 22+)
```

`--fake` keeps its data in `~/.zozobox-fake/`. To give the soundboard some clips there, copy any WAVs into `~/.zozobox-fake/soundboard/`. (`python -m zozobox.content bootstrap --data-dir ~/.zozobox-fake` makes the TTS starter clips, but it needs real API keys and the clips play only once approved on the dashboard.)

## Deploying

The box's Pi runs it under **pi-ops** (the owner's Pi deployment system): `git-deploy` clones this repo to `~/apps/daily-panel`, tracks GitHub `main` and runs one systemd unit, `app-zozobox.service`, from [`deploy/pi.toml`](deploy/pi.toml). **Only merges to `main` deploy.** The full steps are in [docs/DEPLOY.md](docs/DEPLOY.md). In short:

1. Use the Pi the box is wired to. If pi-ops is not bootstrapped on it yet, do that first (pi-ops' README).
2. Add a read-only deploy key and the `github-rw-daily-panel` ssh alias, then run `sudo deploy/host-setup.sh` once (apt packages, I2C, groups, udev, `asound.conf`, the poweroff sudoers rule, `~/.config/zozobox`).
3. Fill in `~/.config/zozobox/env` (API keys, worker URL and token) and adjust `~/.config/zozobox/box.toml`.
4. Deploy the Cloudflare Worker and set up the Twilio number ([cloud/worker/README.md](cloud/worker/README.md)).
5. `git-deploy install daily-panel`, check `git-deploy status daily-panel`, and add the GitHub webhook.
6. Set the dashboard password at `https://raspberryfly.tailaba449.ts.net:8792/setup?token=...` (Tailscale only). The content bootstrap runs by itself; approve the phrases on the dashboard.
7. Bring up the hardware with the checklist in [docs/BRINGUP.md](docs/BRINGUP.md).

The unit runs the supervisor (`python -m zozobox.run`), which starts the engine, the dashboard (`127.0.0.1:8791`) and sync, runs the nightly content at about 02:30 and mood reprocessing hourly, and restarts a crashed child with backoff. Data lives in `~/.local/share/zozobox`, never in the clone. Logs: `journalctl -u app-zozobox -f`.

## Docs

- [SPEC.md](SPEC.md): the behavior specification.
- [docs/PLAN.md](docs/PLAN.md): milestones, module contracts and hardware notes.
- [docs/ENGINE.md](docs/ENGINE.md): the interaction engine, and the content and mood contracts.
- [docs/SYNC.md](docs/SYNC.md): the Pi to cloud protocol.
- [docs/DEPLOY.md](docs/DEPLOY.md): deploying on the Pi with pi-ops, the cloud, Twilio, Tailscale and operating the box.
- [docs/BRINGUP.md](docs/BRINGUP.md): the hardware bring-up checklist (M11).
- [docs/BOM.md](docs/BOM.md): bill of materials (buttons, spade terminals, Dupont jumpers, GPIO breakout, audio, printer).
- [docs/hardware/button_stencil_2x2.pdf](docs/hardware/button_stencil_2x2.pdf): 1:1 cutting template for the 2 x 2 button panel (wiring: BRINGUP.md step 1).
- [docs/hardware-research.md](docs/hardware-research.md): notes on the handset and LED driver choices.
