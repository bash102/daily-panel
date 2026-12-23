from __future__ import annotations

import base64
import io
import json
import urllib.error

import pytest

from zozobox.content import MediaError, tiny_png
from zozobox.content import media as M


def drawing(mime: str = "image/png", cost: float | None = 0.0104, data: bytes = tiny_png()) -> bytes:
    url = f"data:{mime};base64,{base64.b64encode(data).decode()}"
    return json.dumps({"choices": [{"message": {"images": [{"image_url": {"url": url}}]}}],
                       "usage": {"cost": cost}}).encode()


@pytest.fixture
def router(monkeypatch):
    """Records requests; answers each with the next of `replies` (then a drawing)."""
    monkeypatch.setenv("OPENROUTER_API_KEY", " k3y\n")
    monkeypatch.setattr(M.time, "sleep", lambda s: None)
    requests, replies = [], []

    def urlopen(req, timeout):
        requests.append(req)
        reply = replies.pop(0) if replies else drawing()
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(reply)

    monkeypatch.setattr(M.urllib.request, "urlopen", urlopen)
    return requests, replies


def test_draws_only_where_no_data_is_kept(router):
    res = M.OpenRouterMedia().image("a cat")
    req = router[0][0]
    body = json.loads(req.data)
    assert req.full_url == "https://openrouter.ai/api/v1/chat/completions"
    assert req.get_header("Authorization") == "Bearer k3y"
    assert body["model"] == "microsoft/mai-image-2.7-flash"
    assert body["messages"] == [{"role": "user", "content": "a cat"}]
    assert body["provider"] == {"zdr": True, "data_collection": "deny"}
    assert res.data == tiny_png() and res.ext == "png"
    assert (res.usage.provider, res.usage.usd) == ("openrouter", 0.0104)


def test_other_models_may_answer_with_a_jpeg(router):
    router[1].append(drawing("image/jpeg", cost=0.035))
    res = M.OpenRouterMedia(image_model="google/x").image("a cat")
    assert json.loads(router[0][0].data)["model"] == "google/x"
    assert res.ext == "jpg" and res.usage.usd == 0.035


@pytest.mark.parametrize("cost", [None, 0, "x"])
def test_a_drawing_with_no_known_cost_is_still_priced(router, cost):
    router[1].extend([drawing(cost=cost), drawing(cost=cost)])
    assert M.OpenRouterMedia().image("a cat").usage.usd == 0.011
    assert M.OpenRouterMedia(image_model="mystery").image("a cat").usage.usd == 0.20


@pytest.mark.parametrize("reply", [
    b"", b"[]", b"<html>", b'{"error": {"message": "no"}}', b'{"choices": []}',
    b'{"choices": [{"message": {"images": [{"image_url": {"url": null}}]}}]}',
    b'{"choices": [{"message": {"images": [{"image_url": {"url": "https://x/y.png"}}]}}]}',
    drawing(data=b""),
])
def test_a_reply_without_a_drawing_is_an_error_but_still_logged(router, reply):
    router[1].append(reply)
    with pytest.raises(MediaError, match="no image data") as ei:
        M.OpenRouterMedia().image("a cat")
    assert ei.value.usage is not None and ei.value.usage.usd > 0


@pytest.mark.parametrize("code, match", [
    (400, "400"), (401, "OPENROUTER_API_KEY"), (402, "out of credit"),
])
def test_permanent_errors_are_not_retried(router, code, match):
    router[1].append(urllib.error.HTTPError("https://x", code, "nope", {}, None))
    with pytest.raises(MediaError, match=match) as ei:
        M.OpenRouterMedia().image("a cat")
    assert not ei.value.retryable and len(router[0]) == 1


def test_passing_errors_are_retried(router):
    router[1].append(urllib.error.HTTPError("https://x", 503, "busy", {}, None))
    assert M.OpenRouterMedia().image("a cat").data and len(router[0]) == 2


@pytest.mark.parametrize("key", ["", "k3y\nk3y", "k3y\u2013"])
def test_a_missing_or_bad_key_sends_nothing(router, monkeypatch, key):
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    with pytest.raises(MediaError, match="missing or invalid") as ei:
        M.OpenRouterMedia().image("a cat")
    assert not ei.value.retryable and router[0] == [] and "k3y" not in str(ei.value)
