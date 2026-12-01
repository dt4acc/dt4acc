"""KIT storage ring (KARA) twin: its files made from KIT's MML data, the twin from them

KIT's data are not in the repository. The tests on a small ring of their own
(made up values, MML's shape) run always; those on KIT's data only with
``DT4ACC_KIT_MML_DIR`` set (KIT's MML directory), and check against KIT's
data themselves (no KIT values written here):

* the twin's files (``accelerator_setup.json``, ``kit_lattice.json``) are made
  with Python only and give the twin back as made from MML directly
* calibration as MML's ``anka_amp2k.m``: ``K = polyval(PolyCoeffs, I) / E``
* the design lattice needs supply currents within MML's setpoint ranges
* PVs named as MML's channel names
"""
import asyncio
import json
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
from dt4acc.custom_facility.kit import twin_setup
from dt4acc.custom_facility.kit.make_accelerator_setup import main as make_files_main
from dt4acc.custom_facility.kit.run_kit_twin import initialise_pvs, initialise_turn_by_turn_pvs, make_controller
from dt4acc.custom_facility.kit.twin_setup import (
    BRHO_PER_GEV, LATTICE_FILE, SETUP_FILE, build_managers, calibration, load_setup, write_files,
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
    """quadrupoles (generic multipoles, as MML's), sextupoles, correctors, BPMs,
    two cavities of the same name: MML's shape"""
    def quad(k):
        return at.Multipole("QF" if k > 0 else "QD", 0.3, [0, 0], [0, k])

    elements = []
    for k in (1.2, -1.2):
        elements += [
            at.Monitor("BPM"), at.Drift("D", 1.0), quad(k), at.Drift("D", 0.5),
            at.Multipole("SD", 0.1, [0, 0, 0], [0, 0, -5.0]), at.Corrector("CH", 0.0, [0.0, 0.0]),
            at.Drift("D", 1.0), quad(k), at.Drift("D", 1.0),
            at.Dipole("BB", 1.0, np.pi, PassMethod="BndMPoleSymplectic4Pass"), at.Drift("D", 1.0),
            at.RFCavity("RF", 0.0, 0.5e6, 1e9, 100, 1e9),
        ]
    ring = at.Lattice(elements, energy=1e9, periodicity=1)
    ring.set_rf_frequency()
    return ring


def small_kit_data() -> kit_data.KitData:
    ring = small_ring()
    idx = {name: [i for i, e in enumerate(ring) if e.FamName == name] for name in ("QF", "SD", "CH", "BPM")}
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
def small(monkeypatch, tmp_path):
    """the small ring's files written and the twin loaded from them"""
    monkeypatch.setattr(twin_setup, "MAGNET_FAMILIES", {
        "QF": ("Quadrupole", "B2"), "SD": ("Sextupole", "B3"), "HCM": ("Steerer", "x_kick")})
    write_files(small_kit_data(), tmp_path)
    return load_setup(tmp_path)


def test_small_ring_files(small, tmp_path):
    assert (tmp_path / SETUP_FILE).is_file() and (tmp_path / LATTICE_FILE).is_file()
    names = [r["name"] for r in small.magnets]
    assert names == ["QF-S1-01", "QF-S2-01", "SD-S1-01", "SD-S2-01", "HCM-S1-01", "HCM-S2-01"]
    assert {r["pc"] for r in small.magnets} == {"X:PS:MQF-01", "X:PS:MSD-01", "X-S1:PS:MCH-01", "X-S2:PS:MCH-01"}
    # the lattice read back has the devices' names; the corrector of sector 2 is the weaker one
    ring = small.lattice
    assert [ring[r["index"]].FamName for r in small.magnets] == names
    assert small.magnets[-1]["amp2k"] == [1.5e-3, 0.0]
    assert small.bpms == ["X-S1:BPM:01", "X-S2:BPM:01"]
    # two cavities of one name: named uniquely, both driven by the RF channel
    assert small.cavities == ["RF-1", "RF-2"]
    assert small.rf == ("X:SignGen:01", "Frequency", 1e6) and small.dcct == ("X:BeamInfo:01", "Current")
    assert small.harmonic_number == small.lattice.harmonic_number > 0


def test_missing_files_say_how_to_make_them(tmp_path):
    with pytest.raises(FileNotFoundError, match="make_accelerator_setup"):
        load_setup(tmp_path)


def test_calibration_as_mml_amp2k(small):
    """K = polyval(PolyCoeffs, I) / E[GeV], E = Brho / (1e9 / c)"""
    energy_gev = small.brho / BRHO_PER_GEV
    for r in small.magnets:
        conv = create_translation_object_for_data_model(calibration(r), brho=small.brho)
        currents = np.linspace(*r["range"], 11)
        mml = np.polyval(r["amp2k"], currents) / energy_gev
        np.testing.assert_allclose([conv.inverse(i) for i in currents], mml, rtol=1e-12, atol=1e-15)
        for i in currents:
            assert conv.forward(conv.inverse(i)) == pytest.approx(i, abs=1e-9)


def test_managers(small):
    lm, ts = build_managers(small)
    assert lm is not None and ts is not None


def twin_pvs(setup):
    backend = SimulatorBackend(name="KIT_on_PyAT", acc=PyATAcceleratorSimulator(at_lattice=setup.lattice))
    controller = make_controller(backend, View(bpms=setup.bpms), setup)
    builder = RecordingBuilder()
    builder.SetDeviceName(PREFIX)
    asyncio.run(initialise_pvs(builder, controller, setup))
    initialise_turn_by_turn_pvs(builder, backend, setup)
    return builder


def expected_pvs(setup):
    rf, dcct = setup.rf, setup.dcct
    expected = {f"{pc}:Current:{f}" for pc in {r["pc"] for r in setup.magnets} for f in ("Setpoint", "Readback")}
    expected |= {f"{r['name']}:{f}" for r in setup.magnets for f in ("Cm:set", "Cm:rdbk", "im:I", "x:set", "y:set")}
    expected |= {f"{b}:SA:{p}" for b in setup.bpms for p in "XY"}
    expected |= {f"{b}:signal:tbt:{p}" for b in setup.bpms for p in "XY"}
    expected |= {f"{rf[0]}:{rf[1]}", f"{dcct[0]}:{dcct[1]}", "TBT:n_turns", "TUNEZR:flq:rdH"}
    return expected


def test_twin_pvs(small):
    pvs = set(twin_pvs(small).names(PREFIX))
    missing = sorted(expected_pvs(small) - pvs)
    assert not missing, missing


# --------------------------------------------------------------------------
# on KIT's data
# --------------------------------------------------------------------------
kit = pytest.mark.skipif(not os.environ.get(kit_data.MML_DIR_ENV),
                         reason=f"KIT's data are not in the repository: set {kit_data.MML_DIR_ENV}")


@pytest.fixture(scope="module")
def kit_files(tmp_path_factory):
    out = tmp_path_factory.mktemp("kit")
    assert make_files_main([os.environ[kit_data.MML_DIR_ENV], str(out)]) == 0
    return out


@pytest.fixture(scope="module")
def kit_setup(kit_files):
    return load_setup(kit_files)


@kit
def test_kit_files_as_from_mml_directly(kit_files, kit_setup):
    """the twin from its files is the twin made from MML's data directly"""
    records, ring = twin_setup.make_files(kit_data.load(os.environ[kit_data.MML_DIR_ENV]))
    with open(kit_files / SETUP_FILE) as fp:
        assert json.load(fp) == json.loads(json.dumps(records))
    assert [e.FamName for e in kit_setup.lattice] == [e.FamName for e in ring]
    assert kit_setup.lattice.energy == ring.energy
    for a, b in zip(kit_setup.lattice, ring):
        assert type(a) is type(b)
        if hasattr(a, "PolynomB"):
            np.testing.assert_array_equal(a.PolynomB, b.PolynomB)


@kit
def test_kit_device_database(kit_setup):
    records = kit_setup.magnets
    assert records and len({r["name"] for r in records}) == len(records)
    assert {r["family"] for r in records} >= {"Q1", "Q2", "Q3", "Q4", "Q5", "SH", "HCM", "VCM"}
    assert kit_setup.bpms and kit_setup.cavities and kit_setup.harmonic_number > 0


@kit
def test_kit_calibration_as_mml_amp2k(kit_setup):
    energy_gev = kit_setup.brho / BRHO_PER_GEV
    for r in kit_setup.magnets:
        conv = create_translation_object_for_data_model(calibration(r), brho=kit_setup.brho)
        currents = np.linspace(*r["range"], 13)
        mml = np.polyval(r["amp2k"], currents) / energy_gev
        np.testing.assert_allclose([conv.inverse(i) for i in currents], mml, rtol=1e-12, atol=1e-15,
                                   err_msg=r["name"])


@kit
def test_kit_design_currents_within_the_setpoint_ranges(kit_setup):
    builder = twin_pvs(kit_setup)
    out = []
    for r in kit_setup.magnets:
        i = builder.records[f"{PREFIX}:{r['pc']}:Current:Setpoint"].value
        lo, hi = r["range"]
        if not lo - 1e-6 <= i <= hi + 1e-6:
            out.append((r["pc"], i, r["range"]))
    assert not out, out


@kit
def test_kit_pv_names(kit_setup):
    pvs = set(twin_pvs(kit_setup).names(PREFIX))
    missing = sorted(expected_pvs(kit_setup) - pvs)
    assert not missing, missing


@kit
def test_kit_optics(kit_setup):
    _, ring_data, _ = kit_setup.lattice.get_optics()
    assert np.all(np.isfinite(ring_data.tune[:2]))
