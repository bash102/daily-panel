"""Bundled chimes, generated deterministically (no binary files in the repo).

    python -m zozobox.assets DIR      # writes click.wav, beep.wav and bell.wav in DIR

The app calls `ensure_chimes(<data_dir>/chimes)` at startup, so a fresh box
always has them. The same code always produces the same bytes (stdlib only,
no randomness), and a file is rewritten only when its bytes differ.

- click: a short 2 kHz tick (40 ms, 8 ms decay) played on every accepted press.
- beep: an 880 Hz tone (300 ms) before the caller reply records.
- bell: one soft bell strike (1.8 s) when a caller's new message arrives.

All are 48 kHz 16-bit mono like every other asset, with a peak of PEAK_DBFS
(-2 dBFS; the click's attack overlaps its decay, so it peaks at -3.2): just
under the speech assets' -1.5 dBTP, so they sit at the same level on the box
speaker's ceiling. They play on the speaker only (Output.SPEAKER). Chosen by ear at bring-up (docs/BRINGUP.md);
at the earlier -10 dBFS and 25 ms they were too quiet on the Pi jack + amp.
"""

from __future__ import annotations

import io
import logging
import math
import struct
import sys
import wave
from pathlib import Path

log = logging.getLogger(__name__)

RATE = 48000
CLICK = "click.wav"
BEEP = "beep.wav"
BELL = "bell.wav"
PEAK_DBFS = -2.0
_AMP = 10 ** (PEAK_DBFS / 20)


def _wav(samples: list[float]) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(
            struct.pack("<h", max(-32767, min(32767, round(s * 32767)))) for s in samples))
    return buf.getvalue()


def click_wav() -> bytes:
    n = int(0.040 * RATE)
    out = []
    for i in range(n):
        t = i / RATE
        attack = min(1.0, i / (0.001 * RATE))  # 1 ms ramp: no pop
        env = attack * math.exp(-t / 0.008)
        out.append(_AMP * env * math.sin(2 * math.pi * 2000 * t))
    return _wav(out)


def beep_wav() -> bytes:
    n = int(0.30 * RATE)
    fade = int(0.015 * RATE)
    out = []
    for i in range(n):
        env = min(1.0, i / fade, (n - 1 - i) / fade)
        t = i / RATE
        out.append(_AMP * env * math.sin(2 * math.pi * 880 * t))
    return _wav(out)


def bell_wav() -> bytes:
    n = int(1.8 * RATE)
    fade = int(0.05 * RATE)
    # (pitch ratio, loudness, decay in s): a real bell's overtones aren't multiples
    # of its pitch, and the high ones die first.
    partials = ((1.0, 0.55, 0.60), (2.0, 0.22, 0.40), (2.76, 0.15, 0.22), (5.40, 0.08, 0.08))
    out = []
    for i in range(n):
        t = i / RATE
        env = min(1.0, i / (0.003 * RATE), (n - 1 - i) / fade)
        out.append(_AMP * env * sum(
            a * math.exp(-t / d) * math.sin(2 * math.pi * 784 * r * t) for r, a, d in partials))
    return _wav(out)


CHIMES = {CLICK: click_wav, BEEP: beep_wav, BELL: bell_wav}


def ensure_chimes(directory: str | Path) -> dict[str, Path]:
    """Write the chimes into `directory` when missing or different."""
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    for name, make in CHIMES.items():
        p = d / name
        data = make()
        try:
            same = p.read_bytes() == data
        except OSError:
            same = False
        if not same:
            tmp = p.with_name(p.name + ".tmp")
            try:
                tmp.write_bytes(data)
                tmp.replace(p)
            except OSError as e:
                log.error("chimes: cannot write %s: %s", p, e)
                continue  # the others still sound
        out[name] = p
    return out


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0].startswith("-"):
        print("usage: python -m zozobox.assets DIR", file=sys.stderr)
        return 2
    for p in ensure_chimes(args[0]).values():
        print(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
