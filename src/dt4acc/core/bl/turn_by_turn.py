"""Turn by turn data of a storage ring twin, independent of the control system

A beam started at the beginning of the ring lattice, at the closed orbit
plus an offset (e.g. a kicked beam), tracked for some turns and read at the
ring's BPMs. The control systems only publish it:

* EPICS: :mod:`dt4acc.custom_epics.ioc.turn_by_turn` (PVs ``TBT:...``,
  ``<bpm>:signal:tbt:X`` / ``Y``), used by the BESSY II and MLS ring twins
* Tango: :mod:`dt4acc.custom_tango.ioc.turn_by_turn` (the ring simulator's
  ``tbt_*`` attributes, the BPM devices' ``XPosDD`` / ``ZPosDD``), used by
  the SOLEIL twin

The BESSY II injection twin has its own turn by turn data: there the beam
comes from the transfer line (``custom_facility/bessyii_injection``).

The phase space coordinates are named as dt4acc-lib's
:class:`~dt4acc_lib.model.output.track.ParticleState`:
``x, px, y, py, delta, ct``.
"""
from typing import List, Optional, Sequence
import threading

import at
import numpy as np
from pydantic import BaseModel, ConfigDict

from dt4acc_lib.model.output.track import ParticleState
from dt4acc_lib.model.output.track_as_np_wrapper import NPStatesForTurns
from dt4acc_lib.pyat_simulator.accelerator_simulator import PyATAcceleratorSimulator
from dt4acc_lib.pyat_simulator.simulator_backend import SimulatorBackend

#: as many turns as the BPM electronics (Libera) record
MAX_TURNS = 64 * 1024
DEFAULT_TURNS = 128
#: the ParticleState fields, in its order
COORDINATES = ("x", "px", "y", "py", "delta", "ct")
UNITS = {"x": "m", "px": "rad", "y": "m", "py": "rad", "delta": "", "ct": "m"}
#: default start: 1 mm off the closed orbit in x and y (a kicked beam)
DEFAULT_OFFSET = (1e-3, 0.0, 1e-3, 0.0, 0.0, 0.0)


class TurnByTurnResult(BaseModel):
    """One computation: the state tracked, the positions at the BPMs, turn after turn"""

    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True)

    #: start state tracked (closed orbit + offset), ``COORDINATES``
    start: List[float]
    #: number of turns tracked
    n_turns: int
    #: the BPMs (lattice element ids), in ring order
    monitors: List[str]
    #: [turn, monitor] horizontal position [m]; NaN once the beam is lost
    x: np.ndarray
    #: [turn, monitor] vertical position [m]; NaN once the beam is lost
    y: np.ndarray
    #: [turn, monitor] particles still there
    survived: np.ndarray

    def at(self, monitor: str) -> (np.ndarray, np.ndarray):
        """x, y [m] at one BPM, turn after turn"""
        k = self.monitors.index(monitor)
        return self.x[:, k], self.y[:, k]

    @classmethod
    def from_turns(cls, start: ParticleState, n_turns: int, monitors: Sequence[str],
                   turns: NPStatesForTurns) -> "TurnByTurnResult":
        by_uid = {e.uid: e for e in turns.per_element}
        per_monitor = [by_uid[m] for m in monitors]
        return cls(
            start=list(start.as_array()),
            n_turns=n_turns,
            monitors=list(monitors),
            x=np.array([e.get_x().nanmean_per_turn() for e in per_monitor]).T,
            y=np.array([e.get_y().nanmean_per_turn() for e in per_monitor]).T,
            survived=np.array(
                [e.get_survived().get_n_particles_survived_per_turn() for e in per_monitor], dtype=float
            ).T,
        )


def ring_monitors(backend: SimulatorBackend, name_prefix: Optional[str] = None) -> List[str]:
    """the ring's BPMs: its ``at.Monitor`` elements (lattice element ids), in lattice
    order; ``name_prefix``: only those whose name starts with it (e.g. ``BPMZ``)"""
    return [
        getattr(e, "UUID", e.FamName)
        for e in backend.acc.acc
        if isinstance(e, at.Monitor) and (name_prefix is None or e.FamName.startswith(name_prefix))
    ]


