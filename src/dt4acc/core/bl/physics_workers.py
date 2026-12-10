"""Processes for the calculations of a twin (closed orbit, optics, emittance, turn by turn)

pyAT holds Python's interpreter lock while it tracks: a calculation in a
thread stops all other threads of the process (IOC, PV Access, event loop)
for its duration, and one process runs one pyAT calculation at a time
(dt4acc-lib's ``PYAT_LOCK``). A twin that promises an orbit for each of 10
settings a second therefore calculates in other processes: the closed orbit
in one of its own (``SimulatorBackend.orbit_executor``), the slow results in
others. They get lattice snapshots, pickled, and return their results; the
twin's process applies the settings and serves the PVs.

They are dt4acc-lib's ``LatticeWorkers``: each keeps a copy of the lattice and
gets only the elements that changed, not the whole lattice each time. They
are started with ``spawn``: forking a process that already runs threads (soft
IOC, PV Access, event loop) can leave the child hanging.
"""
import gc
from typing import Tuple

from dt4acc_lib.pyat_simulator.accelerator_simulator import calculate_optics, calculate_orbit
from dt4acc_lib.pyat_simulator.lattice_workers import LatticeWorkers

#: processes by default: optics and turn by turn can run at the same time
DEFAULT_WORKERS = 2


def _ready() -> bool:
    """imports pyAT and dt4acc-lib in a worker: the first real job does not wait for it"""
    import at  # noqa: F401
    import dt4acc_lib.pyat_simulator.accelerator_simulator  # noqa: F401
    import dt4acc.core.bl.emittance  # noqa: F401
    import dt4acc.core.bl.turn_by_turn  # noqa: F401
    return True


def physics_workers(n_workers: int = DEFAULT_WORKERS, niceness: int = 0) -> LatticeWorkers:
    """``n_workers`` processes, started now; the caller shuts them down"""
    workers = LatticeWorkers(n_workers, niceness=niceness)
    workers.run_in_each(_ready)
    return workers


#: processes for the closed orbit: a setting's orbit starts while the last one is calculated
ORBIT_WORKERS = 2
#: niceness of the slow workers: the orbit's processes get a core first
SLOW_NICENESS = 5


def ring_workers(backend) -> Tuple[LatticeWorkers, LatticeWorkers]:
    """The worker processes of a ring twin, set on ``backend``, each with its
    first calculation done (pyAT's first in a process is slower):
    :data:`ORBIT_WORKERS` for the closed orbit (``backend.orbit_executor``),
    :data:`DEFAULT_WORKERS` for optics (``backend.optics_executor``),
    emittance and turn by turn, at a lower priority.

    Returns (orbit workers, slow workers); the caller shuts them down.
    """
    orbit, slow = physics_workers(ORBIT_WORKERS), physics_workers(niceness=SLOW_NICENESS)
    lattice = backend.snapshot().lattice
    orbit.submit_to_each(calculate_orbit, lattice)
    slow.submit_to_each(calculate_optics, lattice)
    backend.orbit_executor, backend.optics_executor = orbit, slow
    return orbit, slow


def freeze_startup_objects() -> None:
    """Keep the objects made so far (lattice, records, configuration: most of
    the twin's memory) out of Python's garbage collection: a full collection
    scans them all and stops the twin's process for 0.1 - 0.25 s (BESSY II),
    missing the 10 Hz of the orbit. Call it once the twin is set up."""
    gc.collect()
    gc.freeze()


__all__ = ["DEFAULT_WORKERS", "ORBIT_WORKERS", "freeze_startup_objects", "physics_workers", "ring_workers"]
