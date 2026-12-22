#!/usr/bin/env python3
"""
server_manager.py
=================

Process topology
----------------

.. code-block:: text

    Main process (this file)
    │
    ├── MexecService (mp.Process, daemon)
    │     One process owns the pyAT lattice and the
    │     TranslatingCommandExecutionEngine (mexec).
    │     Exposes a SyncMexecProxy via multiprocessing.managers TCP socket.
    │     The asyncio event loop inside this process runs forever so that
    │     backend state-machine transitions fire correctly between calls.
    │
    ├── TangoServerProcess × N  (one per domain/family from tango_device_setup)
    │     Each spawned by single_server.main_loop().
    │     Connects to MexecService and gets a SyncMexecProxy.
    │     single_server injects an AsyncMexecAdapter into the process so that
    │     TangoController and device write-handlers can call await mexec.set()/trigger_read().
    │
    └── magnet-heartbeat-thread
          Periodically writes to one magnet to keep calculations firing
          and verify the system is alive end-to-end.
"""

import itertools
import multiprocessing as mp
import os
import signal
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Sequence

import select
from tango import DeviceProxy, DevFailed

from dt4acc.custom_tango.ioc.mexec_server_for_physics_engine import _run_mexec_service, _connect_to_mexec_service
from dt4acc.custom_tango.ioc.mexec_client import fetch_device_properties
from dt4acc.custom_tango.ioc.devices.tango_device_setup import (
    DevicesInAnotherServer,
    ensure_devices,
    register_all_devices,
)
from dt4acc.custom_tango.ioc.devices.virtual_devices import RING_SIM_DEV
from dt4acc.custom_tango.ioc.devices.server_grouping import server_for
from dt4acc.custom_tango.ioc import mexec_config, single_server
from dt4acc.custom_tango.ioc.die_with_launcher import die_with_parent, kill_children_with_this_process
from dt4acc.core.utils.logger import get_logger


logger = get_logger()

# ---------------------------------------------------------------------------
# Facility configuration — set by the launch script before calling main()
# ---------------------------------------------------------------------------

# Path to the AT lattice file (.m or .json)


# Heartbeat — pure recalculation, no lattice writes, no noise
# Set by the launch script. Period in seconds (0 = disabled).
HEARTBEAT_PERIOD = 1.0
DEFAULT_TANGO_START_BATCH_SIZE = 0
TANGO_START_BATCH_SIZE_ENV = "DT4ACC_TANGO_START_BATCH_SIZE"
DEFAULT_TANGO_START_TIMEOUT_S = 240.0
TANGO_START_TIMEOUT_ENV = "DT4ACC_TANGO_START_TIMEOUT_S"
#: the launcher's pid, exported by main() for its children (_child): a child started after
#: the launcher ended (killed hard) stops at once
LAUNCHER_PID_ENV = "DT4ACC_LAUNCHER_PID"


# ---------------------------------------------------------------------------
# Calculation heartbeat — no writes, no lattice perturbation
# ---------------------------------------------------------------------------

def _wait_for_heartbeat_start(start_evt, stop_evt):
    start = time.time()
    for cnt in itertools.count():
        if start_evt.is_set():
            return True
        if stop_evt.is_set():
            return False
        time.sleep(0.2)
        if (cnt % (5 * 30)) == 0:
            dt = (time.time() - start) / 60
            logger.warning("%.1f min: waiting for tango devices to start", dt)


def _calculation_heartbeat(start_evt, stop_evt, period_s=1.0):
    """
    Heartbeat that triggers a full twiss+orbit+tune recalculation every
    period_s seconds WITHOUT writing to or changing the lattice.

    The calculation uses the current lattice state — so:
    - On startup it reflects nominal values
    - After a magnet write it reflects the changed lattice
    - Between writes it is stable and does not add any noise

    Results are pushed to RingSimulatorDevice via the TangoController
    queue — the same path as a normal magnet write.
    """
    if not _wait_for_heartbeat_start(start_evt, stop_evt):
        logger.warning("Calculation heartbeat exiting before devices ready.")
        return

    logger.warning("Calculation heartbeat started — recalculating every %.1fs", period_s)

    # Connect to the RingSimulatorDevice to trigger recalculation via Recalculate command

    dev = None
    while not stop_evt.is_set():
        try:
            dev = DeviceProxy(RING_SIM_DEV)
            dev.ping()
            logger.warning("Calculation heartbeat: %s reachable", RING_SIM_DEV)
            break
        except Exception as exc:
            logger.warning("Calculation heartbeat: waiting for %s: %s", RING_SIM_DEV, exc)
            stop_evt.wait(5.0)

    if stop_evt.is_set():
        return

    while not stop_evt.is_set():
        try:
            dev.command_inout("Recalculate")
        except DevFailed as exc:
            logger.warning("Calculation heartbeat: Recalculate failed: %s", exc)
        except Exception as exc:
            logger.error("Calculation heartbeat error: %s", exc)
        stop_evt.wait(period_s)


