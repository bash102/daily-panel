from __future__ import annotations

import base64
import http.client
import io
import json
import urllib.error

import pytest

from zozobox.content import MediaError, tiny_png
from zozobox.content import media as media_mod
from zozobox.content.media import CloudMedia


def drawing(mime: str = "image/png", cost: float | None = 0.0104, data: bytes = tiny_png()) -> bytes:
    url = f"data:{mime};base64,{base64.b64encode(data).decode()}"
    return json.dumps({"choices": [{"message": {"images": [{"image_url": {"url": url}}]}}],
                       "usage": {"cost": cost}}).encode()


@pytest.fixture
def router(cloud, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", " k3y\n")
    return cloud(drawing())


def test_draws_only_where_no_data_is_kept(router):
    res = CloudMedia().image("a cat")
    req = router[0][0]
    body = json.loads(req.data)
    assert req.full_url == "https://openrouter.ai/api/v1/chat/completions"
    assert req.get_header("Authorization") == "Bearer k3y"
    assert body["model"] == "microsoft/mai-image-2.7-flash"
    assert body["messages"] == [{"role": "user", "content": "a cat"}]
    assert body["provider"] == {"zdr": True, "data_collection": "deny"}
    assert res.data == tiny_png() and res.ext == "png"
    assert (res.usage.provider, res.usage.usd) == ("openrouter", 0.0104)


def test_another_model_can_be_chosen(router):
    router[1].append(drawing("image/jpeg", cost=0.035))
    res = CloudMedia(image_model="google/x").image("a cat")
    assert json.loads(router[0][0].data)["model"] == "google/x"
    assert res.data == tiny_png() and res.usage.usd == 0.035


@pytest.mark.parametrize("cost", [None, 0, "x"])
def test_a_drawing_with_no_known_cost_is_still_priced(router, cost):
    router[1].extend([drawing(cost=cost), drawing(cost=cost)])
    assert CloudMedia().image("a cat").usage.usd == 0.011
    assert CloudMedia(image_model="mystery").image("a cat").usage.usd == 0.20


@pytest.mark.parametrize("reply", [
    b"", b"[]", b"<html>", b'{"error": {"message": "no"}}', b'{"choices": []}',
    b'{"choices": [{"message": {"images": [{"image_url": {"url": null}}]}}]}',
    b'{"choices": [{"message": {"images": [{"image_url": {"url": "https://x/y.png"}}]}}]}',
    drawing(data=b""),
])
def test_a_reply_without_a_drawing_is_an_error_but_still_logged(router, reply):
    router[1].append(reply)
    with pytest.raises(MediaError, match="no image data") as ei:
        CloudMedia().image("a cat")
    assert ei.value.usage is not None and ei.value.usage.usd > 0


@pytest.mark.parametrize("code, match", [
    (400, "ZOZOBOX_IMAGE_MODEL"), (404, "ZOZOBOX_IMAGE_MODEL"), (401, "OPENROUTER_API_KEY"), (402, "out of credit"),
])
def test_permanent_errors_are_not_retried(router, code, match):
    router[1].append(urllib.error.HTTPError("https://x", code, "nope", {}, None))
    with pytest.raises(MediaError, match=match) as ei:
        CloudMedia().image("a cat")
    assert not ei.value.retryable and len(router[0]) == 1


def test_passing_errors_are_retried(router):
    router[1].append(urllib.error.HTTPError("https://x", 503, "busy", {}, None))
    assert CloudMedia().image("a cat").data and len(router[0]) == 2


def test_a_late_provider_failure_is_retried(router, sleeps):
    failed = b'{"id": "gen-1", "error": {"code": 502, "message": "upstream"}}'
    router[1].append(failed)
    assert CloudMedia().image("a cat").data and sleeps == [1]
    router[1].extend([failed, failed])
    with pytest.raises(MediaError, match="502") as ei:
        CloudMedia(max_retries=1).image("a cat")
    assert ei.value.retryable and len(router[0]) == 4
    router[1].append(b'{"error": {"code": 403, "message": "flagged"}}')
    with pytest.raises(MediaError, match="403.*OPENROUTER_API_KEY") as ei:
        CloudMedia().image("a cat")
    assert not ei.value.retryable and len(router[0]) == 5


@pytest.mark.parametrize("code, header, wait", [
    (429, "30", 30), (503, "9999", 60), (402, "5", 5),
    (429, "0", 1), (429, "Wed, 23 Dec 2026 10:00:00 GMT", 1),
])
def test_a_retry_waits_as_long_as_asked(router, sleeps, code, header, wait):
    router[1].append(urllib.error.HTTPError("https://x", code, "wait", {"Retry-After": header}, None))
    assert CloudMedia().image("a cat").data and sleeps == [wait]


@pytest.mark.parametrize("key", ["", "k3y\nk3y", "k3y\u2013"])
def test_a_missing_or_bad_key_sends_nothing(router, monkeypatch, key):
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    with pytest.raises(MediaError, match="missing or invalid") as ei:
        CloudMedia().image("a cat")
    assert not ei.value.retryable and router[0] == [] and "k3y" not in str(ei.value)


@pytest.mark.parametrize("body", [
    {"error": {"code": 403, "message": "Budget limit\nexceeded"}},
    {"choices": [{"finish_reason": "error",
                  "error": {"code": 403, "message": "Budget limit\nexceeded"}}]},
])
@pytest.mark.parametrize("status", [200, 403])
def test_a_refusal_says_why(router, body, status):
    raw = json.dumps(body).encode()
    router[1].append(raw if status == 200 else
                     urllib.error.HTTPError("https://x", 403, "no", {}, io.BytesIO(raw)))
    with pytest.raises(MediaError, match="403: Budget limit exceeded .*credit limit") as ei:
        CloudMedia().image("a cat")
    assert not ei.value.retryable and len(router[0]) == 1


def test_a_failure_on_the_choice_is_retried(router, sleeps):
    router[1].append(b'{"choices": [{"error": {"code": 502, "message": "upstream"}}]}')
    assert CloudMedia().image("a cat").data and sleeps == [1]


@pytest.mark.parametrize("sent, stops_at", [(b" ", 150), (b"x", 250)])
def test_a_stalled_reply_has_a_time_limit(router, monkeypatch, sent, stops_at):
    class Stalled(io.BytesIO):
        def read1(self, size=-1):
            clock[0] += 50
            return sent

    clock = [0.0]
    monkeypatch.setattr(media_mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(media_mod.urllib.request, "urlopen", lambda req, timeout: Stalled())
    with pytest.raises(MediaError, match="timed out") as ei:
        CloudMedia(timeout_s=120, max_retries=0).image("a cat")
    assert ei.value.retryable and clock[0] == stops_at


def test_a_drawing_that_arrives_late_is_kept(router, monkeypatch):
    class Late(io.BytesIO):
        def read1(self, size=-1):
            clock[0] += 150
            return super().read1(size)

    clock = [0.0]
    monkeypatch.setattr(media_mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(media_mod.urllib.request, "urlopen",
                        lambda req, timeout: Late(b"  " + drawing()))
    assert CloudMedia(timeout_s=120, max_retries=0).image("a cat").data == tiny_png()


@pytest.mark.parametrize("head, body", [
    (b"Content-Length: 99", b"RIFFcut"),
    (b"Transfer-Encoding: chunked", b"63\r\nRIFFcut"),
])
def test_a_reply_cut_short_is_a_network_error(router, monkeypatch, head, body):
    class Socket:
        def makefile(self, mode):
            return io.BytesIO(b"HTTP/1.1 200 OK\r\n" + head + b"\r\n\r\n" + body)

    def urlopen(req, timeout):
        reply = http.client.HTTPResponse(Socket())
        reply.begin()
        return reply

    monkeypatch.setattr(media_mod.urllib.request, "urlopen", urlopen)
    with pytest.raises(MediaError, match="network error"):
        CloudMedia(max_retries=0).image("a cat")