def parse_stop_at(text: str) -> Optional[str]:
    """an element id, e.g. ``"Q1M2D1R"``; empty (or blanks): None, no stop"""
    return text.strip() or None


def check_stop_at(backend: SimulatorBackend, element: Optional[str]) -> None:
    """ValueError unless ``element`` is None or the id of exactly one lattice
    element (as dt4acc-lib's ``stop_at`` and ``start_at``)"""
    if element is None:
        return
    uids = backend.get_element_uids()[: len(backend.acc.acc)]
    found = uids.count(element)
    if found != 1:
        raise ValueError(f"stop_at {element!r}: expected one element of that id in the lattice, found {found}")


class RingTurnByTurn:
    """Tracks the ring from its first element: closed orbit + ``offset``, ``n_turns``,
    read at ``monitors`` (lattice element ids, e.g. from :func:`ring_monitors`).

    ``stop_at`` (a lattice element id, :meth:`set_stop_at`): the beam ends
    there. A BPM that is the stop still sees the beam, the later ones and all
    later turns do not (NaN, none survived)."""

    def __init__(self, backend: SimulatorBackend, monitors: Sequence[str],
                 offset: Sequence[float] = DEFAULT_OFFSET, n_turns: int = DEFAULT_TURNS):
        assert backend.acc.is_ring
        assert len(monitors) > 0, "turn by turn data needs at least one BPM"
        self.backend = backend
        self.monitors = list(monitors)
        self._settings_lock = threading.Lock()
        self.offset = ParticleState.from_sequence(offset)
        self.n_turns = n_turns
        self._stop_at: Optional[str] = None

    def get_stop_at(self) -> Optional[str]:
        with self._settings_lock:
            return self._stop_at

    def set_stop_at(self, element: Optional[str]) -> None:
        """the element the beam ends at; None: no stop. ValueError if the
        lattice has not exactly one element of that id (nothing changed then)"""
        check_stop_at(self.backend, element)
        with self._settings_lock:
            self._stop_at = element

    @property
    def n_turns(self) -> int:
        with self._settings_lock:
            return self._n_turns

    @n_turns.setter
    def n_turns(self, value: int):
        value = int(value)
        if not 1 <= value <= MAX_TURNS:
            raise ValueError(f"n_turns {value}: expected 1 .. {MAX_TURNS}")
        if hasattr(self, "_settings_lock"):
            with self._settings_lock:
                self._n_turns = value
        else:
            self._n_turns = value

    def set_offset(self, coordinate: str, value: float):
        """one coordinate of the start offset (``COORDINATES``)"""
        if coordinate not in COORDINATES:
            raise ValueError(f"coordinate {coordinate!r}: expected one of {COORDINATES}")
        with self._settings_lock:
            setattr(self.offset, coordinate, float(value))

    def closed_orbit(self) -> np.ndarray:
        """at the start of the lattice; zero without a closed orbit"""
        _, __, optics = self.backend.get_optics()
        if optics is None:
            return np.zeros(ParticleState.n_elements())
        _, __, elem_data = optics
        return np.asarray(elem_data.closed_orbit[0], dtype=float)

    def snapshot(self):
        """Copy the backend lattice and TBT settings before worker dispatch."""
        with self._settings_lock:
            offset = self.offset.as_array().copy()
            n_turns = self._n_turns
            monitors = tuple(self.monitors)
            stop_at = self._stop_at
        backend_snapshot = self.backend.snapshot()
        return {
            "backend_snapshot": backend_snapshot,
            "offset": offset,
            "n_turns": n_turns,
            "monitors": monitors,
            "stop_at": stop_at,
        }

    def compute(
        self,
        snapshot=None,
        spread: Optional[np.ndarray] = None,
        *,
        lattice=None,
        offset=None,
        n_turns: Optional[int] = None,
        monitors: Optional[Sequence[str]] = None,
        stop_at: Optional[str] = None,
    ) -> TurnByTurnResult:
        """Track one particle or a bunch from a stable lattice/settings snapshot.

        ``spread`` contains per-particle offsets from the closed-orbit start.
        The keyword-only legacy arguments remain available while callers move
        to the single ``snapshot`` argument.
        """
        backend_snapshot = None
        if snapshot is None:
            snapshot = self.snapshot()
        if snapshot is not None:
            backend_snapshot = snapshot["backend_snapshot"]
            lattice = backend_snapshot.lattice
            offset = snapshot["offset"]
            n_turns = snapshot["n_turns"]
            monitors = snapshot["monitors"]
            stop_at = snapshot["stop_at"]
        offset = self.offset.as_array() if offset is None else np.asarray(offset)
        n_turns = self.n_turns if n_turns is None else n_turns
        monitors = self.monitors if monitors is None else monitors
        stop_at = self.get_stop_at() if lattice is None and stop_at is None else stop_at

        if lattice is None:
            closed_orbit = self.closed_orbit()
        else:
            closed_orbit = self.backend.acc.get_track_parameters(lattice=lattice)[0]
        start = ParticleState.from_sequence(closed_orbit + offset)
        particles = [start]
        if spread is not None:
            particles = [
                ParticleState.from_sequence(start.as_array() + delta)
                for delta in np.asarray(spread, dtype=float)
            ]
        turns = self.backend.compute_track(
            particles,
            n_turns,
            monitors,
            stop_at=stop_at,
            lattice=lattice,
            snapshot=backend_snapshot,
        )
        return TurnByTurnResult.from_turns(start, n_turns, monitors, turns)