# ---------------------------------------------------------------------------
# Process monitor
# ---------------------------------------------------------------------------

@dataclass
class ProcessMonitor:
    event: Any
    process: Any
    server_name: str
    instance_name: str

    def trl_prefix(self):
        return f"{self.server_name}/{self.instance_name}"


def _wait_all_started(
    monitors: Sequence[ProcessMonitor],
    timeout_s: float = DEFAULT_TANGO_START_TIMEOUT_S,
) -> bool:
    start = time.time()
    remaining = {pm.trl_prefix(): pm for pm in monitors}

    for cnt in itertools.count():
        elapsed_s = time.time() - start
        dt = elapsed_s / 60
        newly_ready = {k: pm for k, pm in remaining.items() if pm.event.is_set()}
        for k in newly_ready:
            logger.info("%.2f min: %s signalled startup", dt, k)
            remaining.pop(k)
        if not remaining:
            return True

        for pm in monitors:
            if not pm.process.is_alive() or pm.process.exitcode:
                logger.error("Process %s (pid=%s) died", pm.trl_prefix(), pm.process.pid)
                return False

        if timeout_s > 0 and elapsed_s >= timeout_s:
            logger.error(
                "Timed out after %.1fs waiting for Tango server(s): %s",
                timeout_s,
                list(remaining),
            )
            return False

        time.sleep(0.2)
        if (cnt % (5 * 30)) == 0:
            logger.warning("%.2f min: still waiting for %s", dt, list(remaining))


def _get_tango_start_batch_size() -> int:
    raw_value = os.environ.get(
        TANGO_START_BATCH_SIZE_ENV,
        str(DEFAULT_TANGO_START_BATCH_SIZE),
    )
    if raw_value == "":
        return DEFAULT_TANGO_START_BATCH_SIZE

    try:
        batch_size = int(raw_value)
    except ValueError:
        logger.warning(
            "Invalid %s=%r; using default batch size %d",
            TANGO_START_BATCH_SIZE_ENV,
            raw_value,
            DEFAULT_TANGO_START_BATCH_SIZE,
        )
        return DEFAULT_TANGO_START_BATCH_SIZE

    if batch_size < 0:
        logger.warning(
            "Invalid %s=%d; using default batch size %d",
            TANGO_START_BATCH_SIZE_ENV,
            batch_size,
            DEFAULT_TANGO_START_BATCH_SIZE,
        )
        return DEFAULT_TANGO_START_BATCH_SIZE

    return batch_size


def _get_tango_start_timeout_s() -> float:
    raw_value = os.environ.get(
        TANGO_START_TIMEOUT_ENV,
        str(DEFAULT_TANGO_START_TIMEOUT_S),
    )
    if raw_value == "":
        return DEFAULT_TANGO_START_TIMEOUT_S

    try:
        timeout_s = float(raw_value)
    except ValueError:
        logger.warning(
            "Invalid %s=%r; using default timeout %.1fs",
            TANGO_START_TIMEOUT_ENV,
            raw_value,
            DEFAULT_TANGO_START_TIMEOUT_S,
        )
        return DEFAULT_TANGO_START_TIMEOUT_S

    if timeout_s < 0:
        logger.warning(
            "Invalid %s=%.1f; using default timeout %.1fs",
            TANGO_START_TIMEOUT_ENV,
            timeout_s,
            DEFAULT_TANGO_START_TIMEOUT_S,
        )
        return DEFAULT_TANGO_START_TIMEOUT_S

    return timeout_s


def _iter_batches(items: Sequence[tuple[str, str]], batch_size: int):
    if batch_size == 0:
        yield list(items)
        return

    for start in range(0, len(items), batch_size):
        yield list(items[start:start + batch_size])


def _start_tango_server_process(
    server_name: str,
    instance_name: str,
    started: list | None = None,
) -> ProcessMonitor:
    """Start one Tango server process. The process is appended to started
    (when given) before it is started, so that a shutdown during the start
    still finds it."""
    evt = mp.Event()
    process = mp.Process(
        target=_child,
        args=(single_server.main_loop, server_name, instance_name, evt),
        name=f"tango-{server_name}-{instance_name}",
    )
    if started is not None:
        started.append(process)
    process.start()
    return ProcessMonitor(
        event=evt,
        process=process,
        server_name=server_name,
        instance_name=instance_name,
    )


