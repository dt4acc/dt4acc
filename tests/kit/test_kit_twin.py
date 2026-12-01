"""KIT storage ring (KARA) twin: built from KIT's own data when it starts

KIT's data are not in the repository. The tests on a small ring of their own
(made up values, MML's shape) run always; those on KIT's data only with
``DT4ACC_KIT_DATA_DIR`` set, and check against KIT's data themselves (no KIT
values written here):

* calibration as MML's ``anka_amp2k.m``: ``K = polyval(PolyCoeffs, I) / E``
* the design lattice needs supply currents within MML's setpoint ranges
* PVs named as MML's channel names
"""
import asyncio
import os

import at
import numpy as np
import pytest
# loads the EPICS record types, before any module that imports softioc's records
from softioc import builder as _softioc_builder  # noqa: F401

from dt4acc_lib.bl.translator_service import create_translation_object_for_data_model
from dt4acc_lib.pyat_simulator.accelerator_simulator import PyATAcceleratorSimulator
from dt4acc_lib.pyat_simulator.simulator_backend import SimulatorBackend
from dt4acc.custom_epics.ioc.view import View
from dt4acc.custom_facility.kit import data as kit_data
from dt4acc.custom_facility.kit.run_kit_twin import initialise_pvs, initialise_turn_by_turn_pvs, make_controller
from dt4acc.custom_facility.kit.twin_setup import (
    BRHO_PER_GEV, build_managers, build_setup, calibration, load_setup, magnet_records,
)

from tests.recording_builder import RecordingBuilder

PREFIX = "TEST"

#: made up, in the shape of KIT's anka_magnetconfig.m
MAGNETCONFIG = """
function magnetConfig = anka_magnetconfig( family, field, deviceList )
    % a comment with [1 2 3] in it
    if strcmp(family, 'BEND')
        polycoeffs = ones(size(deviceList, 1), 1) * [1e-12 2e-9 -3e-6 4e-3 -1e-2];
        physicsSign = 1;
    elseif strcmp(family, 'QF')
        % focusing quadrupoles
        polycoeffs = ones(size(deviceList, 1), 1) * [-1e-10 1e-7 -2e-5 1.5e-2 -5e-2];
        physicsSign = 1;
    elseif strcmp(family, 'SD')
        polycoeffs = ones(size(deviceList, 1), 1) * [-0.3 1.0];
        physicsSign = -1;
    elseif strcmp(family, 'HCM')
        polycoeffs = ones(size(deviceList, 1), 1) * [3e-3 0];
        [~, ~, rowIndices] = findrowindex(deviceList, [2 1]);
        polycoeffs(rowIndices, :) = polycoeffs(rowIndices, :) * 0.5;
        physicsSign = 0;
    else
        error(['Unknown family: ' family]);
    end
end
"""


def test_magnetconfig():
    cal = kit_data.parse_magnetconfig(MAGNETCONFIG)
    assert set(cal) == {"BEND", "QF", "SD", "HCM"}
    assert cal["QF"].coeffs == (-1e-10, 1e-7, -2e-5, 1.5e-2, -5e-2) and cal["QF"].physics_sign == 1
    assert cal["SD"].coeffs == (-0.3, 1.0) and cal["SD"].physics_sign == -1
    assert cal["HCM"].for_device((2, 1)) == (1.5e-3, 0.0)
    assert cal["HCM"].for_device((1, 1)) == (3e-3, 0.0)


def test_magnetconfig_without_coefficients_is_an_error():
    with pytest.raises(ValueError, match="QF"):
        kit_data.parse_magnetconfig("if strcmp(family, 'QF')\n physicsSign = 1;\nend")


