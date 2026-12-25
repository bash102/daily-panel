# Bill of materials

Parts for one button box. Links are examples, not endorsements; any part with the same spec works. Design decisions behind these are in [SPEC.md](../SPEC.md) §1; wiring is in [BRINGUP.md](BRINGUP.md) step 1.

## Computer and I/O

| Part | Qty | Spec / notes |
|---|---|---|
| Raspberry Pi 3 Model B+ | 1 | 1 GB RAM. Runs alongside other pi-ops apps (DEPLOY.md, "Memory"). |
| Pi case with GPIO access | 1 | **Tried and rejected: the Flirc aluminum case for Pi 2B/3B/3B+.** It is a good passive heatsink (the shell touches the CPU through a thermal pad), but GPIO is reached only through a slot in the bottom, and **a 40-pin ribbon cable does not fit** (tested at bring-up, 2026-12). The replacement case is installed and the ribbon fits; its name and link still need to be added here. Any case must let a 40-pin ribbon (about 52 mm wide, plus its IDC connector, about 9 mm tall) or the jumper wires reach the header. Alternative: the box is the enclosure, so a bare Pi on standoffs with a stick-on heatsink also works. |
| GPIO breakout + 40-pin ribbon | 1 set | **Quluxe "RPi GPIO Breakout Expansion Board + Ribbon Cable, T-type"**, 2 sets, Amazon ASIN [B08D3S6FGH](https://www.amazon.com/dp/B08D3S6FGH). Brings the 40 header pins out of the case to a board inside the box. **Needs a case that a 40-pin ribbon fits through: the Flirc case does not** (see the case row). It is a **breakout, not an I/O expander**: it adds no pins, and none are needed (the buttons use 4 GPIOs, the LEDs go through the PCA9685). Its pins are male, labelled with BCM numbers: connect with female Dupont jumpers (below). A 40-pin **screw-terminal** breakout is a sturdier alternative for a slapped box. |
| microSD card | 1 | 16 GB or more, A1/A2 class. |
| Power supply | 1 | **5.1 V, 3-4 A** for the Pi and the LED driver (SPEC §1). The printer has its own adapter. |
| *(Optional)* USB Wi-Fi adapter | 1 | E.g. Amazon ASIN [B07P6N2TZH](https://www.amazon.com/dp/B07P6N2TZH). For an older Pi whose onboard Wi-Fi drops out. `raspberryfly` uses a **TP-Link Archer T3U (RTL8812BU)** as `wlan1`, preferred over the onboard `wlan0`, which stays as a backup; the kernel (Debian 13, 6.18) drives it without extra packages. Check that the chipset has a Linux driver before buying another model. |

## Buttons and LEDs

| Part | Qty | Spec / notes |
|---|---|---|
| Illuminated arcade button, 60 mm | 4 | **uxcell 60 mm dome with LED**, Amazon ASIN [B07XYV5NNP](https://www.amazon.com/dp/B07XYV5NNP); red, green, blue, yellow. Microswitch (COM / NO / NC) plus a **12 V** LED lamp holder; **all tabs are 4.8 mm (0.187")**. The panel is cut with [`hardware/button_stencil_2x2.pdf`](hardware/button_stencil_2x2.pdf). The 12 V LED's built-in ~460 Ω resistor is **bridged** for 5 V (BRINGUP 1.3). |
| PCA9685 16-channel PWM driver | 1 | **Adafruit #815** or a compatible clone, e.g. Amazon ASIN [B07BRS249H](https://www.amazon.com/dp/B07BRS249H) (the one in this box). Check a clone for the **220 Ω on each PWM output** (this one has them) and, if the LEDs never light while `i2cdetect` shows `40`, tie **OE to GND** (BRINGUP 1.2). Address `0x40` with A0-A5 open. Not an I/O expander: it only drives the LEDs; the buttons go straight to GPIO. |
| Female spade (quick-disconnect) terminals, **fully insulated, 4.8 mm (0.187")** | 16 + spares | E.g. Amazon ASIN [B0B4RTG4CK](https://www.amazon.com/dp/B0B4RTG4CK). 4 per button: COM, NO, LED +, LED −; every tab on these buttons is 4.8 mm. Nylon-sleeved, for **22-18 AWG** (red), so a terminal touching the aluminum case or another tab cannot short. |
| Dupont jumper wires, female-female, 20 cm | 1 kit | **Elegoo EL-CP-004**, Amazon ASIN [B01EV70C78](https://www.amazon.com/dp/B01EV70C78): 120 wires, 40 each of F-F, M-F and M-M; the box uses the **F-F** ones. From the breakout's male pins. Cut one end off and crimp or solder a spade terminal onto it, or use female-to-bare-wire jumpers. About 15 wires: from the breakout, 4 button signals + 1 shared button ground, PCA9685 VCC, GND, SDA, SCL and V+ (5 V), and 1 shared 5 V run to the LED anodes; plus 4 LED cathode wires from the PCA9685's PWM pins. Mixed colours make them easy to trace. Dupont plugs can work loose when the box is slapped: dab hot glue on each one once everything works. |
| Hook-up wire | 1 roll | 22 AWG stranded, two colours (for example red = 5 V, black = GND), for runs between the buttons. |
| *(Optional)* Resistors for hardening | 4 + 4 | **1 kΩ** in series with each button GPIO (static protection); **10 kΩ** pull-ups to 3.3 V only if long wires give phantom presses (BRINGUP 1.1). |
| Heat-shrink tubing, cable ties | 1 kit | Over the resistor bridges and soldered joints; strain relief for every wire bundle, the 3.5 mm plug and the handset cord. |

## Audio

| Part | Qty | Spec / notes |
|---|---|---|
| Native Union POP Phone (USB-C) | 1 | Amazon ASIN [B0FK5BQ9YK](https://www.amazon.com/dp/B0FK5BQ9YK). Handset: earpiece and mic in one USB audio device (card `Phone`). Cord shortened or held to **30 cm max**. |
| USB-C (female) to USB-A (male) adapter | 1 | For the POP Phone. |
| Amplifier, externally powered | 1 | Fed from the Pi's 3.5 mm jack (card `Headphones`). Its gain knob is **set once and taped** (it is after every software cap; BRINGUP "Volume math"). |
| Speaker | 1 | Amazon ASIN [B0D45JF1JR](https://www.amazon.com/dp/B0D45JF1JR) (the one in this box). Box speaker for chimes and speech. |
| 3.5 mm stereo cable | 1 | Pi jack to amp input. Keep the contacts clean (an oxidized plug caused hiss at bring-up) and strain-relieve it. A right-angle plug resists being knocked loose. |
| *(Optional)* 3.5 mm ground-loop isolator | 1 | Only if hum returns. |
| *(Optional)* USB audio DAC | 1 | Only if the Pi jack's hiss is too much (cleaner and louder; BRINGUP step 14). |

## Printer

| Part | Qty | Spec / notes |
|---|---|---|
| Brother QL-800 | 1 | USB, with its own power adapter. **Editor Lite off** (BRINGUP). |
| DK-2205 continuous 62 mm paper | 1+ rolls | Continuous, not die-cut stickers (SPEC §1). |

## Enclosure

| Part | Qty | Spec / notes |
|---|---|---|
| Button plate, 6 x 6 in | 1 | Cut from the stencil (1 in holes, 4 mm anti-rotation pin holes). |
| Wall-mounted box | 1 | Printer behind a ~5 mm finger-proof slot, a parent-access lid, ventilation (SPEC §1). |
| Standoffs, M2.5 | 4+ | For the breakout, the PCA9685 and (optionally) a bare Pi. Keep boards off any metal case or panel. |

## Tools

| Tool | Used for |
|---|---|
| **Crimper for insulated terminals** (dedicated, e.g. Amazon ASIN [B0GFDXJS3R](https://www.amazon.com/dp/B0GFDXJS3R); a ratcheting one gives the most even crimps) | Spade (quick-disconnect) terminals. Use the die colour that matches the terminal's sleeve: red = 22-18 AWG. Give each crimp a firm tug test. (Crimping your own Dupont pins needs a separate Dupont crimper; ready-made jumpers avoid it.) |
| **Wire strippers**, 20-24 AWG (e.g. **Klein Tools 11057**, 20-30 AWG stranded, Amazon ASIN [B000XEUPMQ](https://www.amazon.com/dp/B000XEUPMQ)) | Stripping hook-up wire and the cut ends of Dupont jumpers (about 6 mm for spades). |
| **Hot air gun** (e.g. **WEP 858-V** rework station, adjustable temperature, Amazon ASIN [B0BWJPTBNZ](https://www.amazon.com/dp/B0BWJPTBNZ)) | Shrinking heat-shrink over the bridged LED resistors and soldered joints. Start at a low setting and raise it only until the tubing shrinks. Keep it off the plastic buttons, the case and the boards. |
| **Hot glue gun** | Securing Dupont plugs on the breakout, strain relief for wire bundles, the 3.5 mm plug and the handset cord. Not on the Pi's CPU or heatsink or anything else that gets hot. Hot glue peels off cleanly if a wire has to move. |
| Soldering iron + solder | Bridging each button's built-in LED resistor (BRINGUP 1.3), and the optional series resistors. |
| Multimeter | Diode/Vf checks, continuity, the 220 Ω and LED voltages at "bright" (BRINGUP 1.3), checking 3.3 V vs 5 V before power-on. |