def _release_tango_client() -> None:
    """Drop this process's Tango client before the device servers are forked.

    ensure_devices() talks to the Tango database, which leaves an omniORB
    client and an open connection to sys/database/2 in this process. On Linux
    the servers are forked: each would inherit that client and share the same
    socket, and servers starting together then mix their database calls
    ("Failed to connect to device sys/database/2", "A Tango process died
    during startup"). Spawned processes (Windows) start clean, so this is
    harmless there. Tango objects created later (the calculation heartbeat's
    DeviceProxy) build a new client.
    """
    import tango

    tango.ApiUtil.cleanup()


#: the BLAS thread pools of numpy, limited to one thread in the device servers
SERVER_BLAS_THREAD_ENVS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")


def _limit_server_blas_threads() -> None:
    """One BLAS thread in the device-server processes started from now on.

    On import, numpy's BLAS commits buffers for one thread per core: about
    240 MB of committed memory per process on a 16-core workstation. Windows
    counts committed memory against RAM + page file even if it is never
    touched, so 145 spawned servers needed some 39 GB and the twin could not
    start. The servers do no linear algebra (the MexecService, started
    before, keeps its threads): one thread brings a server down to about
    45 MB. A value already set in the environment is kept. Forked servers
    (Linux) share the launcher's numpy and are not affected.
    """
    for name in SERVER_BLAS_THREAD_ENVS:
        os.environ.setdefault(name, "1")


# ---------------------------------------------------------------------------
# Shutdown: SIGTERM / SIGINT stop every child process, at any time
# ---------------------------------------------------------------------------

#: seconds left to the children to stop after terminate(), before kill()
SHUTDOWN_TERMINATE_GRACE_S = 5.0
#: seconds waited for the killed children to be reaped
SHUTDOWN_KILL_WAIT_S = 2.0


#: the stop signals. SIGBREAK (Windows): CTRL_BREAK_EVENT, how a process group is asked
#: to stop there (the SOLEIL injection twin stops each of its twins so); without a
#: handler it ends the launcher at once, without stopping its children
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM) + ((signal.SIGBREAK,) if hasattr(signal, "SIGBREAK") else ())


def _child(target, *args):
    """a child process (MexecService, Tango server): ``target(*args)``, CTRL_BREAK ignored.
    CTRL_BREAK_EVENT reaches every process of the console group at once: the launcher
    stops its children itself, in order (_stop_processes), as after SIGTERM.

    Linux: SIGTERM when the launcher ends, also killed hard (die_with_parent); Windows
    does it through the launcher's job object (main())."""
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    launcher_pid = os.environ.get(LAUNCHER_PID_ENV)
    die_with_parent(int(launcher_pid) if launcher_pid else None)
    return target(*args)


class ShutdownRequested(BaseException):
    """Raised in the main thread by the SIGTERM / SIGINT handler.

    A BaseException, as KeyboardInterrupt: it must cross the ``except Exception``
    of the startup (e.g. around ``_connect_to_mexec_service()``), else the signal
    is lost and, the stop event being set, the next ones are ignored."""


def _stop_processes(
    processes: Sequence[Any],
    grace_s: float = SHUTDOWN_TERMINATE_GRACE_S,
    kill_wait_s: float = SHUTDOWN_KILL_WAIT_S,
) -> list:
    """terminate() every started, still alive process, join them within
    grace_s in total, then kill() the remaining ones. Returns the processes
    that had to be killed."""
    alive = [p for p in processes if p.pid is not None and p.is_alive()]
    for p in alive:
        try:
            p.terminate()
        except Exception as exc:
            logger.warning("terminate %s (pid=%s): %s", p.name, p.pid, exc)

    deadline = time.monotonic() + grace_s
    for p in alive:
        p.join(max(0.0, deadline - time.monotonic()))

    killed = [p for p in alive if p.is_alive()]
    for p in killed:
        logger.warning("%s (pid=%s) still alive after %.1fs: killing it", p.name, p.pid, grace_s)
        try:
            p.kill()
        except Exception as exc:
            logger.warning("kill %s (pid=%s): %s", p.name, p.pid, exc)
    deadline = time.monotonic() + kill_wait_s
    for p in killed:
        p.join(max(0.0, deadline - time.monotonic()))
    return killed


