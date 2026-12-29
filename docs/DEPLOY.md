# Deploying the button box

The box runs on its Raspberry Pi under **pi-ops** (`bash102/pi-ops`), the owner's Pi deployment system. pi-ops' `git-deploy` clones this repo onto the Pi, tracks GitHub `main`, and runs it as one systemd unit. **Only merges to `main` deploy**: a push to `main` reaches the Pi through the GitHub webhook (or pi-ops' 10-minute timer), and `git-deploy` pulls, reinstalls when `pyproject.toml` or `deploy/pi.toml` changed, restarts the unit and checks its health. Branches never run on the box.

The hardware checks that need a person standing at the box are in [BRINGUP.md](BRINGUP.md). The Cloudflare Worker is deployed separately, as before ([cloud/worker/README.md](../cloud/worker/README.md)).

## What runs where

Everything runs as the pi-ops **service user, `bash102`** (pi-ops hardcodes that name, see step 1). Nothing the box writes at runtime is inside the clone.

| Path | What |
|---|---|
| `~/apps/daily-panel` | The clone that `git-deploy` manages, on `main`. Never edit it by hand: a local change blocks deploys. |
| `~/apps/daily-panel/.venv` | The virtualenv. It sees the system site packages, so apt's `python3-lgpio` (gpiozero's pin factory) is importable. |
| `~/.config/zozobox/box.toml` | Static box config: pins, cards, ceilings, printer. Template: `deploy/box.toml.example`. |
| `~/.config/zozobox/env` | Secrets: the pi-ops `env_file`, mode `600`. Template: `deploy/env.example`. |
| `~/.local/share/zozobox` | All data: the SQLite store, media, soundboard, chimes, locks, the setup token, `supervisor-state.json`. |
| `app-zozobox.service` | The one unit, rendered by `git-deploy` from [`deploy/pi.toml`](../deploy/pi.toml). Logs: `journalctl -u app-zozobox`. |
| `https://raspberryfly.tailaba449.ts.net:8792/` | The parent dashboard, over Tailscale only (`tailscale serve`, set up by `git-deploy`). |

The unit runs `python -m zozobox.run`, a small supervisor ([`zozobox/run.py`](../zozobox/run.py)) that starts everything else as child processes. Each child's log lines are prefixed with its name (`engine: ...`, `dashboard: ...`).

| Child | Command | When |
|---|---|---|
| `engine` | `python -m zozobox.app` | Always. Restarted with backoff (1 s up to 60 s) if it exits. |
| `dashboard` | `python -m zozobox.dashboard --host 127.0.0.1 --port 8791 --printer brother --secure-cookies` | Always. Its `/healthz` is pi-ops' health check. |
| `sync` | `python -m zozobox.sync run` | When `ZOZOBOX_CLOUD_URL` and `ZOZOBOX_BOX_TOKEN` are filled in (https only). |
| `nightly` | `python -m zozobox.content nightly` | Daily at about 02:30 box-local time. If the Pi was off then, or the run was cut short, it runs at the next start. |
| `mood` | `python -m zozobox.mood reprocess` | Hourly: mood takes recorded while offline. |
| `bootstrap` | `python -m zozobox.content bootstrap` | Automatically while fixed phrases, the callers' names included, are missing (not just awaiting approval). Checked a minute after start and then every 6 hours, and run at most once every 12 hours. |

`nightly`, `mood` and `bootstrap` need the Anthropic key. `nightly` and `bootstrap` also need the OpenRouter key and the Azure key and region; `mood` also needs the cloud URL and token. These three heavy jobs never run at the same time (the supervisor waits, and content also holds its own lock), and the content CLI enforces the spend cap. A child that exits with its configuration-error status (engine or dashboard `2`, a bad `box.toml` or a store that cannot be opened; sync `3`) is not restarted in a loop: the supervisor logs the error and retries every 5 minutes. Any other exit, an uncaught exception (`1`) included, is restarted with backoff. Anything missing from the env file is logged once at start-up and only the parts that need it are skipped, so the engine and the dashboard keep running and the health check stays green.

Limits the supervisor puts on its jobs, because the unit is one cgroup:

