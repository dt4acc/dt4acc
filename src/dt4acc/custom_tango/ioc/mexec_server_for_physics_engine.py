import asyncio
import functools
import importlib
import logging
import os
import threading
from collections import defaultdict

from dt4acc.core.utils.logger import get_logger
from dt4acc.core.bl.handle_lattice import lattice_loader
from dt4acc.custom_tango.ioc import mexec_config
from dt4acc.custom_tango.ioc.sync_mexec_proxy import SyncMexecProxy
from dt4acc.custom_tango.ioc.virtual_pass_through_command_rewriter import VirtualPassthroughCommandRewriter
from dt4acc_lib.pyat_simulator.accelerator_simulator import PyATAcceleratorSimulator
from dt4acc_lib.pyat_simulator.simulator_backend import SimulatorBackend

# Suppress transitions state machine INFO logs across all processes
logging.getLogger("transitions").setLevel(logging.WARNING)
logging.getLogger("transitions.core").setLevel(logging.WARNING)
logging.getLogger("dt4acc_lib").setLevel(logging.WARNING)

from dt4acc_lib.model.utils.command import BehaviourOnError, Command  # noqa: E402

logger = get_logger()

# Callable that returns (yellow_pages, liaison_manager, translator_service)
LOAD_MANAGERS_FN = None

# The twin's view settings and the connection to this service live in
# mexec_client (no pyAT): the device-server processes import that module only.
# Re-exported here for the launch scripts and existing callers.
from dt4acc.custom_tango.ioc.mexec_client import (  # noqa: E402,F401
    MEXEC_CONNECT_RETRY_INTERVAL_S,
    MEXEC_CONNECT_RETRY_TIMEOUT_S,
    MexecManagerService,
    _connect_to_mexec_service,
    engine_view,
    expected_view,
    lattice_properties_for_device,
    set_expected_view,
    settle_supplies_enabled,
    translated_design_view,
)


def _get_load_managers():
    """Return the load_managers callable set by the launch script."""
    if LOAD_MANAGERS_FN is not None:
        return LOAD_MANAGERS_FN

    spec = os.environ.get("DT4ACC_LOAD_MANAGERS")
    if spec:
        module_name, _, function_name = spec.partition(":")
        if not module_name or not function_name:
            raise ValueError("DT4ACC_LOAD_MANAGERS must use 'module:function' syntax")
        module = importlib.import_module(module_name)
        return getattr(module, function_name)

    if LOAD_MANAGERS_FN is None:
        raise ValueError(
            f"LOAD_MANAGERS_FN not set — set {__name__}.LOAD_MANAGERS_FN "
            "in the launch script before calling main(), or set DT4ACC_LOAD_MANAGERS"
        )


@functools.lru_cache(maxsize=1)
def local_device_to_lattice_properties() -> dict:
    """device_name -> sorted list of AT lattice-element properties it controls.

    Read straight from the active facility's liaison manager inverse table
    (LOAD_MANAGERS_FN, set by the facility's run_*_twin.py) — the single
    source of truth for how a Tango device name maps onto the AT lattice.
    It runs where load_managers() runs anyway: in this service (which hands
    the table to the device servers, SyncMexecProxy.sync_device_properties),
    at device registration, and in tests. load_managers() may read the
    lattice: a device-server process asks the service instead
    (mexec_client.fetch_device_properties).

    Use this instead of re-deriving the mapping from device-name patterns
    (e.g. "CDLV"/"CRFCY" substrings) or magnet type/subtype heuristics —
    those duplicate what the facility's liasion_translator_setup.py already
    computes correctly, and can drift out of sync with it.
    """
    _, lm, _ = _get_load_managers()()
    by_device = defaultdict(set)
    for elem in lm.inverse_lut.lut:
        for lat_p in elem.lat_ids:
            by_device[elem.dev_id.device_name].add(lat_p.property)
    return {name: sorted(props) for name, props in by_device.items()}