class _ShutdownSignals:
    """SIGTERM / SIGINT handler of the launcher.

    The first signal sets stop_evt and raises ShutdownRequested in the main
    thread, which unwinds main() to its cleanup; later signals are ignored.
    While a child process is being started (deferred()), the exception is
    raised only once the start returned, so that no child escapes the
    cleanup. A child forked with this handler installed restores the default
    action and re-delivers the signal to itself.
    """

    def __init__(self, stop_evt: threading.Event):
        self.stop_evt = stop_evt
        self._owner_pid = os.getpid()
        self._defer = 0

    def install(self):
        for signum in STOP_SIGNALS:
            signal.signal(signum, self._handle)

    def _handle(self, signum, _frame):
        if os.getpid() != self._owner_pid:
            signal.signal(signum, signal.SIG_DFL)
            os.kill(os.getpid(), signum)
            return
        if self.stop_evt.is_set():
            return
        logger.warning("Signal %d received — shutting down.", signum)
        self.stop_evt.set()
        if not self._defer:
            raise ShutdownRequested(signum)

    def deferred(self):
        signals = self

        class _Deferred:
            def __enter__(self):
                signals._defer += 1

            def __exit__(self, exc_type, *_):
                signals._defer -= 1
                if exc_type is None and not signals._defer and signals.stop_evt.is_set():
                    raise ShutdownRequested()
                return False

        return _Deferred()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _use_a_free_port_if_reserved() -> None:
    """Windows: the MexecService on a free port when Windows has reserved its port
    (mexec_config.free_port_if_reserved). Set before any child process starts: the
    spawned ones (MexecService, servers) read it from DT4ACC_MEXEC_PORT."""
    port = mexec_config.free_port_if_reserved(mexec_config._MANAGER_PORT)
    if port != mexec_config._MANAGER_PORT:
        logger.warning(
            "MexecService port %d is reserved by Windows (Hyper-V / WSL / Docker, see "
            "'netsh interface ipv4 show excludedportrange protocol=tcp'): using the free port %d. "
            "Give another one with --port to choose it.", mexec_config._MANAGER_PORT, port,
        )
        mexec_config._MANAGER_PORT = port
    os.environ[mexec_config.MEXEC_PORT_ENV] = str(mexec_config._MANAGER_PORT)


def _fork_children_on_linux() -> None:
    """On Linux, start the children with fork, whatever Python's default.

    Python 3.14 starts them through a fork server by default: their parent is then the
    fork server, which outlives this launcher killed hard (SIGKILL), and so do they.
    Forked, their parent is this launcher, and die_with_parent stops them with it. Fork is
    also how the twin has always run on Linux (Python <= 3.13)."""
    if sys.platform.startswith("linux") and mp.get_start_method(allow_none=True) != "fork":
        mp.set_start_method("fork", force=True)


def main():
    """Run the twin until SIGTERM / SIGINT, or until a child process dies.

    The signal handlers are installed first, so that a signal at any time,
    startup included, stops every child process (terminate, join, kill) before
    exiting. Exit code: 0 after a signal, 1 when a child process failed.
    """
    os.environ.setdefault("TANGO_HOST", "localhost:10000")
    _use_a_free_port_if_reserved()
    # killed hard (SIGKILL, a crash, the Task Manager), this launcher cannot stop its
    # children: they end with it, through its job object (Windows) or die_with_parent (Linux)
    kill_children_with_this_process()
    _fork_children_on_linux()
    os.environ[LAUNCHER_PID_ENV] = str(os.getpid())

    stop_evt = threading.Event()
    signals = _ShutdownSignals(stop_evt)
    signals.install()
    processes: list = []
    exit_code = 1
    try:
        exit_code = _run(processes, stop_evt, signals)
    except ShutdownRequested:
        exit_code = 0
    finally:
        stop_evt.set()
        for signum in STOP_SIGNALS:
            signal.signal(signum, signal.SIG_IGN)
        logger.warning("Stopping %d child process(es).", len(processes))
        killed = _stop_processes(processes)
        logger.warning("Shutdown complete%s.", f" ({len(killed)} killed)" if killed else "")
    sys.exit(exit_code)


