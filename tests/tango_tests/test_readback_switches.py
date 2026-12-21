"""The readback switches of the Tango servers (single_server.enable_device_view_readback,
enable_supply_readback), set by a facility's run script in the launcher, reach the server
processes also when they are spawned (Windows): through the environment. No Tango server
needed."""

import multiprocessing as mp

import pytest

pytest.importorskip("tango")

from dt4acc.custom_tango.ioc import single_server  # noqa: E402


def _switches_of_a_new_server_process(queue):
    from dt4acc.custom_tango.ioc import single_server as server

    queue.put((server._device_view, server.supply_readback_enabled()))


@pytest.fixture
def switches_off(monkeypatch):
    monkeypatch.delenv(single_server.DEVICE_VIEW_READBACK_ENV, raising=False)
    monkeypatch.delenv(single_server.SUPPLY_READBACK_ENV, raising=False)
    monkeypatch.setattr(single_server, "_device_view", False)
    monkeypatch.setattr(single_server, "_supply_readback", False)


def _in_a_spawned_process():
    context = mp.get_context("spawn")
    queue = context.Queue()
    process = context.Process(target=_switches_of_a_new_server_process, args=(queue,))
    process.start()
    try:
        return queue.get(timeout=120)
    finally:
        process.join(30)


def test_off_by_default(switches_off):
    assert _in_a_spawned_process() == (False, False)


def test_a_spawned_server_process_sees_the_switches(switches_off):
    single_server.enable_device_view_readback()
    single_server.enable_supply_readback()
    assert single_server._device_view and single_server.supply_readback_enabled()
    assert _in_a_spawned_process() == (True, True)
