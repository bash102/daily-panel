from __future__ import annotations

import io
import urllib.error
import xml.etree.ElementTree as ET

import pytest

from zozobox.content import MediaError, tiny_wav
from zozobox.content import azure_speech as az
from zozobox.content import media

NS = {"s": "http://www.w3.org/2001/10/synthesis", "m": "https://www.w3.org/2001/mstts"}


@pytest.fixture
def azure(monkeypatch):
    """Records requests; answers each with the next of `replies` (then a WAV)."""
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k3y")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    requests, replies = [], []

    def urlopen(req, timeout):
        requests.append(req)
        reply = replies.pop(0) if replies else tiny_wav()
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(reply)

    monkeypatch.setattr(az.urllib.request, "urlopen", urlopen)
    return requests, replies


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, "nope", {}, None)


def spoken(req) -> tuple[str, str, str]:
    voice = ET.fromstring(req.data).find("s:voice", NS)
    line = voice.find("m:express-as", NS)
    return voice.get("name"), line.get("style"), line.text


def test_speaks_in_the_chosen_voice_and_style(azure):
    requests, _ = azure
    res = az.AzureSpeechMedia().tts("Hello Buddy")
    assert res.data.startswith(b"RIFF") and res.ext == "wav"
    req = requests[0]
    assert req.full_url == "https://eastus.tts.speech.microsoft.com/cognitiveservices/v1"
    assert req.get_header("Ocp-apim-subscription-key") == "k3y"
    assert spoken(req) == ("en-US-Tiana:DragonHDLatestNeural", "happy", "Hello Buddy")
    az.AzureSpeechMedia().tts("Night-night", style="quiet")
    assert spoken(requests[1])[1] == "quiet"


def test_names_cannot_break_the_markup(azure):
    requests, _ = azure
    text = 'A message from <Pop> & "Jo"!'
    az.AzureSpeechMedia().tts(text)
    assert spoken(requests[0])[2] == text


def test_characters_xml_forbids_are_dropped(azure):
    requests, _ = azure
    az.AzureSpeechMedia().tts("Let\x19s go\x00 to\ud83d the caf\u00e9 \U0001f600")
    assert spoken(requests[0])[2] == "Let s go  to  the caf\u00e9 \U0001f600"


def test_cost_includes_the_billed_style_tag(azure):
    usage = az.AzureSpeechMedia().tts("Hi").usage
    billed = len('<mstts:express-as style="happy">Hi</mstts:express-as>')
    assert (usage.provider, usage.input_units) == ("azure", billed)
    assert usage.usd == pytest.approx(billed * 22 / 1e6, abs=1e-6)


@pytest.mark.parametrize("error, match", [
    (http_error(429), "429"), (http_error(503), "503"),
    (TimeoutError(), "timed out"), (urllib.error.URLError("down"), "network error"),
])
def test_passing_errors_are_retried_then_reported(azure, error, match):
    requests, replies = azure
    replies.append(error)
    assert az.AzureSpeechMedia(max_retries=1).tts("x").data
    replies.extend([error, error])
    with pytest.raises(MediaError, match=match) as ei:
        az.AzureSpeechMedia(max_retries=1).tts("x")
    assert ei.value.retryable and len(requests) == 4


@pytest.mark.parametrize("code, match", [(401, "AZURE_SPEECH_KEY"), (400, "400")])
def test_permanent_errors_are_not_retried(azure, code, match):
    requests, replies = azure
    replies.append(http_error(code))
    with pytest.raises(MediaError, match=match) as ei:
        az.AzureSpeechMedia().tts("x")
    assert not ei.value.retryable and len(requests) == 1


def test_empty_audio_is_an_error_but_still_logged(azure):
    azure[1].append(b"")
    with pytest.raises(MediaError, match="empty") as ei:
        az.AzureSpeechMedia().tts("x")
    assert ei.value.usage is not None


@pytest.mark.parametrize("name, value", [
    ("AZURE_SPEECH_KEY", ""), ("AZURE_SPEECH_KEY", "k3y\nk3y"), ("AZURE_SPEECH_KEY", "k3y\u2013"),
    ("AZURE_SPEECH_REGION", ""), ("AZURE_SPEECH_REGION", "evil.example/"),
])
def test_missing_or_bad_settings_send_nothing(azure, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(MediaError, match="missing or invalid") as ei:
        az.AzureSpeechMedia().tts("x")
    assert not ei.value.retryable and azure[0] == []
    assert "k3y" not in str(ei.value)


def test_pasted_settings_are_tidied(azure, monkeypatch):
    monkeypatch.setenv("AZURE_SPEECH_KEY", " k3y\r")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "East US\r")
    az.AzureSpeechMedia().tts("x")
    req = azure[0][0]
    assert req.full_url.startswith("https://eastus.tts.speech.microsoft.com/")
    assert req.get_header("Ocp-apim-subscription-key") == "k3y"
