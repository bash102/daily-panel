"""The child's world: the caregivers, friends, comfort things and places parents entered.

`world_block` puts them into the Claude prompts. `image_subject` keeps the names
of people and comfort things out of what is sent to the image model.
"""

from __future__ import annotations

import re
import unicodedata

from ..store.settings import Settings

SOFT_TOY = "a soft toy"
GROWN_UP = "a friendly grown-up"
CHILD = "a friendly child"


def world_block(settings: Settings) -> str:
    """The section for the system prompts; "" when every list is empty."""
    lists = (
        ("Caregivers", settings.caregivers),
        ("Friends (other children)", settings.friends),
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


def _name_forms(name: str) -> str:
    """A regex for `name` (a key) as typed or with more capitals, never fewer:
    "priya" also matches "Priya" and "PRIYA", but "Bear" does not match "bear"."""

    def char(c: str) -> str:
        if c == " ":
            return r"\s+"
        if c == "'":
            return "['\u2019]"
        return "(?:" + "|".join(re.escape(form) for form in dict.fromkeys((c, c.upper()))) + ")"

    return "".join(map(char, name))


def _friend_names(friend: str) -> list[str]:
    """The whole name and, if it has 2 or more letters, its first word. Each word is
    spelled like "Mckenzie", so that `_name_forms` also matches "McKenzie"."""
    words = [w.capitalize() for w in _key(friend).split()]
    whole, first = " ".join(words), words[0]
    return [whole, first] if sum(map(str.isalpha, first)) >= 2 else [whole]


def _name_pattern(names: list[str]) -> re.Pattern[str]:
    """Any form of `names` (keys) as a whole word, with an article or possessive
    before it and a possessive 's after it."""
    alternatives = "|".join(map(_name_forms, sorted(names, key=len, reverse=True)))
    # Not \b: names can start or end with punctuation. "_" counts as punctuation.
    # The article is lazy so that a name such as "The Bun" is matched whole.
    return re.compile(
        r"(?<![^\W_])(?:(?i:a|an|the|his|her|their|my)\s+)??"
        rf"(?P<name>{alternatives})(?P<s>['\u2019][sS])?(?![^\W_])"
    )


def _is_everyday_word(name: str, what: str) -> bool:
    """A lowercase name found in its own description ("blanket", "a soft blue
    blanket") is an ordinary word, not a private name."""
    return name.islower() and any(
        _key(m["name"]) == name for m in _name_pattern([name]).finditer(what))


def image_subject(subject: str, comfort_thing: str, settings: Settings) -> str:
    """`subject` with no saved caregiver, friend or comfort-thing name (see `_name_forms`
    and `_friend_names`) in it, apart from comfort things named with an everyday word
    (see `_is_everyday_word`).

    If `comfort_thing` is a saved one, its description replaces the whole subject.
    The result can be empty if a saved name is itself general wording ("soft toy").
    """
    things = {_key(t.name): t.what or SOFT_TOY for t in settings.comfort_things}
    private_things = {_key(t.name) for t in settings.comfort_things
                      if not _is_everyday_word(_key(t.name), t.what)}
    names = [*private_things, *map(_key, settings.caregivers)]
    friends = [n for f in settings.friends for n in _friend_names(f)]
    wanted = _key(comfort_thing).casefold()
    if not names and not friends:
        return next((w for key, w in things.items() if key.casefold() == wanted), subject)
    pattern = _name_pattern(names + friends)

    def replace_names(text: str, descriptions: dict[str, str]) -> str:
        def replacement(m: re.Match[str]) -> str:
            found = _key(m["name"])
            # A name typed exactly like this wins over another name's capitalized form.
            name = found if found in names else next(
                (n for n in names if re.fullmatch(_name_forms(n), found)), None)
            if name in private_things:
                return descriptions.get(name, SOFT_TOY)
            return (GROWN_UP if name else CHILD) + (m["s"] or "").lower()

        return pattern.sub(replacement, unicodedata.normalize("NFC", text))

    # Names inside descriptions get general wording, so descriptions never nest.
    descriptions = {key: replace_names(what, {}) for key, what in things.items()}
    chosen = next((d for key, d in descriptions.items() if key.casefold() == wanted), subject)
    text = replace_names(chosen, descriptions)
    # A replacement can still complete or contain a name: cut those out. Every pass
    # removes at least one character, so this ends.
    while pattern.search(text):
        text = " ".join(pattern.sub(" ", text).split())
    return text
