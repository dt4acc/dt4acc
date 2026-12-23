"""A launcher killed hard takes its children with it.

SIGKILL on Linux, TerminateProcess on Windows (a crash, the Task Manager or an IDE's stop
button do the same): the launcher's cleanup cannot run. Its children (MexecService, Tango
servers) end anyway: die_with_parent on Linux, the launcher's job object on Windows
(custom_tango/ioc/die_with_launcher.py). No Tango server needed.
"""

import os
import signal
import subprocess
import sys

import pytest

pytest.importorskip("tango")  # server_manager imports it

from dt4acc.custom_tango.ioc import die_with_launcher  # noqa: E402

#: server_manager.main() whose _run() starts two children as the real ones (_child), waits
#: until both run their target (killed earlier, a spawned child dies of it while it starts),
#: prints their pids, then waits to be killed
_LAUNCHER_WITH_TWO_CHILDREN = """
import multiprocessing as mp, os, sys, time
from dt4acc.custom_tango.ioc import server_manager

def sleep_forever(ready):
    open(ready, "w").close()
    while True:
        time.sleep(1)

def run(processes, stop_evt, signals):
    marks = [os.path.join(sys.argv[1], f"child{i}") for i in range(2)]
    for mark in marks:
        child = mp.Process(target=server_manager._child, args=(sleep_forever, mark), daemon=True)
        child.start()
        processes.append(child)
    deadline = time.monotonic() + 30
    while not all(os.path.exists(mark) for mark in marks):
        if time.monotonic() > deadline:  # the children did not start: no pids, the test fails
            return 1
        time.sleep(0.1)
    print(" ".join(str(p.pid) for p in processes), flush=True)
    while True:
        time.sleep(0.1)

if __name__ == "__main__":
    if len(sys.argv) > 2:
        mp.set_start_method(sys.argv[2])
    server_manager._use_a_free_port_if_reserved = lambda: None
    server_manager._run = run
    sys.exit(server_manager.main())
"""


def _start_launcher(tmp_path, start_method):
    """the launcher, and its two children once they run their target"""
    psutil = pytest.importorskip("psutil")
    script = tmp_path / "launcher.py"
    script.write_text(_LAUNCHER_WITH_TWO_CHILDREN)
    launcher = subprocess.Popen([sys.executable, str(script), str(tmp_path), start_method],
                                stdout=subprocess.PIPE, text=True, env={**os.environ, "TANGO_HOST": "localhost:1"})
    children = [psutil.Process(int(pid)) for pid in launcher.stdout.readline().split()]
    assert len(children) == 2
    return launcher, children


@pytest.mark.skipif(not (sys.platform == "win32" or sys.platform.startswith("linux")),
                    reason="job object (Windows) or PR_SET_PDEATHSIG (Linux)")
def test_a_launcher_killed_hard_takes_its_children_with_it(tmp_path):
    psutil = pytest.importorskip("psutil")
    launcher, children = _start_launcher(tmp_path, "spawn" if sys.platform == "win32" else "fork")
    try:
        launcher.kill()  # SIGKILL / TerminateProcess: no cleanup
        launcher.wait(5)
        gone, alive = psutil.wait_procs(children, timeout=10)
        assert alive == []
    finally:
        for child in children:
            if child.is_running():
                child.kill()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="forkserver: Linux")
def test_a_launcher_asked_for_a_fork_server_still_forks_its_children(tmp_path):
    """Python 3.14's default on Linux is a fork server: it would be the children's parent,
    and outlive the launcher killed hard. The launcher forks them anyway"""
    psutil = pytest.importorskip("psutil")
    launcher, children = _start_launcher(tmp_path, "forkserver")
    try:
        assert all(child.ppid() == launcher.pid for child in children)
        launcher.kill()
        launcher.wait(5)
        gone, alive = psutil.wait_procs(children, timeout=10)
        assert alive == []
    finally:
        launcher.kill()  # a failed check comes before the kill
        for child in children:
            if child.is_running():
                child.kill()


def test_the_launcher_forks_its_children_on_linux_only(monkeypatch):
    from dt4acc.custom_tango.ioc import server_manager
    calls = []
    monkeypatch.setattr(server_manager.mp, "get_start_method", lambda allow_none=False: "spawn")
    monkeypatch.setattr(server_manager.mp, "set_start_method",
                        lambda method, force=False: calls.append((method, force)))
    monkeypatch.setattr(server_manager.sys, "platform", "linux")
    server_manager._fork_children_on_linux()
    assert calls == [("fork", True)]
    calls.clear()
    for platform in ("win32", "darwin"):
        monkeypatch.setattr(server_manager.sys, "platform", platform)
        server_manager._fork_children_on_linux()
    assert calls == []


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG: Linux only")
def test_a_child_whose_launcher_already_ended_stops_at_once():
    """the launcher may end between the child's start and its prctl: the child sees it has
    another parent than the launcher's pid it was given, and stops"""
    not_the_parent = os.getpid() + 1_000_000
    child = subprocess.run(
        [sys.executable, "-c",
         "import time; from dt4acc.custom_tango.ioc.die_with_launcher import die_with_parent; "
         f"die_with_parent({not_the_parent}); time.sleep(30)"],
        timeout=20)
    assert child.returncode == -signal.SIGTERM


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG: Linux only")
def test_a_child_of_a_living_launcher_keeps_running():
    child = subprocess.run(
        [sys.executable, "-c",
         "import os; from dt4acc.custom_tango.ioc.die_with_launcher import die_with_parent; "
         "die_with_parent(os.getppid()); print('running')"],
        capture_output=True, text=True, timeout=20)
    assert child.returncode == 0
    assert child.stdout.strip() == "running"


@pytest.mark.skipif(sys.platform == "win32", reason="the job object is Windows only")
def test_no_job_object_outside_windows():
    assert die_with_launcher.kill_children_with_this_process() is False


@pytest.mark.skipif(sys.platform == "win32", reason="the prctl is Linux only")
def test_die_with_parent_does_nothing_on_other_platforms(monkeypatch):
    monkeypatch.setattr(die_with_launcher.sys, "platform", "darwin")
    die_with_launcher.die_with_parent(1)  # not this process's parent: would stop it on Linux
