"""Speech from Azure and drawings through OpenRouter, over their REST APIs.

Azure's key and region come from AZURE_SPEECH_KEY and AZURE_SPEECH_REGION. HD
voices exist only in some regions (East US is one). One fixed voice is used
for every clip (SPEC 7.0). OpenRouter's key comes from OPENROUTER_API_KEY, and
drawing requests ask for zero data retention (`zdr`, SPEC 7.0).

`FakeMedia` returns tiny valid WAV/PNG bytes for tests.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.request
import wave
import zlib
from dataclasses import dataclass
from typing import Any, Callable, Protocol
from xml.sax.saxutils import escape, quoteattr

from .spend import Usage, azure_tts_usage, openrouter_image_usage

DEFAULT_IMAGE_MODEL = "microsoft/mai-image-2.7-flash"
DEFAULT_VOICE = "en-US-Tiana:DragonHDLatestNeural"
DEFAULT_VOICE_STYLE = "happy"
IMAGE_SETTINGS = "OPENROUTER_API_KEY, its credit limit and ZOZOBOX_IMAGE_MODEL"
SPEECH_SETTINGS = "AZURE_SPEECH_KEY, AZURE_SPEECH_REGION and ZOZOBOX_TTS_VOICE"


class MediaError(RuntimeError):
    def __init__(self, msg: str, usage: Usage | None = None, *, retryable: bool = True,
                 retry_after: float = 0.0):
        super().__init__(msg)
        self.usage = usage
        self.retryable = retryable
        self.retry_after = retry_after


@dataclass(frozen=True)
class MediaResult:
    data: bytes
    usage: Usage | None = None
    ext: str = "wav"


class MediaAPI(Protocol):
    def tts(self, text: str, style: str | None = None) -> MediaResult: ...  # WAV
    def image(self, prompt: str) -> MediaResult: ...  # some models send a JPEG, whatever `ext` says


def secret(name: str) -> str:
    """The key in `name`, or "" when it is missing or could not be sent."""
    key = os.environ.get(name, "").strip()
    # http.client quotes a bad header value in its error, which would log the key.
    return key if re.fullmatch(r"[!-~]+", key) else ""


def _retry_after(e: urllib.error.HTTPError) -> float:
    """The reply's Retry-After in seconds, at most a minute; 0 without a usable one."""
    value = (e.headers.get("Retry-After") or "").strip() if e.headers else ""
    return min(float(value), 60.0) if re.fullmatch(r"[0-9]+(\.[0-9]+)?", value) else 0.0


def _api_error(what: str, code: int, settings: str, message: Any = "",
               wait: float = 0.0) -> MediaError:
    # OpenRouter sends a 402 with Retry-After while it is still settling recent calls.
    if code == 402 and not wait:
        return MediaError(f"{what}: the account is out of credit", retryable=False)
    reason = " ".join(str(message or "").split())[:200] or http.client.responses.get(code, "error")
    hint = f" (check {settings})" if code in (400, 401, 403, 404) else ""
    return MediaError(f"{what}: API error {code}: {reason}{hint}",
                      retryable=code in (402, 408, 429) or code >= 500, retry_after=wait)


def _json(raw: bytes) -> dict:
    try:
        reply = json.loads(raw)
    except ValueError:
        return {}
    return reply if isinstance(reply, dict) else {}


def _reply_error(reply: dict) -> dict:
    """The error object in a reply, at the top or on its first choice; {} without one."""
    error = reply.get("error")
    if not error:
        try:
            error = reply["choices"][0]["error"]
        except (LookupError, TypeError):
            error = None
    return error if isinstance(error, dict) else {}


def _read_reply(raw: bytes) -> dict:
    """OpenRouter's reply, {} if it is not a JSON object. When a provider fails late,
    the status is 200 and the body holds the error with the real code."""
    reply = _json(raw)
    error = _reply_error(reply)
    if isinstance(error.get("code"), int):
        raise _api_error("image", error["code"], IMAGE_SETTINGS, error.get("message"))
    return reply