def twiss_in_from_env():
    """the beam entering a transfer line (yaml: beta, alpha, dispersion, closed_orbit)
    from ``DT4ACC_TWISS_IN_FILE``; None (a ring) if not set"""
    path = os.environ.get("DT4ACC_TWISS_IN_FILE")
    if not path:
        return None
    import yaml
    from dt4acc_lib.model.input.twiss_in import TwissIn

    with open(path) as fp:
        twiss_in = TwissIn(**yaml.safe_load(fp))
    logger.warning("MexecService: a transfer line, beam entering it %s", twiss_in)
    return twiss_in


def _build_mexec():
    """Build the TranslatingCommandExecutionEngine on the service process."""
    from dt4acc.core.bl.translating_command_execution_engine import (
        TranslatingCommandExecutionEngine,
    )

    acc = lattice_loader.load()
    backend = SimulatorBackend(
        name="Facility specific PYAT",
        acc=PyATAcceleratorSimulator(at_lattice=acc, twiss_in=twiss_in_from_env()),
    )
    load_managers = _get_load_managers()
    _, lm, ts = load_managers()

    cmd_rewriter = VirtualPassthroughCommandRewriter(liaison_manager=lm, translation_service=ts)

    return TranslatingCommandExecutionEngine(
        backend=backend,
        cmd_rewriter=cmd_rewriter,
        expected_view_for_output=engine_view(),
        num_readings=1,
    )

# ---------------------------------------------------------------------------
# MexecService — one process, one lattice, one mexec
# ---------------------------------------------------------------------------
def _run_mexec_service():
    """
    Entry point for the MexecService process.
    """
    service_loop = asyncio.new_event_loop()

    def _run_loop():
        logger.warning("Mexec service loop runing on pid %d", os.getpid())
        asyncio.set_event_loop(service_loop)
        service_loop.run_forever()

    threading.Thread(target=_run_loop, daemon=True, name="mexec-service-loop").start()

    future = asyncio.run_coroutine_threadsafe(_async_build_mexec(), service_loop)
    mexec = future.result(timeout=120)
    logger.warning("MexecService: lattice ready, mexec built. running on pid %d", os.getpid())
    if settle_supplies_enabled():
        n = asyncio.run_coroutine_threadsafe(_settle_supplies(mexec), service_loop).result(timeout=600)
        logger.warning("MexecService: %d power supplies set to their nominal current", n)


    proxy = SyncMexecProxy(mexec=mexec, service_loop=service_loop)
    MexecManagerService.register("get_mexec_proxy", callable=lambda: proxy)
    MexecManagerService.register("sync_reset", callable=proxy.sync_reset)
    MexecManagerService.register("sync_reinit", callable=proxy.sync_reinit)
    MexecManagerService.register("sync_peek", callable=proxy.sync_peek)

    mgr = MexecManagerService(
        address=(mexec_config._MANAGER_HOST, mexec_config._MANAGER_PORT),
        authkey=mexec_config._MANAGER_AUTHKEY,
    )
    mgr.get_server().serve_forever()


async def _async_build_mexec():
    return _build_mexec()


async def _settle_supplies(mexec) -> int:
    """Write every power supply's current, as translated from the loaded
    lattice (device_values), back through the liaison once: the twin then
    starts at its supplies' nominal currents, and writing a device's own
    value back is a no-op. The lattice file need not be in the liaison's
    image (e.g. dipole shares of combined-function magnets missing)."""
    from dt4acc.custom_tango.ioc.device_values import device_value_from, lattice_ids, supply_names

    _, lm, ts = _get_load_managers()()
    currents = {}
    for name in supply_names(lm):
        values = {}
        for lat in lattice_ids(lm, name, "set_current"):
            try:
                values[lat] = await mexec.backend.read(lat.element_name, lat.property)
            except Exception:
                continue
        current = device_value_from(lm, ts, values, name, "set_current")
        if current is not None:
            currents[name] = current
    for name, current in currents.items():
        await mexec.set([Command(id=name, property="set_current", value=current,
                                 behaviour_on_error=BehaviourOnError.stop)])
    return len(currents)


