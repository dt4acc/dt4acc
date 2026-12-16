"""Turn by turn data of the Tango twins (custom_tango/ioc/turn_by_turn)

* the physics engine's service on the SOLEIL II lattice: the BPMs from the
  device database, a beam off the closed orbit oscillates with the tunes,
  tracked again only after a change (skipped without the SOLEIL files)
* the ring simulator's follower, with the service in process
* a BPM device as SOLEIL II's Libera devices (XPosDDC / YPosDDC, XPosTDP /
  YPosTDP, XPosSA / YPosSA, XPosFA / YPosFA in mm, Sum*, DDBufferSize), served in a Tango test context (no database), next
  to a stand in for the ring simulator
"""
import os
import threading
from pathlib import Path

import numpy as np
import pytest

from dt4acc.config.data.querries import configure_data_file, get_bpms, get_data_file
from dt4acc.core.bl.handle_lattice import lattice_loader
from dt4acc.custom_tango.ioc.turn_by_turn import M2MM, MAX_TURNS, TurnByTurnFollower, TurnByTurnService
from dt4acc_lib.pyat_simulator.accelerator_simulator import PyATAcceleratorSimulator
from dt4acc_lib.pyat_simulator.simulator_backend import SimulatorBackend

#: the files the SOLEIL twin runs with (custom_facility/soleil/utils/command_line_interface)
SOLEIL_DATA = Path(os.environ.get("DT4ACC_SOLEIL_DATA", Path.home() / "Documents" / "dt4acc_config_data"))
SOLEIL_LATTICE = SOLEIL_DATA / "SOLEIL_II_V3635_STAB_SYM1_SB3_MULT7_4SX60_V001_Nomenclature.m"
SOLEIL_SETUP = SOLEIL_DATA / "accelerator_setup.json"


def peak_tune(signal) -> float:
    s = np.asarray(signal) - np.mean(signal)
    n = 16 * len(s)
    return np.fft.rfftfreq(n)[np.argmax(np.abs(np.fft.rfft(s * np.hanning(len(s)), n)))]


@pytest.fixture(scope="module")
def soleil_service():
    if not (SOLEIL_LATTICE.exists() and SOLEIL_SETUP.exists()):
        pytest.skip(f"SOLEIL lattice / device database not found in {SOLEIL_DATA}")
    previous = get_data_file()
    configure_data_file(SOLEIL_SETUP)
    try:
        lattice_loader.set_lattice_file(SOLEIL_LATTICE)
        backend = SimulatorBackend(name="soleil", acc=PyATAcceleratorSimulator(at_lattice=lattice_loader.load()))
        yield TurnByTurnService(backend)
    finally:
        configure_data_file(previous)


def test_soleil_bpms_from_the_device_database(soleil_service):
    ids = soleil_service.tbt.monitors
    # SOLEIL's values stay out of the repository: compared with its device database
    in_db = {bpm["uuid"] for bpm in get_bpms()}
    assert len(ids) > 0 and set(ids) <= in_db


@pytest.mark.parametrize("plane", [0, 1])
def test_soleil_oscillates_with_the_tunes(soleil_service, plane):
    offset = [1e-4, 0, 0, 0, 0, 0] if plane == 0 else [0, 0, 1e-4, 0, 0, 0]
    soleil_service.configure(offset, 128)
    summary = soleil_service.update()
    assert summary["n_turns"] == 128 and summary["survived"][-1] == 1
    xy = np.asarray(soleil_service.at(summary["bpm_ids"][0]))
    signal = xy[:128] if plane == 0 else xy[128:256]
    np.testing.assert_array_equal(xy[256:], 1), "x, y, then the particles there"
    _, ring_data, _ = soleil_service.tbt.backend.acc.acc.get_optics()
    q = ring_data.tune[plane]
    assert peak_tune(signal) == pytest.approx(min(q, 1 - q), abs=2e-3)


def test_soleil_tracks_again_only_after_a_change(soleil_service):
    soleil_service.configure([1e-4, 0, 1e-4, 0, 0, 0], 16)
    generation = soleil_service.update()["generation"]
    assert soleil_service.update()["generation"] == generation, "nothing changed"
    soleil_service.configure([2e-4, 0, 1e-4, 0, 0, 0], 16)
    assert soleil_service.update()["generation"] == generation + 1


class InProcessProxy:
    """the physics engine's SyncMexecProxy, for the follower, without processes"""

    def __init__(self, service: TurnByTurnService):
        self.service = service

    def sync_tbt_configure(self, offset, n_turns):
        self.service.configure(offset, n_turns)

    def sync_tbt_update(self):
        return self.service.update()

    def sync_tbt_at(self, bpm_id):
        return self.service.at(bpm_id)

    def sync_tbt_inject(self, start, n_turns):
        return self.service.inject(start, n_turns)


