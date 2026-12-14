"""Tango devices are grouped in one server per cell by default (server_grouping)."""
import collections
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("tango")

from dt4acc.custom_tango.ioc.devices import server_grouping, tango_device_setup  # noqa: E402
from dt4acc.custom_tango.ioc.devices.server_grouping import SERVER_GROUPING_ENV, server_for  # noqa: E402


def test_cell_grouping_is_the_default(monkeypatch):
    monkeypatch.delenv(SERVER_GROUPING_ENV, raising=False)
    assert server_for("AN01-AR/EM-COR/CDRH.1") == ("AN01", "twin")
    assert server_for("AN01-SD/DG-EPOS/BPM.01") == ("AN01", "twin")
    assert server_for("AN06-SD/RF-HARM/CAV-pc") == ("AN06", "twin")


def test_a_domain_without_dash_is_a_cell_of_its_own(monkeypatch):
    monkeypatch.delenv(SERVER_GROUPING_ENV, raising=False)
    assert server_for("RING/QF/QF1") == ("RING", "twin")


def test_domain_grouping(monkeypatch):
    monkeypatch.setenv(SERVER_GROUPING_ENV, "domain")
    assert server_for("AN01-AR/EM-COR/CDRH.1") == ("AN01-AR", "twin")
    assert server_for("AN01-SD/DG-EPOS/BPM.01") == ("AN01-SD", "twin")


def test_the_simulator_devices_keep_a_server_each(monkeypatch):
    monkeypatch.delenv(SERVER_GROUPING_ENV, raising=False)
    assert server_for("simulator/ringsimulator/ringsimulator") == ("simulator", "ringsimulator")
    assert server_for("simulator/rfpc/rfpc") == ("simulator", "rfpc")


def test_family_grouping(monkeypatch):
    monkeypatch.setenv(SERVER_GROUPING_ENV, "family")
    assert server_for("AN01-AR/EM-COR/CDRH.1") == ("AN01-AR", "EM-COR")


def test_an_unknown_grouping_is_refused(monkeypatch):
    monkeypatch.setenv(SERVER_GROUPING_ENV, "arc")
    with pytest.raises(ValueError, match=SERVER_GROUPING_ENV):
        server_for("AN01-AR/EM-COR/CDRH.1")


def test_servers_to_start_follow_the_grouping(monkeypatch):
    monkeypatch.delenv(SERVER_GROUPING_ENV, raising=False)
    assert tango_device_setup.family_trl_to_single_server_arguments(
        "magnet: AN01-AR/EM-SX/SX.1"
    ) == ("AN01", "twin")


def _expected(name, server):
    return tango_device_setup.DeviceExpected(
        kind="magnet", name=name, class_name="MultipoleDevice",
        server_name=server[0], instance_name=server[1],
    )


def test_a_device_registered_in_another_server_is_reported(monkeypatch):
    plan = tango_device_setup.DevicePlan(devices=[
        _expected("AN01-AR/EM-SX/SX.1", ("AN01", "twin")),
        _expected("AN01-AR/EM-SX/SX.2", ("AN01", "twin")),
    ])
    registered = {"AN01-AR/EM-SX/SX.1": "AN01/twin", "AN01-AR/EM-SX/SX.2": "AN01-AR/EM-SX"}
    db = SimpleNamespace(get_device_info=lambda name: SimpleNamespace(ds_full_name=registered[name]))
    monkeypatch.setattr(tango_device_setup, "Database", lambda: db)
    monkeypatch.setattr(tango_device_setup, "build_device_plan", lambda: plan)

    report = tango_device_setup.check_devices()

    assert report.present == ["magnet: AN01-AR/EM-SX/SX.1"]
    assert len(report.errors) == 1 and "expected AN01/twin" in report.errors[0]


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

    monkeypatch.delenv(SERVER_GROUPING_ENV, raising=False)
    monkeypatch.setenv("DT4ACC_INTEGRATED_STRENGTH", "1")
    monkeypatch.setenv("DT4ACC_LOAD_MANAGERS", "dt4acc.custom_facility.soleil.liasion_translator_setup:load_managers")
    querries.configure_data_file(catalogue)
    lattice_loader.set_lattice_file(lattice)

    plan = tango_device_setup.build_device_plan()

    per_server = collections.Counter(d.server_str for d in plan.devices)
    simulator = {s for s in per_server if s.startswith("simulator/")}
    assert simulator == {"simulator/ringsimulator", "simulator/rfpc"}
    cells = {d.name.split("/")[0].split("-")[0] for d in plan.devices} - {"simulator"}
    assert len(per_server) == len(cells) + 2
    assert all(d.server_str == "/".join(server_for(d.name)) for d in plan.devices)
    assert server_grouping.DOMAIN_INSTANCE == "twin"
