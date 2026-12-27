"""Small collaborator protocols the engine needs from later milestones, with
simple real implementations and Fake twins for tests.

- `PhraseBook`: fixed TTS phrases by name (M6 generates and caches them).
- `MoodClassifier`: speech -> mood label (M7 implements the cloud version).
- `Soundboard`: the bundled clip pack.

Phrase names the engine uses are listed in `PHRASES` (see docs/ENGINE.md);
the ones naming a caller have keys from `zozobox.phone_line`.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Protocol, Sequence

log = logging.getLogger(__name__)

AUDIO_EXTS: tuple[str, ...] = (".wav", ".opus", ".ogg", ".mp3", ".flac")

RECOGNIZED_MOODS: tuple[str, ...] = ("happy", "mad", "sad", "neutral")
CLASSIFIER_LABELS: tuple[str, ...] = RECOGNIZED_MOODS + ("unknown",)

# Alternate wordings for lines the child hears often: phrase -> how many wordings in all.
# The extra ones are named <phrase>_2, <phrase>_3...; the engine asks for the base
# name and plays one of the available wordings at random (phrase_variants).
PHRASE_VARIANT_COUNTS: dict[str, int] = {
    "all_printed_today": 3,
    "sleepy": 3,
    "here_is_your_card": 3,
    "no_story_yet": 2,
    "printer_sleepy": 2,
    "ask_mood": 2,
}


def phrase_variants(name: str) -> tuple[str, ...]:
    """`name` and its alternate wordings, e.g. sleepy, sleepy_2, sleepy_3."""
    return (name, *(f"{name}_{i}" for i in range(2, PHRASE_VARIANT_COUNTS.get(name, 1) + 1)))


def phrase_base(name: str) -> str:
    """The phrase a wording belongs to: sleepy_2 -> sleepy."""
    base, _, n = name.rpartition("_")
    return base if n.isdigit() and base in PHRASE_VARIANT_COUNTS else name


# Every fixed phrase name the engine may ask for, plus the alternate wordings.
# Missing ones are skipped.
_BASE_PHRASES: tuple[str, ...] = (
    "sleepy",
    "printer_sleepy",
    "no_story_yet",
    "print_not_ready",
    "ask_mood",
    "ask_mood_again",
    "you_feel_happy",
    "you_feel_mad",
    "you_feel_sad",
    "you_feel_neutral",
    "all_printed_today",
    "here_is_your_card",
    "praise_great_job",
    "praise_well_done",
    "praise_you_did_it",
    "message_saved",
    "message_replaced",
    "message_silent",
    "message_failed",
    "message_busy",
    "message_cancelled",
    "no_one_to_send_to",
    "animal_cow",
    "animal_duck",
    "animal_sheep",
    "animal_puppy",
    "animal_kitty",
    "animal_pig",
    "animal_horse",
    "animal_owl",
    "animal_frog",
    "animal_lion",
)
PHRASES: tuple[str, ...] = tuple(v for p in _BASE_PHRASES for v in phrase_variants(p))


# --------------------------------------------------------------- phrases ----


class PhraseBook(Protocol):
    def path_for(self, name: str) -> Path | None: ...


class DirPhraseBook:
    """Phrases as files named `<name>.<ext>` in one directory."""

    def __init__(self, directory: str | Path, exts: Sequence[str] = AUDIO_EXTS):
        self.directory = Path(directory)
        self.exts = tuple(exts)

    def path_for(self, name: str) -> Path | None:
        for ext in self.exts:
            p = self.directory / f"{name}{ext}"
            try:
                if p.is_file():
                    return p
            except OSError as e:
                log.warning("phrase folder %s: %s", self.directory, e)
                return None
        return None


class StorePhraseBook:
    """Phrases from the content cache (kind='phrase', meta['key']=name,
    media['audio']), falling back to another PhraseBook (e.g. bundled files)."""

    def __init__(self, store, fallback: PhraseBook | None = None):
        self.store = store
        self.fallback = fallback

    def path_for(self, name: str) -> Path | None:
        try:
            item = self.store.content.phrase(name)
            if item is not None and "audio" in item.media:
                p = self.store.media_path(item.media["audio"])
                if p.is_file():
                    return p
        except Exception:
            log.exception("phrase lookup failed for %s", name)
        return self.fallback.path_for(name) if self.fallback is not None else None


class FakePhraseBook:
    """Creates a tiny placeholder file per phrase under `directory`.
    Names in `missing` (or not in `names`, when given) return None; a phrase
    listed there covers its alternate wordings too (sleepy covers sleepy_2)."""

    def __init__(self, directory: str | Path, *, names: Iterable[str] | None = None,
                 missing: Iterable[str] = ()):
        self.directory = Path(directory)
        self.names = set(names) if names is not None else None
        self.missing = set(missing)
        self.asked: list[str] = []

    def path_for(self, name: str) -> Path | None:
        self.asked.append(name)
        base = phrase_base(name)
        if name in self.missing or base in self.missing or (
                self.names is not None and name not in self.names):
            return None
        p = self.directory / f"{name}.wav"
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"RIFF")
        return p


# ------------------------------------------------------------------ mood ----


@dataclass(frozen=True)
class MoodResult:
    """label: one of CLASSIFIER_LABELS. offline=True: no answer could be had
    now (no network, API error, timeout); the engine treats the answer as
    unrecognized and leaves the audio for M7 to recognize later."""

    label: str = "unknown"
    transcript: str = ""
    offline: bool = False


class MoodClassifier(Protocol):
    def classify(self, path: Path) -> MoodResult: ...  # blocking; may raise


class FakeMoodClassifier:
    """Returns scripted results in order (then `default`). An Exception in the
    script is raised instead. `gate`, when given, blocks classify() until set."""

    def __init__(self, results: Iterable[MoodResult | Exception] = (), *,
                 default: MoodResult = MoodResult("unknown"),
                 gate: threading.Event | None = None):
        self.results = list(results)
        self.default = default
        self.gate = gate
        self.calls: list[Path] = []

    def classify(self, path: Path) -> MoodResult:
        self.calls.append(Path(path))
        if self.gate is not None:
            self.gate.wait(10)
        r = self.results.pop(0) if self.results else self.default
        if isinstance(r, Exception):
            raise r
        return r


# ------------------------------------------------------------ soundboard ----


class Soundboard(Protocol):
    def clips(self) -> list[Path]: ...


class DirSoundboard:
    """Every audio file under a directory (recursively), sorted."""

    def __init__(self, directory: str | Path, exts: Sequence[str] = AUDIO_EXTS):
        self.directory = Path(directory)
        self.exts = tuple(exts)

    def clips(self) -> list[Path]:
        try:
            return sorted(
                p for p in self.directory.rglob("*")
                if p.is_file() and p.suffix.lower() in self.exts and not p.name.startswith(".")
            )
        except OSError:
            log.exception("soundboard: cannot list %s", self.directory)
            return []


class StoreSoundboard:
    """The soundboard the engine process uses: the TTS starter clips from the
    content store that are servable (approved, or auto when the kind isn't held),
    plus every audio file the owner imported into `directory` (no approval:
    the parent chose them). The legacy `starter/` subdirectory is ignored, so
    ungated TTS clips from an older bootstrap are never played."""

    IGNORED_SUBDIRS = ("starter",)

    def __init__(self, store, directory: str | Path | None = None):
        self.store = store
        self.dir = DirSoundboard(directory) if directory is not None else None

    def clips(self) -> list[Path]:
        out: list[Path] = []
        try:
            seen: set[str] = set()
            for it in self.store.content.list("soundboard", include_withheld=False,
                                              include_superseded=False, limit=1000):
                key = it.meta.get("key") or it.id
                if not it.servable or key in seen or "audio" not in it.media:
                    continue
                p = self.store.media_path(it.media["audio"])
                if p.is_file():
                    seen.add(key)  # newest servable take per clip
                    out.append(p)
        except Exception:
            log.exception("soundboard: store lookup failed")
        if self.dir is not None:
            for p in self.dir.clips():
                try:
                    first = p.relative_to(self.dir.directory).parts[0]
                except ValueError:
                    first = ""
                if first not in self.IGNORED_SUBDIRS:
                    out.append(p)
        return sorted(out)


def animal_phrase(clip: Path) -> str | None:
    """The phrase that names the animal after a clip named after one
    (cow.wav -> animal_cow). Starter clips (cow-<id>.wav) already say it."""
    name = f"animal_{clip.stem}"
    return name if name in PHRASES else None


def clip_name(clip: Path) -> str:
    """A clip's name without the id that starter clips end in."""
    return re.sub(r"-[0-9a-f]{8}$", "", clip.stem)


class FakeSoundboard:
    def __init__(self, clips: Iterable[str | Path] = ()):
        self._clips = [Path(c) for c in clips]

    def clips(self) -> list[Path]:
        return list(self._clips)
