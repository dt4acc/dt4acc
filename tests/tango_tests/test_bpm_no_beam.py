"""
test_bpm_no_beam.py
===================
Beam loss on the BPMs (no running twin needed).

The optics calculation fails (no closed orbit, the ring simulator in ALARM):
the view calls the simulator's ``push_no_beam``; orbit_x / orbit_y and the
BPM spectra become NaN, their lengths kept, and every BPM device reads NaN
positions and a sum of 0, until an orbit is found again. Before, the view
pushed a one-element ``[0.0]`` orbit and the BPMs kept the last orbit
(SumSA = 1).
"""
import asyncio
import math
import os
import socket
import time
from types import SimpleNamespace

import numpy as np
import pytest

tango = pytest.importorskip("tango")
from tango.test_context import MultiDeviceTestContext  # noqa: E402

from dt4acc.custom_tango.views import calculation_result_view  # noqa: E402

ORBIT_INDEX = 3
N_ELEMENTS = 6
ORBIT_X = np.arange(N_ELEMENTS) * 1e-4   # [m]; at the BPM: 3e-4
ORBIT_Y = -ORBIT_X
M2MM = 1e3


# --- the view: what it sends to the simulator device
class RecordingProxy:
    calls: list = []

    def __init__(self, name):
        self.name = name

    def set_timeout_millis(self, ms):
        pass

    def command_inout(self, cmd, value=None):
        RecordingProxy.calls.append((cmd, value))

    def write_attribute(self, name, value):
        RecordingProxy.calls.append(("write " + name, value))


@pytest.fixture
def calls(monkeypatch):
    RecordingProxy.calls = []
    monkeypatch.setattr(calculation_result_view, "DeviceProxy", RecordingProxy)
    return RecordingProxy.calls


def _view():
    return calculation_result_view.CalculationResultView(prefix="")


def test_push_invalid_publishes_no_beam(calls):
    asyncio.run(_view().push_invalid())
    commands = [c for c, _ in calls]
    assert "push_no_beam" in commands
    assert "push_orbit_x" not in commands and "push_orbit_y" not in commands, \
        "a one-element orbit would leave the BPMs on the last orbit"


def test_orbit_and_bpm_spectra_keep_nan(calls):
    orbit = SimpleNamespace(names=["D1", "BPM_001", "FBPM_001", "Q1"],
                            x=[0.0, math.nan, 1e-4, math.inf], y=[0.0, math.nan, -1e-4, 0.0])
    asyncio.run(_view().push_orbit(orbit))
    sent = dict(calls)
    assert math.isnan(sent["push_orbit_x"][1]) and math.isinf(sent["push_orbit_x"][3])
    assert sent["push_bpm_names"] == ["BPM_001", "FBPM_001"]
    assert math.isnan(sent["push_bpm_x"][0]) and sent["push_bpm_x"][1] == 1e-4
    assert math.isnan(sent["push_bpm_y"][0])
    assert not [c for c, _ in calls if c.startswith("write ")], "a written attribute refuses NaN"


def test_twiss_still_sanitized():
    assert calculation_result_view.to_float_list([math.nan, 1.0]) == [0.0, 1.0]
    assert math.isnan(calculation_result_view.to_float_list([math.nan], sanitize=False)[0])


