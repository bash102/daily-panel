from __future__ import annotations

import signal
import threading

import pytest

from zozobox import app
from zozobox.stopping import stop_on_signals
from zozobox.store import Store
from zozobox.sync import __main__ as sync_main


class RecordingStop(threading.Event):
    def __init__(self) -> None:
        super().__init__()
        self.set_by: list[threading.Thread] = []

    def set(self) -> None:
        self.set_by.append(threading.current_thread())
        super().set()


def run_app(stop, tmp_path, monkeypatch):
    monkeypatch.setattr(app.App, "run", lambda self, stop: wait_for_signal(stop))
    app.main(["--fake", "--no-keys", "--data-dir", str(tmp_path / "data")], stop=stop)


def run_sync(stop, tmp_path, monkeypatch):
    monkeypatch.setenv("ZOZOBOX_CLOUD_URL", "https://cloud.test")
    monkeypatch.setenv("ZOZOBOX_BOX_TOKEN", "test-token")

    class Client:
        def run(self, stop, **_kw):
            wait_for_signal(stop)

    sync_main.main(["run"], stop=stop, make_store=lambda _dir: Store(tmp_path / "data"),
                   make_client=lambda *a, **kw: Client())


def wait_for_signal(stop):
    signal.raise_signal(signal.SIGTERM)
    assert stop.wait(5)
    return 0


@pytest.mark.parametrize("run", [run_app, run_sync])
def test_a_stop_signal_never_sets_the_event_on_the_main_thread(run, tmp_path, monkeypatch):
    """The main thread may be inside stop.wait(), holding the lock stop.set() needs."""
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    stop = RecordingStop()
    try:
        run(stop, tmp_path, monkeypatch)
    finally:
        for s, h in before.items():
            signal.signal(s, h)
    assert stop.set_by and threading.main_thread() not in stop.set_by


def test_a_stop_signal_needs_no_new_thread(monkeypatch):
    """Out of memory, starting a thread in the handler would lose the signal."""
    stop = threading.Event()
    before = stop_on_signals(stop)
    monkeypatch.setattr(threading.Thread, "start",
                        lambda self: pytest.fail("the handler started a thread"))
    try:
        signal.raise_signal(signal.SIGTERM)
        assert stop.wait(5)
    finally:
        for s, h in before.items():
            signal.signal(s, h)
