# Bill of materials

Parts for one Zozo's button box. **Have** = already bought or in use on `raspberryfly`. Links are examples, not endorsements; any part with the same spec works. Design decisions behind these are in [SPEC.md](../SPEC.md) §1; wiring is in [BRINGUP.md](BRINGUP.md) step 1.

## Computer and I/O

| Part | Qty | Spec / notes | Status |
|---|---|---|---|
| Raspberry Pi 3 Model B+ | 1 | 1 GB RAM. Runs alongside other pi-ops apps (DEPLOY.md, "Memory"). | Have |
| Flirc aluminum case for Pi 2B/3B/3B+ | 1 | Passive heatsink case (the shell touches the CPU through the supplied thermal pad). GPIO is reached only through a **slot in the bottom**; measure it before relying on a ribbon cable (needs about 52 mm for a 40-pin ribbon). Optional: the box is the enclosure, so a bare Pi on standoffs with a stick-on heatsink also works. | Have |
| GPIO breakout + 40-pin ribbon | 1 set | **Quluxe "RPi GPIO Breakout Expansion Board + Ribbon Cable, T-type"**, 2 sets, Amazon ASIN [B08D3S6FGH](https://www.amazon.com/dp/B08D3S6FGH). Brings the 40 header pins out of the case to a board inside the box. It is a **breakout, not an I/O expander**: it adds no pins, and none are needed (the buttons use 4 GPIOs, the LEDs go through the PCA9685). Its pins are male, labelled with BCM numbers: connect with female Dupont jumpers (below). A 40-pin **screw-terminal** breakout is a sturdier alternative for a slapped box. | Have |
| microSD card | 1 | 16 GB or more, A1/A2 class. | Have |
| Power supply | 1 | **5.1 V, 3-4 A** for the Pi and the LED driver (SPEC §1). The printer has its own adapter. | Have |

## Buttons and LEDs

| Part | Qty | Spec / notes | Status |
|---|---|---|---|
| Illuminated arcade button, 60 mm | 4 | **uxcell 60 mm dome**, red, green, blue, yellow. Microswitch (COM / NO / NC) plus a 12 V LED lamp holder. The panel is cut with [`hardware/button_stencil_2x2.pdf`](hardware/button_stencil_2x2.pdf). The 12 V LED's built-in ~460 Ω resistor is **bridged** (BRINGUP 1.3). | Have |
| PCA9685 16-channel PWM driver | 1 | **Adafruit #815**, address `0x40` (A0-A5 open), OE left open, 220 Ω on each output (BRINGUP 1.2). | Have |
| Female spade (quick-disconnect) terminals, **fully insulated** | 16 + spares | 4 per button: COM, NO, LED +, LED −. **Measure each tab's width first**: microswitch tabs are usually **4.8 mm (0.187")**; LED holder tabs are 4.8 mm or **2.8 mm (0.110")**. Buy a fully insulated (nylon sleeve) assortment in both sizes for **22-18 AWG** (red). Insulated, so a terminal touching the aluminum case or another tab cannot short. | To buy |
| Dupont jumper wires, female-female, 20 cm | 1 pack (40) | From the breakout's male pins. Cut one end off and crimp or solder a spade terminal onto it, or use female-to-bare-wire jumpers. About 15 wires: from the breakout, 4 button signals + 1 shared button ground, PCA9685 VCC, GND, SDA, SCL and V+ (5 V), and 1 shared 5 V run to the LED anodes; plus 4 LED cathode wires from the PCA9685's PWM pins. Mixed colours make them easy to trace. Dupont plugs can work loose when the box is slapped: dab hot glue on each one once everything works. | To buy |
| Hook-up wire | 1 roll | 22 AWG stranded, two colours (for example red = 5 V, black = GND), for runs between the buttons. | To buy |
| Resistors (optional hardening) | 4 + 4 | **1 kΩ** in series with each button GPIO (static protection); **10 kΩ** pull-ups to 3.3 V only if long wires give phantom presses (BRINGUP 1.1). | Optional |
| Heat-shrink tubing, cable ties | 1 kit | Over the resistor bridges and soldered joints; strain relief for every wire bundle, the 3.5 mm plug and the handset cord. | To buy |

## Audio

| Part | Qty | Spec / notes | Status |
|---|---|---|---|
| Native Union POP Phone (USB-C) | 1 | Handset: earpiece and mic in one USB audio device (card `Phone`). Cord shortened or held to **30 cm max**. | Have |
| USB-C (female) to USB-A (male) adapter | 1 | For the POP Phone. | Have |
| Amplifier, externally powered | 1 | Fed from the Pi's 3.5 mm jack (card `Headphones`). Its gain knob is **set once and taped** (it is after every software cap; BRINGUP "Volume math"). | Have |
| Speaker | 1 | Box speaker for chimes and speech. | Have |
| 3.5 mm stereo cable | 1 | Pi jack to amp input. Keep the contacts clean (an oxidized plug caused hiss at bring-up) and strain-relieve it. A right-angle plug resists being knocked loose. | Have |
| 3.5 mm ground-loop isolator | 1 | Only if hum returns. | Optional |
| USB audio DAC | 1 | Only if the Pi jack's hiss is too much (cleaner and louder; BRINGUP step 14). | Optional |

## Printer

| Part | Qty | Spec / notes | Status |
|---|---|---|---|
| Brother QL-800 | 1 | USB, with its own power adapter. **Editor Lite off** (BRINGUP). | Have |
| DK-2205 continuous 62 mm paper | 1+ rolls | Continuous, not die-cut stickers (SPEC §1). | Have |

## Enclosure

| Part | Qty | Spec / notes | Status |
|---|---|---|---|
| Button plate, 6 x 6 in | 1 | Cut from the stencil (1 in holes, 4 mm anti-rotation pin holes). | To make |
| Wall-mounted box | 1 | Printer behind a ~5 mm finger-proof slot, a parent-access lid, ventilation (SPEC §1). | To make |
| Standoffs, M2.5 | 4+ | For the breakout, the PCA9685 and (optionally) a bare Pi. Keep boards off the aluminum case and any metal. | To buy |

## Tools

| Tool | Used for |
|---|---|
| **Ratcheting crimper for insulated terminals** | Spade (quick-disconnect) terminals. Use the die colour that matches the terminal's sleeve: red = 22-18 AWG. Give each crimp a firm tug test. (Crimping your own Dupont pins needs a separate Dupont crimper; ready-made jumpers avoid it.) |
| **Wire strippers**, 20-24 AWG | Stripping hook-up wire and the cut ends of Dupont jumpers (about 6 mm for spades). |
| **Hot air gun** | Shrinking heat-shrink over the bridged LED resistors and soldered joints. Keep it off the plastic buttons, the case and the boards. |
| **Hot glue gun** | Securing Dupont plugs on the breakout, strain relief for wire bundles, the 3.5 mm plug and the handset cord. Not on the Pi's CPU side of the Flirc case or anything that gets hot. Hot glue peels off cleanly if a wire has to move. |
| Soldering iron + solder | Bridging each button's built-in LED resistor (BRINGUP 1.3), and the optional series resistors. |
| Multimeter | Diode/Vf checks, continuity, the 220 Ω and LED voltages at "bright" (BRINGUP 1.3), checking 3.3 V vs 5 V before power-on. |