- **Memory.** pi-ops' unit has `MemoryMax=450M` and no `OOMPolicy=`, so systemd's default `OOMPolicy=stop` applies: if the kernel OOM-kills **any** process in the unit, systemd stops the whole box (engine, dashboard, sync) and `Restart=on-failure` starts it again 5 s later. `pi.toml` cannot change that. So each heavy job runs with `RLIMIT_DATA` = `ZOZOBOX_JOB_MEMORY_MB` (default 256 MB, set it in the env file; `0` turns it off) and fails with a `MemoryError` inside the job rather than tripping the cgroup. The dashboard has no such limit of its own: measured on the Pi, the running unit uses about 128 MB of the 450 MB, and the first press of **Suggest places** loads the Claude client into the dashboard, which adds about 70 MB until the next restart.
- **No restart loop.** Each heavy job's start is written to `supervisor-state.json` before it runs. One interrupted run (a deploy restart, an OOM stop) is retried at the next start; a job started twice without ever finishing is not started again for that nightly slot (until the next 02:30), within 12 h for bootstrap, or within the hour for mood, and the journal says `started 2 times without finishing`.
- **Deadlines.** nightly and bootstrap 2 h, mood 30 min, `content status` 5 min. Past it the job's process group gets SIGTERM, then SIGKILL 25 s later, and an error is logged.
- **Priority.** Heavy jobs run at nice 10 and, with `ionice`, IO class idle.
- **Clock.** Nightly, catch-up and bootstrap decisions wait until the clock is NTP-synchronized (the Pi 3 has no RTC); the journal says so while it waits. `ZOZOBOX_REQUIRE_TIME_SYNC=0` turns that off.
- **Code on disk.** `git-deploy` rebases the clone **before** it installs and restarts the unit. While that install runs, or when it fails (`install-failed`) or the health check fails (`unhealthy`) and the app is blocked, the old supervisor is still running on the new files. It notices (the clone's git HEAD changed since it started), starts **no new jobs** and logs `code changed on disk since start`; crashed children are still restarted so the box keeps working (they import the new code). Fix the cause, then `git-deploy unblock daily-panel` and `git-deploy sync daily-panel`, which restarts the unit.

## 1. Target Pi: `raspberryfly`

The box runs on **`raspberryfly`**, the pi-ops Pi (Debian 13 arm64, service user `bash102`, webhook at `https://raspberryfly.tailaba449.ts.net/hooks/sync`). pi-ops is already bootstrapped there, so no pi-ops setup is needed. The buttons, the PCA9685 LED driver, the handset, the speaker DAC and the QL-800 must all be wired to `raspberryfly`: its GPIO header, its I2C bus and its USB ports.

**The service user must be `bash102`.** pi-ops hardcodes it: `bootstrap.sh` creates `/etc/git-webhook` with group `bash102` (it fails without that group), its `git-mirror-sync`, `git-deploy-commit` and `git-webhook` units run `User=bash102`, and `git-deploy` (running as that user) renders the app unit's `User=` from whoever runs it. On `raspberryfly` that user already exists, with the passwordless sudo for `systemctl` and `tailscale` that pi-ops needs (git-deploy runs `sudo systemctl daemon-reload/enable/restart` and `sudo tailscale serve` from the webhook and the timers, without a terminal). Another user name would need changes in pi-ops, which this project does not make. `host-setup.sh` warns if you pass any other `--user`.

On a 1 GB Pi 3 the box alone is capped at `memory_max = "450M"`. That figure is an **estimate, not a measurement** (see [`deploy/pi.toml`](../deploy/pi.toml)). Because one OOM kill stops the whole unit (above), measure it during bring-up: after a nightly run and a mood run, `systemctl show -p MemoryPeak app-zozobox` (and `-p MemoryCurrent`) give the unit's peak. Keep `memory_max` at least 25% above the peak (it is a `deploy/pi.toml` change, merged to `main`), and keep `ZOZOBOX_JOB_MEMORY_MB` below `memory_max` minus what the engine, dashboard and sync use together. **Shared host:** `raspberryfly` also runs dsdigest (400M cap, lowered from 700M at bring-up), emporia-data (300M cap) and babyburn (400M cap), and has 905 MB RAM plus 905 MB zram (zstd). On a 1 GB Pi 3 the four caps add up to more than the RAM, so an OOM kill can hit any of them. Measure all four units' `MemoryPeak` during bring-up. If the total is close to physical RAM, lower `ZOZOBOX_JOB_MEMORY_MB` and `memory_max`, or add swap (zram).

Before you start:

- **OS:** `raspberryfly` runs Debian 13 arm64. If it is plain Debian rather than Raspberry Pi OS, `host-setup.sh` creates what is missing: the GPIO and I2C groups and udev rules, I2C in `config.txt`, and the `lgpio` build fallback (below).
- **Time zone:** set the Pi's time zone to the box's (`sudo timedatectl set-timezone America/New_York`). The nightly run uses it (or set `ZOZOBOX_TZ` in the env file). Quiet hours, the box day and the review window for the child's messages use the box's own **Time zone setting on the dashboard** (step 8), which you set to the same zone.
- **Clock:** `timedatectl` should show `System clock synchronized: yes`. The Pi 3 has no RTC. Plain Debian has no `fake-hwclock`; `systemd-timesyncd` saves the time in `/var/lib/systemd/timesync/clock` and restores it at boot, so after a power cut the clock starts at the last saved time until NTP syncs (Raspberry Pi OS also has `fake-hwclock`). Make sure an NTP client runs (`systemd-timesyncd` or `chrony`): the supervisor holds the nightly run, its catch-up and the bootstrap until the clock is synchronized.
- **Ports:** the box uses `127.0.0.1:8791` and serves the dashboard on tailnet port `8792`. On the pi-ops Pi, `8000`/`8443` (dsdigest) and `8787`/`8788` (emporia-data) are already taken; `443` is the public Funnel for `/hooks` and is never used for apps.

### Wi-Fi

`raspberryfly` has two Wi-Fi radios: a TP-Link Archer T3U USB adapter (preferred; the kernel's own `rtw88_8822bu` driver, nothing to install) and the Pi's built-in one as a backup. pi-ops sets up neither, so after a rebuild do this by hand, over Ethernet or the connection you set up while imaging the card:

1. Find each radio's permanent address (`nmcli` can show a random one while a radio is not connected). To tell which one is the USB adapter, unplug it: its name disappears from `nmcli device`.

   ```bash
   cat /sys/class/net/wlan0/phy80211/macaddress
   cat /sys/class/net/wlan1/phy80211/macaddress
   ```

2. Add two profiles per network, one for each radio. Tie them to the radio's address, because `wlan0` and `wlan1` can swap. Give the USB adapter's profile route metric `100` and the built-in radio's `600`, so traffic uses the USB adapter while both are connected.

   ```bash
   sudo nmcli con add type wifi ifname '*' con-name home-usb ssid '<network>' \
     802-11-wireless.mac-address '<USB address>' 802-11-wireless.powersave 2 \
     wifi-sec.key-mgmt wpa-psk ipv4.route-metric 100 connection.autoconnect-priority 30
   sudo nmcli con add type wifi ifname '*' con-name home-builtin ssid '<network>' \
     802-11-wireless.mac-address '<built-in address>' 802-11-wireless.powersave 2 \
     wifi-sec.key-mgmt wpa-psk ipv4.route-metric 600 connection.autoconnect-priority 30
   ```

   `powersave 2` turns Wi-Fi power saving off. To save more than one network, give each its own profile names and a different priority: the highest one in range is used.

3. Enter each profile's password with `sudo nmtui` ("Edit a connection"), which keeps it out of the shell history. Then connect and check: both radios should be `connected`, and the USB adapter's default route should have metric 100.

   ```bash
   sudo nmcli con up home-usb && sudo nmcli con up home-builtin
   nmcli device && ip route show default
   ```

4. Install the watchdog once section 6 below has cloned the app. NetworkManager can give up on a network after a few failed tries; every minute, this reconnects any radio that is not connected.

   ```bash
   cd ~/apps/daily-panel/deploy/wifi
   sudo install -m 755 wifi-watchdog /usr/local/sbin/
   sudo install -m 644 wifi-watchdog.service wifi-watchdog.timer /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now wifi-watchdog.timer
   ```

   Its log: `journalctl -u wifi-watchdog`.

## 2. Deploy key and ssh alias

As in pi-ops' "Add an app", step 2. On the Pi, as the service user:

```bash
ssh-keygen -t ed25519 -N '' -f ~/.ssh/gh_deploy_rw_daily-panel -C "$(hostname) daily-panel"
cat >> ~/.ssh/config <<'EOF'
Host github-rw-daily-panel
  HostName github.com
  User git
  IdentityFile ~/.ssh/gh_deploy_rw_daily-panel
  IdentitiesOnly yes
EOF
cat ~/.ssh/gh_deploy_rw_daily-panel.pub
```

Add the public key to the GitHub repo under **Settings → Deploy keys**, **read-only** (do not tick "Allow write access"): `deploy/pi.toml` has `autocommit = []`, so `git-deploy` never pushes. The alias must be lowercase (git-lfs lowercases host names). Check it: `ssh -T github-rw-daily-panel` greets you with the repo name.

## 3. host-setup.sh (once, as root)

`git-deploy` installs and runs the app but cannot do root setup. [`deploy/host-setup.sh`](../deploy/host-setup.sh) does that part, once (it is idempotent, so re-running it is safe). The clone does not exist yet, so run it from a temporary one:

```bash
git clone -q github-rw-daily-panel:bash102/daily-panel.git /tmp/zozobox-setup
sudo /tmp/zozobox-setup/deploy/host-setup.sh          # as bash102; as anyone else: --user bash102
rm -rf /tmp/zozobox-setup
```

Later re-runs: `sudo ~/apps/daily-panel/deploy/host-setup.sh`. It does the following:

- **apt:** `python3-venv python3-dev python3-lgpio alsa-utils ffmpeg libusb-1.0-0 fonts-dejavu-core i2c-tools`. A package that this distribution lacks is skipped with a warning. Without `python3-lgpio` (plain Debian), pip builds `lgpio` from the `[pi]` extra, which needs a C compiler, `swig` and `liblgpio-dev`: the script installs `build-essential swig liblgpio-dev` when available. If `liblgpio-dev` is not packaged either, install `build-essential swig` and build the lgpio C library from source (github.com/joan2937/lg, `make && sudo make install`). If `git-deploy install` already ran and failed on it, the app is `blocked` (`install-failed`) and, on a first install, `app-zozobox.service` does not exist yet, so `systemctl restart` cannot help: run `git-deploy unblock daily-panel`, then `git-deploy sync daily-panel`. With no good deploy recorded yet, that sync runs the manifest's `install` again.
- **I2C** for the PCA9685: `raspi-config nonint do_i2c 0` when `raspi-config` exists. Otherwise it appends a marked block `[all]` / `dtoverlay=` / `dtparam=i2c_arm=on` to `/boot/firmware/config.txt` (or `/boot/config.txt`): the `[all]` and the empty `dtoverlay=` make sure the parameter applies to the base device tree on every model, not to an earlier overlay or a `[pi4]` section. On Debian's `raspi-firmware`, which regenerates `config.txt` on kernel upgrades, the block also goes into `/etc/default/raspi-firmware-custom`, which it appends. It loads the `i2c-dev` module. **Reboot** when it says so, then check that `/dev/i2c-1` exists (the script skips this step once it does).
- **Groups:** adds the service user (default `$SUDO_USER`, else `bash102`; `--user NAME` overrides, but only `bash102` works with pi-ops) to `gpio i2c audio lp plugdev`, those that exist. On plain Debian, which has no rules for them, it creates `gpio` and `i2c` and installs `deploy/udev/99-zozobox-gpio-i2c.rules` (`/dev/gpiochip*` and `/dev/i2c-*`, mode `0660`). The pi-ops unit has no `SupplementaryGroups=`; systemd gives it the user's groups at each start.
- **udev rule for the QL-800** (`04f9:209b`, group `lp`).
- **`/etc/asound.conf`** (the softvol hard caps), only if there is none. Otherwise it writes `/etc/asound.conf.zozobox-new` next to it.
- **sudoers:** `/etc/sudoers.d/zozobox-poweroff`, rendered from `deploy/sudoers/zozobox-poweroff` for the service user and checked with `visudo -cf`. The rule names exactly `/usr/bin/systemctl poweroff` (the parent chord), but under pi-ops it adds no confinement: `bash102` already has passwordless `sudo systemctl` for git-deploy (see "Privileges" below).
- **Clock:** warns if the clock is not NTP-synchronized.
- **`~/.config/zozobox`** (mode `700`) with `box.toml` from `deploy/box.toml.example` and `env` from `deploy/env.example` (mode `600`, owned by the service user), and **`~/.local/share/zozobox`** (mode `700`). Existing files are never overwritten.

## 4. Secrets and box.toml

Edit the env file as the service user: `nano ~/.config/zozobox/env`. Keep it mode `600`: pi-ops blocks the deploy if it is missing, inside the clone or readable by group or other. The format is systemd's `EnvironmentFile`: one `KEY=VALUE` per line, no `export`, single quotes around a value with spaces, `#`, `\` or a double quote (see pi-ops' README, "Secrets").

| Variable | Where it comes from |
|---|---|
| `ANTHROPIC_API_KEY` | Anthropic Console. Create a **separate key** in a "zozobox" workspace and set a workspace spend limit (SPEC 7.0). |
| `OPENROUTER_API_KEY` | OpenRouter, for the drawings. Add credit, then create a key with a credit limit. In its [privacy settings](https://openrouter.ai/settings/privacy), enforce zero data retention and choose **ZDR only**. |
| `AZURE_SPEECH_KEY`, `AZURE_SPEECH_REGION` | Azure. In the Azure portal, create a Foundry resource on the Standard (S0) tier in **East US** (`eastus`), East US 2 or West US 2, which have the HD voices. The resource's page shows its key. |
| `ZOZOBOX_CLOUD_URL` | The worker's `PUBLIC_BASE_URL` (step 5), an `https://` URL. Sync and mood jobs are not started (and the token is never sent) while this or the token is still `replace-me`, or when the URL is not https. |
| `ZOZOBOX_BOX_TOKEN` | The same value as the worker's `BOX_TOKEN` secret. |

You can deploy before the worker exists: leave the cloud values as `replace-me` and fill them in after step 5. Editing the env file does not deploy anything; afterwards run `sudo systemctl restart app-zozobox`.

`~/.config/zozobox/box.toml` holds the wiring and devices. Every key is optional and the defaults are listed in the file. Once the app is installed (step 6), check an edit with:

```bash
~/apps/daily-panel/.venv/bin/python -m zozobox.app --check-config
sudo systemctl restart app-zozobox
```

A typo, such as an unknown key, a pin used twice or a role missing, makes the engine (and the dashboard, which reads the same file for reprints) exit with status 2 and a clear message in `journalctl -u app-zozobox`. The supervisor does not restart them in a loop on that status: it retries every 5 minutes, so fix the file and restart the unit. Note that the health check then fails, so a deploy at that moment reports `unhealthy` (see Operating). The values you will most likely change during bring-up:

- `[buttons].pins`: BCM pin numbers.
- `[leds].channels`: PCA9685 channels.
- `[leds].invert`: flip it if brightness comes out backwards.
- `[audio.handset|speaker|mic].card`: the ALSA short names from `aplay -l`. Change them in `/etc/asound.conf` too.
- `mixer_control`
- `max_fraction`: the volume ceilings.
- `[printer].identifier`

## 5. Cloudflare Worker and Twilio

The worker is deployed from any computer with Node 22 or later, not from the Pi, exactly as before. Follow [cloud/worker/README.md](../cloud/worker/README.md), "Deploy". In short:

1. Run `npx wrangler login`.
2. Create the D1 database and copy its id into `wrangler.toml`, then apply the migrations.
3. Create the R2 bucket `zozobox-archive`.
4. Set `PUBLIC_BASE_URL`.
5. Set the secrets: `TWILIO_*`, `REPLY_CONTACT_NUMBER`, `PARENT_NUMBER`, `CALLER_PIN`, `BOX_TOKEN` and `MEDIA_SIGNING_KEY`.
6. Run `npx wrangler deploy`.

Put the same `BOX_TOKEN` into `~/.config/zozobox/env` as `ZOZOBOX_BOX_TOKEN`, and the URL as `ZOZOBOX_CLOUD_URL`. Check that the Pi can reach the worker, then restart:

```bash
(set -a; . ~/.config/zozobox/env; curl -H "Authorization: Bearer $ZOZOBOX_BOX_TOKEN" "$ZOZOBOX_CLOUD_URL/api/health")
sudo systemctl restart app-zozobox && journalctl -u app-zozobox -g '^sync:' -n 20
```

Twilio:

1. Buy a US local voice-capable number in the Twilio console (about $1.15/month).
2. Under Phone Numbers, open the number. Set **A call comes in** to Webhook, `POST https://<worker host>/twilio/voice`. Leave the SMS webhook empty.
3. The texts (to the reply contact when the child's reply is published, and to the parent on a PIN lockout, if `REQUIRE_PIN` is on) are sent from this number. For US numbers, complete Twilio's A2P 10DLC registration, or texts may be filtered.
4. Test: call the number from the phone in `REPLY_CONTACT_NUMBER`, press 2 and leave a message. Within a sync pass (30 s) the red button's LED should pulse gently. [BRINGUP.md](BRINGUP.md), step 9, has the full test. Then save the caller list (step 8, "Phone line").

## 6. Install with git-deploy

On the Pi, as the service user:

```bash
git-deploy install daily-panel
git-deploy status daily-panel
```

On a rebuilt Pi, install the Wi-Fi watchdog now (section 1, "Wi-Fi", step 4).

`install` clones into `~/apps/daily-panel`, creates `.venv`, runs the manifest's `install` (re-running `python3 -m venv --system-site-packages .venv` over git-deploy's plain venv, which switches it to see the system packages and keeps what is installed, then `pip install -e '.[pi]'`), writes and enables `app-zozobox.service`, starts it, waits up to 30 s for `http://127.0.0.1:8791/healthz`, and then runs `sudo tailscale serve --bg --https=8792 http://127.0.0.1:8791`. The first `pip install` on a Pi 3 takes several minutes.

`git-deploy status daily-panel` should show the unit `active` and `env_file: /home/bash102/.config/zozobox/env (ok)`. If install comes back `blocked` (for example the env file is missing or too open), fix the cause, then `git-deploy unblock daily-panel` and `git-deploy sync daily-panel`. Re-running `install` does not clear a block.

## 7. GitHub webhook

So that merges deploy at once (the 10-minute timer catches up otherwise), add a webhook to the GitHub repo: payload URL `https://raspberryfly.tailaba449.ts.net/hooks/sync`, **content type `application/json`**, the secret from `/etc/git-webhook/env`, **push events only**. Only pushes to `main` trigger a sync.

## 8. First run: password, bootstrap, approvals

The authenticated **Home → Box processes** panel shows the supervisor's engine and sync process states, restart counts and nightly schedule. Reports older than 90 seconds are treated as unavailable. Use the separate Sync panel to verify cloud delivery and the bring-up checklist to verify hardware. The deployment probe `/healthz` checks dashboard availability only.

Set `ZOZOBOX_NIGHTLY_AT=off` in the service env file and restart to suspend scheduled nightly generation and catch-up. Bootstrap and mood remain enabled. Set a local HH:MM or remove the override and restart to resume. A missed run may start immediately.

**Dashboard password.** Until a parent password exists, `/setup` only works with a one-time token:

```bash
cat ~/.local/share/zozobox/dashboard-setup-token
journalctl -u app-zozobox -g setup        # the same token, in the dashboard's log
```

From a tailnet device, open `https://raspberryfly.tailaba449.ts.net:8792/setup?token=<token>` and choose the password. The token file is deleted once the password is set.

**Content bootstrap.** Once the Anthropic, OpenRouter and Azure values are in the env file, the supervisor notices that the fixed phrases are missing (about a minute after start) and runs `python -m zozobox.content bootstrap` by itself: the phrases, the evergreen fallbacks and the soundboard starter pack. Follow it with `journalctl -u app-zozobox -g bootstrap -f`. It respects the spend cap; if it stops early, the supervisor tries again after 12 hours while phrases are still missing. To run it now instead, see "Run content by hand" under Operating.

**Settings and approvals.** Log in to the dashboard. On the settings page, set the child's name (empty at first: until then calls and stories say "the child"), the **Time zone** to the box's zone (the same as `timedatectl` shows), the location (weather) and the quiet hours. **Approve the fixed phrases**, the soundboard clips and the evergreen items. Until you do, the box plays no spoken phrases. The nightly run (about 02:30) makes new content each night. Which kinds wait for your approval is set under **Parental controls** on the settings page (SPEC 7.1): at first all AI-made content except the weather. The first nightly run is at the first 02:30 after the first start.

### The child's world (optional)

These settings let stories and coloring pages use people, things and places your child knows, now and then. Leave a list empty if you don't want it used.

1. **Weather location.** Press **Use my location** to fill in the latitude and longitude, then type the town's name yourself. The browser asks for permission first. The button only works on the dashboard's `https` address or on `localhost`; anywhere else, type the numbers in.
2. **Caregivers.** One name per line, up to 6, as your child says them (`Mama`, `Nana`).
3. **Friends.** One first name per line, up to 10. Only stories use them, not coloring pages. They are other families' children, so leave out surnames, and don't put their names in **Places** or **Comfort things**, which drawings can use.
4. **Comfort things.** One per line, up to 6, as `Name: what it is` (`Bunny: a gray stuffed rabbit`). Drawings use the description, so add one.
5. **Places.** One per line, up to 8 (`the duck pond`). **Suggest places** asks Claude for ideas near the town in the Name field, or near the saved town if that field is empty, and adds them to the list. Read them and remove what doesn't fit. Each request to Claude costs a little and counts toward the monthly spend cap.
6. Press **Save settings**. Neither button saves anything by itself.

Famous characters and brands are still not allowed in stories and drawings, so a comfort thing called `Elmo` won't be used.

**Where these settings go.**

- **Claude** gets the lists, with the child's name and age range, each time it writes or reviews a story or a coloring page. The friends list goes with stories only. It gets the town's name only when you press **Suggest places**, and never the coordinates.
- **Microsoft Azure** speaks the stories and the coloring page introductions, so it gets any name or place in that text.
- **Microsoft** also makes the drawings, reached through **OpenRouter**. The box asks OpenRouter to use only providers that keep no data. Both get a short description of the picture, which can include a place or what a comfort thing looks like. Saved caregiver and comfort-thing names are taken out of drawing requests as you typed them, or with more capitals. Part of a name, a plural or a different spelling can slip through. One exception: an everyday lowercase word that is part of its own description (`blanket: a soft blue blanket`) stays.
- **Open-Meteo**, the weather service, gets the coordinates and no names.
- **Your Cloudflare archive (R2)** keeps finished stories and coloring pages (text, audio and drawings) and printed pages, with any names and places in them. The lists themselves are not uploaded. Deleting an item on the dashboard, even permanently, does not delete the archive's copy.

Weather, letter words and the fixed phrases never use the lists.

### Phone line

**Settings → Phone line** decides who can leave messages and who hears the child's.

- **Only listed numbers can call.** Up to 20 callers, each with a name and a number. Someone who only uses a private link needs no number, and can't call. Settings warns about a caller who has neither a number nor a link. A number without a country code is read as a US one. Everyone else, hidden numbers included, hears "This line is only for family and friends. Contact the child's caretakers for access." Nothing is recorded. **Recent unknown callers** on the same page shows who was turned away, for the last 90 days and at most 20 numbers.
- **While the list is empty**, only the number set up with the worker (`REPLY_CONTACT_NUMBER`) can call. It counts as Grandma-La, and she hears the child's messages. The first list you save replaces that, so include her. Emptying the list brings it back.
- **One message is kept per caller.** A new one replaces only that caller's older one. The archive keeps them all.
- **Their messages** can **Wait for my OK**: they play on the box only after you approve them in **Approvals**.
- **Messages per day** (1 to 20, empty for no limit) stops the phone line and the private link from taking more from that caller until the next day, in the box's time zone. Calls and link messages both count. If this is empty, calls have no limit and a link stops at 20 a day, calls counted. The person who hears the child's messages can still call in and listen.
- **Hears the messages**: one caller, or Nobody. If they have a number, that person gets a text when a message from the child is published, and can listen by calling and pressing 1. With a private link they can also listen on its page. **Someone new hears only what was recorded for them** (see "The child's messages" below the table).
- **Messages from before the first list** have no caller. Saving the first list gives them for good to the caller named Grandma-La or, if there is none, to whoever hears the child's messages. They are announced with that name, also when you choose someone else later. If you list no Grandma-La and choose Nobody, they stay Grandma-La's until you choose someone, and then count as from that person. So does a message from a call made just before the worker got the list.
- **Caller ID can be faked.** Someone who fakes a listed number can leave a message, and someone who fakes the chosen contact's number could hear the child's latest message. `REQUIRE_PIN` (see "PIN" below) adds a second check.
- **Private links** let a saved caller leave a message from their phone's browser ([SPEC 7.2](../SPEC.md#72-phone-line-twilio-fully-in-the-cloud)). In that caller's row under **Settings → Phone line**, press **Create link**, then **Share link** or **Copy**. The link is shown only once. Send it only to that person: anyone who has it can leave a message as them. **Replace link** ends the old one, and **Turn off link** ends it without a new one. Each change takes effect at the box's next sync, within about a minute while the box is online. While it is offline, a link that you replaced or turned off, or that ended with a new name or a removal, keeps working. Until a new link is active, the page says that it isn't working: wait a few minutes, then press **Try again** on it. To check one from a phone, see [BRINGUP.md](BRINGUP.md), section 15.

| Change | What happens to that person's messages |
|---|---|
| Change only the number, or clear it | They stay, and so does the private link. |
| Change the name, with or without the number | A new name is a new person, also when it only fixes a typo. The old messages stop playing and stay in the archive under the old name, and the link stops working. The new person starts fresh: they need a new clip and a new link. |
| Remove (clear both fields) | They stop playing, on the box and for the light. They stay in the archive and in the history. The link stops working. |
| Add a removed person again | They start fresh: their old message stays silent until they leave a new one. |

**The child's messages belong to whoever they were recorded for.** When someone else is chosen to hear them, the earlier ones are withheld from the phone line for good and stay in the archive. Choosing Nobody and then the same person again keeps them. Emptying the list counts as choosing Grandma-La. A new name in the listener's row doesn't inherit the role: nobody hears the messages until you choose.

Settings asks before it saves a new name, a removal or a new listener. The question needs JavaScript; without it, the save does the same without asking.

**New names are voiced** ("A message from <name>!") usually within a day. If spoken phrases wait for your approval, they then wait in **Approvals**. Until then the message plays without the announcement. To voice them now, run `zbox zozobox.content bootstrap` (see "Run content by hand").

**Record a message** on the **Recordings** page makes the box invite the child to talk. The child can also start it by holding red for 3 seconds. Nothing else records for the phone line. A request from the page waits up to 5 minutes while the box is busy. It is dropped in quiet hours, when nobody is chosen, after a restart or power cut, and when the parent buttons are held; the page says what happened, and you can ask again.

**PIN.** Callers are not asked for one. To ask listed callers for `CALLER_PIN` as well, uncomment `REQUIRE_PIN = "true"` in `cloud/worker/wrangler.toml` and run `npm run deploy` in `cloud/worker`. A private link never asks for it. The PIN code stays until the owner signs off the testing cycle ([BRINGUP.md](BRINGUP.md), step 9).

**Where names and numbers are stored**

| Place | What | How long |
|---|---|---|
| Box: `zozobox.db` | The list (settings, and in the upload queue only until it is sent), the caller of each message, rejected calls (event log, at most 200 a day), the text of each voiced name | Not deleted automatically |
| Box: `media/phrases/` | The voiced names, no numbers | Kept, also after a caller is removed |
| Box: `sync_state.json` (mode `600`) | The list last queued for the cloud | Until the next change |
| Cloudflare D1 | The list, the caller of each message, calls let in, rejected calls | List: until the next change. Messages: kept. Calls let in: about a day. Rejected calls: 90 days. Wrong-PIN counts (only with `REQUIRE_PIN` on): kept |
| Cloudflare R2: `control/config.json` | The list | Until the next change |
| Cloudflare R2: `phrases/`, `content/index/` | The voiced names, no numbers | Kept |

Wherever the list is stored, it includes a hash of each private link, never the link itself.

**Who receives them.** Names go to Cloudflare, Twilio (which greets callers by name) and Microsoft Azure (which speaks them for the box). Numbers go to Cloudflare and Twilio. Nothing from the list goes to Claude. Backups of the box's data hold all of it too.

### Soundboard clips

`bootstrap` TTS-generates the starter pack: 16 hand-reviewed silly clips (animal sounds, a robot, giggles, nursery rhymes), stored like the phrases in the content store. The texts are in `zozobox/content/soundboard.py`. They are TTS output, so while **Parental controls** holds them each clip waits on the **Approvals** page (SPEC 7.1), and the soundboard plays only the approved ones. Until you approve some or import your own, Yellow plays nothing but the click. SPEC 2.3 asks for bundled CC0 sounds; those can't be redistributed from this repo, so the TTS pack stands in and your imported CC0 clips complete it. To add real recordings:

1. On [freesound.org](https://freesound.org), search, then under **License** tick **Creative Commons 0**. CC0 needs no attribution. We still record the source.
2. Prefer short clips (1 to 10 s), gentle sounds and no sudden loud parts. Listen to the whole clip before adding it. The file name matters: after a clip named exactly `cow`, `duck`, `sheep`, `puppy`, `kitty`, `pig`, `horse`, `owl`, `frog` or `lion`, the box says the animal's name, once you approve that phrase.
3. Copy it to the Pi and import it as the service user. This loudness-normalizes it to -16 LUFS, 48 kHz mono, and logs it in `soundboard/CREDITS.tsv`:
   ```bash
   ~/apps/daily-panel/.venv/bin/zozobox-import-clip ~/cow.flac \
       --source https://freesound.org/s/12345/ --license CC0 --author someone
   ```
   Imported clips go to the directory the engine plays from (`[app].soundboard_dir` in `box.toml`, default `~/.local/share/zozobox/soundboard`) and need no approval: you chose and listened to them. Clips longer than 20 s are refused (`--max-s` changes that). The engine picks up new files on the next press.
4. To remove an imported clip, delete its file from `soundboard/imported/`. To remove a starter clip, reject it on the dashboard: on **Approvals** while it waits, later on its page in the **Archive**. To bring it back, or to go back to an older take, approve it on its Archive page. Purging doesn't remove it for good: `bootstrap` can make it again. `bootstrap --force-soundboard` makes every starter clip again.

### Fallback phrases (optional)

The engine looks for each fixed phrase in the content store first. If it isn't there, it looks for `~/.local/share/zozobox/assets/phrases/<name>.wav` (for example `sleepy.wav`). You can record your own voice for any phrase there. Normalize it first: `~/apps/daily-panel/.venv/bin/python -c "from zozobox.audio import normalize; normalize('in.m4a', 'sleepy.wav')"`. The names are listed in [ENGINE.md](ENGINE.md).

Some phrases have alternate wordings (`sleepy_2`, `sleepy_3`, see docs/ENGINE.md), and the engine picks one of the available wordings at random. If you record your own `sleepy.wav`, approved store wordings like `sleepy_2` still play some of the time. To hear only your voice, record every wording (`sleepy_2.wav`, `sleepy_3.wav` too).

## 9. Dashboard access: Tailscale only

The dashboard binds `127.0.0.1:8791` only. `git-deploy` publishes it with `tailscale serve --https=8792`, so it is reachable **only from the tailnet**, over HTTPS with a real certificate, at `https://raspberryfly.tailaba449.ts.net:8792/` (SPEC 8). It is not on the home LAN, and you should never open a router port for it. The session cookie is marked `Secure`.

- In the Tailscale admin console, **disable key expiry** for the Pi, so the box never drops off the tailnet while nobody is watching.
- Limit access to the parents' devices with an ACL. For example, allow only `group:parents` to reach `tag:zozobox:8792`, and tag the Pi `tag:zozobox`. On a shared pi-ops Pi, scope the rule to port 8792 so it does not open the other apps.
- Never serve the box on 443: on the pi-ops Pi that port is the public Funnel for `/hooks`.
- Login limits: 5 wrong passwords per parent per 5 minutes, 20 in all. Behind `tailscale serve` every request reaches the dashboard from `127.0.0.1`, so the per-parent limit is keyed on the `Tailscale-User-Login` header that `tailscale serve` adds (and replaces if a client sends it), or, for a tagged device without a user, the last `X-Forwarded-For` address. One parent mistyping does not lock out the other.

## 10. Pulling the plug

Pulling the plug must be safe (SPEC 1). The data side is: SQLite runs in WAL mode with fsyncs, and media files and state files are written to a temp file and renamed, so a power cut loses at most the last moment. The old read-only overlay root is **not used** with pi-ops: every deploy writes the clone (`~/apps`), pi-ops' state (`~/.local/state/git-deploy`) and the unit (`/etc/systemd/system`), and an overlay would throw all of that away at the next reboot. The root filesystem is a normal ext4 journal filesystem.

Optional hardening, for an SD card you want to protect further: put the data on its own ext4 partition, mounted at the data dir. Stop the unit, copy the data across, then mount it with `commit=5`:

```
LABEL=boxdata  /home/bash102/.local/share/zozobox  ext4  defaults,noatime,commit=5  0  2
```

(`sudo mkfs.ext4 -L boxdata /dev/mmcblk0p3`; `sudo systemctl stop app-zozobox`; mount it at `/mnt`, `sudo cp -a ~/.local/share/zozobox/. /mnt/`, unmount, `sudo mount ~/.local/share/zozobox`, `sudo chown bash102: ~/.local/share/zozobox`, `chmod 700` it; `sudo systemctl start app-zozobox`.)

## Parent shutdown, and a sudo-free alternative

Holding red and yellow for 5 s makes the box chime: two beeps if a sync pass reached the cloud in the last 5 minutes, one otherwise (offline, or sync not running). The LEDs then blink, and the engine runs `sudo -n /usr/bin/systemctl poweroff`. The sudoers drop-in from `host-setup.sh` allows that command for the service user; it is what makes the chord work on a Pi where the user has no other sudo. The unit that pi-ops renders has no `NoNewPrivileges=`, so sudo works from it.

### Privileges (accepted risk)

Under pi-ops the box does **not** run as a confined user. Every child (engine, dashboard, sync, the content and mood jobs) runs as `bash102`, which pi-ops needs to have passwordless `sudo systemctl` (and `sudo tailscale`) for git-deploy's restarts from the webhook and the timers. Passwordless `sudo systemctl <anything>` is root-equivalent, and pi-ops' unit has no sandboxing (`NoNewPrivileges=`, `ProtectSystem=` and so on). So a code-execution bug in the tailnet-reachable dashboard is root on the Pi, and the poweroff-only drop-in confines nothing. The old standalone install used a dedicated `zozobox` user with heavy systemd hardening; pi-ops (read-only for this project) renders one fixed unit and has no way to add either. This is recorded as an accepted risk (SPEC 8). What limits it: the dashboard is only on the tailnet (ACL it to the parents' devices, step 9), it needs the parent password, and logins are rate-limited. To remove the risk, pi-ops would need to support a separate app user or unit hardening; raise that with the pi-ops owner.

If you prefer polkit to sudo:

1. Add `/etc/polkit-1/rules.d/50-zozobox-poweroff.rules` (for `bash102`):
   ```js
   polkit.addRule(function (action, subject) {
     if (subject.user == "bash102" &&
         (action.id == "org.freedesktop.login1.power-off" ||
          action.id == "org.freedesktop.login1.power-off-multiple-sessions")) {
       return polkit.Result.YES;
     }
   });
   ```
2. In `box.toml`, set `[app] shutdown_command = ["/usr/bin/systemctl", "poweroff"]`, and restart the unit.
3. Remove `/etc/sudoers.d/zozobox-poweroff`.

## Operating

Run these on the Pi as the service user.

| Task | Command |
|---|---|
| Status of the deploy | `git-deploy status daily-panel` |
| Follow all logs | `journalctl -u app-zozobox -f` |
| One child's lines | `journalctl -u app-zozobox -g '^engine:'` (or `dashboard:`, `sync:`, `nightly:`, `mood:`, `bootstrap:`) |
| Engine status (which hardware came up) | `journalctl -u app-zozobox -g "engine ready"` |
| What the supervisor runs or skips | `cd ~/.local/share/zozobox && (set -a; . ~/.config/zozobox/env; ~/apps/daily-panel/.venv/bin/python -m zozobox.run --plan)` |
| Restart everything (after editing the env file or `box.toml`) | `sudo systemctl restart app-zozobox` |
| Stop the box (bench tests, BRINGUP.md) | `sudo systemctl stop app-zozobox` |
| Deploy now | `git-deploy sync daily-panel` |
| Hold deploys, for example during a family visit | `git-deploy pause daily-panel --reason "Grandma visiting"`; afterwards `git-deploy resume daily-panel`, then `git-deploy sync daily-panel` |
| After a `blocked` or `unhealthy` deploy is fixed | `git-deploy unblock daily-panel`, then `git-deploy sync daily-panel` (unblock alone deploys nothing) |
| One sync pass | `sudo systemctl restart app-zozobox` (sync runs a pass at start) |
| Engine "failed" after a `box.toml` edit | `journalctl -u app-zozobox -g '^engine:' -n 20` shows the config error (exit 2, retried every 5 minutes); fix it, then `sudo systemctl restart app-zozobox` |
| The box restarted by itself | `journalctl -u app-zozobox -g 'oom\|Failed with result'`: `oom-kill` means a process hit `memory_max` and systemd stopped the whole unit (`OOMPolicy=stop`). Check `systemctl show -p MemoryPeak app-zozobox`, then lower `ZOZOBOX_JOB_MEMORY_MB` or raise `memory_max` |
| "started 2 times without finishing" | A job was cut off twice (OOM or restarts); it is skipped until its next slot. Find the cause as above; to run it now, use "Run content by hand" |
| "code changed on disk since start" | A deploy is installing, or it failed and the app is blocked: `git-deploy status daily-panel`, fix the cause, `git-deploy unblock daily-panel`, `git-deploy sync daily-panel` |

While a deploy is paused the box keeps running exactly as it is; `git-deploy status` shows `PAUSED`. A paused or blocked deploy never stops the running unit.

**Run content by hand.** The supervisor's scheduled runs and a manual one never overlap (content holds a lock; a second run reports `locked`). Load the env file first:

```bash
zbox() { (cd ~/.local/share/zozobox && set -a && . ~/.config/zozobox/env && set +a &&
          ~/apps/daily-panel/.venv/bin/python -m "$@"); }
zbox zozobox.content status
zbox zozobox.content nightly          # tonight's content now
zbox zozobox.content bootstrap        # phrases, evergreen, soundboard pack
```

**Updating** is merging to `main`. Never `git pull`, edit or `git reset` inside `~/apps/daily-panel`: a local change blocks deploys with "worktree has local changes", and pi-ops' README explains how to recover. Changes to `deploy/host-setup.sh` need a manual re-run (`sudo ~/apps/daily-panel/deploy/host-setup.sh`); git-deploy does not run it.

**Going back to an older version.** First switch off **Wait for my OK** for the child's outgoing messages and set every caller to **Play right away**, so that no new message is held. Then approve or reject every held voice message on **Approvals**: older versions can't read them. While one is still held there, the archive's recordings show empty, and if it is the child's, no message from the child is sent to the phone line, until you update again. Older versions also hold no voice messages: callers' messages play right away and the child's are published after the review delay. Generated content follows the old approval date again, and daily limits stop. Saving the caller list there removes each caller's hold and limit, so set them again after you update. With private links, first read ["Going back from private links"](#going-back-from-private-links).

## Changing over to the generic names

This applies once, to a box and worker from before the code stopped naming people. **Merging deploys the Pi, so migrate and deploy the worker before the merge.** The old worker cannot use the renamed D1 tables. **"The new worker" in this section is the one at commit `a158458`, not a later one**: later versions refuse the old box's recordings of the child, ignore its commands to withhold them, and their migrations fail on a database that has only `0001`. The old box works with the old worker and with that one, so no message is lost on the way. The box is stopped only to make a safe backup, and it stays stopped until it runs the new code so that the backup is complete. Pick a quiet time.

1. **On the Pi**, stop the box and back up its data. The SQLite database is only safe to copy while the box is stopped.
   ```bash
   backup=~/zozobox-backup-$(date +%Y%m%d-%H%M%S)
   sudo systemctl stop app-zozobox &&
     cp -a ~/.local/share/zozobox "$backup" && echo "backup complete: $backup"
   ```
   **If it does not print `backup complete`, stop here**: the backup is missing or partial (a full SD card, for example). Write down the folder name. Rolling back needs it.
2. **On the computer you deploy the worker from**, at the top of the repo:
   ```bash
   git checkout a158458
   cd cloud/worker
   npm ci
   npm run migrate:remote
   npm run deploy          # straight away: calls fail between these two commands
   ```
3. **Check the worker** (on the Pi). Health alone does not read the database, so also read the config and a renamed table. All three should print `200`.
   ```bash
   (set -a; . ~/.config/zozobox/env
    for p in health config allowed_callers/messages; do
      curl -s -o /dev/null -w "$p %{http_code}\n" -H "Authorization: Bearer $ZOZOBOX_BOX_TOKEN" "$ZOZOBOX_CLOUD_URL/api/$p"
    done)
   ```
   **If any of them is not `200`, do not merge.** Start the box again with `sudo systemctl start app-zozobox`: it still works with the old or the new worker. Fix the worker first (if `migrate:remote` worked but `deploy` failed, calls fail until `npm run deploy` succeeds). Once it is fixed and all three print `200`, repeat step 1 for a fresh backup, then go on to step 4.
4. **Merge the pull request.** Then on the Pi:
   ```bash
   git-deploy sync daily-panel
   git-deploy status daily-panel
   git -C ~/apps/daily-panel log --oneline -1
   ```
   The last line must be the merge. If it isn't, or the status shows blocked or paused, stop and fix that first (see the table under [Operating](#operating)). Otherwise start the box. This does nothing if the deploy already started it:
   ```bash
   sudo systemctl start app-zozobox
   ```
5. **Check the box.** `journalctl -u app-zozobox -g 'migrated schema' -n 5` shows `store: migrated schema`, and `journalctl -u app-zozobox -g '^sync:' -n 20` shows a clean pass. On the dashboard the old messages are still listed. Call the line, leave a message, and check that the Grandma-La button lights and plays it.

A `box.toml` that still says `red = "grandma"` keeps working; `"messages"` is the new name.

**Secrets can be renamed later.** The new worker uses `GRANDMA_NUMBER` and `GRANDMA_PIN` while `REPLY_CONTACT_NUMBER` and `CALLER_PIN` are unset, and the new ones win when both are set. When convenient, on the computer you deploy the worker from, in `cloud/worker`:

```bash
npx wrangler secret put REPLY_CONTACT_NUMBER   # prompts for <+1XXXXXXXXXX>
npx wrangler secret put CALLER_PIN             # prompts for <4-digit PIN>
```

Call the line and check that it still works. (The PIN is only asked for with `REQUIRE_PIN` on.) Only then delete the old ones:

```bash
npx wrangler secret delete GRANDMA_NUMBER
npx wrangler secret delete GRANDMA_PIN
```

**Rolling the box back.** The old code refuses the migrated database, so restoring the backup is part of going back:

1. Stop the box: `sudo systemctl stop app-zozobox`
2. Restore the data, keeping the migrated copy aside. Put the folder name from step 1 of the changeover in the first line:
   ```bash
   backup=~/zozobox-backup-YYYYMMDD-HHMMSS
   test -d "$backup" &&
     mv ~/.local/share/zozobox ~/zozobox-migrated-$(date +%Y%m%d-%H%M%S) &&
     cp -a "$backup" ~/.local/share/zozobox && echo restored
   ```
   If it does not print `restored`, stop: do not start the box or revert the merge yet. Check the folder name and the free space (`df -h ~`). Nothing is lost: the good data is still in the backup folder, and the migrated copy, if it was moved, is in `~/zozobox-migrated-...`. If `box.toml` was changed to `"messages"`, change it back to `"grandma"`.
3. Revert the merge on `main`. Do this after the restore: the revert deploys and starts the box.
4. On the Pi, run the three commands of step 4 above. The last line must now be the revert: the new code would migrate the restored data again. Then run `sudo systemctl start app-zozobox`.

The worker from `a158458` stays: the migrations are not undone, and it still accepts the old box's paths and keys. **If a later worker is deployed, deploy `a158458` again before you start the old box** (`git checkout a158458`, then `npm ci` and `npm run deploy` in `cloud/worker`). A later one would refuse the child's recordings and ignore a parent's withhold. The old box imports the messages the new worker recorded, including those left since the backup.

**Restoring the backup undoes what parents did on the dashboard since then**: settings, approvals and withheld or deleted messages. A caller message that was withheld or purged after the backup becomes playable again, so withhold it again. The worker keeps the quiet hours, time zone and review delay it was last sent, because the box does not notice that its own went back. If you changed one of them since the backup, change it to something else on the dashboard, wait a minute, then set it to what you want. Anything else saved on the box after the backup is only in the `~/zozobox-migrated-...` folder.

## Changing over to the caller list

This applies once, to a box and worker from before the caller list. **Merging deploys the Pi within 10 minutes, so back up the box, migrate and deploy the worker before the merge.** The box is stopped from the backup until the merge, so that the backup is complete. Pick a quiet time when nobody is calling.

**If a command in steps 2 to 5 fails, or you stop there for any reason, start the box again** with `sudo systemctl start app-zozobox` on the Pi. The old box works with the old and the new worker, and with the migrations applied. When you go on, **repeat steps 1 and 2 first**: the box has been running, so the old backup is out of date.

**If step 6 fails, start the box too**, with the same command. The last line of step 6 tells which program starts:

- **It is not the merge:** the old program, as above. If the status doesn't show `blocked` or `PAUSED`, run `git-deploy pause daily-panel --reason "changeover"`, so that the new program can't arrive before you have a fresh backup. Fix the cause and repeat steps 1 and 2. Then run `git-deploy resume daily-panel` (after a block, `git-deploy unblock daily-panel`) and step 6 again.
- **It is the merge:** the new program, even when the status shows `blocked`, because `git-deploy` puts the new code in place before it checks it. It upgrades the data as it starts, and it works with the new worker. **Don't repeat step 2**: the backup you have is the one the old program can still read. Fix the cause, run `git-deploy unblock daily-panel` and `git-deploy sync daily-panel`, and go on with step 7. If the new program doesn't keep running, roll the box back (below).

1. **On the computer you deploy the worker from**, check out the branch of the pull request (not `main`) and check that no recording is waiting:
   ```bash
   git fetch origin && git checkout --detach origin/feat/voicemail-box
   cd cloud/worker
   npm ci
   npx wrangler d1 execute zozobox --remote --command \
     "SELECT status, count(*) AS n FROM twilio_ingest WHERE status IN ('pending', 'stored', 'rejected') GROUP BY status"
   ```
   **If it lists `pending`, wait 5 minutes and run it again.** The old worker retries these every 5 minutes. The new one deletes a waiting recording when it can't tell who left it, or when that number can't call any more. `stored` and `rejected` are fine.
2. **On the Pi**, stop the box and back up its data:
   ```bash
   backup=~/zozobox-backup-$(date +%Y%m%d-%H%M%S)
   sudo systemctl stop app-zozobox &&
     cp -a ~/.local/share/zozobox "$backup" && echo "backup complete: $backup"
   ```
   **If it does not print `backup complete`, stop here** and start the box again. Write down the folder name. Rolling back needs it.
3. **Apply both migrations**, in `cloud/worker` on the computer:
   ```bash
   npm run migrate:remote
   npx wrangler d1 migrations list zozobox --remote
   ```
   The first command applies `0004_voicemail.sql` and `0005_call_caller.sql`. The second must say that nothing is left to apply. The old worker keeps working. **If either command fails, or something is left, do not deploy the worker**: it needs both migrations. Start the box again and find the cause. Running `migrate:remote` once more is safe: it applies only what is missing.
4. **Deploy the worker:**
   ```bash
   npm run deploy
   ```
   **If it fails**, the old worker keeps answering calls. Start the box again and find the cause.
5. **Check the line.** On the Pi, all four should print `200`:
   ```bash
   (set -a; . ~/.config/zozobox/env
    for p in health config allowed_callers/messages phone/rejected; do
      curl -s -o /dev/null -w "$p %{http_code}\n" -H "Authorization: Bearer $ZOZOBOX_BOX_TOKEN" "$ZOZOBOX_CLOUD_URL/api/$p"
    done)
   ```
   Then call from any phone except the one in `REPLY_CONTACT_NUMBER`: you hear "This line is only for family and friends. Contact the child's caretakers for access." If Grandma-La is around, have her call too: the line greets her by name and doesn't ask for a PIN.

   **If something is wrong, do not merge.** Roll the worker back (below) and start the box again.
6. **Merge the pull request.** Then on the Pi:
   ```bash
   git-deploy sync daily-panel
   git-deploy status daily-panel
   git -C ~/apps/daily-panel log --oneline -1
   ```
   The last line must be the merge. If it isn't, or the status shows blocked or paused, follow "If step 6 fails" above (the table under [Operating](#operating) helps to find the cause). Otherwise start the box. This does nothing if the deploy already started it:
   ```bash
   sudo systemctl start app-zozobox
   ```
7. **Check the box.** `journalctl -u app-zozobox -g 'migrated schema' -n 5` shows `v2 -> v3` and `v3 -> v4`, and `journalctl -u app-zozobox -g '^sync:' -n 20` shows no errors. On the dashboard, **Recordings** still lists the old messages.
8. **Save the caller list** in **Settings → Phone line**. Include Grandma-La, and choose who hears the child's messages. If the box still has messages from before, name her exactly `Grandma-La`: this first save gives them for good to the caller with that name. Without one, they go to the person you choose and are announced with that name. After a minute, check on the Pi that the worker has the list:
   ```bash
   (set -a; . ~/.config/zozobox/env
    curl -s -H "Authorization: Bearer $ZOZOBOX_BOX_TOKEN" "$ZOZOBOX_CLOUD_URL/api/config" |
      python3 -c 'import json, sys; print(len((json.load(sys.stdin)["phone_line"] or {"callers": []})["callers"]), "callers")')
   ```
   It prints the number of callers you saved.
9. **Voice the names and approve them.** Run `zbox zozobox.content bootstrap` (see "Run content by hand" under [Operating](#operating)), or wait up to a day. Then approve the new clips in **Approvals**: one "A message from ...!" per caller, and one "Let's send a message to ...!".
10. **Do the testing cycle** in [BRINGUP.md](BRINGUP.md), step 9.

**What works in between**

| State | Who can call | The box |
|---|---|---|
| Migrations applied, old worker (after step 3) | As before: anyone with the PIN | As before (stopped for the changeover) |
| New worker, old box (after step 4) | Only the number in `REPLY_CONTACT_NUMBER`, without a PIN. **Everyone else who used the PIN is turned away** | Messages wait in the cloud while the box is stopped. If you start the old box, it plays them as before |
| New worker, new box, no saved list (after step 6) | The same | Red plays messages, and records one when held for 3 seconds. Names are not spoken until their clips are approved |
| List saved (after step 8) | Everyone on the list | Everything, names once their clips are approved |

**Rolling the worker back.** The old worker runs on the migrated tables, so nothing in D1 is undone. On the computer, at the top of the repo, check out the last commit of `main` before this change and deploy it:

```bash
git checkout a158458
cd cloud/worker
npm ci
npm run deploy
```

It asks for the PIN again, lets in anyone who has it, ignores the caller list and texts `REPLY_CONTACT_NUMBER`. The new box keeps working with it, but the messages have no caller: they count as from the person who hears the child's messages, and each replaces the one before. The list is not lost: the new worker uses it again once it is back, and a change made in between reaches it within about an hour.

**Rolling the box back.** The old program refuses the newer database, so restoring the backup is part of going back. Do it in this order:

1. Stop the box: `sudo systemctl stop app-zozobox`
2. Restore the data, keeping the newer copy aside. Put the folder name from step 2 in the first line:
   ```bash
   backup=~/zozobox-backup-YYYYMMDD-HHMMSS
   test -d "$backup" &&
     mv ~/.local/share/zozobox ~/zozobox-migrated-$(date +%Y%m%d-%H%M%S) &&
     cp -a "$backup" ~/.local/share/zozobox && echo restored
   ```
   If it does not print `restored`, stop: do not start the box or revert the merge yet. Check the folder name and the free space (`df -h ~`).
3. Remove `hold_s` and `long_hold_s` from `~/.config/zozobox/box.toml` if you added them: the old program doesn't know them.
4. Revert the merge on `main`. Do this after the restore: the revert deploys and starts the box.
5. On the Pi, run the three `git` commands of step 6. The last line must now be the revert. Then run `sudo systemctl start app-zozobox`.

The new worker can stay. The old box imports the messages left since the backup, but plays only the newest one, whoever left it, and doesn't say who it is from. The worker keeps using the saved caller list until you change the quiet hours, time zone, review delay or child's name on the old box. After that only `REPLY_CONTACT_NUMBER` can call.

What parents did on the dashboard since the backup is undone, as described at the end of "Changing over to the generic names". If you move forward again later, start from step 1 and save the list again. Older messages have then lost their caller: saving the list gives them all to Grandma-La or, if she isn't listed by that name, to the person who hears the child's messages. Only the last one the old box held plays.

## Updating the phone line for parental controls

Do this **before** the box gets this version, that is, before it is merged to the branch the box deploys. The panel says an approved message from the child has no review delay, and only the new worker does that. The old box works with the new worker.

From `cloud/worker` on the computer you deploy from, on this version:

```bash
npm ci
npm run migrate:remote   # first: the new worker needs the column, the old one does not mind it
npm run deploy
```

Daily limits work only after this. If the box gets the new version first, then while any caller has a limit it sends the caller list again every hour, because the old worker doesn't keep the limit. That is harmless.

## Updating the phone line for private links

Update the worker **before** the box gets this version, that is, before it is merged to the branch the box deploys. The old worker has no message page, and it refuses a caller list that has a caller without a number, together with every other setting sent with it. The old box works with the new worker. There is no migration.

From `cloud/worker` on the computer you deploy from, with the branch that is about to be merged checked out:

```bash
npm ci
npm run deploy
```

Open `<PUBLIC_BASE_URL>/messages/` in a browser. It says "This link doesn't work any more. Please ask for a new one.", because the address has no link's code. If it says "not found", the page isn't deployed. Then merge. The box updates within about ten minutes, and after its next sync each saved caller under **Settings → Phone line** has **Create link**. Until the worker is updated, the page says that private links need an updated phone line.

### Going back from private links

Before going back to an older box version, or to an older worker, give every caller a phone number or remove them, save, and wait for a sync (about a minute).

- **An older box** can't read a list with a caller who has no number. It acts as if no list were saved: only `REPLY_CONTACT_NUMBER` can call, and holds and daily limits are gone. With or without numbers, it sends the list without the links, so every link stops working. The links work again after you update, unless the phone line was saved on the older version.
- **An older worker** has no message page, so every link stops working. If its stored list has a caller without a number, nobody can call, and nothing is published or texted, until the box sends a list it accepts. If that happened, give every caller a number or remove them, and save.

## Updating the phone line for listening back

Callers can listen to their message, send it or delete it before it goes to the box. Only the worker changes, and the box needs no update, so do this at any time before or after the merge. From `cloud/worker` on the computer you deploy from:

```bash
npm ci
npm run migrate:remote
npm run deploy
```

**Migrate first:** the new worker needs the table that `0007` adds, and saves no messages without it. The old worker keeps working on the migrated database, so going back needs only a deploy of the older version. Then call the line, leave a message and press 1 to hear it.

## Changing over to the Azure voice

This applies once, to a box that already runs with the OpenAI voice. **Merging deploys the Pi, so add the Azure values before the merge.** Without them the box makes no new content, and the story button soon says only that the story is still being made.

1. **Before the merge, on the Pi**, add `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION` to `~/.config/zozobox/env` (step 4). The old program ignores them. If the file sets `ZOZOBOX_TTS_VOICE`, remove that line: OpenAI's voice names don't work with Azure.
2. **Merge**, and wait until `git-deploy status daily-panel` shows the new commit as `active`.
3. **Re-record the old clips**, or the box speaks in two voices. Bootstrap by itself only makes clips that are missing. Define `zbox` as in "Run content by hand" under [Operating](#operating), then:
   ```bash
   zbox zozobox.content bootstrap --force --force-evergreen-audio
   ```
   This is 190 clips, about $0.40. Add `--force-soundboard` only if the box still plays the spoken starter clips: it also makes the ones you rejected again.
4. **Approve the new phrases** in **Approvals** if spoken phrases wait for your approval. Until then the box plays the old ones. The ready-made stories, cards and weather lines change without approval. Stories and cards the box has already made keep the old voice.

To go back, revert the merge on GitHub. This works only until OpenAI's old voice shuts down on January 6, 2027. The old program ignores the Azure values and plays the new clips.

## Changing over to the OpenRouter drawings

This applies once, to a box that already runs with OpenAI's drawings. **Merging deploys the Pi, so add the OpenRouter key before the merge.** Without it the box makes no new content at all, the stories and the weather included.

1. **Before the merge, on the Pi**, add `OPENROUTER_API_KEY` to `~/.config/zozobox/env` (step 4). The old program ignores it. If the file sets `ZOZOBOX_IMAGE_MODEL`, remove that line: OpenAI's own model names don't work with OpenRouter. Keep `OPENAI_API_KEY` until you have done the next section.
2. **Merge**, and wait until `git-deploy status daily-panel` shows the new commit as `active`.
3. **Check the next letter card and coloring page** on the dashboard. The nightly job draws them once the current ones are used.

Drawings the box already has are kept. To go back, revert the merge on GitHub and restore any `ZOZOBOX_IMAGE_MODEL` line you removed. This works only until OpenAI shuts down `gpt-image-2` on February 10, 2027.

## Changing over to Cloudflare speech-to-text

This applies once, to a box whose mood answers still go to OpenAI. **Update the worker before the merge.** Merging deploys the Pi, and the new program needs the new worker: until it is updated, mood answers wait and the dashboard shows a configuration error. The old program works with either. On Cloudflare's free plan, answers also wait once the day's free allowance is used up.

1. **Update the worker** on the computer, from the branch, in `cloud/worker`: `npm install && npm run deploy`. It needs no migration and no new secret.
2. **Check it from the Pi.** This sends one of the box's own phrases and should print its words, as in `{"text": "..."}`:
   ```bash
   (set -a; . ~/.config/zozobox/env; curl -sS -H "Authorization: Bearer $ZOZOBOX_BOX_TOKEN" -H "Content-Type: audio/wav" \
     --data-binary @"$(ls ~/.local/share/zozobox/media/phrases/all_printed_today-*.wav | head -1)" "$ZOZOBOX_CLOUD_URL/api/transcribe")
   ```
   If it prints anything else, or no words, do not merge.
3. **Merge**, and wait until `git-deploy status daily-panel` shows the new commit as `active`.
4. **Do the mood check-in once** and look for the answer on the dashboard. If it is missing, go back as described below.
5. **Remove the OpenAI key**: delete the `OPENAI_API_KEY` line from `~/.config/zozobox/env`, and delete the key in OpenAI's console once you are sure you won't go back.

To go back, revert the merge on GitHub and put the key back. The new worker can stay. This works only until OpenAI shuts down its transcription models on February 26, 2027.

## Moving from the old standalone install

Earlier versions installed to `/opt/zozobox`, `/etc/zozobox` and `/var/lib/zozobox` with their own `zozobox-*` units and a `zozobox` system user. To move a box over:

1. `sudo systemctl disable --now zozobox-engine zozobox-dashboard zozobox-sync zozobox-nightly.timer zozobox-mood-reprocess.timer`, then `sudo rm /etc/systemd/system/zozobox-* && sudo systemctl daemon-reload`. `host-setup.sh` warns while they are still installed.
2. Do steps 2 to 4. Copy the old config and secrets: `sudo cat /etc/zozobox/box.toml > ~/.config/zozobox/box.toml` and the four values from `/etc/zozobox/secrets.env` into `~/.config/zozobox/env`.
3. Copy the data: `sudo cp -a /var/lib/zozobox/. ~/.local/share/zozobox/ && sudo chown -R bash102: ~/.local/share/zozobox`. Leave the old `[app]` paths out of `box.toml` (they default to the new data dir).
4. Do steps 6 and 7. Once the box works, remove `/opt/zozobox`, `/etc/zozobox`, `/var/lib/zozobox` and the `zozobox` user (`sudo userdel zozobox`). `host-setup.sh` has already rewritten `/etc/sudoers.d/zozobox-poweroff` for the service user.
