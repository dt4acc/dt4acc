"""SOLEIL: hand the beam leaving TL2 over to the storage ring, as
``bessyii_injection/handover.py``

TL2 and the ring are two models, run as stages: the beam leaving the first is
the beam entering the second.

* TL2: the beam leaving the line (line frame): its centroid, or a bunch with shot to shot
  jitter and static errors (``dt4acc.core.bl.line_shot``, set at the injection device)
* injection geometry: the line's reference against the ring's reference at the injection
  point, a difference state: ring state = line state + geometry
* ring: its lattice starts at the injection point (``INJECTION_ELEMENT``). The injected
  beam is tracked from there on the ring's physics engine as its turn by turn data
  (``Inject`` of the ring simulator), read at the ring's BPMs.

A shot (:meth:`InjectionHandover.shot`) hands over the beam as it is then: as at the
machine, the injection is fired on demand, changes of TL2, the ring or the geometry act
at the next shot.

Todo: the hand-over should be a core component, shared with ``bessyii_injection``; to be
reviewed together with how the ring is organised (``docs/notes/v2_status.md``, 1h).
"""
from typing import Callable, Optional, Sequence

import numpy as np

from dt4acc.core.bl.line_shot import centroid
from dt4acc.core.bl.turn_by_turn import COORDINATES

#: where TL2's beam enters the ring: the first element of its lattice, centre of the
#: injection straight. TL2 ends at the middle of the injection straight too. To be
#: confirmed by SOLEIL, as the geometry there (a placeholder: no offset)
INJECTION_ELEMENT = "SD01ICENTER"
#: turns tracked by default, as the BESSY II injection twin
DEFAULT_TURNS = 2


def to_ring(line_state: Sequence[float], geometry: Sequence[float]) -> np.ndarray:
    """The line's state in the ring's frame"""
    return np.asarray(line_state, dtype=float) + np.asarray(geometry, dtype=float)


class InjectionHandover:
    """``line_exit()``: the particles leaving the line now, one after the other (x, px, y,
    py, delta, ct each; NaN: lost in the line; empty if there is none); ``ring``: its
    simulator device (command ``Inject``)"""

    def __init__(self, *, line_exit: Callable[[], Sequence[float]], ring):
        self._line_exit = line_exit
        self.ring = ring
        self.geometry = np.zeros(len(COORDINATES))
        #: centroids at the last shot, of the particles that left the line
        self.line_exit = np.zeros(0)
        self.injected = np.zeros(0)
        #: particles injected at the last shot (those that left the line)
        self.n_injected = 0

    def set_geometry(self, values: Sequence[float]) -> None:
        values = np.asarray(values, dtype=float)
        if values.shape != (len(COORDINATES),):
            raise ValueError(f"geometry: expected {len(COORDINATES)} values ({', '.join(COORDINATES)})")
        self.geometry = values

    def shot(self) -> Optional[np.ndarray]:
        """The beam leaving the line now, injected into the ring (tracked there): the
        injected centroid; None if no beam leaves the line (its optics failed, all lost):
        nothing is injected, the ring's turn by turn data stay as they are"""
        values = np.asarray(self._line_exit(), dtype=float).ravel()
        n = len(COORDINATES)
        particles = values.reshape(-1, n) if len(values) and len(values) % n == 0 else np.zeros((0, n))
        alive = particles[np.all(np.isfinite(particles), axis=1)]
        if len(alive) == 0:
            self.line_exit = self.injected = np.zeros(0)
            self.n_injected = 0
            return None
        self.line_exit = centroid(alive)
        injected = alive + self.geometry
        self.injected = centroid(injected)
        self.n_injected = len(alive)
        self.ring.Inject(injected.ravel())
        return self.injected