def compute_tbt_snapshot(snapshot, monitors: Sequence[str]) -> TurnByTurnResult:
    """Process-pool entry point for BESSY's expensive turn-by-turn tracking."""
    backend_snapshot = snapshot["backend_snapshot"]
    accelerator = PyATAcceleratorSimulator(
        at_lattice=backend_snapshot.lattice,
        twiss_in=backend_snapshot.twiss_in,
    )
    backend = SimulatorBackend(acc=accelerator, name="turn-by-turn worker")
    tbt = RingTurnByTurn(
        backend,
        monitors,
        offset=snapshot["offset"],
        n_turns=snapshot["n_turns"],
    )
    tbt._stop_at = snapshot["stop_at"]
    return tbt.compute(
        lattice=backend_snapshot.lattice,
        offset=snapshot["offset"],
        n_turns=snapshot["n_turns"],
        monitors=monitors,
        stop_at=snapshot["stop_at"],
    )


class LatestTurnByTurn:
    """The last result of a :class:`RingTurnByTurn`, tracked again only if the lattice (its
    optics) or the settings changed since: cheap to ask periodically (e.g. by a heartbeat)"""

    def __init__(self, tbt: RingTurnByTurn):
        self.tbt = tbt
        self._result: Optional[TurnByTurnResult] = None
        self._computed_for = None

    def _state(self):
        # the backend computes new optics after each lattice change: compared as the object
        _, __, optics = self.tbt.backend.get_optics()
        return optics, tuple(self.tbt.offset.as_array()), self.tbt.n_turns, tuple(self.tbt.monitors), self.tbt.get_stop_at()

    def _is_current(self, state) -> bool:
        if self._computed_for is None:
            return False
        last_optics, *last_settings = self._computed_for
        optics, *settings = state
        return last_optics is optics and last_settings == settings

    def get(self) -> TurnByTurnResult:
        state = self._state()
        if not self._is_current(state):
            self._result = self.tbt.compute()
            self._computed_for = state
        return self._result


__all__: Sequence[str] = [
    "COORDINATES", "DEFAULT_OFFSET", "DEFAULT_TURNS", "MAX_TURNS", "UNITS",
    "LatestTurnByTurn", "RingTurnByTurn", "TurnByTurnResult", "check_stop_at", "parse_stop_at", "ring_monitors",
    "compute_tbt_snapshot",
]
