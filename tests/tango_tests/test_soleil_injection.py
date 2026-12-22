"""SOLEIL injection twin: the hand over (custom_facility/soleil_injection/handover) fired on
demand, a shot at a time, and what the launcher sets for it; without a running Tango system"""
from types import SimpleNamespace

import numpy as np
import pytest

from dt4acc.custom_facility.soleil_injection.handover import InjectionHandover, to_ring


class Ring:
    """stand in for the ring simulator device: what was injected"""

    def __init__(self):
        self.shots = []

    def Inject(self, state):
        self.shots.append(np.array(state, dtype=float))


def handover(exit_state):
    ring = Ring()
    return InjectionHandover(line_exit=lambda: exit_state, ring=ring), ring


def test_ring_state_is_line_state_plus_geometry():
    np.testing.assert_allclose(to_ring([1, 2, 3, 4, 5, 6], [1, 0, 0, 0, 0, 1]), [2, 2, 3, 4, 5, 7])


def test_a_shot_injects_the_beam_leaving_the_line():
    h, ring = handover([1e-4, 2e-4, 0, 0, 0, 0])
    h.set_geometry([-1e-3, 0, 0, 0, 0, 0])
    assert not ring.shots, "no shot yet: nothing injected"
    np.testing.assert_allclose(h.shot(), [-9e-4, 2e-4, 0, 0, 0, 0])
    (state,) = ring.shots
    np.testing.assert_allclose(state, [-9e-4, 2e-4, 0, 0, 0, 0])
    np.testing.assert_allclose(h.injected, state)
    np.testing.assert_allclose(h.line_exit, [1e-4, 2e-4, 0, 0, 0, 0])


def test_every_shot_injects_also_unchanged():
    """a shot is a shot: the ring tracks it again, as the BPMs are triggered again"""
    h, ring = handover([0.0] * 6)
    h.shot()
    h.shot()
    assert len(ring.shots) == 2


def test_geometry_acts_at_the_next_shot():
    h, ring = handover([0.0] * 6)
    h.set_geometry([1e-3, 0, 0, 0, 0, 0])
    assert not ring.shots
    h.shot()
    np.testing.assert_allclose(ring.shots[-1], [1e-3, 0, 0, 0, 0, 0])


@pytest.mark.parametrize("exit_state", [[], [float("nan")] * 6])
def test_no_beam_leaving_the_line_injects_nothing(exit_state):
    h, ring = handover(exit_state)
    assert h.shot() is None
    assert not ring.shots
    assert len(h.injected) == 0 and len(h.line_exit) == 0


def test_a_bunch_is_injected_without_the_particles_lost_in_the_line():
    nan = float("nan")
    leaving = [[1e-4, 0, 0, 0, 0, 0], [3e-4, 0, 0, 0, 0, 0], [nan] * 6]
    h, ring = handover(np.ravel(leaving))
    h.set_geometry([-1e-3, 0, 0, 0, 0, 0])
    np.testing.assert_allclose(h.shot(), [-8e-4, 0, 0, 0, 0, 0])
    (state,) = ring.shots
    np.testing.assert_allclose(state, [-9e-4, 0, 0, 0, 0, 0, -7e-4, 0, 0, 0, 0, 0])
    np.testing.assert_allclose(h.line_exit, [2e-4, 0, 0, 0, 0, 0])
    assert h.n_injected == 2


def test_all_lost_in_the_line_injects_nothing():
    h, ring = handover([float("nan")] * 12)
    assert h.shot() is None and not ring.shots and h.n_injected == 0


def test_shot_settings_off_by_default_and_as_the_paper():
    """the injection device's defaults: one particle, no jitter, no errors; the rms values,
    once enabled, as SOLEIL's study (IPAC'26 WEP5008, Table 1)"""
    pytest.importorskip("tango")
    from dt4acc.core.bl.line_shot import LineShot
    from dt4acc.custom_facility.soleil_injection import injection_device as d

    off = d.shot_settings(n_particles=1, emittance=d.EMITTANCE, sigma_delta=0, jitter_rms=[0] * 6,
                          errors_rms=[0] * 3, seed=1)
    shots = LineShot()
    shots.configure(**off)
    assert shots.is_trivial
    on = d.shot_settings(n_particles=1000, emittance=d.EMITTANCE, sigma_delta=0, jitter_rms=d.JITTER_RMS,
                         errors_rms=d.ERRORS_RMS, seed=1)
    shots.configure(**on)
    assert shots.jitter.entry == (20e-6, 2.5e-6, 2e-6, 1e-6)
    assert (shots.errors.gradient, shots.errors.quadrupole_roll, shots.errors.pulsed_field) == (0.01, 2e-4, 4.7e-4)
    assert shots.elements.gradient == ("Q10", "Q11", "Q12")


