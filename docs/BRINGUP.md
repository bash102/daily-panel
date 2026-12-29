# Hardware bring-up checklist (M11)

This checklist is for the owner, at the real box, after [DEPLOY.md](DEPLOY.md) steps 1 to 8. Work through it in order and tick each box. Run every command as the pi-ops service user (the user that owns `~/apps/daily-panel`). Whenever a step changes `~/.config/zozobox/box.toml`, run `~/apps/daily-panel/.venv/bin/python -m zozobox.app --check-config`, leave the service stopped during bench tests, then run `sudo systemctl restart app-zozobox` when ready for integrated testing.

### Before stopping the service

- [ ] Use an adult tester and harmless sample audio. Keep the child away from both outputs until the enclosure, cord restraint and sound measurements pass. Never calibrate against a person's ear.
- [ ] Record the deployed revision with `git -C ~/apps/daily-panel rev-parse --short HEAD`. Note the original settings so you can restore them. Keep PINs, tokens and recordings out of the test log.
- [ ] Check `ZOZOBOX_NIGHTLY_AT` in `~/.config/zozobox/env`. On the updated supervisor, `off` pauses nightly runs and catch-up. **12:00 schedules noon.** Removing the override restores 02:30. A change takes effect on service restart. Bootstrap and mood jobs can still run.
- [ ] Before creating new content, open **Settings** and check the switches under **Parental controls**. A switch affects only what arrives after you save. Check automatically approved material already in the archive and withhold unsuitable items before use.

### Stop for bench tests

Stop the box before you use the bench tool, because the engine owns the pins and the audio devices. `app-zozobox` is one unit for the engine, the dashboard and sync, so they all stop; start it again when you are done (`sudo systemctl start app-zozobox`). A deploy while it is stopped would start it again, so hold deploys for the session:

```bash
git-deploy pause daily-panel --reason "bring-up bench tests"
sudo systemctl stop app-zozobox
bench() { (cd ~/.local/share/zozobox && LG_WD=$PWD ~/apps/daily-panel/.venv/bin/zozobox-bench "$@"); }
```

The `cd` and `LG_WD` matter: gpiozero's lgpio pin factory writes small notification files into its working directory, and they must not land in the clone (`~/apps/daily-panel`), where they would block deploys. Afterwards: `sudo systemctl start app-zozobox`, then `git-deploy resume daily-panel` and `git-deploy sync daily-panel`.

## 1. Wiring (SPEC 1, 1.1)

Parts: [BOM.md](BOM.md). Power the Pi off before you wire anything. "Pin" means the **physical header pin number** (1-40). "GPIO" means the BCM number the software uses (`[buttons].pins`).

### 1.0 Panel: cutting the button holes

[`docs/hardware/button_stencil_2x2.pdf`](hardware/button_stencil_2x2.pdf) is a 1:1 template for a **6 x 6 in plate** with four **uxcell 60 mm arcade buttons** in a 2 x 2 grid.

- Print it at **100% / Actual Size**, then check the two scale bars: 50 mm must measure exactly 5 cm, and the 2 in bar must measure 2 in.
- Line the 6 x 6 in square up with the plate edge.
- Each button gets a **1 in (25.4 mm) hole**, plus two **4 mm anti-rotation pin holes 37.5 mm apart**, center to center. The pins stop a slapped button from turning in the panel. The dashed 60 mm circle is the bezel, which covers the cut edge.
- The buttons are 3 in (76.2 mm) apart, center to center, and 1.5 in from each edge.
- Mark the colours on the stencil before cutting. Put red and yellow far enough apart that the 5 s parent chord (red + yellow) cannot happen by accident.

### 1.1 Buttons (switches)

