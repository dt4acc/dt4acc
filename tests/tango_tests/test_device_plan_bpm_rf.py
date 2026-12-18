"""Device plan of a small SOLEIL-like catalogue with BPMs and RF cavities.

No Tango server needed: build_device_plan() only reads the catalogue (and the
lattice for the BPM orbit indices, monkeypatched here). The catalogue mirrors
the records of the SOLEIL II V3636 one (soleil-ii-lattice,
dt4acc/<STEM>_dt4acc_tango_pc-family.json): BPM and FBPM families are both
plain BPMs, the main cavity is driven by simulator/rfpc/rfpc and the harmonic
one by its own power supply.
"""

import logging

import pytest

pytest.importorskip("tango")

from dt4acc.config.data import querries  # noqa: E402
from dt4acc.custom_tango.ioc.devices import tango_device_setup  # noqa: E402

CATALOGUE = [
    {"uuid": "BPM_001", "type": "BPM", "FamName": "BPM",
     "name": "AN01-SD/DG-EPOS/BPM.02", "s_pos": 4.0214},
    {"uuid": "FBPM_001", "type": "BPM", "FamName": "FBPM",
     "name": "AN01-SD/DG-EPOS/BPM.03", "s_pos": 0.0},
    {"uuid": "RF_002", "type": "RFCavity", "FamName": "RF",
     "name": "AN02-SD/RF-CAV/CAV", "pc": "simulator/rfpc/rfpc"},
    {"uuid": "RFHARMON_002", "type": "RFCavity", "FamName": "RFHARMON",
     "name": "AN06-SD/RF-HARM/CAV", "pc": "AN06-SD/RF-HARM/CAV-pc"},
]

# uuid -> (AT element index, s position), as _bpm_lattice_positions() returns
LATTICE_POSITIONS = {"BPM_001": (12, 4.0214), "FBPM_001": (15, 5.5)}


@pytest.fixture
def catalogue(monkeypatch):
    previous = querries.get_data_file()
    querries.configure_data(CATALOGUE)
    monkeypatch.setattr(tango_device_setup, "_bpm_lattice_positions", lambda: dict(LATTICE_POSITIONS))
    yield
    querries.configure_data_file(previous)


def _by_kind(plan, kind):
    return {d.name: d for d in plan.devices if d.kind == kind}


def test_bpm_and_fbpm_are_both_bpm_devices(catalogue):
    bpms = _by_kind(tango_device_setup.build_device_plan(), "bpm")

    assert set(bpms) == {"AN01-SD/DG-EPOS/BPM.02", "AN01-SD/DG-EPOS/BPM.03"}
    for device in bpms.values():
        assert device.class_name == "BPMDevice"
        assert (device.server_name, device.instance_name) == ("AN01-SD", "DG-EPOS")

    bpm = bpms["AN01-SD/DG-EPOS/BPM.02"].properties
    assert bpm == {"lattice_id": ["BPM_001"], "s_pos": ["4.0214"], "orbit_index": ["12"]}
    # FBPM: s_pos 0.0 in the catalogue is filled from the lattice
    fbpm = bpms["AN01-SD/DG-EPOS/BPM.03"].properties
    assert fbpm == {"lattice_id": ["FBPM_001"], "s_pos": ["5.5"], "orbit_index": ["15"]}


def test_rf_cavities_and_their_power_supplies(catalogue):
    plan = tango_device_setup.build_device_plan()

    cavities = _by_kind(plan, "cavity")
    assert set(cavities) == {"AN02-SD/RF-CAV/CAV", "AN06-SD/RF-HARM/CAV"}
    assert {d.class_name for d in cavities.values()} == {"CavityDevice"}
    assert cavities["AN02-SD/RF-CAV/CAV"].properties == {"element_uuid": ["RF_002"]}

    power_supplies = _by_kind(plan, "cavity_power_converter")
    assert set(power_supplies) == {"simulator/rfpc/rfpc", "AN06-SD/RF-HARM/CAV-pc"}
    assert {d.class_name for d in power_supplies.values()} == {"CavityPowerConverterDevice"}

    assert "simulator/ringsimulator/ringsimulator" in _by_kind(plan, "ring_simulator")


def test_only_the_main_cavity_sets_the_reference_frequency(catalogue):
    assert querries.get_rf_cavity_uuids() == ["RF_002"]
    assert [d["name"] for d in querries.get_elements_per_power_converter("simulator/rfpc/rfpc")] == [
        "AN02-SD/RF-CAV/CAV"
    ]


def test_bpm_missing_from_the_lattice_is_reported(catalogue, monkeypatch, caplog):
    monkeypatch.setattr(tango_device_setup, "_bpm_lattice_positions", lambda: {"BPM_001": (12, 4.0214)})
    # the dt4acc logger has its own handler and does not always propagate
    monkeypatch.setattr(tango_device_setup.logger, "propagate", True)

    with caplog.at_level(logging.WARNING, logger="dt4acc"):
        bpms = _by_kind(tango_device_setup.build_device_plan(), "bpm")

    assert bpms["AN01-SD/DG-EPOS/BPM.03"].properties["orbit_index"] == ["-1"]
    assert any("FBPM_001" in r.getMessage() and "not found in the lattice" in r.getMessage()
               for r in caplog.records)
