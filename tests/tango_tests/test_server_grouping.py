"""Tango devices per server process (server_grouping): per family by default, per cell
for the SOLEIL twins."""
import collections
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("tango")

from dt4acc.custom_tango.ioc.devices import server_grouping, tango_device_setup  # noqa: E402
from dt4acc.custom_tango.ioc.devices.server_grouping import SERVER_GROUPING_ENV, server_for  # noqa: E402


def test_family_grouping_is_the_default(monkeypatch):
    """other facilities keep a server per family: MAX IV R1's domains all start with R1-"""
    monkeypatch.delenv(SERVER_GROUPING_ENV, raising=False)
    assert server_for("R1-101/DIA/BPM-01") == ("R1-101", "DIA")
    assert server_for("R1-1/MAG/CRDIP-01") == ("R1-1", "MAG")


def test_soleil_twins_default_to_cell_unless_set(monkeypatch):
    monkeypatch.delenv(SERVER_GROUPING_ENV, raising=False)
    assert server_grouping.default_grouping("cell") == "cell"
    assert server_for("AN01-AR/EM-COR/CDRH.1") == ("DT4ACCTwin", "AN01")
    monkeypatch.setenv(SERVER_GROUPING_ENV, "domain")
    assert server_grouping.default_grouping("cell") == "domain"
    with pytest.raises(ValueError, match=SERVER_GROUPING_ENV):
        server_grouping.default_grouping("arc")


def test_cell_grouping(monkeypatch):
    monkeypatch.setenv(SERVER_GROUPING_ENV, "cell")
    assert server_for("AN01-AR/EM-COR/CDRH.1") == ("DT4ACCTwin", "AN01")
    assert server_for("AN01-SD/DG-EPOS/BPM.01") == ("DT4ACCTwin", "AN01")
    assert server_for("AN06-SD/RF-HARM/CAV-pc") == ("DT4ACCTwin", "AN06")


def test_a_domain_without_dash_is_a_cell_of_its_own(monkeypatch):
    monkeypatch.setenv(SERVER_GROUPING_ENV, "cell")
    assert server_for("RING/QF/QF1") == ("DT4ACCTwin", "RING")


def test_domain_grouping(monkeypatch):
    monkeypatch.setenv(SERVER_GROUPING_ENV, "domain")
    assert server_for("AN01-AR/EM-COR/CDRH.1") == ("DT4ACCTwin", "AN01-AR")
    assert server_for("AN01-SD/DG-EPOS/BPM.01") == ("DT4ACCTwin", "AN01-SD")


def test_the_simulator_devices_keep_a_server_each(monkeypatch):
    monkeypatch.setenv(SERVER_GROUPING_ENV, "cell")
    assert server_for("simulator/ringsimulator/ringsimulator") == ("DT4ACCTwin", "ringsimulator")
    assert server_for("simulator/rfpc/rfpc") == ("DT4ACCTwin", "rfpc")


def test_family_grouping_keeps_the_former_names(monkeypatch):
    monkeypatch.setenv(SERVER_GROUPING_ENV, "family")
    assert server_for("AN01-AR/EM-COR/CDRH.1") == ("AN01-AR", "EM-COR")
    assert server_for("simulator/rfpc/rfpc") == ("simulator", "rfpc")


def test_an_unknown_grouping_is_refused(monkeypatch):
    monkeypatch.setenv(SERVER_GROUPING_ENV, "arc")
    with pytest.raises(ValueError, match=SERVER_GROUPING_ENV):
        server_for("AN01-AR/EM-COR/CDRH.1")


def test_servers_to_start_follow_the_grouping(monkeypatch):
    monkeypatch.setenv(SERVER_GROUPING_ENV, "cell")
    assert tango_device_setup.family_trl_to_single_server_arguments(
        "magnet: AN01-AR/EM-SX/SX.1"
    ) == ("DT4ACCTwin", "AN01")


def _expected(name, server):
    return tango_device_setup.DeviceExpected(
        kind="magnet", name=name, class_name="MultipoleDevice",
        server_name=server[0], instance_name=server[1],
    )


def test_a_device_registered_in_another_server_is_reported(monkeypatch):
    plan = tango_device_setup.DevicePlan(devices=[
        _expected("AN01-AR/EM-SX/SX.1", ("DT4ACCTwin", "AN01")),
        _expected("AN01-AR/EM-SX/SX.2", ("DT4ACCTwin", "AN01")),
    ])
    registered = {"AN01-AR/EM-SX/SX.1": "DT4ACCTwin/AN01", "AN01-AR/EM-SX/SX.2": "AN01-AR/EM-SX"}
    db = SimpleNamespace(get_device_info=lambda name: SimpleNamespace(ds_full_name=registered[name]))
    monkeypatch.setattr(tango_device_setup, "Database", lambda: db)
    monkeypatch.setattr(tango_device_setup, "build_device_plan", lambda bpm_positions=True: plan)

    report = tango_device_setup.check_devices()

    assert report.present == ["magnet: AN01-AR/EM-SX/SX.1"]
    assert len(report.errors) == 1 and "expected DT4ACCTwin/AN01" in report.errors[0]


def _soleil_ii_inputs():
    lattice_package = pytest.importorskip("soleil_ii_lattice")
    stem = "SOLEIL_II_V3636_sym1_SB3_mult9_v001_GMAO_Nomenclature"
    try:
        return (
            Path(lattice_package.lattices[stem + ".m"]),
            Path(lattice_package.configurations[f"dt4acc/{stem}_dt4acc_tango_pc-family.json"]),
        )
    except KeyError:
        pytest.skip("soleil-ii-lattice has no V3636 pc-family catalogue")


def test_soleil_ii_servers_per_cell(monkeypatch):
    lattice, catalogue = _soleil_ii_inputs()
    from dt4acc.config.data import querries
    from dt4acc.core.bl.handle_lattice import lattice_loader

    monkeypatch.setenv(SERVER_GROUPING_ENV, "cell")
    monkeypatch.setenv("DT4ACC_INTEGRATED_STRENGTH", "1")
    monkeypatch.setenv("DT4ACC_LOAD_MANAGERS", "dt4acc.custom_facility.soleil.liasion_translator_setup:load_managers")
    querries.configure_data_file(catalogue)
    lattice_loader.set_lattice_file(lattice)

    plan = tango_device_setup.build_device_plan()

    per_server = collections.Counter(d.server_str for d in plan.devices)
    assert {"DT4ACCTwin/ringsimulator", "DT4ACCTwin/rfpc"} <= set(per_server)
    assert all(s.startswith("DT4ACCTwin/") for s in per_server)
    cells = {d.name.split("/")[0].split("-")[0] for d in plan.devices} - {"simulator"}
    assert len(per_server) == len(cells) + 2
    assert all(d.server_str == "/".join(server_for(d.name)) for d in plan.devices)


def test_check_does_not_load_the_lattice_for_the_bpm_positions(monkeypatch):
    seen = []
    monkeypatch.setattr(tango_device_setup, "build_device_plan",
                        lambda bpm_positions=True: seen.append(bpm_positions) or tango_device_setup.DevicePlan())
    monkeypatch.setattr(tango_device_setup, "Database", lambda: None)
    tango_device_setup.check_devices()
    assert seen == [False]