def test_geometry_needs_all_coordinates():
    h, _ = handover([0.0] * 6)
    with pytest.raises(ValueError):
        h.set_geometry([0.0] * 5)


def test_injection_device_shot_fires_the_line_then_injects():
    """the order of a shot: TL2's BPMs see the beam pass, then it enters the ring"""
    tango = pytest.importorskip("tango")  # noqa: F841
    from dt4acc.custom_facility.soleil_injection.injection_device import InjectionDevice

    calls = []
    h, ring = handover([1e-4, 0, 0, 0, 0, 0])
    ring.Inject = lambda state: calls.append("ring")
    line = SimpleNamespace(Fire=lambda: calls.append("line"))
    device = SimpleNamespace(_line_proxy=lambda: line, _handover=h)
    InjectionDevice.shot(device)
    assert calls == ["line", "ring"]


def test_only_the_injection_twin_injects_on_demand(monkeypatch):
    """its ring tracks only for a shot, its TL2's BPMs are single pass; the twins on
    their own are not (they do not get these variables), nor do they leak in"""
    from dt4acc.custom_facility.soleil_injection.utils.command_line_interface import (
        build_args_parser, ring_env, tl_env)

    monkeypatch.setenv("DT4ACC_SINGLE_PASS", "1")
    # the ring's inputs have no default
    args = build_args_parser().parse_args(["--ring-lattice", "ring.m", "--ring-setup", "ring.json"])
    ring, tl = ring_env(args), tl_env(args)
    assert ring["DT4ACC_ACCELERATOR_SETUP_FILE"] == "ring.json"
    assert ring["DT4ACC_TBT_ON_DEMAND"] == "1" and "DT4ACC_SINGLE_PASS" not in ring
    assert tl["DT4ACC_SINGLE_PASS"] == "1" and "DT4ACC_TBT_ON_DEMAND" not in tl


@pytest.mark.parametrize("single_pass, attributes", [("", ("orbit_x", "orbit_y")), ("1", ("shot_x", "shot_y"))])
def test_bpm_devices_follow_the_shot_in_single_pass(monkeypatch, single_pass, attributes):
    pytest.importorskip("tango")
    import importlib

    from dt4acc.custom_tango.ioc import mexec_config
    from dt4acc.custom_tango.ioc.devices import bpm_device

    monkeypatch.setenv("DT4ACC_SINGLE_PASS", single_pass)
    try:
        importlib.reload(mexec_config)
        assert importlib.reload(bpm_device).POSITION_ATTRIBUTES == attributes
    finally:
        monkeypatch.delenv("DT4ACC_SINGLE_PASS")
        importlib.reload(mexec_config)
        importlib.reload(bpm_device)


def test_simulator_device_unchanged_by_default(monkeypatch):
    """the other twins: the same device name as before"""
    import importlib

    from dt4acc.custom_tango.ioc import mexec_config

    monkeypatch.delenv("DT4ACC_SIM_DEVICE", raising=False)
    assert importlib.reload(mexec_config).SIMULATOR_DEVICE == "simulator/ringsimulator/ringsimulator"


def test_shot_loop_of_before_init_ends_without_a_shot():
    """Init sets the old events and makes new ones: the old thread must see its own, else it
    fires a shot nobody asked for and every later Inject fires twice"""
    pytest.importorskip("tango")
    import threading

    from dt4acc.custom_facility.soleil_injection.injection_device import InjectionDevice

    fired = []
    stop, shots = threading.Event(), threading.Event()
    device = SimpleNamespace(_stop=stop, _shots=shots, _connect=lambda: None, shot=lambda: fired.append(1))
    threads = [threading.Thread(target=InjectionDevice._shot_loop, args=(device, stop, shots), daemon=True),
               threading.Thread(target=InjectionDevice._loop, args=(device, stop), daemon=True)]
    for thread in threads:
        thread.start()
    device._stop, device._shots = threading.Event(), threading.Event()  # init_device
    stop.set(), shots.set()                                             # delete_device
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()
    assert not fired


