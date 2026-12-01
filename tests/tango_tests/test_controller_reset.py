"""Reset / Reinit of the Tango twins' simulator devices must not wait for the
recalculation they start: its results are pushed to the very device whose
command is still running (a deadlock, seen on the SOLEIL TL2 simulator after an
optics failure). The magnet devices are refreshed before the command returns,
as before; the recalculation follows in the background."""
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
    assert calls == [command, "refreshed"], "magnet devices refreshed before returning"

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
