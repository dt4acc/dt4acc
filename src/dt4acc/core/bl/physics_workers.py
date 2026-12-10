"""Processes for the slow calculations of a twin (optics, emittance, turn by turn)

One process runs one pyAT calculation at a time (dt4acc-lib's
``PYAT_LOCK``), and Python threads share one interpreter lock. A twin that
promises a fast closed orbit (e.g. 10 settings a second) therefore runs its
slow calculations in other processes: they get lattice snapshots, pickled,
and return their results; the twin's process keeps calculating the orbit.

The processes are started with ``spawn``: forking a process that already runs
threads (soft IOC, PV Access, event loop) can leave the child hanging.
"""
import multiprocessing
from concurrent.futures import ProcessPoolExecutor

#: processes by default: optics and turn by turn can run at the same time
DEFAULT_WORKERS = 2


def _ready() -> bool:
    """imports pyAT and dt4acc-lib in a worker: the first real job does not wait for it"""
    import at  # noqa: F401
    import dt4acc_lib.pyat_simulator.accelerator_simulator  # noqa: F401
    import dt4acc.core.bl.emittance  # noqa: F401
    import dt4acc.core.bl.turn_by_turn  # noqa: F401
    return True


def physics_workers(n_workers: int = DEFAULT_WORKERS) -> ProcessPoolExecutor:
    """A pool of ``n_workers`` processes, started now; the caller shuts it down"""
    pool = ProcessPoolExecutor(max_workers=n_workers, mp_context=multiprocessing.get_context("spawn"))
    for future in [pool.submit(_ready) for _ in range(n_workers)]:
        future.result()
    return pool


__all__ = ["DEFAULT_WORKERS", "physics_workers"]