def test_injection_device_keeps_its_proxies(monkeypatch):
    pytest.importorskip("tango")
    from dt4acc.custom_facility.soleil_injection import injection_device as d

    created = []

    def device_proxy(name):
        created.append(name)
        return SimpleNamespace(set_timeout_millis=lambda _: None)

    monkeypatch.setattr(d, "DeviceProxy", device_proxy)
    device = SimpleNamespace(_ring=None, _line=None, _proxies_lock=d.InjectionDevice._proxies_lock,
                             _new_proxy=d.InjectionDevice._new_proxy)
    for _ in range(3):
        d.InjectionDevice._ring_proxy(device)
        d.InjectionDevice._line_proxy(device)
    assert created == [d.RING_SIM_DEV, d.TL_SIM_DEV]


def test_launcher_waits_for_the_twins_to_stop():
    """a twin needs some seconds to stop its own processes; one that does not stop is killed"""
    import subprocess
    import sys
    import time

    from dt4acc.custom_facility.soleil_injection.run_soleil_injection_twin import popen_options, stop_processes

    def start(on_sigterm):
        # Windows asks a twin to stop with CTRL_BREAK_EVENT, seen as SIGBREAK
        stop_signal = "SIGBREAK" if sys.platform == "win32" else "SIGTERM"
        process = subprocess.Popen(
            [sys.executable, "-c", "import signal, sys, time\n"
             f"signal.signal(signal.{stop_signal}, lambda *_: {on_sigterm})\n"
             "print('up', flush=True)\nwhile True: time.sleep(0.1)"],
            stdout=subprocess.PIPE, **popen_options())
        process.stdout.readline()
        return process

    slow = start("(time.sleep(3), sys.exit(7))")
    t0 = time.monotonic()
    stop_processes([slow])
    assert slow.returncode == 7 and time.monotonic() - t0 < 10, "ended by itself, no longer waited for"
    stuck = start("None")
    stop_processes([stuck], timeout_s=1)
    assert stuck.wait(5) == (1 if sys.platform == "win32" else -9)  # taskkill /F: exit code 1


def test_launcher_kills_a_stuck_twin_with_its_processes():
    import subprocess
    import sys
    import time
    from pathlib import Path

    from dt4acc.custom_facility.soleil_injection.run_soleil_injection_twin import popen_options, stop_processes

    if not sys.platform.startswith("linux"):
        pytest.skip("looks at /proc")
    twin = subprocess.Popen(
        [sys.executable, "-c", "import signal, subprocess, sys, time\n"
         "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
         "print(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']).pid, flush=True)\n"
         "time.sleep(60)"], stdout=subprocess.PIPE, **popen_options())
    server = Path("/proc") / twin.stdout.readline().decode().strip() / "stat"
    stop_processes([twin], timeout_s=1)
    end = time.monotonic() + 5
    while server.exists() and server.read_text().split()[2] != "Z" and time.monotonic() < end:
        time.sleep(0.05)
    assert not server.exists() or server.read_text().split()[2] == "Z"


def test_launcher_stops_the_processes_of_a_twin_whose_launcher_ended():
    """a twin's launcher that crashed or was killed leaves its servers running: they are
    stopped as well"""
    import subprocess
    import sys
    import time
    from pathlib import Path

    from dt4acc.custom_facility.soleil_injection.run_soleil_injection_twin import popen_options, stop_processes

    if not sys.platform.startswith("linux"):
        pytest.skip("looks at /proc")
    twin = subprocess.Popen(
        [sys.executable, "-c", "import subprocess, sys\n"
         "print(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']).pid, flush=True)"],
        stdout=subprocess.PIPE, **popen_options())
    server = Path("/proc") / twin.stdout.readline().decode().strip() / "stat"
    twin.wait(5)
    assert server.exists(), "the twin's server outlives its launcher"
    t0 = time.monotonic()
    stop_processes([twin], timeout_s=5)
    end = time.monotonic() + 5
    while server.exists() and server.read_text().split()[2] != "Z" and time.monotonic() < end:
        time.sleep(0.05)
    assert not server.exists() or server.read_text().split()[2] == "Z"
    assert time.monotonic() - t0 < 5, "stopped, not left to the timeout"


def test_launcher_stops_the_other_twins_when_one_can_not_be_asked(monkeypatch):
    """a failed stop request (the process ended meanwhile, no console on Windows) kills that
    twin and goes on with the others"""
    from dt4acc.custom_facility.soleil_injection import run_soleil_injection_twin as launcher

    class Twin:
        def __init__(self, pid):
            self.pid, self.returncode = pid, None

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode

    twins = [Twin(1), Twin(2)]
    asked, killed = [], []

    def ask(process):
        if process.pid == 1:
            raise ProcessLookupError("gone")
        asked.append(process.pid)
        process.returncode = 0

    def kill(process):
        killed.append(process.pid)
        process.returncode = -9

    monkeypatch.setattr(launcher, "_ask_to_stop", ask)
    monkeypatch.setattr(launcher, "_kill", kill)
    monkeypatch.setattr(launcher, "_running", lambda process: process.returncode is None)
    launcher.stop_processes(twins, timeout_s=1)
    assert asked == [2] and killed == [1]