def small_ring() -> at.Lattice:
    """4 quadrupoles (generic multipoles, as MML's), 2 sextupoles, 2 correctors,
    2 BPMs, a cavity: MML's shape"""
    def quad(k):
        return at.Multipole("QF" if k > 0 else "QD", 0.3, [0, 0], [0, k])

    elements = []
    for k in (1.2, -1.2):
        elements += [
            at.Monitor("BPM"), at.Drift("D", 1.0), quad(k), at.Drift("D", 0.5),
            at.Multipole("SD", 0.1, [0, 0, 0], [0, 0, -5.0]), at.Corrector("CH", 0.0, [0.0, 0.0]),
            at.Drift("D", 1.0), quad(k), at.Drift("D", 1.0),
            at.Dipole("BB", 1.0, np.pi, PassMethod="BndMPoleSymplectic4Pass"), at.Drift("D", 1.0),
        ]
    elements += [at.RFCavity("RF", 0.0, 1e6, 1e9, 100, 1e9)]
    ring = at.Lattice(elements, energy=1e9, periodicity=1)
    ring.set_rf_frequency()
    return ring


def small_kit_data() -> kit_data.KitData:
    ring = small_ring()
    idx = {name: [i for i, e in enumerate(ring) if e.FamName == name] for name in ("QF", "QD", "SD", "CH", "BPM")}
    ao = {
        "QF": {"DeviceList": [[1, 1], [2, 1]], "AT": {"ATIndex": np.array(idx["QF"]) + 1},
               "Setpoint": {"ChannelNames": ["X:PS:MQF-01:Current:Setpoint"] * 2, "Range": [0, 300]}},
        "SD": {"DeviceList": [[1, 1], [2, 1]], "AT": {"ATIndex": np.array(idx["SD"]) + 1},
               "Setpoint": {"ChannelNames": ["X:PS:MSD-01:Current:Setpoint"] * 2, "Range": [0, 200]}},
        "HCM": {"DeviceList": [[1, 1], [2, 1]], "AT": {"ATIndex": np.array(idx["CH"]) + 1},
                "Setpoint": {"ChannelNames": ["X-S1:PS:MCH-01:Current:Setpoint", "X-S2:PS:MCH-01:Current:Setpoint"],
                             "Range": [-1, 1]}},
        "BPMx": {"DeviceList": [[1, 1], [2, 1]], "AT": {"ATIndex": np.array(idx["BPM"]) + 1},
                 "Monitor": {"ChannelNames": ["X-S1:BPM:01:SA:X", "X-S2:BPM:01:SA:X"]}},
        "RF": {"Setpoint": {"ChannelNames": "X:SignGen:01:Frequency", "HW2PhysicsParams": 1e6}},
        "DCCT": {"Monitor": {"ChannelNames": "X:BeamInfo:01:Current"}},
    }
    return kit_data.KitData(ao=ao, ad={"HarmonicNumber": 100}, lattice=ring,
                            calibrations=kit_data.parse_magnetconfig(MAGNETCONFIG), files={})


@pytest.fixture
def small(monkeypatch):
    # only the small ring's families
    from dt4acc.custom_facility.kit import twin_setup
    monkeypatch.setattr(twin_setup, "MAGNET_FAMILIES", {
        "QF": ("Quadrupole", "B2"), "SD": ("Sextupole", "B3"), "HCM": ("Steerer", "x_kick")})
    return build_setup(small_kit_data())


def test_small_ring_records(small):
    names = [r["name"] for r in small.records]
    assert names == ["QF-S1-01", "QF-S2-01", "SD-S1-01", "SD-S2-01", "HCM-S1-01", "HCM-S2-01"]
    assert {r["pc"] for r in small.records} == {"X:PS:MQF-01", "X:PS:MSD-01", "X-S1:PS:MCH-01", "X-S2:PS:MCH-01"}
    # the lattice elements got the names; the corrector of sector 2 is the weaker one
    ring = small.lattice
    assert [ring[r["index"]].FamName for r in small.records] == names
    assert small.records[-1]["coeffs"] == [1.5e-3, 0.0]
    assert small.bpms == ["X-S1:BPM:01", "X-S2:BPM:01"]
    assert small.rf == ("X:SignGen:01", "Frequency", 1e6) and small.dcct == ("X:BeamInfo:01", "Current")


