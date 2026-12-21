"""Reset / Reinit of the Tango twins' simulator devices must not wait for the
recalculation they start: its results are pushed to the very device whose
command is still running (a deadlock, seen on the SOLEIL TL2 simulator after an
optics failure). Nor for the magnet devices' refresh, about 2000 on the SOLEIL II
ring: both follow in the background."""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from dt4acc.custom_tango.ioc.tango_controller import TangoController


@pytest.fixture
def controller(monkeypatch):
    release = threading.Event()
    calls = []

    async def reread_default_readings():
        # as a push to the device blocked behind the running command
        await asyncio.get_running_loop().run_in_executor(None, release.wait, 10)
        calls.append("recalculated")

    delegate = SimpleNamespace(mexec=SimpleNamespace(), reread_default_readings=reread_default_readings)
    ctrl = TangoController(
        controller_delegate=delegate, name="test",
        sync_reset=lambda: calls.append("reset"), sync_reinit=lambda: calls.append("reinit"),
    )
    monkeypatch.setattr(ctrl, "_refresh_all_magnet_devices", lambda: calls.append("refreshed"))
    yield ctrl, calls, release
    release.set()


@pytest.mark.parametrize("command", ["reset", "reinit"])
def test_returns_before_the_recalculation(controller, command):
    ctrl, calls, release = controller
    t0 = time.time()
    getattr(ctrl, command)()
    assert time.time() - t0 < 1.0, "did not wait for the recalculation"
    assert calls == [command, "refreshed"]

    release.set()  # the device's command has returned: the results get through
    end = time.time() + 5
    while "recalculated" not in calls and time.time() < end:
        time.sleep(0.05)
    assert calls == [command, "refreshed", "recalculated"]


def test_a_failed_recalculation_is_logged(controller, monkeypatch):
    from dt4acc.custom_tango.ioc import tango_controller as module

    ctrl, calls, _ = controller
    logged = threading.Event()
    monkeypatch.setattr(module.logger, "warning", lambda msg, *args: "recalculation failed" in msg and logged.set())

    async def failing():
        raise RuntimeError("optics calculation failed")

    ctrl.delegate.reread_default_readings = failing
    ctrl.reset()
    assert calls == ["reset", "refreshed"] and logged.wait(5)


class FakeTango:
    """stand in for the Tango database and the device proxies"""

    def __init__(self, monkeypatch, exported, own):
        import tango
        from dt4acc.config.data import querries

        self.created, self.refreshed = [], []
        self.failures = {}  # device: how many of its next refreshes fail
        self.hung = set()  # devices whose server does not answer in time
        self.tried = []
        self.gate = threading.Event()  # closed: RefreshFromCache takes long
        self.gate.set()
        fake = self

        class Database:
            def get_device_exported_for_class(self, class_name):
                return SimpleNamespace(value_string=exported.get(class_name, []))

        class DeviceProxy:
            def __init__(self, name):
                self.name = name
                fake.created.append(name)

            def set_timeout_millis(self, _):
                pass

            def command_inout(self, command):
                assert command == "RefreshFromCache"
                fake.gate.wait(10)
                fake.tried.append(self.name)
                if self.name in fake.hung:
                    raise Exception(SimpleNamespace(reason="API_DeviceTimedOut"))  # as tango.DevFailed
                if fake.failures.get(self.name, 0):
                    fake.failures[self.name] -= 1
                    raise RuntimeError("timeout")
                fake.refreshed.append(self.name)

        monkeypatch.setattr(tango, "Database", Database)
        monkeypatch.setattr(tango, "DeviceProxy", DeviceProxy)
        monkeypatch.setattr(querries, "get_controlled_elements", lambda: own)


EXPORTED = {"MultipoleDevice": ["AN01-AR/EM-QP/Q.01", "LT2/EM-QP/Q.01"],
            "CavityPowerConverterDevice": ["AN01-AR/RF/CAV-pc", "LT2/RF/CAV-pc"]}
OWN = [{"name": "an01-ar/em-qp/q.01", "pc": "AN01-AR/EM-QP/Q.01-pc"}, {"name": "cav", "pc": "AN01-AR/RF/CAV-pc"}]
OWN_DEVICES = ["AN01-AR/EM-QP/Q.01", "AN01-AR/RF/CAV-pc"]


def wait_until(predicate, timeout_s=5.0):
    end = time.time() + timeout_s
    while not predicate() and time.time() < end:
        time.sleep(0.01)
    return predicate()


@pytest.fixture
def refreshing_controller(monkeypatch):
    """a controller with its own refresh; no physics engine: the bulk refresh fails, and is logged"""
    from dt4acc.custom_tango.ioc import tango_controller as module

    def no_engine():
        raise ConnectionRefusedError("no physics engine")

    async def reread_default_readings():
        pass

    monkeypatch.setattr(module, "_connect_to_mexec_service", no_engine)
    delegate = SimpleNamespace(mexec=SimpleNamespace(), reread_default_readings=reread_default_readings)
    return TangoController(controller_delegate=delegate, name="test", sync_reset=lambda: None,
                           sync_reinit=lambda: None)