def test_launcher_exits_with_1_when_a_twin_ends(monkeypatch):
    """as server_manager: 1 when a process died, 0 when asked to stop"""
    from types import SimpleNamespace

    from dt4acc.custom_facility.soleil_injection import run_soleil_injection_twin as launcher

    args = SimpleNamespace(ring_lattice="r.m", tango_host="h:1", ring_port=1, tl_lattice="t.m",
                           tl_twiss_in="t.json", tl_port=2)
    monkeypatch.setattr(launcher, "build_args_parser", lambda: SimpleNamespace(parse_args=lambda: args))
    monkeypatch.setattr(launcher, "ring_env", lambda _: {})
    monkeypatch.setattr(launcher, "tl_env", lambda _: {})
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **k: SimpleNamespace(poll=lambda: 1, pid=0))
    monkeypatch.setattr(launcher, "stop_processes", lambda processes: None)
    monkeypatch.setattr(launcher.signal, "signal", lambda *a: None)
    monkeypatch.setattr(launcher, "kill_twins_with_this_launcher", lambda: None)  # not pytest in the job
    assert launcher.main() == 1


def test_launcher_passes_no_preexec_fn_on_windows(monkeypatch):
    """Popen refuses it there"""
    import subprocess

    from dt4acc.custom_facility.soleil_injection import run_soleil_injection_twin as launcher

    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    assert launcher.popen_options() == dict(creationflags=0x200)


def test_launcher_gives_the_free_port_to_the_twin_and_to_the_injection_device(monkeypatch):
    """Windows: a reserved port replaced by a free one (mexec_config.free_port_if_reserved),
    before the twins start: TL2's engine and the injection device get the same port"""
    from types import SimpleNamespace

    from dt4acc.custom_facility.soleil_injection import run_soleil_injection_twin as launcher

    args = SimpleNamespace(ring_lattice="r.m", tango_host="h:1", ring_port=50200, tl_lattice="t.m",
                           tl_twiss_in="t.json", tl_port=50210)
    started = []

    def popen(command, env=None, **_):
        started.append((command, env))
        return SimpleNamespace(poll=lambda: 1, pid=0)

    monkeypatch.setattr(launcher, "free_port_if_reserved", lambda port: 58046 if port == 50210 else port)
    monkeypatch.setattr(launcher, "build_args_parser", lambda: SimpleNamespace(parse_args=lambda: args))
    monkeypatch.setattr(launcher, "ring_env", lambda _: {})
    monkeypatch.setattr(launcher, "tl_env", lambda _: {})
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    monkeypatch.setattr(launcher, "stop_processes", lambda processes: None)
    monkeypatch.setattr(launcher.signal, "signal", lambda *a: None)
    monkeypatch.setattr(launcher, "kill_twins_with_this_launcher", lambda: None)  # not pytest in the job
    launcher.main()
    (ring, _), (tl, _), (_, injection_env) = started
    assert ring[ring.index("--port") + 1] == "50200"
    assert tl[tl.index("--port") + 1] == "58046"
    assert injection_env["DT4ACC_TL_MEXEC_PORT"] == "58046"


#: a launcher that puts itself in the job, then starts a twin (here a sleeping process)
_LAUNCHER_IN_ITS_JOB = """
import subprocess, sys
from dt4acc.custom_facility.soleil_injection import run_soleil_injection_twin as launcher

launcher.kill_twins_with_this_launcher()
twin = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], **launcher.popen_options())
print(twin.pid, flush=True)
twin.wait()
"""


def test_a_killed_launcher_takes_its_twins_with_it(tmp_path):
    """Windows: the launcher killed (TerminateProcess), its cleanup cannot run: its twins
    end anyway, through its job object (Linux: _die_with_parent)"""
    import subprocess
    import sys

    if sys.platform != "win32":
        pytest.skip("Windows job object")
    psutil = pytest.importorskip("psutil")
    script = tmp_path / "launcher.py"
    script.write_text(_LAUNCHER_IN_ITS_JOB)
    launcher = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    twin = psutil.Process(int(launcher.stdout.readline()))
    try:
        launcher.kill()
        launcher.wait(5)
        twin.wait(10)
        assert not twin.is_running()
    finally:
        if twin.is_running():
            twin.kill()