# --- the simulator device and a BPM device, in a Tango test context
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def ring_and_bpm(tmp_path_factory):
    """The real RingSimulatorDevice and a BPMDevice, in a server process of their own:
    in this process, the simulator would outlive its context and answer the BPM
    devices of the next test contexts (test_turn_by_turn). The server process
    takes its settings from the environment: an empty catalogue (no RF cavity),
    and the simulator's name for the BPM device (a real name would reach a twin
    running on this machine)."""
    from dt4acc.custom_tango.ioc.devices import bpm_device, virtual_devices

    port = _free_port()
    ring_sim_name = f"tango://127.0.0.1:{port}/test/ringsim/no-beam#dbase=no"
    catalogue = tmp_path_factory.mktemp("no_beam") / "accelerator_setup.json"
    catalogue.write_text("[]")
    environment = {"DT4ACC_ACCELERATOR_SETUP_FILE": str(catalogue), "DT4ACC_SIM_DEVICE": ring_sim_name}
    saved = {name: os.environ.get(name) for name in environment}
    os.environ.update(environment)
    # the catalogue and the simulator's name are read when their modules are imported (already
    # done here): a server process forked from this one (Linux) keeps them, a spawned one
    # (Windows) reads the environment again
    from dt4acc.config.data import querries
    from dt4acc.custom_tango.ioc import mexec_config
    names = pytest.MonkeyPatch()
    names.setattr(querries, "_DATA_FILE", catalogue)
    names.setattr(querries, "_DATA", None)
    for module, constant in ((mexec_config, "SIMULATOR_DEVICE"), (virtual_devices, "RING_SIM_DEV"),
                             (bpm_device, "RING_SIM_DEV"), (calculation_result_view, "SIMULATOR_DEVICE")):
        names.setattr(module, constant, ring_sim_name)
    devices_info = [
        {"class": virtual_devices.RingSimulatorDevice, "devices": [{"name": "test/ringsim/no-beam"}]},
        {"class": bpm_device.BPMDevice,
         "devices": [{"name": "test/bpm/no-beam",
                      "properties": {"lattice_id": "BPM_001", "orbit_index": ORBIT_INDEX}}]},
    ]
    try:
        with MultiDeviceTestContext(devices_info, process=True, host="127.0.0.1", port=port) as context:
            bpm = context.get_device("test/bpm/no-beam")
            bpm.ping()  # its always_executed_hook subscribes to the orbit
            yield tango.DeviceProxy(ring_sim_name), bpm
    finally:
        names.undo()
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _wait(predicate, timeout_s=10.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _publish_orbit(ring_sim):
    ring_sim.command_inout("push_orbit_x", ORBIT_X)
    ring_sim.command_inout("push_orbit_y", ORBIT_Y)
    ring_sim.command_inout("push_bpm_names", ["BPM_001"])
    ring_sim.command_inout("push_bpm_x", [ORBIT_X[ORBIT_INDEX]])
    ring_sim.command_inout("push_bpm_y", [ORBIT_Y[ORBIT_INDEX]])


def _reads_orbit(bpm) -> bool:
    return (bpm.SumSA == 1.0 and bpm.XPosSA == pytest.approx(ORBIT_X[ORBIT_INDEX] * M2MM)
            and bpm.YPosSA == pytest.approx(ORBIT_Y[ORBIT_INDEX] * M2MM))


def _reads_no_beam(bpm) -> bool:
    return (bpm.SumSA == 0.0 and bpm.SumFA == 0.0
            and all(math.isnan(v) for v in (bpm.XPosSA, bpm.YPosSA, bpm.XPosFA, bpm.YPosFA, bpm.x, bpm.y)))


def test_bpm_reads_the_orbit(ring_and_bpm):
    ring_sim, bpm = ring_and_bpm
    _publish_orbit(ring_sim)
    assert _wait(lambda: _reads_orbit(bpm))


def test_no_beam_nan_positions_and_sum_0(ring_and_bpm):
    ring_sim, bpm = ring_and_bpm
    _publish_orbit(ring_sim)
    assert _wait(lambda: _reads_orbit(bpm))
    ring_sim.command_inout("push_no_beam")
    assert _wait(lambda: _reads_no_beam(bpm)), \
        f"SumSA={bpm.SumSA} XPosSA={bpm.XPosSA}: the BPM kept the last orbit"
    orbit_x = ring_sim.read_attribute("orbit_x").value
    assert len(orbit_x) == N_ELEMENTS and np.all(np.isnan(orbit_x)), "lengths kept, all NaN"
    assert np.all(np.isnan(ring_sim.read_attribute("bpm_x_attr").value))
    assert np.all(np.isnan(ring_sim.read_attribute("bpm_y_attr").value))
    assert list(ring_sim.read_attribute("bpm_names_attr").value) == ["BPM_001"]
    # an orbit again (Reset / Reinit): the BPM follows it
    _publish_orbit(ring_sim)
    assert _wait(lambda: _reads_orbit(bpm))


def test_an_orbit_too_short_is_no_beam(ring_and_bpm):
    ring_sim, bpm = ring_and_bpm
    _publish_orbit(ring_sim)
    assert _wait(lambda: _reads_orbit(bpm))
    ring_sim.command_inout("push_orbit_x", [0.0])
    ring_sim.command_inout("push_orbit_y", [0.0])
    assert _wait(lambda: _reads_no_beam(bpm))
    _publish_orbit(ring_sim)
    assert _wait(lambda: _reads_orbit(bpm))


def test_bpm_spectra_are_read_only(ring_and_bpm):
    ring_sim, _ = ring_and_bpm
    for name in ("bpm_names_attr", "bpm_x_attr", "bpm_y_attr"):
        assert ring_sim.get_attribute_config(name).writable == tango.AttrWriteType.READ, name


# --- the simulator itself, on its heartbeat while the beam is lost
class SimulatorStandIn:
    """what RingSimulatorDevice._ensure_no_beam uses of the device"""

    def __init__(self, orbit):
        self._orbit_x = np.array(orbit, dtype=float)
        self._orbit_y = -self._orbit_x
        self.pushed = 0

    def push_no_beam(self):
        self.pushed += 1
        self._orbit_x = np.full(len(self._orbit_x), math.nan)
        self._orbit_y = np.full(len(self._orbit_y), math.nan)


def test_heartbeat_publishes_no_beam_once():
    """push_invalid's push_no_beam was lost: the simulator's heartbeat pushes it, once"""
    from dt4acc.custom_tango.ioc.devices.virtual_devices import RingSimulatorDevice

    sim = SimulatorStandIn(ORBIT_X)
    for _ in range(3):
        RingSimulatorDevice._ensure_no_beam(sim)
    assert sim.pushed == 1
    assert np.isnan(sim._orbit_x).all() and len(sim._orbit_x) == N_ELEMENTS


def test_heartbeat_nothing_to_push_without_an_orbit():
    from dt4acc.custom_tango.ioc.devices.virtual_devices import RingSimulatorDevice

    sim = SimulatorStandIn([])
    RingSimulatorDevice._ensure_no_beam(sim)
    assert sim.pushed == 0