def test_soleil_inject_tracks_the_shot_from_its_start(soleil_service):
    """a shot: the injected beam's absolute start, against the closed orbit as it is now;
    a new result every shot, also when nothing changed"""
    offset = np.array([1e-4, 0, -1e-4, 0, 0, 0])
    start = soleil_service.tbt.closed_orbit() + offset
    summary = soleil_service.inject(list(start), 16)
    np.testing.assert_allclose(summary["start"], start, atol=1e-15)
    np.testing.assert_allclose(summary["offset"], offset, atol=1e-15)
    assert summary["n_turns"] == 16 and summary["survived"][-1] == 1
    assert soleil_service.inject(list(start), 16)["generation"] == summary["generation"] + 1
    with pytest.raises(ValueError):
        soleil_service.inject([0.0] * 5, 16)


def test_soleil_inject_a_bunch(soleil_service):
    """a bunch, one particle after the other: tracked together, the BPMs see their
    centroid, the sum the particles left; offset: of the centroid"""
    co = soleil_service.tbt.closed_orbit()
    spread = np.array([[1e-5, 0, 0, 0, 0, 0], [-1e-5, 0, 0, 0, 0, 0], [0, 0, 1e-5, 0, 0, 0], [0, 0, -1e-5, 0, 0, 0]])
    lost = np.array([[5e-2, 0, 0, 0, 0, 0]])  # far outside the acceptance
    particles = co + np.vstack([spread, lost])
    summary = soleil_service.inject(list(particles.ravel()), 4)
    np.testing.assert_allclose(summary["offset"], particles.mean(axis=0) - co, atol=1e-15)
    assert summary["survived"][-1] == 4, "the far particle is lost"
    xy = np.asarray(soleil_service.at(summary["bpm_ids"][0]))
    assert len(xy) == 3 * 4 and xy[-1] == 4, "x, y, then the particles there: 4 at the last turn"
    for values in ([0.0] * 7, [float("nan")] * 6, []):
        with pytest.raises(ValueError):
            soleil_service.inject(values, 4)


def test_follower_on_demand_tracks_only_shots(soleil_service):
    news = []
    arrived = threading.Event()

    def on_new(summary):
        news.append(summary)
        arrived.set()

    follower = TurnByTurnFollower(proxy=lambda: InProcessProxy(soleil_service), on_new=on_new, on_demand=True)
    follower.set_n_turns(8)
    follower.set_offset([2e-4, 0, 0, 0, 0, 0])
    follower.request()  # as the heartbeat
    assert not arrived.wait(1.0) and follower.count == 0, "no shot: nothing tracked"

    start = list(soleil_service.tbt.closed_orbit() + np.array([0, 0, 1e-4, 0, 0, 0]))
    follower.inject(start)
    assert arrived.wait(30) and follower.count == 1
    assert news[-1]["n_turns"] == 8, "the turns set before act at the shot"
    np.testing.assert_allclose(news[-1]["start"], start, atol=1e-15)
    with pytest.raises(ValueError):
        follower.inject([0.0] * 5)


def test_follower_publishes_new_results(soleil_service):
    news = []
    arrived = threading.Event()

    def on_new(summary):
        news.append(summary)
        arrived.set()

    follower = TurnByTurnFollower(proxy=lambda: InProcessProxy(soleil_service), on_new=on_new)
    follower.set_n_turns(32)
    assert arrived.wait(30) and follower.count == 1 and news[-1]["n_turns"] == 32
    xy = follower.at(news[-1]["bpm_ids"][5])
    assert len(xy) == 3 * 32, "x, y, the particles there"
    with pytest.raises(ValueError):
        follower.set_n_turns(MAX_TURNS + 1)
    with pytest.raises(ValueError):
        follower.set_offset([0.0] * 5)


def test_tracking_runs_on_the_service_loop(monkeypatch):
    """pyAT's tracking is not thread safe: all use of the lattice on one thread (the service
    loop), turn by turn too, else optics and tracking in two threads crash the physics engine"""
    import asyncio
    from types import SimpleNamespace

    from dt4acc.custom_tango.ioc import sync_mexec_proxy, turn_by_turn

    threads = []

    class Service:
        def __init__(self, backend):
            pass

        def update(self):
            threads.append(threading.current_thread())
            return {}

    monkeypatch.setattr(turn_by_turn, "TurnByTurnService", Service)
    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()
    try:
        proxy = sync_mexec_proxy.SyncMexecProxy(mexec=object(), service_loop=loop)
        monkeypatch.setattr(proxy, "mexec", SimpleNamespace(backend=SimpleNamespace(acc=SimpleNamespace(is_ring=True))))
        proxy.sync_tbt_update()
    finally:
        loop.call_soon_threadsafe(loop.stop)
        loop_thread.join()
    assert threads == [loop_thread]


