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


def _ignore_sigterm_and_sleep(ignoring):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    ignoring.set()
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
    ignoring = mp.Event()
    stubborn = mp.Process(target=_ignore_sigterm_and_sleep, args=(ignoring,), daemon=True)
    stubborn.start()
    # not a fixed delay: through a fork server (Python 3.14's default on Linux) the first
    # child takes over a second to start
    assert ignoring.wait(30)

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


#: a launcher whose _run() starts one child as the real ones (_child) and waits
_LAUNCHER_WITH_ONE_CHILD = """
import multiprocessing as mp, sys, time
from dt4acc.custom_tango.ioc import server_manager

def sleep_forever():
    while True:
        time.sleep(1)

def run(processes, stop_evt, signals):
    child = mp.Process(target=server_manager._child, args=(sleep_forever,), daemon=True)
    child.start()
    processes.append(child)
    print(child.pid, flush=True)
    while True:
        time.sleep(0.1)

if __name__ == "__main__":
    server_manager._use_a_free_port_if_reserved = lambda: None
    server_manager._run = run
    sys.exit(server_manager.main())
"""


@pytest.mark.skipif(sys.platform != "win32", reason="CTRL_BREAK_EVENT: Windows only")
def test_ctrl_break_stops_the_launcher_and_its_children(tmp_path):
    """Windows: a process group is asked to stop with CTRL_BREAK_EVENT (SIGBREAK), as the
    SOLEIL injection twin stops each twin. It reaches the launcher and its children at once:
    the launcher stops them, in order, and exits with 0, as after SIGTERM; the children
    ignore it (server_manager._child)"""
    import os
    import subprocess

    import psutil

    script = tmp_path / "launcher.py"
    script.write_text(_LAUNCHER_WITH_ONE_CHILD)
    launcher = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True,
                                env={**os.environ, "TANGO_HOST": "localhost:1"},
                                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    child = psutil.Process(int(launcher.stdout.readline()))
    time.sleep(1.0)  # the child has installed its SIG_IGN

    launcher.send_signal(signal.CTRL_BREAK_EVENT)

    assert launcher.wait(15) == 0, "stopped by the signal, not ended by it"
    child.wait(5)
    assert not child.is_running()
