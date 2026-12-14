"""The launcher drops its Tango client before forking the device servers.

server_manager.main() asks the Tango database which servers to start
(ensure_devices), then forks one process per server on Linux. A forked
server must not inherit the launcher's omniORB client and its database
connection: servers starting together would share that socket.
"""
import inspect
import re

import pytest

pytest.importorskip("tango")

import tango  # noqa: E402

from dt4acc.custom_tango.ioc import server_manager  # noqa: E402


def test_release_tango_client_cleans_up_the_api_util(monkeypatch):
    calls = []
    monkeypatch.setattr(tango.ApiUtil, "cleanup", staticmethod(lambda: calls.append("cleanup")))
    server_manager._release_tango_client()
    assert calls == ["cleanup"]


def test_launcher_releases_the_client_after_asking_the_database_and_before_forking():
    lines = inspect.getsource(server_manager).splitlines()

    def first_call(pattern):
        return next(i for i, line in enumerate(lines) if re.search(pattern, line))

    asked = first_call(r"=\s*ensure_devices\(")
    released = first_call(r"^\s+_release_tango_client\(\)\s*$")
    forked = first_call(r"_start_tango_server_process\(server_name")
    assert asked < released < forked


def test_servers_get_one_blas_thread_unless_set(monkeypatch):
    monkeypatch.delenv("OPENBLAS_NUM_THREADS", raising=False)
    monkeypatch.setenv("OMP_NUM_THREADS", "4")
    monkeypatch.delenv("MKL_NUM_THREADS", raising=False)
    server_manager._limit_server_blas_threads()
    import os
    assert os.environ["OPENBLAS_NUM_THREADS"] == "1"
    assert os.environ["MKL_NUM_THREADS"] == "1"
    assert os.environ["OMP_NUM_THREADS"] == "4"


def test_blas_threads_are_limited_after_the_service_and_before_the_servers():
    lines = inspect.getsource(server_manager).splitlines()

    def first_call(pattern):
        return next(i for i, line in enumerate(lines) if re.search(pattern, line))

    service = first_call(r"svc_proc\.start\(\)")
    limited = first_call(r"^\s+_limit_server_blas_threads\(\)\s*$")
    forked = first_call(r"_start_tango_server_process\(server_name")
    assert service < limited < forked


def test_launcher_takes_the_device_properties_from_the_service_before_the_check():
    """The device plan of the check would otherwise load the lattice again."""
    lines = inspect.getsource(server_manager).splitlines()

    def first_call(pattern):
        return next(i for i, line in enumerate(lines) if re.search(pattern, line))

    reachable = first_call(r"sync_proxy, _, _ = _connect_to_mexec_service\(\)")
    fetched = first_call(r"^\s+fetch_device_properties\(sync_proxy\)\s*$")
    asked = first_call(r"=\s*ensure_devices\(")
    assert reachable < fetched < asked