def test_calibration_as_mml_amp2k(small):
    """K = polyval(PolyCoeffs, I) / E[GeV], E = Brho / (1e9 / c)"""
    energy_gev = small.brho / BRHO_PER_GEV
    for r in small.records:
        conv = create_translation_object_for_data_model(calibration(r), brho=small.brho)
        currents = np.linspace(*r["range"], 11)
        mml = np.polyval(r["coeffs"], currents) / energy_gev
        np.testing.assert_allclose([conv.inverse(i) for i in currents], mml, rtol=1e-12, atol=1e-15)
        for i in currents:
            assert conv.forward(conv.inverse(i)) == pytest.approx(i, abs=1e-9)


def test_managers(small):
    lm, ts = build_managers(small)
    assert lm is not None and ts is not None


def test_twin_pvs(small):
    backend = SimulatorBackend(name="KIT_on_PyAT", acc=PyATAcceleratorSimulator(at_lattice=small.lattice))
    controller = make_controller(backend, View(bpms=small.bpms), small)
    builder = RecordingBuilder()
    builder.SetDeviceName(PREFIX)
    asyncio.run(initialise_pvs(builder, controller, small))
    initialise_turn_by_turn_pvs(builder, backend, small)
    pvs = set(builder.names(PREFIX))
    expected = {f"{pc}:Current:{f}" for pc in {r["pc"] for r in small.records} for f in ("Setpoint", "Readback")}
    expected |= {f"{b}:SA:{p}" for b in small.bpms for p in "XY"}
    expected |= {"X:SignGen:01:Frequency", "X:BeamInfo:01:Current"}
    missing = sorted(expected - pvs)
    assert not missing, missing


# --------------------------------------------------------------------------
# on KIT's data
# --------------------------------------------------------------------------
kit = pytest.mark.skipif(not os.environ.get(kit_data.DATA_DIR_ENV),
                         reason=f"KIT's data are not in the repository: set {kit_data.DATA_DIR_ENV}")


@pytest.fixture(scope="module")
def kit_setup():
    return load_setup()


@kit
def test_kit_device_database(kit_setup):
    records = kit_setup.records
    assert records and len({r["name"] for r in records}) == len(records)
    # every magnet family of MML's that the twin controls, a calibration for each
    assert {r["family"] for r in records} >= {"Q1", "Q2", "Q3", "Q4", "Q5", "SH", "HCM", "VCM"}
    assert kit_setup.bpms and kit_setup.cavities and kit_setup.harmonic_number > 0


@kit
def test_kit_calibration_as_mml_amp2k(kit_setup):
    energy_gev = kit_setup.brho / BRHO_PER_GEV
    for r in kit_setup.records:
        conv = create_translation_object_for_data_model(calibration(r), brho=kit_setup.brho)
        currents = np.linspace(*r["range"], 13)
        mml = np.polyval(r["coeffs"], currents) / energy_gev
        np.testing.assert_allclose([conv.inverse(i) for i in currents], mml, rtol=1e-12, atol=1e-15,
                                   err_msg=r["name"])


@kit
def test_kit_design_currents_within_the_setpoint_ranges(kit_setup):
    backend = SimulatorBackend(name="KIT_on_PyAT", acc=PyATAcceleratorSimulator(at_lattice=kit_setup.lattice))
    controller = make_controller(backend, View(bpms=kit_setup.bpms), kit_setup)
    builder = RecordingBuilder()
    builder.SetDeviceName(PREFIX)
    asyncio.run(initialise_pvs(builder, controller, kit_setup))
    out = []
    for r in kit_setup.records:
        i = builder.records[f"{PREFIX}:{r['pc']}:Current:Setpoint"].value
        lo, hi = r["range"]
        if not lo - 1e-6 <= i <= hi + 1e-6:
            out.append((r["pc"], i, r["range"]))
    assert not out, out


@kit
def test_kit_optics(kit_setup):
    _, ring_data, _ = kit_setup.lattice.get_optics()
    assert np.all(np.isfinite(ring_data.tune[:2]))
