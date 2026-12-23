import pytest

from zozobox.mood import CloudTranscriber, ServiceUnavailable
from zozobox.mood.stt import wav_seconds
from zozobox.sync import CloudApi
from zozobox.sync.fake import FakeCloud


@pytest.fixture
def cloud():
    return FakeCloud(heard=" I happy ")


@pytest.fixture
def stt(cloud):
    return CloudTranscriber(api=CloudApi(cloud.base_url, cloud.token, cloud))


def test_sends_the_clip_and_returns_the_words(wav, cloud, stt):
    tr = stt.transcribe(wav)
    assert tr.text == "I happy"
    [req] = cloud.requests
    assert (req.method, req.path, req.body) == ("POST", "/api/transcribe", wav.read_bytes())
    assert tr.spend.provider == "cloudflare" and tr.spend.unit == "seconds"
    assert tr.spend.input_units == 2.0
    assert tr.spend.usd == pytest.approx(2 / 60 * 0.000513, abs=1e-8)


def test_nobody_speaks(wav, cloud, stt):
    cloud.heard = ""
    assert stt.transcribe(wav).text == ""


@pytest.mark.parametrize("status,kind", [
    (400, "bad_request"), (413, "bad_request"), (401, "auth"), (403, "auth"),
    (404, "config"), (405, "config"), (429, "rate_limit"), (500, "server"), (503, "server"),
])
def test_errors(wav, cloud, stt, status, kind):
    cloud.fail_next(status)
    with pytest.raises(ServiceUnavailable) as ei:
        stt.transcribe(wav)
    assert (ei.value.provider, ei.value.kind) == ("cloudflare", kind)
    assert len(cloud.requests) == 1


def test_an_old_worker_says_what_to_do(wav, cloud, stt):
    cloud.heard = None
    with pytest.raises(ServiceUnavailable, match="deploy the new one") as ei:
        stt.transcribe(wav)
    assert ei.value.config_error


def test_offline(wav, cloud, stt):
    cloud.offline = True
    with pytest.raises(ServiceUnavailable) as ei:
        stt.transcribe(wav)
    assert ei.value.kind == "network" and not ei.value.per_take


def test_a_clip_that_cannot_be_read_never_leaves_the_box(tmp_path, cloud, stt):
    junk = tmp_path / "junk.wav"
    junk.write_bytes(b"junk")
    for p in (junk, tmp_path / "nope.wav"):
        assert wav_seconds(p) == 0.0
        with pytest.raises(ServiceUnavailable) as ei:
            stt.transcribe(p)
        assert ei.value.kind == "unreadable" and ei.value.per_take
    assert cloud.requests == []


@pytest.mark.parametrize("url,token", [
    ("", ""), ("replace-me", "replace-me"), ("http://box.example.net", "t0ken"),
])
def test_missing_or_unsafe_cloud_settings(wav, monkeypatch, url, token):
    monkeypatch.setenv("ZOZOBOX_CLOUD_URL", url)
    monkeypatch.setenv("ZOZOBOX_BOX_TOKEN", token)
    with pytest.raises(ServiceUnavailable) as ei:
        CloudTranscriber().transcribe(wav)
    assert ei.value.kind == "config" and "t0ken" not in str(ei.value)