Each arcade button (uxcell 60 mm, [BOM](BOM.md)) has a microswitch with three terminals: **COM**, **NO** (normally open) and **NC** (normally closed). Use **COM and NO**; leave NC empty. All tabs, switch and LED, take **4.8 mm (0.187") insulated female spades**.

| Button | NO goes to | COM goes to |
|---|---|---|
| Red | **GPIO 17 = pin 11** | GND |
| Green | **GPIO 21 = pin 40** | GND (pin 39 is next to it) |
| Blue | **GPIO 22 = pin 15** | GND |
| Yellow | **GPIO 20 = pin 38** | GND (pin 39 or 34) |

- GND pins: 6, 9, 14, 20, 25, 30, 34, 39 (9 and 14 are near red and blue; 34 and 39 are near green and yellow). The four COM wires can share one ground wire.
- GPIO 20/21 are the I2S/PCM pins; this box does not use I2S (audio is the 3.5 mm jack and USB), so they are free. Changing a pin means editing `[buttons].pins` in `~/.config/zozobox/box.toml` on the Pi, then `--check-config` and a restart.
- **No pull resistors are needed.** The software turns on the Pi's internal pull-ups (`Button(pin, pull_up=True)` in `zozobox/hw/pi.py`), so a released button reads high and a pressed one reads low. Debounce is in software (`debounce_s`, 20 ms).
- Never use GPIO 2/3 (pins 3/5, the I2C bus for the LED driver) or GPIO 14/15 (pins 8/10, UART).
- Twist each button's pair of wires, and keep them away from the amp's power leads.
- **Optional hardening** (not required by the software):
  - A **1 kΩ resistor in series** in each GPIO line, at the Pi end. It limits a static discharge from a toddler's hand and does not change how the button reads.
  - If you see phantom presses with wires longer than about 50 cm, add a **10 kΩ pull-up from each GPIO to 3.3 V**, which is stiffer than the internal ~50 kΩ.

### 1.2 Button LEDs through the PCA9685 (SPEC 1.1)

The LED terminals on each lamp holder are separate from the switch. They are polarised: if an LED stays dark, swap its two wires.

| From | To |
|---|---|
| PCA9685 **VCC** (logic) | Pi **3.3 V, pin 1**. **Never 5 V**: the board's I2C pull-ups go to VCC. |
| PCA9685 **GND** | Pi GND, e.g. pin 6 (common ground) |
| PCA9685 **SDA / SCL** | Pi **pin 3 (GPIO 2) / pin 5 (GPIO 3)** |
| PCA9685 **V+** and every LED **+** (anode) | **5 V**, Pi pin 2 or 4 |
| Each LED **−** (cathode) | the PCA9685 **PWM pin** of its channel: red **0**, green **1**, blue **2**, yellow **3** (`[leds].channels`) |
| PCA9685 **OE** (output enable, active-low) | **Leave unconnected.** The Adafruit #815 pulls it low, so the outputs are on; the software dims and turns the LEDs off over I2C and never uses OE. Only on a board without that pull-down: tie OE to GND. Never tie it high: that keeps every LED off and looks like a wiring fault. |

- Use the PWM pin of each channel's 3-pin column, not V+ or GND. That line has the board's **220 Ω series resistor**; check that yours has one.
- The outputs sink current in open-drain mode (`[leds] open_drain`). They tolerate 5.5 V, so the anodes must be on **5 V, never 12 V**.

#### PCA9685 I2C address (A0-A5 jumpers)

**Intended: all six address jumpers open, address `0x40`.** That is the board's default and the software's default, and nothing else on this Pi's I2C bus uses it.

The Adafruit #815 has six solder jumpers marked **A0-A5**. Each one you bridge adds to the base address `0x40`:

| Jumper | A0 | A1 | A2 | A3 | A4 | A5 |
|---|---|---|---|---|---|---|
| Adds | +1 | +2 | +4 | +8 | +16 | +32 |

For example, bridging A0 gives `0x41`, and A0 + A2 gives `0x45`. Don't pick `0x70`: the PCA9685 also answers on `0x70` as its "All Call" address. That is also why `i2cdetect` often shows **`70` next to `40`**, which is normal.

**If you change the address, change one config value:** `[leds] i2c_address` in **`~/.config/zozobox/box.toml` on the Pi** (the per-box config; the repo's `deploy/box.toml.example` is only the template, and editing it changes nothing on the box). Then:

```bash
nano ~/.config/zozobox/box.toml          # under [leds]:  i2c_address = 0x41  (hex is fine in TOML)
sudo i2cdetect -y 1                       # the new address must show up
~/apps/daily-panel/.venv/bin/python -m zozobox.app --check-config
sudo systemctl restart app-zozobox        # the engine and `bench leds` read the same value
```

If the address in `box.toml` doesn't match the jumpers, the engine logs `leds: init failed (ValueError: No I2C device at address: 0x..)` and keeps retrying every 30 s. The buttons and audio keep working.

### 1.3 LED current: include the forward voltage

`I = (5 V − Vf − V_out) / (R_button + 220 Ω)`

- **Vf** is the LED's forward voltage at the real current. A multimeter's diode test runs at about 1 mA and reads 0.1-0.2 V low. Blue and green are usually "out of range" on it, because they need about 3 V.
- **V_out** is the PCA9685 output's own drop, about 0.3 V.

The 12 V arcade buttons have a built-in resistor of about 460 Ω. At 12 V that gave red `(12 − 1.73)/458 ≈ 22 mA` and yellow `(12 − 1.81)/462 ≈ 22 mA`. At 5 V it leaves only 2.5-4 mA (dim). Even with no button resistor at all, the board's 220 Ω alone is more than a 15 mA target needs. So:

- **Bridge the button's built-in resistor (0 Ω) on all four LEDs**, and let the board's 220 Ω set the current. Estimates:

| LED | Vf at current (est.) | Current with 0 Ω + 220 Ω |
|---|---|---|
| Red | ~1.95 V | ~12 mA |
| Yellow | ~2.0 V | ~12 mA |
| Blue | ~3.0 V | ~7-8 mA |
| Green | ~3.0 V | ~7-8 mA |

- A bridged LED must **only** ever connect to a PCA9685 output with its 220 Ω. Wired straight to a supply rail, it has no current limit and burns out.
- If your board has **no** series resistors, keep a resistor in each button instead: about **150 Ω** for red and yellow, about **100 Ω** for blue and green (15-16 mA at 5 V).
- Even out the brightness in software (`[leds].trim`, step 2 "Balance"), not with resistors: red and yellow will be the brighter pair.
- **Measure, then record here.** With each LED held bright (`bench leds`), measure the voltage across its 220 Ω (current = V / 220) and across the LED (real Vf). Replace the estimates in the table with those values.

### 1.4 Checklist

- [ ] Panel cut from the stencil; buttons and the anti-rotation pins seated; colours as marked.
- [ ] **Buttons:** NO to GPIO red 17, green 21, blue 22, yellow 20 (pins 11, 40, 15, 38), COM to GND. No pull resistors.
- [ ] **PCA9685:** VCC to 3.3 V (pin 1), GND common, SDA pin 3, SCL pin 5, V+ to 5 V, OE left open.
- [ ] **LEDs:** anodes to 5 V, cathodes to PWM 0/1/2/3. Built-in button resistors bridged (or sized as in 1.3).
- [ ] **I2C check:** `sudo i2cdetect -y 1` shows `40` (and usually `70`, the All Call address). If not, check VCC, SDA/SCL, the A0-A5 jumpers (all open) and that I2C is enabled. Two wiring faults seen at bring-up: a wire one pin off (the board's pull-up showed on GPIO 4, pin 7, which reads high even with the Pi's pull-down applied: `pinctrl set 4 ip pd; pinctrl get 4`), and SDA and SCL swapped (the board then answers only when SDA is driven on GPIO 3).
- [ ] **USB:** the handset and the QL-800 are plugged in; the printer has its own power adapter.
- [ ] **Speaker:** the Pi's 3.5 mm jack goes to the external amp (its gain knob taped, step 5). The plug must be clean and strain-relieved (see the bring-up log).
- [ ] **Handset cord:** at most 30 cm, with strain relief.

## 2. LEDs and the invert check

- [ ] Run `bench leds --hold 4`. Each LED steps through off, dim, bright, gentle pulse, slow pulse and fast pulse in turn.
- [ ] **Invert check.** "off" must be fully dark, "dim" a faint glow and "bright" full brightness. If off is bright and bright is dark, set `[leds] invert = false`. If off still glows faintly, the outputs are not open-drain: check `open_drain = true` and the wiring (SPEC 1.1). **An LED that stays lit after the bench tool exits** (which sets every channel to 0) is not on a PWM pin, usually its cathode is on the column's GND pin. With the built-in resistor bridged nothing limits its current: power off and move it to the PWM pin. **An LED that is steadily on during `bench leds`** is on another channel: see the bring-up log of 2026-12-20 for finding it.
- [ ] **Flicker.** The pulse states show no visible flicker. Also check with a phone camera; if needed, raise `pwm_hz`, up to 1500.
- [ ] **Balance.** The four colours look equally bright when dim. If not, use `[leds].trim` (for example `{ blue = 0.7 }`), and `dim_level` if dim is too bright or too faint.

## 3. Buttons

- [ ] Run `bench buttons`. Each press prints the right colour and role.
- [ ] Mash one button fast: about one press per second is accepted (the lockout), and nothing repeats while you hold it.
- [ ] Hit two buttons at once: only the first is reported.
- [ ] Hold red and yellow for 5 s: `PARENT CHORD` is printed once.
- [ ] If a colour is wrong, fix `[buttons].pins`. If you want a different layout, change `[roles]`.

## 4. ALSA card discovery

- [ ] Run `aplay -l` and `arecord -l`. Note the short name in brackets for each card, for example `card 1: Phone [POP Phone]` gives `Phone`. Check that the handset shows up as both a playback and a capture device (SPEC 9.2).
- [ ] Run `amixer -c <card> scontrols` for each card. Note the playback control (`PCM`, `Speaker`, `Headphone`...) and the mic control (`Mic`, `Capture`...).
- [ ] Put the names into `~/.config/zozobox/box.toml`: `[audio.handset].card` and `.mixer_control`, `[audio.speaker]`, and `[audio.mic].card` and `.mixer_control`. Use `"none"` if a card has no control. Its ceiling then comes only from asound.conf.
- [ ] Put the same card names into `/etc/asound.conf`: `hw:CARD=...` and `card ...` in both blocks. For each output, check its channel count with `aplay -D hw:CARD=<card> --dump-hw-params /dev/zero`. If it only takes 1 channel, set `channels 1` in that dmix block.
- [ ] Test each PCM: `aplay -D zozobox_handset ~/.local/share/zozobox/chimes/beep.wav` and the same with `zozobox_speaker`. (The engine writes the chimes at its first start.)
- [ ] Set the softvol caps to 100%: `amixer -c <handset card> sset 'Zozobox Handset Cap' 100%` and `amixer -c <speaker card> sset 'Zozobox Speaker Cap' 100%`. The controls appear after the first play. Then run `sudo alsactl store`.
- [ ] Check the handset's pick-up button: `sudo evtest`. Note whether it shows up as a key. v1 ignores it (SPEC 9.2).

## 5. Volume ceiling calibration (hearing safety, SPEC 5)

You need a sound level meter, or a calibrated meter app, set to dBA and slow response. The target is **75 to 80 dBA at the earpiece**, held against the meter as it would be against an ear. Do the box speaker at the child's usual distance.

### Volume math

Read this before changing any number below. Every output goes through the same chain, and **gains in dB add up**:

```
asset (-16 LUFS, true peak <= -1.5 dBTP)
  -> softvol hard cap   max_dB in /etc/asound.conf        (fixed; the backstop)
  -> dmix               handset only
  -> hardware mixer     PCM on the card, set by the app   (max_fraction x dashboard volume)
  -> earpiece           | speaker: 3.5 mm jack -> external amp (its gain knob) -> speaker
```

`output level = asset level + softvol gain + mixer gain (+ amp gain on the speaker)`

**1. Softvol cap.** With its control at 100% (step 4), softvol attenuates by exactly `max_dB`. Measured at bring-up by playing a -30.1 dBFS 1 kHz tone through a softvol into a file: `max_dB -12` gave -12.0 dB and `max_dB -6` gave -6.0 dB. **`amixer` reads the controls back as -14.50 dB and -6.85 dB at 100%. That readback is wrong; trust `max_dB`.**

**2. The app's mixer setting.** `zozobox/audio/alsa.py` (`volume_percent`, `amixer_cmd`) sets

```
p = floor(volume x max_fraction x 100)          applied as: amixer -M -c <card> sset PCM <p>%
```

`volume` is that output's dashboard volume (handset or speaker), 0..1 (`[audio] default_volume` for both until the dashboard sets them). `max_fraction` is the ceiling, so the dashboard can only go below it.

**3. `-M` is a mapped scale, not raw percent.** For a control whose dB range is wider than 24 dB, alsa-utils (`volume_mapping.c`) turns `p` into a gain as follows, then rounds to the nearest hardware step:

```
gain_dB = 60 x log10( p x (1 - m) + m ) + max_dB_hw        m = 10^((min_dB_hw - max_dB_hw) / 60)
                                                            (m = 0 when the minimum is "mute")
inverse:  p = (10^((gain_dB - max_dB_hw) / 60) - m) / (1 - m)
```

`60 x log10` is the cube root of the amplitude, so equal percent steps sound roughly equal. (Controls with a range of 24 dB or less are linear in dB instead.) Plain `amixer sset PCM 90%` (no `-M`) is **raw** percent of the integer range. It is a different number for the same gain, so never copy a raw percent into `max_fraction`.

| Card (raspberryfly) | Control | Raw range | dB range | m |
|---|---|---|---|---|
| `Phone` (POP Phone handset) | `PCM` | 0..147 (0.19 dB/step) | -28.37 .. -0.94 dB | 10^(-27.43/60) = 0.349 |
| `Headphones` (3.5 mm jack) | `PCM` | -10239..400 (0.01 dB/step) | mute .. **+4.00 dB** | 0 |

Checked on the Pi (formula vs. `amixer` after `sset -M`; the handset differs only by its 0.19 dB step):

| `-M` % | Phone predicted | Phone actual | Headphones predicted | Headphones actual |
|---|---|---|---|---|
| 100 | -0.94 | -0.94 | +4.00 | +4.00 |
| 84 | -3.81 | -3.74 | -0.54 | -0.54 |
| 70 | -6.60 | -6.54 | -5.29 | -5.29 |
| 58 | -9.26 | -9.34 | -10.19 | -10.19 |
| 50 | -11.20 | -11.21 | -14.06 | -14.06 |
| 35 | -15.28 | -15.31 | -23.36 | -23.36 |

**Worked example: the handset at bring-up.** The owner chose the level by ear, playing a -16 LUFS speech clip at raw `PCM 90%`, which is -3.74 dB (raw 132 of 147). On the mapped scale that is `p = (10^((-3.74 + 0.94)/60) - 0.349) / 0.651 = (0.898 - 0.349) / 0.651 = 0.84`, so `max_fraction = 0.84`. Going forward: `0.84 x (1 - 0.349) + 0.349 = 0.896`, then `60 x log10(0.896) - 0.94 = -3.81 dB`, which rounds to the -3.74 dB step. With `default_volume = 1.0` (the owner wants the handset at its maximum), the total digital gain is `-12.0 + -3.74 = -15.7 dB`. A -16 LUFS asset reaches the earpiece DAC at about -31.7 LUFS, with peaks at or below `-1.5 - 15.7 = -17.2 dBFS`. At the template's old `default_volume = 0.7`, the handset would have played at `p = 58%` (-9.3 dB), 5.6 dB quieter.

**The speaker.** The jack's mixer can go **above** unity (+4 dB), and **the amp's gain knob comes after every cap**. At first, `max_fraction = 0.7` (`60 x log10(0.7) + 4.00 = -5.29 dB`) plus the `-6 dB` cap gave `-11.3 dB` into the amp. That was audible only with the amp knob at maximum, where the amp's gain also raised the noise. Better gain staging is to send the most signal the Pi can give without clipping and turn the amp down. So the cap is now `0 dB` and `max_fraction = 0.85`: `60 x log10(0.85) + 4.00 = -0.23 dB` (measured: -0.23 dB). That is 11 dB more, and a -1.5 dBTP asset peaks at -1.7 dBFS, so nothing clips. Going higher would clip: `max_fraction = 1.0` is +4 dB. **With the cap at 0 dB, the taped amp knob is the speaker's only loudness limit**: set it by ear for speech at the child's usual distance, tape it, and then do the dBA check. Turning the knob later undoes the calibration.

**Chimes.** The click (2 kHz, 40 ms, 8 ms decay) and the beep (880 Hz, 300 ms) peak at `PEAK_DBFS = -2 dBFS` (`zozobox/assets.py`), level with the speech peaks. At the earlier -10 dBFS (and a 25 ms click) they were too quiet on the speaker. The owner compared -6, -4 and -2 dBFS by ear and chose -2.

**Digital gain is not dBA.** The numbers above fix the signal level. How loud it is depends on the earpiece's sensitivity and the amp, and the only way to know that is the meter below. The by-ear choice is a starting point; the 75-80 dBA check is still required (SPEC 5).

- [ ] Use a real speech asset as the calibration clip, for example an evergreen story chunk: `ls ~/.local/share/zozobox/media/evergreen/story/*/chunk_0.wav | head -1`. Every asset is normalized to -16 LUFS, so speech is representative.
- [ ] Run `bench audio --volume 1.0 --file <that clip>`. This plays at the **maximum** dashboard volume, which is the worst case.
- [ ] Measure the earpiece. If it is louder than 80 dBA, first lower `max_dB` in the handset softvol block of `/etc/asound.conf` (the hard cap, in 3 dB steps), then fine-tune `[audio.handset].max_fraction`. Repeat until the peak is 80 dBA or less.
- [ ] Do the same for the speaker: `[audio.speaker].max_fraction` and the speaker `max_dB`.
- [ ] Check that a wrong card name means silence, not loud audio: temporarily misspell `mixer_control`, and `bench audio` should refuse to play on that output. Then restore it.
- [ ] At maximum dashboard volume, repeat with the click, beep, a loud message and simultaneous playback. Record the loudest reading for each output, meter setting, distance and amp position. Use a suitable earpiece coupler or get a qualified measurement if the meter cannot measure the handset reliably. Stop if either exceeds the project limit or the measurements are uncertain. Recheck after reboot and any amp or audio changes.
- [ ] Run `sudo alsactl store` once more. Write the final numbers into `box.toml` and keep a note of the meter readings.

## 6. Microphone threshold

- [ ] `bench audio --seconds 4`: say "happy" at a toddler's distance and volume. The output shows `silent=False` and the p90 level.
- [ ] Run it again and stay quiet: `silent=True`, and p90 is clearly below `speech_dbfs` (default -40 dBFS).
- [ ] If speech is reported silent, lower `[audio.mic].speech_dbfs` (for example to -45) or raise `capture_fraction`. If room noise counts as speech, raise it.
- [ ] Check that the box speaker is silent during the recording (no feedback) and comes back afterwards.

## 7. Printer (QL-800)

- [ ] **Turn Editor Lite off.** Hold the Editor Lite button until its green light goes out. Otherwise the printer appears as a USB disk.
- [ ] `lsusb | grep 04f9:209b` shows the printer, and `ls -l /dev/bus/usb/*/*` shows its node with group `lp` (from the udev rule). If it doesn't, run `sudo udevadm trigger` and replug the printer.
- [ ] Load DK-22205 (62 mm continuous) paper.
- [ ] `bench print all` prints a letter card, a weather card, the four-faces mood card and a coloring page, each cut. Check that each card is exactly 62 mm wide and crisp, with nothing cut off.
- [ ] Unplug the printer and run `bench print mood`: it prints `FAILED ... no USB device`, with no crash. Plug it back in.
- [ ] With the box running (`sudo systemctl start app-zozobox`), unplug the printer and press Print: you hear "printer sleepy". Plug it back in, wait about 1 minute (the retry), and press Print again: the card prints.
- [ ] Do a dashboard reprint while the engine prints. The cards come out one after the other, not garbled (the shared lock).

## 8. Engine end-to-end

- [ ] `sudo systemctl start app-zozobox`, then `journalctl -u app-zozobox -g "engine ready"`. The output should say `leds=ok, buttons=ok, audio=ok, printer=ok, mood_classifier=ok`. Anything `failed` is named, with its reason.
- [ ] Refresh **Home → Box processes** twice a minute apart. Confirm engine and sync are running with stable restart counts and the expected nightly schedule. Check **Sync** for a fresh successful pass. A green `/healthz` only proves the web app responds. Investigate missing reports, retries or growing counts in `journalctl -u app-zozobox --since "10 minutes ago"`.
- [ ] Every accepted press clicks on the box speaker.
- [ ] Print goes through the rotation letter → weather → mood → coloring, and each prints once. A fifth press replays the audio with no card. The Print LED pulses gently until all four have printed.
- [ ] **Mood:** answer "happy", and you hear "You feel happy!" and get the happy face. The box stops listening about a second after you do. Stay silent, and you get four faces after about 5 s; press Print while it listens, and you get them right away. Unplug the network and answer: you get four faces, and within the hour the supervisor's mood reprocess job labels the take (`journalctl -u app-zozobox -g '^mood:'`).
- [ ] Story plays. Pressing again skips a chunk. Once the story is heard, the Story LED goes dim.
- [ ] Soundboard plays a different clip each press.

## 9. Phone line and red button: the testing cycle

The PIN code is deleted only after the owner has ticked everything here. Do it outside quiet hours, after the rollout in [DEPLOY.md](DEPLOY.md#changing-over-to-the-caller-list).

You need **two phones** and nine short calls. The phone line must already be updated for parental controls ([DEPLOY.md](DEPLOY.md#updating-the-phone-line-for-parental-controls)).
- **Phone A** belongs to the person chosen to hear the child's messages (Grandma-La). She has to be reachable twice.
- **Phone B** is any phone that is **not** on the caller list yet, for example a parent's.

Sync runs every 30 s, so give the box a minute after each call.

**Prepare**
- [ ] Set the **Review delay** in Settings to 1 minute, and note the old value: ____
- [ ] Press red until every message of other callers has played: the red light is dim.

**Turned away**
- [ ] Call 1, phone B: you hear "This line is only for family and friends. Contact the child's caretakers for access.", and the call ends without a PIN prompt or a beep.
- [ ] Call 2, phone B with the number hidden (in the US, dial `*67` first): you hear the same sentence.
- [ ] Open **Settings → Phone line → Recent unknown callers**: it shows phone B's number and "Hidden number", with the times of these calls.

**Listed callers**

Every message in this part should last about 10 seconds, or the red button checks can't fail. Say the words given, then count slowly from one to ten.

- [ ] Add phone B to the list as `Test phone`, leave Grandma-La chosen to hear the messages, and save: phone B is gone from the unknown callers.
- [ ] Run `zbox zozobox.content bootstrap` (DEPLOY.md, "Run content by hand"): "A message from Test phone!" is in **Approvals**, or already approved if spoken phrases don't wait for approval.
- [ ] Approve it, if it is waiting: it leaves **Approvals**.
- [ ] Call 3, phone B: the line says "Hi Test phone!" and asks for a message, without a PIN or a menu.
- [ ] Say "Wrong message", count to ten and press `#`: the line offers to listen, send or delete.
- [ ] Press 1: you hear it, and the choice again. Press 3: it says that the message is deleted, and offers a new one.
- [ ] Press 1, say "First message", count to ten, press `#` and then 2: the line thanks you.
- [ ] Wait a minute and look at the red button: it pulses gently.
- [ ] Call 4, phone B: say "Second message", count to ten and hang up. After a minute, open **Recordings**. Under **Messages for <name>** there is one message from Test phone, and playing it there gives "Second message". (**History** also lists the one it replaced.)
- [ ] Call 5, phone A: the line says "Hi Grandma-La! Welcome." and offers the menu, without a PIN.
- [ ] Press 2, say "Grandma-La's message", count to ten, press `#` and then 2: after a minute it is on **Recordings** too.

**Red button**

Grandma-La's message is now the newest and Test phone's the next one, whoever else has left messages. Do these in order.

- [ ] When the message reaches the box, one bell rings on the box speaker and red pulses.
- [ ] Press red: you hear "A message from Grandma-La!" and her message, and then nothing more, no beep.
- [ ] Press red: you hear "A message from Test phone!" and "Second message".
- [ ] When it has ended, look at the red button: it is dim.
- [ ] Press red again after each message ends, until Grandma-La's comes round: every other listed caller's message plays once, and "First message" never does.
- [ ] While hers plays, at about "five", hold red for two seconds: it stops, and nothing else starts.
- [ ] Press red: Grandma-La's message plays again from its beginning. (Test phone's would mean that the hold didn't start the round over.)
- [ ] While it plays, at about "three", tap red: it skips to Test phone's message.
- [ ] Let that end. Then press red and keep it down for two seconds: a message starts, and plays on to its end.

**A message from the child**
- [ ] On **Recordings**, press **Record a message for Grandma-La**: the box says "Let's send a message to Grandma-La! Talk after the beep."
- [ ] Press red before the beep: it stops, without a beep or a recording.
- [ ] Start a story, and press **Record a message for Grandma-La** while it plays: the page says that it is waiting for the box.
- [ ] Let the story end: the box says the invite, beeps, and the red button pulses fast.
- [ ] Say something and press red: the fast pulse stops.
- [ ] Reload **Recordings**: the child's message is there, with its review countdown.
- [ ] Wait for the review delay and up to 5 minutes more: phone A gets the text "New message from <name>! ...".
- [ ] Look at phone B: it got no text.
- [ ] Call 6, phone A, and press 1: she hears the message.

**Red held for 3 seconds**

- [ ] Hold red until the box says the invite, then let go. It beeps and records. Press red to stop: it says that it saved the message, or that it replaced the last one if there was one.
- [ ] Right after that, hold red again: the invite plays again. Record, and stop it by holding red for 5 seconds: it says that the new message replaced the last one, and no other recording starts.
- [ ] Record again and press yellow while it records: it says the same, then plays a sound.
- [ ] Hold red, and press red again during the invite: it says "Okay, no message right now!"
- [ ] With a new message waiting, hold red: the message stops and the invite plays. Afterwards red still pulses for the new message.

**Nothing is recorded by surprise**

The second half restarts only this box. Don't pull the plug: other apps run on this Pi (step 13).

- [ ] Set quiet hours to start 2 minutes from now, and wait: the lights go off.
- [ ] Press **Record a message for Grandma-La**: the box stays silent.
- [ ] Hold red for 5 seconds, twice: each time it says that the box is sleeping. No invite plays and nothing is recorded.
- [ ] Reload **Recordings**: it says that the request was dropped because of quiet hours.
- [ ] Set the real quiet hours back: the lights come on again.
- [ ] Start a story, and press **Record a message for Grandma-La** while it plays: the page says that it is waiting.
- [ ] Before the story ends, run `sudo systemctl kill -s SIGKILL app-zozobox` on the Pi. This ends the box's programs as suddenly as a power cut: the story stops at once.
- [ ] Wait two minutes: no invite plays and nothing is recorded.
- [ ] Reload **Recordings**: it says that the box couldn't start the recording you asked for.

**A held message and the daily limit**
- [ ] Set Test phone's **Their messages** to **Wait for my OK** and save. Press red until every message has played: the red light is dim.
- [ ] Call 7, phone B: say "Held message", press `#` and then 2: the line says "Thank you! Your message is saved. Goodbye!"
- [ ] After a minute, the red light is still dim and **Approvals** shows the message.
- [ ] Approve it: the red button pulses. Press red: you hear "Held message".
- [ ] Set Test phone's **Messages per day** to 1, save, and wait a minute.
- [ ] Call 8, phone B: you hear "You've already left your messages for today. Please call again tomorrow!", and the call ends without a beep.
- [ ] Set Test phone's two fields back to **Play right away** and no limit, and save.

**Removed caller**
- [ ] Clear Test phone's name and number and save: the list no longer has them.
- [ ] Press red, letting each message end, until Grandma-La's has played twice: Test phone's never plays.
- [ ] Only if nobody else has a message: press red to start Grandma-La's, and tap red while it plays: it stops, and doesn't start again.
- [ ] Call 9, phone B: you hear the same sentence as in call 1.
- [ ] After a minute, open **Recent unknown callers**: phone B's number is back.

**Finish**
- [ ] Set the review delay back to the old value: Settings shows it.
- [ ] Owner: everything above is ticked, so the PIN code can go. Signed off on: ____

### 9.1 Replacement and withdrawal under interrupted sync

Start each recording with **Record a message** on the dashboard. Coordinate with the SMS recipient. Use distinct, harmless adult test phrases. Allow a full review window plus two five-minute Worker cycles outside quiet hours for each negative check. Note the previous published phrase so you can recognise it.

- [ ] With sync working, record A and wait for upload. While it is still pending, replace it with B and withhold B before the next sync. Refresh **Recordings** until the cloud confirms withdrawal. Check that neither A nor B generates a text or plays on the line.
- [ ] Repeat with the Pi's internet disconnected before recording A. Wait through a sync attempt, replace A with B and withhold B. Use the local dashboard if available, or restore connectivity and withhold B promptly during review. Confirm A stays archived and neither reply publishes. Repeat once without withholding B and verify exactly one text and playback of B.
- [ ] While the Pi is offline but the dashboard remains reachable, check **Withholding pending**. Restore connectivity well before review ends. Refresh until **Cloud confirmed withholding** appears. If sync is unavailable the Worker can still publish a previously uploaded reply. Confirmation cannot recall an earlier text or playback.

## 10. Sync

- [ ] `journalctl -u app-zozobox -g '^sync:' -f` shows no errors (sync only logs warnings and errors). The dashboard shows the sync status as online.
- [ ] Prints, the child's recordings and mood takes appear in the R2 bucket under `prints/`, `recordings/child_user/` and `mood/`.
- [ ] Pull the network for 10 minutes, use the box, then reconnect. The outbox drains, and nothing is lost.
- [ ] Before testing poweroff, arrange downtime for the other apps on this Pi. Have an administrator run `sudo visudo -cf /etc/sudoers.d/zozobox-poweroff` and verify the rule names the service user and only the intended poweroff command.
- [ ] Hold red and yellow for 5 s while online. You hear two beeps, the LEDs blink, and the Pi powers off cleanly. Offline (or with sync not running for more than 5 minutes, for example while the cloud values in the env file are placeholders), you hear one beep.

## 11. Approvals

- [ ] Right after bootstrap, approve all the fixed phrases and the evergreen items on the dashboard. While spoken phrases wait for approval, the box plays only clicks and beeps until you approve them.
- [ ] While stories, letter cards and coloring pages wait for approval, review the night's ones every morning. Anything not approved is not served. Weather cards don't wait unless you switch that on (they still pass the safety review).
- [ ] Check the dashboard's safety-flag and spend panels once a week. The cap is $30/month.

## 12. Quiet hours

- [ ] On the dashboard, set quiet hours to start 2 minutes from now.
- [ ] When they start, all LEDs go off. A press plays "Shh, the box is sleeping" once, and further short presses within 5 minutes are silent. Nothing prints, and Story is blocked.
- [ ] A message from the child recorded just before quiet hours does not publish during them: its review window pauses.
- [ ] Set the real quiet hours back.

## 13. Toddler slap test

- [ ] Slap all four buttons with a flat hand, repeatedly, for 30 s. The box never crashes or locks up, and plays at most about one thing per second, without stacking sounds.
- [ ] Slap during each experience: during a print (the card still prints, or the next press replays), during a recording a parent asked for (it is saved and the slapped button starts), and during the mood question.
- [ ] Yank the handset cord gently and knock the box: nothing comes loose, and the cord holds.
- [ ] Knock the box while speech plays on the speaker: no crackle or hiss bursts from the 3.5 mm plug. It needs strain relief (a cable tie, or a right-angle plug); an oxidized or loose contact makes hiss and hum.
- [ ] Reboot cleanly on the shared Pi. Reserve sudden power-loss tests for an isolated spare image with recoverable test data. Confirm startup, retained prints and messages, and recovery of any pending transfers.
- [ ] Afterwards, `journalctl -u app-zozobox -g '^engine:.*(Traceback|ERROR)'` shows nothing unexpected. Note anything odd in docs/PLAN.md.

## 13.1 Overnight and 48–72 hour trial

- [ ] Restore the intended nightly time, time zone, quiet hours, review delay and calibrated volume. Confirm the Pi clock is synchronized with `timedatectl`. Restart the service after env changes. Check the schedule on Home. Enabling nightly can trigger catch-up immediately.
- [ ] Serve a story and a print item, leave another item unused and let the scheduled job run. In the morning check `journalctl -u app-zozobox --since yesterday -g 'nightly|MemoryError|oom|exited'`, pending approvals, spend and the unused item's carry-over. Approve and actually play and print the new items. Verify the printer also handles a dashboard reprint.
- [ ] After nightly generation and mood processing, record `systemctl show app-zozobox -p MemoryPeak -p MemoryCurrent -p NRestarts`. Compare the peak with the 450M limit and the 25% headroom target in DEPLOY step 1. Investigate restarts or memory failures before handoff.
- [ ] Over 48–72 hours include a clean reboot, an offline period, two quiet-hour transitions and repeated use. Verify fresh sync, no duplicate notifications or prints, preserved history and stable restart counts after each recovery. Log the revision, dates, readings and failures.

When everything here is ticked, set M11 to done in [PLAN.md](PLAN.md). Remember to resume deploys if you paused them (`git-deploy resume daily-panel`).

## 14. Sound design: revisit later

Step 5 must pass before use. Recheck the measurements after any audio change. Revisit the remaining sound preferences after a few weeks of use.

- [ ] **dBA check, both outputs** (step 5), with a meter. The handset (`max_fraction 0.84`) and the speaker (taped amp knob) were set by ear; at most 80 dBA is still required.
- [ ] **Speaker noise.** If hiss is noticeable in a quiet room at night, fit a USB DAC (cleaner and louder than the Pi jack, so the amp knob can come down); for hum, a 3.5 mm ground-loop isolator. Then redo the speaker settings in "Volume math".
- [ ] **Chimes.** The click is only "audible" at -3.2 dBFS peak. Try a brighter click (about 3 kHz), a two-tone tick, or a slightly longer one, and watch whether the child notices their presses. Check the beep is friendly, not startling.
- [ ] **Speaker vs. handset balance.** The dashboard has a volume for each output. If one is too loud next to the other, lower its volume there; change `max_fraction` only to move a ceiling.
- [ ] **Speech loudness.** Every asset is -16 LUFS. Check that stories, letters, callers' messages and the soundboard feel equally loud on both outputs, and that no clip is harsh at the top of the jack's range.
- [ ] **Mic.** Re-check the threshold with the child's real voice at their usual distance (step 6). Keep `Auto Gain Control` off unless quiet takes keep getting lost.
- [ ] **Handset pick-up button.** It produced no events in the bring-up test. Decide whether a hook switch (SPEC) is worth adding.

## 15. Private message page: a check from a real phone

Do this after [DEPLOY.md, "Updating the phone line for private links"](DEPLOY.md#updating-the-phone-line-for-private-links), outside quiet hours. You need the dashboard and a phone with WhatsApp, iPhone or Android, ideally the kind the relative uses. A list must already be saved (DEPLOY.md, "Phone line"): with no list yet, saving a test caller alone would stop everyone else from calling.

Start only when **Recordings** shows no message from the child in review or waiting to be published, and none waits in **Approvals**: the test would replace it.

Step 2 also withholds, for good, everything the child recorded for the person who hears the messages now. It stays in the archive, but they can't play it again after step 14. If they should keep it, leave the choice as it is in step 2 and skip steps 11 to 14.

The test caller has no number, so no text is sent while they hear the child's messages. A message from the child that is published during this check is texted to nobody.

**Create and share the link**
1. [ ] In **Settings → Phone line**, note who hears the child's messages: ____. Under **Parental controls**, note the **Review delay**: ____, set it to 1 minute and press **Save settings**.
2. [ ] Add a caller `Nana` with no number, choose Nana to hear the child's messages, and press **Save phone line**. Nana's row shows **Private link: None**.
3. [ ] Press **Create link** for Nana. A card **Private link for Nana** shows an address ending in `/messages/#` and a long code, with **Copy** and, on most phones, **Share link**.
4. [ ] Share it, or copy it, into a WhatsApp chat with the test phone. Wait a minute.

**Send a message**
5. [ ] On the phone, tap the link in the chat. It opens in the phone's browser or in WhatsApp's own. If it says "This link isn't working. If you just got it, wait a few minutes and press Try again. Otherwise, ask for a new one.", the box hasn't synced yet: wait, then press **Try again**. You see "Hello, Nana!" and a line asking you to press **Record** and talk to the child. **Italiano** switches the language; switch back with **English**.
6. [ ] Press **Record** and allow the microphone. A timer counts toward 2:00, and a bar moves while you talk. If the bar stays empty, the phone isn't hearing you. Say a short sentence and press **Stop**.
7. [ ] If the page says the microphone is blocked or the browser can't record, copy the link from the chat, open it in Safari (iPhone) or Chrome (Android), and go on there. Which one worked: ____
8. [ ] A box says "Not sent yet!", and the big button says **Send to** and the child's name. Play **Your message**: you hear your whole sentence, and it lasts about as long as the clock showed. If the box says the phone didn't save all of it, note the phone and its iOS or Android version: ____ What the phone measured is in Cloudflare's log for the worker, for up to 7 days: search for `message_page`. Press **Send**: you see "Sent! It's on its way to" the child's box, and "If you send another one, it replaces this one."
9. [ ] Wait a minute. The red button pulses gently. Press it: you hear your sentence, after "A message from Nana!" once that name is voiced. If Nana is set to **Wait for my OK**, approve it in **Approvals** first.
10. [ ] Send a full message too. Press **Record**, keep talking until it stops by itself at 2:00, and press **Send**. You see "Sent!" again. Then listen as in step 9: you hear this message to its end, and not the first one. If it doesn't send, the recording stays on the page: note what the page says: ____ Then run `npx wrangler tail` in `cloud/worker`, press **Send** again and note the error: ____ If only the long message fails, the suspect is the Cloudflare free plan's CPU limit for each request.

**Hear the child's message**
11. [ ] On **Recordings**, press **Record a message for Nana**. The box beeps, after inviting the child to talk once that sentence is voiced. Say a test sentence into the handset. Press red to stop. If the child's messages wait for your OK, approve it.
12. [ ] Wait about seven minutes, then reload the page on the phone. Under the child's latest message there is the date and a player. Play it: you hear the test sentence.
13. [ ] Do this even if step 12 failed. On **Recordings**, play the child's message at the top. If it is your test sentence, press **Withhold** and confirm, then reload the page until **History** shows **Cloud confirmed withholding** next to it. If the test message still waits in **Approvals**, reject it there instead. If nothing was recorded, withhold nothing. Go on only when one of these is done: the person you noted must never be able to hear the test message.

**An ordinary caller**
14. [ ] In **Settings → Phone line**, choose the noted person to hear the child's messages again and press **Save phone line**. Wait a minute and reload the page on the phone: the child's message is gone, and **Record** is still there.

**Turn the link off**
15. [ ] In **Settings → Phone line**, press **Turn off link** in Nana's row and confirm. The dashboard says "The link is off." Wait a minute.
16. [ ] Reload the page on the phone: it says "This link isn't working. If you just got it, wait a few minutes and press Try again. Otherwise, ask for a new one."

**Finish**
17. [ ] Under **Parental controls**, set the review delay back and press **Save settings**. In **Settings → Phone line**, clear Nana's name, press **Save phone line** and confirm. Nana is gone from the list.

## Bring-up log: raspberryfly, 2026-11-28

What was found and changed on the real Pi. Owner-side values that are not in the repo (they live in `~/.config/zozobox/box.toml` and `/etc/asound.conf`) are listed so a rebuild can restore them.

- **Pi:** Raspberry Pi 3 Model B Plus Rev 1.3, 905 MB RAM plus 905 MB zram swap (zstd, priority 100). Debian 13 (trixie), kernel 6.18.50+rpt-rpi-v8, America/New_York, NTP synced. Shared with dsdigest, emporia-data and babyburn. Hence `memory_max = "450M"` and `ZOZOBOX_JOB_MEMORY_MB` 256 (PR #1); resize from MemoryPeak after a nightly run.
- **SSH:** `ssh pi` (the Tailscale name) timed out; `ssh bash102@raspberryfly.local` worked. In December 2026 `ssh pi` worked again.
- **host-setup.sh:** installed 180 packages (ffmpeg pulls most of them, +682 MB). As dependencies, it also upgraded `libexpat1` and `zlib1g`. I2C was already on (`dtparam=i2c_arm=on`, `/dev/i2c-1`), so no reboot was needed. `i2cdetect` lives in `/usr/sbin` (use `sudo i2cdetect -y 1`). The bus was empty because the PCA9685 was not wired yet.
- **USB:** QL-800 `04f9:209b`, POP Phone `2d1d:000f`, TP-Link Archer T3U Wi-Fi. There is no separate speaker DAC: the speaker is the Pi's 3.5 mm jack (`Headphones`) into an externally powered amp.
- **Speaker without dmix:** dmix on `hw:CARD=Headphones` hangs on the first write (stock `dmix:CARD=Headphones` too, with any period/buffer size, `slowptr` or `hw_ptr_alignment`), while `hw` and `plughw` play fine. The card has 8 firmware-mixed subdevices, and three overlapping `aplay`s through softvol -> hw all completed. `deploy/asound.conf` now has no speaker dmix.
- **Handset:** card `Phone`, playback 2 ch at 44.1/48 kHz S16_LE/S24_3LE, capture 2 ch at 48 kHz S16_LE. Controls: `PCM`, `Mic`, `Auto Gain Control` (off). At raw `PCM 30%` with the -12 dB cap it was inaudible at 10 cm; it became audible at about raw 45%. **The owner picked raw 90% (-3.74 dB) as the level**, which is `max_fraction = 0.84` plus `default_volume = 1.0` (see "Volume math"). **SPL check pending.**
- **Mic:** `Mic` capture at 147/147 (-0.94 dB), AGC off. Normal speech into the handset gave a mean of -30.5 dBFS and a peak of -5.7 dBFS (no clipping), with a noise floor of about -72 dBFS. That is about 40 dB of SNR, well clear of the default `speech_dbfs = -40`.
- **Speaker:** the jack -> externally powered amp. Software was raised to the maximum without clipping (cap `max_dB 0.0`, `max_fraction = 0.85`, -0.23 dB; see "Volume math"), and the amp knob was set by ear for speech and taped. Speech is loud enough at a knob position with acceptable hiss. The chimes were too quiet at -10 dBFS and now peak at -2 dBFS (owner's pick of -6/-4/-2). **Hiss:** most of it came from an oxidized 3.5 mm plug/jack contact (a poor ground). Reseating the plug a few times cut it a lot. Use contact cleaner and keep the plug strain-relieved (step 13). If hiss comes back, a USB DAC (the Pi jack is a noisy output) or a 3.5 mm ground-loop isolator (for hum) are the fixes. Tell them apart by unplugging the cable at the amp input, then at the Pi end.
- **Pick-up button:** it appears as `Native Union POP Phone` on `event2` (`kbd`), but **no events were seen** during an 8 s press test. v1 ignores it.
- **Deploy:** `git-deploy install daily-panel` took 2 min 26 s, with MemoryPeak about 106 MiB at idle. The GitHub webhook returned 200 on a push to `main` and redeployed in 11 s. Its 403s are expected: GitHub's `ping` and pushes to other branches (including the branch deletion after a merge) fail pi-ops' trigger rule, which accepts only a signed push to `refs/heads/main`. `[audio] default_volume` was ignored, because the store's built-in 0.7 won (fixed in PR #4). Note that **saving the dashboard Settings page stores every field**, the volume included.
- **Cloud:** the account had no workers.dev subdomain, and wrangler's OAuth token cannot create one: the API returns `Authentication error`, so it has to be made in the dashboard. Worker: `https://zozobox.bz-xb732zz.workers.dev`. `BOX_TOKEN` was generated on the Pi and piped into `wrangler secret put`, so it was never displayed. `PARENT_NUMBER` now takes two parents, comma-separated.
- **Twilio:** the first calls rang, or gave a busy tone, and **never reached the worker** (no `/twilio/*` in `wrangler tail`), because the number's voice webhook had not been saved. After **Configure → Voice → A call comes in: Webhook, `…/twilio/voice`, HTTP POST → Save configuration** (look for the green banner), the full flow worked: voice → pin → menu → recorded → recording-status → R2, and the Pi had the 4 s message `live` about 30 s after hang-up. Debug tip: run `npx wrangler tail zozobox --format pretty` while calling. No `/twilio/voice` line means the problem is on Twilio's side.
- **Voice (later replaced by Azure's Tiana, chosen on 2026-12-23):** the first bootstrap (exit 0, 905 s, $0.38, box MemoryPeak 336 MiB under the 450M cap) used coral with "a little slowly ... calm", which sounded slow and flat, with praise falling where it should lift; "Night night" was also mispronounced. Auditions went on the dashboard's Approvals page as pending takes (approve one per phrase; the newest approved take wins): 10 voices (coral, nova, marin, alloy, ash, ballad, cedar, sage, shimmer, verse), then three preschool-teacher styles for marin and ash. **Chosen: marin, mostly "sing-song" with a little "extra-expressive"**. The sleeping line has its own soft lullaby style and is spelled "Night-night!". "Grandma-La" beat "Grandmala". To re-record after a voice change, see docs/DEPLOY.md, "Changing over to the Azure voice". The intent was to pause nightly generation during auditions. The recorded setting `ZOZOBOX_NIGHTLY_AT=12:00` schedules noon. Use `off` with the updated supervisor to pause it.
- **Pending:** handset and speaker dBA calibration, PCA9685, LEDs and buttons (not wired yet), printer, and the rest of this checklist.

## Bring-up log: raspberryfly, 2026-12-19 and 2026-12-20 (LEDs and buttons)

- **I2C:** `i2cdetect` was empty at first. Two wiring faults, found one after the other: the PCA9685's wires were one pin off (its pull-up showed on GPIO 4, pin 7), and after moving them SDA and SCL were swapped. To find the swap, the bus was bit-banged by hand with `pinctrl` (`lgpio` refused to claim GPIO 2/3 while they were in I2C mode): the board acknowledged `0x40` and `0x70` only with SDA on GPIO 3. After swapping the wires, `i2cdetect -y 1` shows `40` and `70`.
- **Green LED lit with the board off:** its cathode was not on a PWM pin. Moved to the PWM pin of its column.
- **LED channels:** the cathodes are on channels **6-9**, not 0-3. They were found by blinking a group of channels, each a different number of times (channel 6 once, 7 twice, ...), and counting the blinks on each button. In `box.toml`: `channels = { red = 9, green = 6, blue = 8, yellow = 7 }`.
- **Invert, flicker:** `bench leds --hold 2`: order red, green, blue, yellow; off fully dark (so `invert = true` with open-drain is right); no visible flicker at 1000 Hz.
- **Dim level:** the default `dim_level = 0.06` is invisible on these buttons: with gamma 2.2 it is 8/4096 duty (0.2%). Now `dim_level = 0.25` (194/4096, 4.7%).
- **Balance:** by eye at dim, with all four held at dim by `bench` (no arguments) so that a BRIGHT button does not skew the comparison, over five rounds: `trim = { red = 0.85, green = 0.5, blue = 2.0, yellow = 1.6 }` (dim duty: green 42, red 135, yellow 545, blue 891 of 4096). Green is much brighter than the rest at equal duty, blue much dimmer. A trim above 1 does not raise "bright" past full, and green's 0.5 caps its "bright" at about 22% duty, so the colours are balanced at dim, not at bright. Blue's light gathers at the rim of the cap (where the LED sits under the dome); a diffuser under the dome would spread it, trim cannot.
- **Buttons:** pressed red, green, blue, yellow; each arrived on the right pin (17, 21, 22, 20). Each press showed 4-8 pressed/released pairs within the same second on the raw input (bounce), which the 20 ms software debounce absorbs. Still to do: the lockout, two-at-once and parent-chord checks (step 3).
- **LEDs dead after every cold boot:** `leds: init failed (RuntimeError: Blinka found installed platform dependencies with unsupported versions ...)`. Blinka accepts Debian's `python3-libgpiod` (which reports 2.2.0) only if a `dpkg-query` finishes within 3 s, and caches a failure for the life of the process. On boot it did not, so the LEDs stayed off until a service restart. The fix is to require `gpiod>=2.2.2,<3` in the `pi` extra (PR #15). Until that is deployed, run `sudo systemctl restart app-zozobox` after a power-on.
- **Handset:** plugged in after boot, the engine's `amixer -c Phone` volume and mic commands failed at start-up. Keep it plugged in at power-on.
- **Still to do:** measured Vf and current for the 1.3 table (multimeter), the remaining step 3 checks, and soundboard clips: the engine logs `soundboard: no playable clips` until they are approved.
