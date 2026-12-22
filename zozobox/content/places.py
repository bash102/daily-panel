"""Ideas for the `places` list, asked for from the dashboard (Suggest places).

Nothing is saved here: the parent reads the ideas and saves the ones they like.
"""

from __future__ import annotations

from ..store.settings import SPECS, SettingsError
from .claude import ClaudeAPI, ClaudeError
from .prompts import PLACES_SCHEMA, PLACES_SYSTEM, places_prompt
from .spend import SpendMeter

PURPOSE = "place_suggest"


def suggest_places(store, claude: ClaudeAPI, town: str) -> list[str]:
    """Up to 8 places near `town` that the `places` setting accepts. Raises
    SpendCapReached or ClaudeError."""
    meter = SpendMeter(store)
    meter.ensure_budget(PURPOSE)
    try:
        res = claude.generate_json(purpose=PURPOSE, system=PLACES_SYSTEM,
                                   content=places_prompt(town), schema=PLACES_SCHEMA, effort="low")
    except ClaudeError as e:
        meter.record(e.usage, PURPOSE)
        raise
    meter.record(res.usage, PURPOSE)
    answers = res.data.get("places")
    kept: tuple[str, ...] = ()
    for answer in answers if isinstance(answers, list) else ():
        try:
            # The setting's own rules: this also drops duplicates and a ninth place.
            kept = SPECS["places"].parse([*kept, answer])
        except SettingsError:
            continue
    return list(kept)
