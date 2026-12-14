"""A Tango device-server process asks the MexecService instead of loading pyAT.

On Windows every device server is a spawned interpreter: importing pyAT
(about 55 MB with matplotlib, h5py, scipy) and reading the lattice for
load_managers() in each of them made a full SOLEIL II twin run out of memory
and start slowly. The server side imports neither: it fetches the device ->
lattice properties table from the service once, and the service converts
lattice values for it.
"""
import subprocess
import sys
import textwrap
from types import SimpleNamespace

import pytest

pytest.importorskip("tango")

from dt4acc.custom_tango.ioc import mexec_client  # noqa: E402
from dt4acc.custom_tango.ioc.sync_mexec_proxy import SyncMexecProxy  # noqa: E402

HEAVY = ("at", "matplotlib", "h5py", "scipy", "dt4acc_lib.pyat_simulator")


def test_a_device_server_process_does_not_import_pyat():
    """What a spawned server imports: the launcher module (re-imported as
    __mp_main__), the server module and the Tango device classes."""
    code = textwrap.dedent(f"""
        import sys
        import dt4acc.custom_facility.soleil.run_soleil_twin
        from dt4acc.custom_tango.ioc import single_server
        from dt4acc.custom_tango.ioc.devices.tango_device_setup import get_all_device_classes
        get_all_device_classes()
        print(sorted(m for m in {HEAVY!r} if m in sys.modules))
    """)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip().splitlines()[-1] == "[]"


@pytest.fixture
def no_fetched_table(monkeypatch):
    monkeypatch.setattr(mexec_client, "_device_properties", None)


def test_fetched_table_is_used_without_load_managers(no_fetched_table, monkeypatch):
    from dt4acc.custom_tango.ioc import mexec_server_for_physics_engine as service

    def must_not_run():
        raise AssertionError("a server process must not build the managers")

    monkeypatch.setattr(service, "local_device_to_lattice_properties", must_not_run)
    proxy = SimpleNamespace(sync_device_properties=lambda: {"AN01-AR/EM-COR/CDRH.1": ["x_kick"]})

    mexec_client.fetch_device_properties(proxy)

    assert mexec_client.lattice_properties_for_device("AN01-AR/EM-COR/CDRH.1") == ["x_kick"]
    assert mexec_client.lattice_properties_for_device("unknown") == ["main_strength"]


def test_without_fetched_table_it_is_computed_locally(no_fetched_table, monkeypatch):
    from dt4acc.custom_tango.ioc import mexec_server_for_physics_engine as service

    monkeypatch.setattr(service, "local_device_to_lattice_properties", lambda: {"QF": ["main_strength"]})
    assert mexec_client.lattice_properties_for_device("QF") == ["main_strength"]


def _proxy_with(load_managers, monkeypatch, peek=2.0):
    from dt4acc.custom_tango.ioc import mexec_server_for_physics_engine as service

    monkeypatch.setattr(service, "LOAD_MANAGERS_FN", load_managers)
    proxy = SyncMexecProxy.__new__(SyncMexecProxy)
    proxy.sync_peek = lambda element_id, prop: peek
    return proxy


def test_service_gives_its_device_properties(monkeypatch):
    from dt4acc.custom_tango.ioc import mexec_server_for_physics_engine as service

    monkeypatch.setattr(service, "local_device_to_lattice_properties", lambda: {"QF": ("main_strength",)})
    proxy = SyncMexecProxy.__new__(SyncMexecProxy)
    assert proxy.sync_device_properties() == {"QF": ["main_strength"]}


def test_service_converts_a_peeked_value_forward(monkeypatch):
    conversion = SimpleNamespace(forward=lambda value: value * 3)
    ts = SimpleNamespace(get=lambda conversion_id: conversion)
    proxy = _proxy_with(lambda: (None, None, ts), monkeypatch)
    assert proxy.sync_peek_device_value("QF.1", "main_strength") == 6.0


def test_service_returns_the_lattice_value_without_conversion(monkeypatch):
    def no_conversion(conversion_id):
        raise KeyError(conversion_id)

    ts = SimpleNamespace(get=no_conversion)
    proxy = _proxy_with(lambda: (None, None, ts), monkeypatch)
    assert proxy.sync_peek_device_value("QF.1", "main_strength") == 2.0
