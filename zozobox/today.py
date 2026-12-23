"""What the box prints and plays for a content item.

Shared by the engine (engine/builders.py) and the dashboard's preview, so the
preview shows the card that prints. Nothing here marks an item as served.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .config import LETTER_CARD_WORDS
from .store import Kind

if TYPE_CHECKING:  # pragma: no cover
    from PIL import Image

    from .store import ContentItem, Store

log = logging.getLogger(__name__)


def media_file(store: "Store", item: "ContentItem | None", key: str) -> Path | None:
    """Absolute path of item.media[key] if it exists on disk."""
    if item is None or key not in item.media:
        return None
    try:
        p = store.media_path(item.media[key])
    except Exception:
        log.warning("bad media path %r in %s", item.media.get(key), item.id)
        return None
    return p if p.is_file() else None


def _open_image(path: Path | None):
    if path is None:
        return None
    try:
        from PIL import Image

        with Image.open(path) as im:
            im.load()
            return im.copy()
    except Exception:
        log.exception("could not open image %s", path)
        return None


def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


def card_content(store: "Store", kind: Kind | str) -> "ContentItem | None":
    """Today's item for a letter, weather or coloring card, if it can print."""
    c = store.content.current_for_today(kind)
    if c is None:
        return None
    if c.kind is Kind.COLORING and media_file(store, c, "art") is None:
        return None
    if c.kind is Kind.LETTER:
        letter = str(c.meta.get("letter") or "").strip()
        if len(letter) != 1 or not letter.isalpha():
            return None
    return c


def letter_words(c: "ContentItem") -> list[str]:
    return [str(w) for w in (c.meta.get("words") or []) if str(w).strip()]


def card_image(store: "Store", c: "ContentItem") -> "Image.Image":
    """The card that prints for a letter, weather or coloring item."""
    from . import printer

    m = c.meta
    if c.kind is Kind.LETTER:
        # One drawing per printed word; letters made before that have one
        # "drawing", of the first word.
        paths = [media_file(store, c, f"drawing_{i}") for i in range(LETTER_CARD_WORDS)]
        paths[0] = paths[0] or media_file(store, c, "drawing")
        return printer.render_letter_card(str(m.get("letter")).strip(), letter_words(c),
                                          [_open_image(p) for p in paths])
    if c.kind is Kind.WEATHER:
        return printer.render_weather_card(
            str(m.get("summary") or ""), str(m.get("icon") or "cloudy"),
            _num(m.get("hi_c")), _num(m.get("lo_c")))
    if c.kind is Kind.COLORING:
        path = media_file(store, c, "art")
        art = _open_image(path)
        if art is None:
            raise RuntimeError(f"coloring art unreadable: {path}")
        title = m.get("title")
        return printer.render_coloring_page(art, title=title if isinstance(title, str) else None)
    raise ValueError(f"no card for {c.kind.value}")


def _natural_key(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def story_chunk_keys(item: "ContentItem") -> list[str]:
    keys = item.meta.get("chunks")
    if isinstance(keys, list) and keys:
        return [str(k) for k in keys if str(k) in item.media]
    chunked = sorted((k for k in item.media if k.startswith("chunk")), key=_natural_key)
    if chunked:
        return chunked
    return ["audio"] if "audio" in item.media else []
