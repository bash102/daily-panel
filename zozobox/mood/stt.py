"""Speech-to-text for mood answers: Whisper on Cloudflare (SPEC 7.0).

    Transcriber protocol: transcribe(path) -> Transcript   (blocking, WAV in)

Raises ServiceUnavailable for network, timeout, auth and API errors
(kind "bad_request" when the worker rejects this audio, "unreadable" when the
file can't be read: both are per-take, see errors.PER_TAKE_KINDS).
Only the audio clip is sent; no names or location.
"""

from __future__ import annotations

import os
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Protocol

from ..sync import CloudApi, CloudError
from ..sync.__main__ import CLOUD_URL_ENV, TOKEN_ENV, check_cloud_config
from .errors import ServiceUnavailable
from .spend import SpendItem, whisper_cost


@dataclass(frozen=True)
class Transcript:
    text: str
    spend: SpendItem | None = None


class Transcriber(Protocol):
    def transcribe(self, path: Path) -> Transcript: ...


def wav_seconds(path: Path) -> float:
    """Duration of a WAV file, 0.0 when it can't be read."""
    try:
        with wave.open(str(path), "rb") as w:
            rate = w.getframerate()
            return w.getnframes() / rate if rate else 0.0
    except Exception:
        return 0.0


class CloudTranscriber:
    """Whisper on the box's own cloud worker (POST /api/transcribe).

    `api` is injected in tests; otherwise it is built from ZOZOBOX_CLOUD_URL
    and ZOZOBOX_BOX_TOKEN."""

    provider = "cloudflare"

    def __init__(self, *, api: CloudApi | None = None, timeout_s: float = 8.0):
        self._api = api
        self.timeout_s = timeout_s

    def _get_api(self) -> CloudApi:
        if self._api is None:
            url = os.environ.get(CLOUD_URL_ENV, "").strip()
            token = os.environ.get(TOKEN_ENV, "").strip()
            problem = check_cloud_config(url, token)
            if problem:
                raise ServiceUnavailable(self.provider, "config", problem)
            self._api = CloudApi(url, token)
        return self._api

    def transcribe(self, path: Path) -> Transcript:
        api = self._get_api()
        seconds = wav_seconds(path)
        if not seconds:
            raise ServiceUnavailable(self.provider, "unreadable", "cannot read audio")
        try:
            text = api.transcribe(Path(path).read_bytes(), timeout_s=self.timeout_s)
        except OSError as e:
            raise ServiceUnavailable(self.provider, "unreadable", type(e).__name__) from e
        except CloudError as e:
            raise _map_cloud_error(e) from e
        return Transcript(text.strip(), whisper_cost(seconds))


def _map_cloud_error(e: CloudError) -> ServiceUnavailable:
    detail = f"HTTP {e.status}" if e.status else ""
    if e.offline:
        kind = "network"
    elif e.auth:
        kind = "auth"
    elif e.status in (404, 405):
        kind, detail = "config", "the cloud worker has no speech-to-text; deploy the new one"
    elif e.status in (400, 413):
        kind = "bad_request"
    elif e.status == 429:
        kind = "rate_limit"
    else:
        kind = "server"
    return ServiceUnavailable("cloudflare", kind, detail)


class FakeTranscriber:
    """Scripted transcripts (str, Transcript or Exception), then `default`."""

    provider = "fake"

    def __init__(self, results: Iterable[str | Transcript | Exception] = (), *,
                 default: str | Transcript = "", spend: SpendItem | None = None):
        self.results = list(results)
        self.default = default
        self.spend = spend
        self.calls: list[Path] = []

    def transcribe(self, path: Path) -> Transcript:
        self.calls.append(Path(path))
        r = self.results.pop(0) if self.results else self.default
        if isinstance(r, Exception):
            raise r
        if isinstance(r, Transcript):
            return r
        return Transcript(r, self.spend)
