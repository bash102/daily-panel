"""The child's world: the caregivers, comfort things and places parents entered.

`world_block` puts them into the Claude prompts. `image_subject` keeps the names
of people and comfort things out of what is sent to the image model.
"""

from __future__ import annotations

import re
import unicodedata

from ..store.settings import Settings

SOFT_TOY = "a soft toy"
GROWN_UP = "a friendly grown-up"


def world_block(settings: Settings) -> str:
    """The section for the system prompts; "" when every list is empty."""
    lists = (
        ("Caregivers", settings.caregivers),
        ("Comfort things",
         [f"{t.name}: {t.what}" if t.what else t.name for t in settings.comfort_things]),
        ("Places", settings.places),
    )
    sections = ["\n".join([f"{title}:", *(f"- {e}" for e in entries)])
                for title, entries in lists if entries]
    return "\n".join([f"{settings.child_name}'s world", *sections]) if sections else ""


def _key(name: str) -> str:
    """One spelling per name: composed accents, single spaces, straight apostrophes."""
    return " ".join(unicodedata.normalize("NFC", name).split()).replace("\u2019", "'")


def _name_pattern(names: list[str]) -> re.Pattern[str]:
    """Any of `names` (keys) as a whole word, with an article or possessive before
    it and a possessive 's after it. Only the article ignores case."""
    longest_first = sorted(names, key=len, reverse=True)
    alternatives = "|".join(
        r"\s+".join(re.escape(word) for word in name.split()).replace("'", "['\u2019]")
        for name in longest_first
    )
    # Not \b: names can start or end with punctuation. "_" counts as punctuation.
    # The article is lazy so that a name such as "The Bun" is matched whole.
    return re.compile(
        r"(?<![^\W_])(?:(?i:a|an|the|his|her|their|my)\s+)??"
        rf"(?P<name>{alternatives})(?P<s>['\u2019]s)?(?![^\W_])"
    )


def image_subject(subject: str, comfort_thing: str, settings: Settings) -> str:
    """`subject` with no saved caregiver or comfort-thing name left in it.

    If `comfort_thing` is a saved one, its description replaces the whole subject.
    The result can be empty if a saved name is itself general wording ("soft toy").
    """
    things = {_key(t.name): t.what or SOFT_TOY for t in settings.comfort_things}
    names = [*things, *map(_key, settings.caregivers)]
    if not names:
        return subject
    pattern = _name_pattern(names)

    def replace_names(text: str, descriptions: dict[str, str]) -> str:
        def replacement(m: re.Match[str]) -> str:
            key = _key(m["name"])
            if key in things:
                return descriptions.get(key, SOFT_TOY)
            return GROWN_UP + (m["s"] or "")

        return pattern.sub(replacement, unicodedata.normalize("NFC", text))

    # Names inside descriptions get general wording, so descriptions never nest.
    descriptions = {key: replace_names(what, {}) for key, what in things.items()}
    wanted = _key(comfort_thing).casefold()
    chosen = next((d for key, d in descriptions.items() if key.casefold() == wanted), subject)
    text = replace_names(chosen, descriptions)
    # A replacement can still complete or contain a name: cut those out. Every pass
    # removes at least one character, so this ends.
    while pattern.search(text):
        text = " ".join(pattern.sub(" ", text).split())
    return text
