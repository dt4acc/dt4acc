"""The MexecService port on Windows: a port Windows has reserved (Hyper-V, WSL,
Docker: WinError 10013) is replaced by a free one, before any child process
starts. No Tango server needed; the sockets are stand-ins."""

import pytest

from dt4acc.custom_tango.ioc import mexec_config


def _socket_refusing(port: int, winerror: int, free: int = 61234):
    class Socket:
        def __init__(self, *_):
            self.port = None

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def bind(self, address):
            if address[1] == port:
                error = OSError(f"bind to {port} refused")
                error.winerror = winerror
                raise error
            self.port = address[1] or free

        def getsockname(self):
            return ("127.0.0.1", self.port)

    return Socket


def test_a_reserved_port_is_replaced_on_windows(monkeypatch):
    monkeypatch.setattr(mexec_config.socket, "socket", _socket_refusing(50200, winerror=10013))
    assert mexec_config.free_port_if_reserved(50200, platform="win32") == 61234


def test_a_port_in_use_is_kept(monkeypatch):
    """another twin on it: the MexecService's own error says so"""
    monkeypatch.setattr(mexec_config.socket, "socket", _socket_refusing(50200, winerror=10048))
    assert mexec_config.free_port_if_reserved(50200, platform="win32") == 50200


def test_a_free_port_is_kept(monkeypatch):
    monkeypatch.setattr(mexec_config.socket, "socket", _socket_refusing(1, winerror=10013))
    assert mexec_config.free_port_if_reserved(50200, platform="win32") == 50200


def test_elsewhere_the_port_is_kept(monkeypatch):
    monkeypatch.setattr(mexec_config.socket, "socket", _socket_refusing(50200, winerror=10013))
    assert mexec_config.free_port_if_reserved(50200, platform="linux") == 50200


def test_the_launcher_passes_the_free_port_to_its_processes(monkeypatch):
    pytest.importorskip("tango")
    from dt4acc.custom_tango.ioc import server_manager

    monkeypatch.setattr(mexec_config, "_MANAGER_PORT", 50200)
    monkeypatch.setattr(mexec_config, "free_port_if_reserved", lambda port: 61234)
    monkeypatch.setenv(mexec_config.MEXEC_PORT_ENV, "50200")
    server_manager._use_a_free_port_if_reserved()
    assert mexec_config._MANAGER_PORT == 61234
    import os

    assert os.environ[mexec_config.MEXEC_PORT_ENV] == "61234"  # the spawned processes read it
