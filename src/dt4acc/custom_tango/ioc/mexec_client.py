"""What a Tango device-server process needs from the MexecService, without pyAT.

The MexecService process (mexec_server_for_physics_engine) owns the lattice,
the liaison manager and the translation service. A device-server process only
talks to it through a multiprocessing manager: this module holds that client
side, the twin's view settings and the device -> lattice properties table, and
imports neither pyAT nor the lattice. Each server process imports it, so on
Windows (spawn, one fresh interpreter per server) keeping pyAT out of it saves
the import and the lattice reading in every server.

mexec_server_for_physics_engine re-exports these names for existing callers.
"""

import multiprocessing.managers
import os
import time

from dt4acc.core.utils.logger import get_logger
from dt4acc.custom_tango.ioc import mexec_config

logger = get_logger()

# Expected view for output — "design" (commands in lattice space),
# "device" where the Tango devices are a facility's own devices (power
# converters, magnets) translated by the liaison manager / translation service.
# Read it through expected_view(): a launch script calls set_expected_view()
# (which also sets DT4ACC_VIEW, inherited by the server processes) before the
# twin starts.
EXPECTED_VIEW = "design"


def expected_view() -> str:
    """The view the twin runs in: DT4ACC_VIEW, else EXPECTED_VIEW."""
    return os.environ.get("DT4ACC_VIEW", EXPECTED_VIEW)


def engine_view() -> str:
    """The view the command execution engine expects its commands in:
    DT4ACC_ENGINE_VIEW, else the twin's view (expected_view()).

    A facility running design-view devices (no power converters) may still
    have its engine in the device view: the magnets then write and read in
    their device space (their names), translated to the lattice by the
    liaison manager and the translation service, the one conversion path
    (see translated_design_view())."""
    return os.environ.get("DT4ACC_ENGINE_VIEW", expected_view())


def translated_design_view() -> bool:
    """Design-view devices whose commands the engine translates: the magnet
    devices address the engine by their device name, not their lattice
    element (see engine_view())."""
    return expected_view() == "design" and engine_view() == "device"


def settle_supplies_enabled() -> bool:
    """Start (and re-initialise) at the power supplies' nominal currents:
    DT4ACC_SETTLE_SUPPLIES=1, device view only (see _settle_supplies)."""
    return os.environ.get("DT4ACC_SETTLE_SUPPLIES") == "1" and expected_view() == "device"


def set_expected_view(view: str) -> None:
    """Choose the view for this process and the ones it starts."""
    global EXPECTED_VIEW
    if view not in ("design", "device"):
        raise ValueError(f"view must be 'design' or 'device', not {view!r}")
    EXPECTED_VIEW = view
    os.environ["DT4ACC_VIEW"] = view


# ---------------------------------------------------------------------------
# Connection to the MexecService
# ---------------------------------------------------------------------------
MEXEC_CONNECT_RETRY_TIMEOUT_S = float(os.environ.get("DT4ACC_MEXEC_CONNECT_RETRY_TIMEOUT_S", "15"))
MEXEC_CONNECT_RETRY_INTERVAL_S = float(os.environ.get("DT4ACC_MEXEC_CONNECT_RETRY_INTERVAL_S", "0.2"))


class MexecManagerService(multiprocessing.managers.BaseManager):
    pass


def _connect_to_mexec_service():
    """(SyncMexecProxy proxy, sync_reset, sync_reinit) of the running service,
    retrying refused connections for MEXEC_CONNECT_RETRY_TIMEOUT_S."""
    MexecManagerService.register("get_mexec_proxy")
    MexecManagerService.register("sync_reset")
    MexecManagerService.register("sync_reinit")
    MexecManagerService.register("sync_peek")
    deadline = time.monotonic() + MEXEC_CONNECT_RETRY_TIMEOUT_S

    while True:
        try:
            client = MexecManagerService(
                address=(mexec_config._MANAGER_HOST, mexec_config._MANAGER_PORT),
                authkey=mexec_config._MANAGER_AUTHKEY,
            )
            client.connect()
            return client.get_mexec_proxy(), client.sync_reset, client.sync_reinit
        except (ConnectionRefusedError, EOFError, OSError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(MEXEC_CONNECT_RETRY_INTERVAL_S)


# ---------------------------------------------------------------------------
# Device name -> lattice properties
# ---------------------------------------------------------------------------
_device_properties = None  # set by fetch_device_properties() in a server process


def fetch_device_properties(sync_proxy) -> dict:
    """Ask the service, once, which lattice properties each device controls,
    and keep the answer for this process (see lattice_properties_for_device)."""
    global _device_properties
    _device_properties = dict(sync_proxy.sync_device_properties())
    return _device_properties


def _device_to_lattice_properties() -> dict:
    """The table from the service when this process fetched it, else computed
    here from the facility's load_managers() (registration, the service
    itself, tests): that path reads the lattice and imports pyAT."""
    if _device_properties is not None:
        return _device_properties
    from dt4acc.custom_tango.ioc.mexec_server_for_physics_engine import local_device_to_lattice_properties

    return local_device_to_lattice_properties()


def lattice_properties_for_device(device_name: str, default=("main_strength",)) -> list:
    """Return the AT lattice-element properties the given Tango device name
    controls (e.g. ["main_strength"], ["B1"], ["A1"], ["frequency", "voltage"]),
    per the active facility's liaison manager. Falls back to `default` if the
    device has no liaison entry (shouldn't normally happen for a registered
    controlled element).
    """
    return list(_device_to_lattice_properties().get(device_name, list(default)))