# --- BPM device, in a Tango test context
tango = pytest.importorskip("tango")
from tango.server import Device, attribute, command  # noqa: E402
from tango.test_context import MultiDeviceTestContext  # noqa: E402

from dt4acc.custom_tango.ioc.devices.bpm_noise import BpmNoiseSettings  # noqa: E402

N_TURNS = 8
#: x, then y [m]
XY = np.concatenate([np.arange(N_TURNS) * 1e-4, -np.arange(N_TURNS) * 1e-4])
#: the particles there, turn after turn: lost after turn 5
SURVIVED = np.array([1.0] * 5 + [0.0] * (N_TURNS - 5))


class RingSimulatorStandIn(BpmNoiseSettings):
    """the ring simulator's turn by turn interface, with a fixed result, and its BPM noise settings"""

    def init_device(self):
        super().init_device()
        self._bpm_noise()
        self._n_turns = N_TURNS
        self._count = 1

    @attribute(dtype=int, access=tango.AttrWriteType.READ_WRITE)
    def tbt_n_turns(self):
        return self._n_turns

    @tbt_n_turns.write
    def tbt_n_turns(self, value):
        self._n_turns = value
        self._count += 1

    @attribute(dtype=int)
    def tbt_count(self):
        return self._count

    @command(dtype_in=str, dtype_out=(float,))
    def TurnByTurnAt(self, bpm_id):
        assert bpm_id == "TEST_BPM"
        return np.concatenate([XY, SURVIVED])


@pytest.fixture(scope="module")
def bpm_device():
    from dt4acc.custom_tango.ioc.devices import bpm_device as module

    devices_info = [
        {"class": RingSimulatorStandIn, "devices": [{"name": "test/ringsim/1"}]},
        {"class": module.BPMDevice,
         "devices": [{"name": "test/bpm/1", "properties": {"lattice_id": "TEST_BPM", "orbit_index": 3}}]},
    ]
    # from before the BPM device starts: with its real name it would reach a twin
    # running on this machine (TANGO_HOST, /etc/tangorc)
    module_ring_sim, module.RING_SIM_DEV = module.RING_SIM_DEV, "tango://localhost:1/no/ring/simulator#dbase=no"
    try:
        with MultiDeviceTestContext(devices_info, process=False) as context:
            ring_sim = context.get_device_access("test/ringsim/1")
            # the BPM device finds the ring simulator under this name (no database)
            module.RING_SIM_DEV = ring_sim
            yield context.get_device("test/bpm/1"), ring_sim
    finally:
        module.RING_SIM_DEV = module_ring_sim


@pytest.mark.parametrize("source", ["DDC", "TDP"])
def test_bpm_turn_by_turn_in_mm(bpm_device, source):
    bpm, _ = bpm_device
    np.testing.assert_allclose(bpm.read_attribute(f"XPos{source}").value, XY[:N_TURNS] * M2MM)
    np.testing.assert_allclose(bpm.read_attribute(f"YPos{source}").value, XY[N_TURNS:] * M2MM)
    np.testing.assert_array_equal(bpm.read_attribute(f"Sum{source}").value, SURVIVED)
    assert bpm.get_attribute_config(f"XPos{source}").unit == "mm"
    assert bpm.get_attribute_config(f"YPos{source}").unit == "mm"


def test_bpm_old_names_gone(bpm_device):
    """SOLEIL II's names: DD is DDC, Z is Y"""
    bpm, _ = bpm_device
    names = set(bpm.get_attribute_list())
    assert not names & {"XPosDD", "ZPosDD", "ZPosSA"}


def test_bpm_buffer_size_is_the_ring_simulators_turns(bpm_device):
    bpm, ring_sim = bpm_device
    assert bpm.DDBufferSize == N_TURNS
    bpm.DDBufferSize = 64
    assert tango.DeviceProxy(ring_sim).tbt_n_turns == 64 and bpm.DDBufferSize == 64


def test_unit_mismatches():
    from types import SimpleNamespace

    from dt4acc.custom_tango.ioc.devices.bpm_device import unit_mismatches

    def props(unit="mm", standard_unit="No standard unit", display_unit="No display unit"):
        return SimpleNamespace(unit=unit, standard_unit=standard_unit, display_unit=display_unit)

    assert unit_mismatches(props()) == []
    assert unit_mismatches(props(standard_unit="1e-3", display_unit="mm")) == [], "a conversion factor, or the same"
    assert unit_mismatches(props(unit="m")) == ["unit 'm'"]
    assert unit_mismatches(props(display_unit="um")) == ["display_unit 'um'"]


