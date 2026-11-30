"""Reset / Reinit of the Tango twins' simulator devices must not wait for the
recalculation they start: its results are pushed to the very device whose
command is still running (a deadlock, seen on the SOLEIL TL2 simulator after an
optics failure). The recalculation and the magnet devices' refresh follow in
the background."""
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
    refreshed = threading.Event()
    monkeypatch.setattr(ctrl, "_refresh_all_magnet_devices", refreshed.set)
    yield ctrl, calls, release, refreshed
    release.set()


@pytest.mark.parametrize("command", ["reset", "reinit"])
def test_returns_before_the_recalculation(controller, command):
    ctrl, calls, release, refreshed = controller
    t0 = time.time()
    getattr(ctrl, command)()
    assert time.time() - t0 < 1.0, "did not wait for the recalculation"
    assert calls == [command] and not refreshed.is_set()

    release.set()  # the device's command has returned: the results get through
    assert refreshed.wait(5), "magnet devices refreshed after the recalculation"
    assert calls == [command, "recalculated"]


def test_refresh_also_after_a_failed_recalculation(controller):
    ctrl, calls, _, refreshed = controller

    async def failing():
        raise RuntimeError("optics calculation failed")

    ctrl.delegate.reread_default_readings = failing
    ctrl.reset()
    assert refreshed.wait(5)
