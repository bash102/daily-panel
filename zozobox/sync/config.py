"""The cloud worker's address and token, from the environment."""

from __future__ import annotations

from typing import Mapping
from urllib.parse import urlsplit

CLOUD_URL_ENV = "ZOZOBOX_CLOUD_URL"
TOKEN_ENV = "ZOZOBOX_BOX_TOKEN"
PLACEHOLDERS = ("replace-me", "example.workers.dev", "<", ">")


def cloud_settings(env: Mapping[str, str]) -> tuple[str, str, str | None]:
    """(url, token, why they are unusable or None)."""
    url = (env.get(CLOUD_URL_ENV) or "").strip()
    token = (env.get(TOKEN_ENV) or "").strip()
    return url, token, check_cloud_config(url, token)


def check_cloud_config(url: str, token: str) -> str | None:
    """Why the cloud settings are unusable (None = fine). The box token is
    only ever sent to a real https worker URL, never to a template value."""
    if not url or not token:
        return f"set {CLOUD_URL_ENV} and {TOKEN_ENV}"
    for name, val in ((CLOUD_URL_ENV, url), (TOKEN_ENV, token)):
        if any(p in val.lower() for p in PLACEHOLDERS):
            return f"{name} is still a placeholder (edit ~/.config/zozobox/env)"
    try:
        u = urlsplit(url)
        host = u.hostname or ""
    except ValueError:
        return f"{CLOUD_URL_ENV} is not a valid URL"
    if not host or u.username or u.password:
        return f"{CLOUD_URL_ENV} is not a valid URL"
    if u.scheme == "https":
        return None
    if u.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
        return None
    return f"{CLOUD_URL_ENV} must be an https:// URL"
