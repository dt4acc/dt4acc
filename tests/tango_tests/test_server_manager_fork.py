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
