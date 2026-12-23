"""The stored beam's emittance, calculated from the ring's lattice

For a steady state beam in a storage ring the emittance is a result of the
lattice (radiation damping and quantum excitation), not a setting: pyAT's
beam envelope (Ohmi) of the twin's lattice, 6D. The vertical emittance comes
from coupling (e.g. skew quadrupoles): an uncoupled lattice gives (almost) 0.

For a transfer line, or the start bunch of tracking, the emittance is a
parameter the user gives (e.g. ``TL:beam:emittance:*``), not calculated here.

In a Tango twin the physics engine calculates it (:class:`LatestEmittance`,
``SyncMexecProxy.sync_ring_emittance``), the ring simulator publishes it
(``emittance_x`` / ``emittance_y``) for the pinhole cameras.

Todo:
  * as a read of the controller (dt4acc-lib's backend), as the orbit and the
    optics, instead of from the backend's lattice here
  * coupling the lattice does not model (errors): the vertical emittance of
    the machine is larger than the twin's
"""
import math
from typing import Dict, Sequence

PLANES = ("x", "y")


def ring_emittance(lattice) -> Dict[str, float]:
    """{"x": ..., "y": ...} [m rad] of ``lattice`` (a pyAT ring); NaN if the
    envelope cannot be calculated (e.g. no closed orbit)"""
    try:
        # radiation on everywhere: a lattice can be 6D with its cavities on and
        # its magnets not radiating (SOLEIL II's), without quantum excitation
        # then (emittance 0)
        ring = lattice.enable_6d(copy=True)
        emittances = ring.envelope_parameters().emittances
        return {plane: max(float(emittances[k]), 0.0) for k, plane in enumerate(PLANES)}
    except Exception:
        return {plane: math.nan for plane in PLANES}


NO_EMITTANCE = {plane: math.nan for plane in PLANES}


class LatestEmittance:
    """The emittance of a backend's ring lattice (dt4acc-lib's SimulatorBackend),
    calculated again only after the lattice changed: when the backend has new
    optics (compared as the object, as :class:`~dt4acc.core.bl.turn_by_turn.LatestTurnByTurn`).
    Cheap to ask periodically. NaN without optics (e.g. a beam loss).

    ``lattice``: the backend's lattice now (default: ``backend.acc.acc``)
    """

    def __init__(self, backend, lattice=None):
        self.backend = backend
        self._lattice = lattice or (lambda: backend.acc.acc)
        self._computed_for = None
        self._value: Dict[str, float] = dict(NO_EMITTANCE)

    def get(self) -> Dict[str, float]:
        _, __, optics = self.backend.get_optics()
        if optics is None:
            self._computed_for = None
            self._value = dict(NO_EMITTANCE)
        elif optics is not self._computed_for:
            self._value = ring_emittance(self._lattice())
            self._computed_for = optics
        return dict(self._value)


__all__: Sequence[str] = ["LatestEmittance", "NO_EMITTANCE", "PLANES", "ring_emittance"]
