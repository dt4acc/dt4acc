"""The launcher's device check: a twin that would serve none or only part of its
devices stops with an error instead of reporting ready (review of #134).

With a Tango database registered with another server grouping (e.g. ``family``,
then started with SOLEIL's ``cell``), every device is in a server the twin does
not start. No Tango server needed: the database and the plan are stand-ins.
"""

import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("tango")

from dt4acc.custom_tango.ioc import server_manager  # noqa: E402
from dt4acc.custom_tango.ioc.devices import tango_device_setup as setup  # noqa: E402
from dt4acc.custom_tango.ioc.server_manager import _ShutdownSignals  # noqa: E402

QUAD = "AN01-AR/EM-QUAD/QF.01"


def _plan_and_database(monkeypatch, registered_in: str):
    """the plan: one quadrupole, served by DT4ACCTwin/AN01; the database: registered in ``registered_in``"""
    expected = setup.DeviceExpected("magnet", QUAD, "MultipoleDevice", "DT4ACCTwin", "AN01")
    monkeypatch.setattr(setup, "build_device_plan", lambda **_: setup.DevicePlan(devices=[expected]))

    class Database:
        def get_device_info(self, name):
            return SimpleNamespace(ds_full_name=registered_in)

    monkeypatch.setattr(setup, "Database", Database)


def test_a_device_in_another_server_is_reported(monkeypatch):
    _plan_and_database(monkeypatch, "DT4ACCTwin/AN01-AR")
    report = setup.check_devices()
    assert report.other_server == [f"magnet: {QUAD}"]
    assert not report.present and len(report.errors) == 1


def test_the_start_is_refused_when_devices_are_in_another_server(monkeypatch):
    _plan_and_database(monkeypatch, "AN01-AR/EM-QUAD")  # registered with the family grouping
    monkeypatch.setenv("DT4ACC_TANGO_SERVER_GROUPING", "cell")
    with pytest.raises(setup.DevicesInAnotherServer, match="--force-kill-db"):
        setup.ensure_devices(register_missing=False)


def test_devices_in_their_server_are_served(monkeypatch):
    _plan_and_database(monkeypatch, "DT4ACCTwin/AN01")
    monkeypatch.setenv("DT4ACC_TANGO_SERVER_GROUPING", "cell")
    assert setup.ensure_devices(register_missing=False) == [("DT4ACCTwin", "AN01")]


class _AliveProcess:
    pid = 1

    def __init__(self, **_):
        pass

    def start(self):
        pass

    def is_alive(self):
        return True


@pytest.mark.parametrize("check", ["another server", "nothing registered"])
def test_the_launcher_stops_with_an_error_instead_of_ready(monkeypatch, check):
    def ensure_devices(register_missing):
        if check == "another server":
            raise setup.DevicesInAnotherServer("registered with another grouping")
        return []

    def went_on():
        raise AssertionError("the launcher went on after the device check")

    monkeypatch.setattr(server_manager.mp, "Process", _AliveProcess)
    monkeypatch.setattr(server_manager.time, "sleep", lambda _s: None)
    monkeypatch.setattr(server_manager, "_connect_to_mexec_service", lambda: (object(), None, None))
    monkeypatch.setattr(server_manager, "fetch_device_properties", lambda _proxy: None)
    monkeypatch.setattr(server_manager, "ensure_devices", ensure_devices)
    monkeypatch.setattr(server_manager, "_release_tango_client", went_on)  # the next step: servers start
    stop_evt = threading.Event()

    processes = []
    assert server_manager._run(processes, stop_evt, _ShutdownSignals(stop_evt)) == 1
    assert len(processes) == 1, "only the MexecService was started"