def test_bpm_warns_once_about_changed_units(bpm_device, monkeypatch):
    from dt4acc.custom_tango.ioc.devices import bpm_device as module

    bpm, _ = bpm_device
    warnings = []
    monkeypatch.setattr(module.logger, "warning", lambda *args: warnings.append(args))
    config = bpm.get_attribute_config("XPosSA")
    config.unit = "m"
    bpm.set_attribute_config(config)
    try:
        bpm.XPosSA, bpm.XPosSA
    finally:
        config.unit = "mm"
        bpm.set_attribute_config(config)
    assert len([w for w in warnings if "XPosSA" in w]) == 1


def test_bpm_slow_acquisition_in_mm(bpm_device):
    bpm, _ = bpm_device
    # no ring simulator orbit events here: the closed orbit is still 0
    for source in ("SA", "FA"):
        assert bpm.read_attribute(f"XPos{source}").value == 0.0
        assert bpm.read_attribute(f"YPos{source}").value == 0.0
        assert bpm.get_attribute_config(f"YPos{source}").unit == "mm"
        assert bpm.read_attribute(f"Sum{source}").value == 1.0, "a closed orbit"



# --- noise on the BPMs' readings (#82)
def new_turn_by_turn(bpm, ring_sim):
    """a new result of the ring simulator (its count goes up), read at the BPM"""
    bpm.DDBufferSize = N_TURNS
    return np.asarray(bpm.XPosDDC)


def test_bpm_turn_by_turn_noise_follows_the_ring_simulators_settings(bpm_device):
    import time

    bpm, ring_sim = bpm_device
    exact = XY[:N_TURNS] * M2MM
    sim = tango.DeviceProxy(ring_sim)
    assert not sim.bpm_noise_tbt_enable and not sim.bpm_noise_sa_enable, "off by default"
    np.testing.assert_array_equal(new_turn_by_turn(bpm, ring_sim), exact)

    sim.bpm_noise_tbt_sigma = 0.05
    sim.bpm_noise_tbt_enable = True
    try:
        # the BPM follows by a change event: a new result after it arrived is noisy
        end = time.time() + 10
        while np.array_equal(got := new_turn_by_turn(bpm, ring_sim), exact) and time.time() < end:
            time.sleep(0.1)
        assert not np.allclose(got, exact, rtol=0, atol=1e-12)
        np.testing.assert_allclose(got, exact, atol=6 * 0.05)
        assert bpm.x == 0.0, "the model (x, m) stays exact"
    finally:
        sim.bpm_noise_tbt_enable = False
    end = time.time() + 10
    while not np.array_equal(got := new_turn_by_turn(bpm, ring_sim), exact) and time.time() < end:
        time.sleep(0.1)
    np.testing.assert_array_equal(got, exact)


def test_bpm_noise_sigma_not_negative(bpm_device):
    _, ring_sim = bpm_device
    sim = tango.DeviceProxy(ring_sim)
    with pytest.raises(tango.DevFailed):
        sim.bpm_noise_sa_sigma = -1.0
    assert sim.bpm_noise_sa_sigma == pytest.approx(0.001), "the default 1 um, shown in mm"


def test_bpm_noise_acts_at_once(bpm_device):
    """a change of the settings: the latest readings (here the orbit at 0) get the noise
    without a new orbit or turn by turn result"""
    import time

    bpm, ring_sim = bpm_device
    sim = tango.DeviceProxy(ring_sim)
    sim.bpm_noise_sa_sigma = 0.01
    sim.bpm_noise_sa_enable = True
    try:
        end = time.time() + 10
        while bpm.XPosSA == 0.0 and time.time() < end:
            time.sleep(0.1)
        assert bpm.XPosSA != 0.0 and bpm.XPosFA == bpm.XPosSA and abs(bpm.YPosSA) < 6 * 0.01
        assert bpm.SumSA == 1.0, "the sum stays exact"
    finally:
        sim.bpm_noise_sa_enable = False
    end = time.time() + 10
    while bpm.XPosSA != 0.0 and time.time() < end:
        time.sleep(0.1)
    assert bpm.XPosSA == 0.0 and bpm.YPosSA == 0.0


def test_apply_setting():
    from dt4acc.core.bl.noise import BpmNoise
    from dt4acc.custom_tango.ioc.devices.bpm_noise import NOISE_ATTRIBUTES, apply_setting, attribute_value

    noise = BpmNoise()
    assert set(NOISE_ATTRIBUTES) == {f"bpm_noise_{k}_{s}" for k in ("sa", "tbt") for s in ("enable", "sigma")}
    apply_setting(noise, "bpm_noise_sa_enable", True)
    apply_setting(noise, "bpm_noise_tbt_sigma", 0.2)
    assert noise.sa.enabled and not noise.tbt.enabled
    assert noise.tbt.sigma == pytest.approx(0.2e-3), "set in mm, kept in m"
    assert attribute_value(noise, "bpm_noise_tbt_sigma") == pytest.approx(0.2)
    with pytest.raises(ValueError):
        apply_setting(noise, "bpm_noise_sa_sigma", float("nan"))