class CloudMedia:
    def __init__(self, *, image_model: str = DEFAULT_IMAGE_MODEL, voice: str = DEFAULT_VOICE,
                 timeout_s: float = 180.0, max_retries: int = 2):
        self.image_model = image_model
        self.voice = voice
        self.timeout_s = timeout_s
        self.max_retries = max_retries

    def image(self, prompt: str) -> MediaResult:
        key = secret("OPENROUTER_API_KEY")
        if not key:
            raise MediaError("image: OPENROUTER_API_KEY is missing or invalid", retryable=False)
        body = {"model": self.image_model, "modalities": ["image"],
                "messages": [{"role": "user", "content": prompt}],
                "provider": {"zdr": True, "data_collection": "deny"}}
        reply = self._send(urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions", json.dumps(body).encode(),
            {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}),
            "image", IMAGE_SETTINGS, _read_reply)
        usage = openrouter_image_usage(self.image_model, reply)
        try:
            url = reply["choices"][0]["message"]["images"][0]["image_url"]["url"]
            data = base64.b64decode(url.partition(";base64,")[2], validate=True)
        except (LookupError, TypeError, ValueError, AttributeError):
            data = b""
        if not data:
            raise MediaError("image: no image data returned", usage)
        return MediaResult(data, usage, "png")

    def tts(self, text: str, style: str | None = None) -> MediaResult:
        """`style` (an Azure HD style name) overrides DEFAULT_VOICE_STYLE for this line."""
        key = secret("AZURE_SPEECH_KEY")
        region = "".join(os.environ.get("AZURE_SPEECH_REGION", "").split()).lower()
        if not key or not re.fullmatch(r"[a-z0-9]+", region):
            raise MediaError("tts: AZURE_SPEECH_KEY or AZURE_SPEECH_REGION is missing or invalid",
                             retryable=False)
        # Azure refuses the whole line if it holds a character XML forbids.
        text = re.sub(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", " ", text)
        spoken = (f"<mstts:express-as style={quoteattr(style or DEFAULT_VOICE_STYLE)}>"
                  f"{escape(text)}</mstts:express-as>")
        ssml = ('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
                'xmlns:mstts="https://www.w3.org/2001/mstts" xml:lang="en-US">'
                f"<voice name={quoteattr(self.voice)}>{spoken}</voice></speak>")
        req = urllib.request.Request(
            f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1", ssml.encode(),
            {"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/ssml+xml",
             "X-Microsoft-OutputFormat": "riff-48khz-16bit-mono-pcm",
             "User-Agent": "button-box"})
        usage = azure_tts_usage(self.voice, spoken)
        data = self._send(req, "tts", SPEECH_SETTINGS)
        if not data:
            raise MediaError("tts: empty audio", usage)
        return MediaResult(data, usage, "wav")

    def _send(self, req: urllib.request.Request, what: str, settings: str,
              read: Callable[[bytes], Any] = bytes) -> Any:
        """The reply, passed through `read`, which can raise MediaError to retry."""
        for attempt in range(self.max_retries + 1):
            try:
                return read(self._post(req, what, settings))
            except MediaError as e:
                if not e.retryable or attempt == self.max_retries:
                    raise
                time.sleep(max(e.retry_after, 2 ** attempt))
        raise AssertionError("unreachable")

    def _post(self, req: urllib.request.Request, what: str, settings: str) -> bytes:
        deadline = time.monotonic() + self.timeout_s
        data = bytearray()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                # OpenRouter sends blanks while it works, which reset the socket's timeout.
                while chunk := r.read1(65536):
                    data += chunk
                    if time.monotonic() > deadline + (self.timeout_s if data.strip() else 0):
                        raise TimeoutError
                # Unlike read(), read1() does not raise when the reply is cut short.
                if getattr(r, "length", None):
                    raise http.client.IncompleteRead(b"", r.length)
                return bytes(data)
        except urllib.error.HTTPError as e:
            try:
                message = _reply_error(_json(e.read())).get("message")
            except (OSError, http.client.HTTPException):
                message = None
            raise _api_error(what, e.code, settings, message, _retry_after(e)) from None
        except TimeoutError:
            raise MediaError(f"{what}: request timed out") from None
        except (OSError, http.client.HTTPException):
            raise MediaError(f"{what}: network error") from None


# ----------------------------------------------------------------- fakes ----


def tiny_wav(seconds: float = 0.1, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


def tiny_png(w: int = 8, h: int = 8) -> bytes:
    """A white grayscale PNG, no Pillow needed."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\xff" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class FakeMedia:
    """Records prompts; returns tiny WAV/PNG. `fail_tts` / `fail_image` may be
    a predicate on the text/prompt, or True, to raise MediaError."""

    def __init__(self, *, fail_tts: Any = False, fail_image: Any = False,
                 usd_tts: float = 0.001, usd_image: float = 0.04):
        self.fail_tts = fail_tts
        self.fail_image = fail_image
        self.usd_tts = usd_tts
        self.usd_image = usd_image
        self.tts_texts: list[str] = []
        self.tts_styles: list[str | None] = []
        self.image_prompts: list[str] = []
        self._lock = threading.Lock()

    @staticmethod
    def _fails(rule: Any, arg: str) -> bool:
        return rule(arg) if callable(rule) else bool(rule)

    def tts(self, text: str, style: str | None = None) -> MediaResult:
        with self._lock:
            self.tts_texts.append(text)
            self.tts_styles.append(style)
        usage = Usage("azure", "fake-voice", len(text), 0, self.usd_tts)
        if self._fails(self.fail_tts, text):
            raise MediaError("fake tts failure", usage)
        return MediaResult(tiny_wav(), usage, "wav")

    def image(self, prompt: str) -> MediaResult:
        with self._lock:
            self.image_prompts.append(prompt)
        usage = Usage("openrouter", DEFAULT_IMAGE_MODEL, 0, 1, self.usd_image)
        if self._fails(self.fail_image, prompt):
            raise MediaError("fake image failure", usage)
        return MediaResult(tiny_png(), usage, "png")