def _run(processes: list, stop_evt: threading.Event, signals: _ShutdownSignals) -> int:
    """Start the MexecService and the Tango servers, then watch them.
    Every child process is appended to processes. Returns the exit code
    when a child process failed; a signal raises ShutdownRequested."""
    # 1. Start MexecService
    svc_proc = mp.Process(
        target=_child,
        args=(_run_mexec_service,),
        name="mexec-service",
        daemon=True,
    )
    with signals.deferred():
        processes.append(svc_proc)
        svc_proc.start()
    logger.warning("MexecService started (pid=%s) — waiting for lattice...", svc_proc.pid)

    for attempt in range(60):
        time.sleep(2.0)
        if not svc_proc.is_alive():
            logger.error("MexecService died during startup!")
            return 1
        try:
            sync_proxy, _, _ = _connect_to_mexec_service()
            logger.warning("MexecService reachable after %.0fs", attempt * 2.0)
            break
        except Exception:
            logger.info("Waiting for MexecService... attempt %d", attempt + 1)
    else:
        logger.error("MexecService never became reachable.")
        return 1

    # 2. Check the Tango devices in the DB. The device plan takes the lattice
    # property of each device (hence the steerers' classes) from the service,
    # which has loaded the lattice: this process does not load it again.
    fetch_device_properties(sync_proxy)
    del sync_proxy  # no connection to the service left to the forked servers
    try:
        single_server_args = ensure_devices(register_missing=False)
    except DevicesInAnotherServer as exc:
        logger.error("%s", exc)
        return 1
    if not single_server_args:
        logger.error("No device of the twin is registered in the Tango database: register them first "
                     "(register_devices --register-devices, or the launchers' --register-devices).")
        return 1
    _release_tango_client()
    _limit_server_blas_threads()
    # the ring simulator's server first (the calculation heartbeat targets it)
    simulator_server_args = [args for args in single_server_args if tuple(args) == server_for(RING_SIM_DEV)]
    device_server_args = list(single_server_args.copy())
    for arg in simulator_server_args:
        device_server_args.remove(arg)
    device_server_args.sort()
    # selected device server args: just here to start some of them earlier
    # should be rather started on the commandline.
    selected_device_server_args = [args for args in device_server_args if args[1].endswith("COR")]
    other_device_server_args = device_server_args.copy()
    for arg in selected_device_server_args:
        other_device_server_args.remove(arg)
    start_order = simulator_server_args + selected_device_server_args + other_device_server_args
    batch_size = _get_tango_start_batch_size()
    start_timeout_s = _get_tango_start_timeout_s()
    if batch_size == 0:
        logger.warning(
            "DB registration done. Starting %d single_servers in parallel (%s=0).",
            len(single_server_args),
            TANGO_START_BATCH_SIZE_ENV,
        )
    else:
        logger.warning(
            "DB registration done. Starting %d single_servers in batches of %d (timeout %.1fs).",
            len(single_server_args),
            batch_size,
            start_timeout_s,
        )

    # 3. Spawn one Tango server process per (server_name, instance_name)
    monitors = []
    start_evt = threading.Event()

    # Start first simulator services then the device servers
    for batch_index, batch in enumerate(_iter_batches(start_order, batch_size), start=1):
        logger.warning(
            "Starting Tango server batch %d (%d server(s)): %s",
            batch_index,
            len(batch),
            [f"{server_name}/{instance_name}" for server_name, instance_name in batch],
        )
        for server_name, instance_name in batch:
            with signals.deferred():
                monitors.append(_start_tango_server_process(server_name, instance_name, processes))
            time.sleep(0.3)

        if batch_size != 0 and not _wait_all_started(monitors, timeout_s=start_timeout_s):
            logger.error("A Tango process died during startup — shutting down.")
            return 1

    # 4. Calculation heartbeat — recalculates twiss+orbit+tune every second
    #    without writing to or changing the lattice (zero noise)
    if HEARTBEAT_PERIOD > 0:
        hb = threading.Thread(
            target=_calculation_heartbeat,
            args=(start_evt, stop_evt),
            kwargs=dict(period_s=HEARTBEAT_PERIOD),
            daemon=True,
            name="calculation-heartbeat",
        )
        hb.start()
    else:
        logger.warning("Calculation heartbeat disabled (HEARTBEAT_PERIOD=0)")

    # 5. Wait for all Tango processes to signal startup
    if not _wait_all_started(monitors, timeout_s=start_timeout_s):
        logger.error("A Tango process died during startup — shutting down.")
        return 1

    logger.warning("All Tango processes ready.")
    start_evt.set()  # release heartbeat

    # 6. Watch until a signal (ShutdownRequested) or a dead child
    while True:
        time.sleep(5)
        if not svc_proc.is_alive():
            logger.error("MexecService died — shutting down.")
            return 1
        for pm in monitors:
            if not pm.process.is_alive() or pm.process.exitcode:
                logger.error("Server %s died — shutting down.", pm.trl_prefix())
                return 1


if __name__ == "__main__":
    main()
