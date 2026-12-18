"""Which Tango device server (process) hosts a device.

Every device server is a process, and on Windows a spawned interpreter
that imports dt4acc, Tango and numpy and connects to the MexecService: the
fewer servers, the faster and lighter the twin starts. Devices are
therefore grouped (DT4ACC_TANGO_SERVER_GROUPING):

- ``family`` (the default): one server per domain and family, e.g.
  ``AN01-AR/EM-COR`` (the grouping and the server names before);
- ``domain``: one server per domain, e.g. ``DT4ACCTwin/AN01-AR``;
- ``cell``: one server per cell, the part of the domain before its first
  ``-``: an arc and its straight section, e.g. all the devices of AN01-AR
  and AN01-SD in the server ``DT4ACCTwin/AN01``. A domain without ``-`` is
  a cell of its own.

``cell`` fits SOLEIL's names (``ANxx-AR``, ``ANxx-SD``): the SOLEIL twins
make it their default (:func:`default_grouping`). Elsewhere the part before
the ``-`` can name the whole machine (MAX IV R1: ``R1-1``, ``R1-101``, ...),
which would put every device in one server: a facility opts in once its
domain names fit.

As Tango names servers ``executable/instance``, the twin's servers share
the executable name ``DT4ACCTwin`` and the cell or domain is the instance.
The simulator's devices (``simulator/ringsimulator/ringsimulator``,
``simulator/rfpc/rfpc``) keep a server each: ``DT4ACCTwin/ringsimulator``,
``DT4ACCTwin/rfpc`` (``simulator/ringsimulator``, ``simulator/rfpc`` with
``family``).

SOLEIL II V3636 (1844 devices), ready line of the full twin, launching
every server at once (2026-12-14):

- family, 145 servers: Linux 68-71 s, 2.0 GB; Windows workstation out of
  memory;
- domain, 42 servers: Linux 38-40 s, 0.9 GB; Windows 154-184 s, 4.1 GB
  committed;
- cell, 22 servers: Linux 32-36 s, 0.65 GB; Windows 135-143 s, 2.9 GB
  committed.

(Linux: dev-el9-1, dev-el9-2, dev-el7-4, PSS of all the twin's processes.)

Registration (tango_device_setup) and the server processes (single_server)
both ask server_for(), so a device is registered in the server that serves
it. Changing the grouping changes the servers of registered devices: the
Tango database must be recreated (the embedded one is, by --force-kill-db).
"""

import os

from dt4acc_lib.model.utils.tango_resource_locator import TangoResourceLocator

SERVER_GROUPING_ENV = "DT4ACC_TANGO_SERVER_GROUPING"
GROUPINGS = ("cell", "domain", "family")
DEFAULT_GROUPING = "family"
#: the executable name of the twin's servers (cell and domain groupings)
SERVER_NAME = "DT4ACCTwin"
#: domains whose devices keep a server per family
SEPARATE_DOMAINS = ("simulator",)


def _checked(value: str) -> str:
    if value not in GROUPINGS:
        raise ValueError(f"{SERVER_GROUPING_ENV} must be one of {GROUPINGS}, not {value!r}")
    return value


def server_grouping() -> str:
    return _checked(os.environ.get(SERVER_GROUPING_ENV, DEFAULT_GROUPING).strip().lower() or DEFAULT_GROUPING)


def default_grouping(grouping: str) -> str:
    """A facility's default grouping, unless DT4ACC_TANGO_SERVER_GROUPING is set:
    exported, so that the registration, the device check and the spawned server
    processes all use it. Call it before any device is registered or served.
    Returns the grouping in use."""
    os.environ.setdefault(SERVER_GROUPING_ENV, _checked(grouping))
    return server_grouping()


def server_for(device_name: str) -> tuple[str, str]:
    """(server name, instance name) of the Tango server hosting ``device_name``."""
    trl = TangoResourceLocator.from_trl(device_name)
    grouping = server_grouping()
    if grouping == "family":
        return trl.domain, trl.family
    if trl.domain in SEPARATE_DOMAINS:
        return SERVER_NAME, trl.family
    if grouping == "cell":
        return SERVER_NAME, trl.domain.split("-", 1)[0]
    return SERVER_NAME, trl.domain
