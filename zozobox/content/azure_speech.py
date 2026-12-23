"""Text-to-speech with Azure Speech's HD voices, over its REST API.

The key and region come from AZURE_SPEECH_KEY and AZURE_SPEECH_REGION. HD
voices exist only in some regions (East US is one). One fixed voice is used
for every clip (SPEC 7.0).
"""

from __future__ import annotations

import http.client
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from .openai_media import MediaError, MediaResult, OpenAIMedia
from .spend import azure_tts_usage

DEFAULT_VOICE = "en-US-Tiana:DragonHDLatestNeural"
DEFAULT_VOICE_STYLE = "happy"


class AzureSpeechMedia(OpenAIMedia):
    """Azure for speech; pictures and transcription stay with OpenAI."""

    def __init__(self, *, voice: str = DEFAULT_VOICE, **openai_kw: Any):
        super().__init__(**openai_kw)
        self.voice = voice

    def tts(self, text: str, style: str | None = None) -> MediaResult:
        """`style` (an Azure HD style name) overrides DEFAULT_VOICE_STYLE for this line."""
        key = os.environ.get("AZURE_SPEECH_KEY", "").strip()
        region = "".join(os.environ.get("AZURE_SPEECH_REGION", "").split()).lower()
        # Check the key first: http.client quotes a header value it rejects in its error.
        if not re.fullmatch(r"[!-~]+", key) or not re.fullmatch(r"[a-z0-9]+", region):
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
        for attempt in range(self.max_retries + 1):
            try:
                data = self._post(req)
                break
            except MediaError as e:
                if not e.retryable or attempt == self.max_retries:
                    raise
                time.sleep(2 ** attempt)
        if not data:
            raise MediaError("tts: empty audio", usage)
        return MediaResult(data, usage, "wav")

    def _post(self, req: urllib.request.Request) -> bytes:
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise MediaError("tts: authentication failed (check AZURE_SPEECH_KEY and "
                                 "AZURE_SPEECH_REGION)", retryable=False) from None
            raise MediaError(f"tts: API error {e.code}: {e.reason}",
                             retryable=e.code in (408, 429) or e.code >= 500) from None
        except TimeoutError:
            raise MediaError("tts: request timed out") from None
        except (OSError, http.client.HTTPException):
            raise MediaError("tts: network error") from None
