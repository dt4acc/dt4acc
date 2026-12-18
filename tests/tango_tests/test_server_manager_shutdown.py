"""Launcher shutdown: SIGTERM / SIGINT stop every child process, startup included.

The pilot device of the SOLEIL II digital twin sends SIGTERM to the launcher
and expects all its children gone within 15 s. No Tango server needed.
"""

import multiprocessing as mp
import signal
import sys
import threading
import time

import pytest

pytest.importorskip("tango")

from dt4acc.custom_tango.ioc import server_manager  # noqa: E402
from dt4acc.custom_tango.ioc.server_manager import (  # noqa: E402
    ShutdownRequested,
    _ShutdownSignals,
    _stop_processes,
)


def _sleep_forever():
    while True:
        time.sleep(1)


def _ignore_sigterm_and_sleep():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    _sleep_forever()


def _start(target):
    process = mp.Process(target=target, daemon=True)
    process.start()
    return process


def test_stop_processes_terminates_children():
    processes = [_start(_sleep_forever) for _ in range(3)]

    killed = _stop_processes(processes, grace_s=5.0, kill_wait_s=2.0)

    assert killed == []
    assert not any(p.is_alive() for p in processes)


@pytest.mark.skipif(sys.platform == "win32", reason="terminate() already kills on Windows")
def test_stop_processes_kills_children_ignoring_sigterm():
    stubborn = _start(_ignore_sigterm_and_sleep)
    time.sleep(1.0)  # let it install its SIG_IGN

    t0 = time.monotonic()
    killed = _stop_processes([stubborn], grace_s=1.0, kill_wait_s=2.0)

    assert killed == [stubborn]
    assert not stubborn.is_alive()
    assert time.monotonic() - t0 < 5.0


def test_stop_processes_skips_unstarted_and_dead_processes():
    unstarted = mp.Process(target=_sleep_forever)
    dead = _start(_sleep_forever)
    dead.terminate()
    dead.join(5.0)

    assert _stop_processes([unstarted, dead], grace_s=0.5, kill_wait_s=0.5) == []


def test_shutdown_budget_is_below_the_pilot_limit():
    # the pilot device waits 15 s after SIGTERM
    assert server_manager.SHUTDOWN_TERMINATE_GRACE_S + server_manager.SHUTDOWN_KILL_WAIT_S < 15.0


def test_signal_raises_once_then_is_ignored():
    stop_evt = threading.Event()
    signals = _ShutdownSignals(stop_evt)

    with pytest.raises(ShutdownRequested):
        signals._handle(signal.SIGTERM, None)
    assert stop_evt.is_set()
    signals._handle(signal.SIGTERM, None)  # a second signal: no exception


def test_a_signal_while_connecting_to_the_service_stops_the_startup(monkeypatch):
    """the startup's ``except Exception`` must not swallow it (review of #130)"""

    class AliveProcess:
        pid = 1

        def __init__(self, **_):
            pass

        def start(self):
            pass

        def is_alive(self):
            return True

    def connect():
        raise ShutdownRequested(signal.SIGTERM)

    monkeypatch.setattr(server_manager.mp, "Process", AliveProcess)
    monkeypatch.setattr(server_manager.time, "sleep", lambda _s: None)
    monkeypatch.setattr(server_manager, "_connect_to_mexec_service", connect)
    stop_evt = threading.Event()

    with pytest.raises(ShutdownRequested):
        server_manager._run([], stop_evt, _ShutdownSignals(stop_evt))


def test_signal_during_a_process_start_is_deferred():
    stop_evt = threading.Event()
    signals = _ShutdownSignals(stop_evt)
    started = []

    with pytest.raises(ShutdownRequested):
        with signals.deferred():
            signals._handle(signal.SIGTERM, None)  # no exception here...
            started.append("process")              # ...so the start completes

    assert started == ["process"]
    assert stop_evt.is_set()