def test_only_the_twins_own_devices_are_refreshed(monkeypatch, refreshing_controller):
    """two twins on one Tango database"""
    tango = FakeTango(monkeypatch, EXPORTED, OWN)
    refreshing_controller.reset()
    assert wait_until(lambda: not refreshing_controller.devices_refreshing)
    assert sorted(tango.refreshed) == OWN_DEVICES


def test_proxies_are_created_once(monkeypatch, refreshing_controller):
    tango = FakeTango(monkeypatch, EXPORTED, OWN)
    for _ in range(3):
        refreshing_controller.reset()
        assert wait_until(lambda: not refreshing_controller.devices_refreshing)
    assert sorted(tango.created) == OWN_DEVICES
    assert sorted(tango.refreshed) == sorted(3 * OWN_DEVICES)


@pytest.mark.parametrize("command", ["reset", "reinit"])
def test_returns_before_the_devices_are_refreshed(monkeypatch, refreshing_controller, command):
    tango = FakeTango(monkeypatch, EXPORTED, OWN)
    tango.gate.clear()
    t0 = time.time()
    getattr(refreshing_controller, command)()
    assert time.time() - t0 < 1.0, "did not wait for the devices"
    assert refreshing_controller.devices_refreshing and not tango.refreshed
    tango.gate.set()
    assert wait_until(lambda: not refreshing_controller.devices_refreshing)
    assert sorted(tango.refreshed) == OWN_DEVICES


def test_a_reset_during_the_refresh_starts_it_over(monkeypatch, refreshing_controller):
    tango = FakeTango(monkeypatch, EXPORTED, OWN)
    tango.gate.clear()
    refreshing_controller.reset()
    assert wait_until(lambda: tango.created)
    refreshing_controller.reset()
    tango.gate.set()
    assert wait_until(lambda: not refreshing_controller.devices_refreshing)
    assert sorted(tango.refreshed[-2:]) == OWN_DEVICES, "all of them after the second reset"


@pytest.mark.parametrize("refuses_mixed, n_calls", [(False, 1), (True, 3)])
def test_cache_refresh_reads_all_at_once(monkeypatch, refuses_mixed, n_calls):
    """every call may wait for a calculation; where it fails, property by property"""
    from dt4acc.custom_tango.ioc import single_server

    for name in ("_nominal_cache", "_initial_values_cache", "_initial_strength_cache"):
        monkeypatch.setattr(single_server, name, {})
    calls = []

    def sync_trigger_read(ids, props):
        calls.append(props)
        if refuses_mixed and len(set(props)) > 1:
            raise ValueError("unknown property")
        return [(i, p, {"frequency": 5e8, "voltage": 1.5e6}[p]) for i, p in zip(ids, props)]

    single_server.refresh_cache_from_lattice(
        SimpleNamespace(sync_trigger_read=sync_trigger_read), ["cav"], {"cav": ["frequency", "voltage"]})
    assert single_server._nominal_cache == {"cav": {"frequency": 5e8, "voltage": 1.5e6}}
    assert len(calls) == n_calls


@pytest.mark.parametrize("n_failures, reported", [(1, []), (2, OWN_DEVICES[:1])])
def test_a_failed_device_is_tried_again(monkeypatch, refreshing_controller, n_failures, reported):
    from dt4acc.custom_tango.ioc import tango_controller as module

    errors = []
    monkeypatch.setattr(module.logger, "error", lambda msg, name, reason: errors.append(name))
    tango = FakeTango(monkeypatch, EXPORTED, OWN)
    tango.failures[OWN_DEVICES[0]] = n_failures
    refreshing_controller.reset()
    assert wait_until(lambda: not refreshing_controller.devices_refreshing)
    assert errors == reported
    assert sorted(tango.refreshed) == [name for name in OWN_DEVICES if name not in reported]


def test_the_failed_devices_are_counted(monkeypatch, refreshing_controller):
    """for clients: devices_refreshing drops to false also when some failed"""
    tango = FakeTango(monkeypatch, EXPORTED, OWN)
    tango.failures[OWN_DEVICES[0]] = 2
    refreshing_controller.reset()
    assert wait_until(lambda: not refreshing_controller.devices_refreshing)
    assert refreshing_controller.devices_refresh_failed == 1
    tango.failures.clear()
    refreshing_controller.reset()
    assert wait_until(lambda: not refreshing_controller.devices_refreshing)
    assert refreshing_controller.devices_refresh_failed == 0


def test_a_server_that_does_not_answer_has_its_other_devices_skipped(monkeypatch, refreshing_controller):
    """each would wait for the timeout too"""
    same_server = ["AN01-AR/EM-QP/Q.01", "AN01-AR/EM-QP/Q.02", "AN01-AR/EM-QP/Q.03"]
    own = [{"name": name} for name in same_server]
    tango = FakeTango(monkeypatch, {"MultipoleDevice": same_server}, own)
    tango.hung.add(same_server[0])
    refreshing_controller.reset()
    assert wait_until(lambda: not refreshing_controller.devices_refreshing)
    assert tango.tried == [same_server[0]] * 2, "once per pass, the others skipped"
    assert refreshing_controller.devices_refresh_failed == 3
