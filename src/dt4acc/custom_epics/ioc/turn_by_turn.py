"""EPICS PVs of a storage ring twin's turn by turn data (BESSY II, MLS)

The computation is the control system independent
:mod:`dt4acc.core.bl.turn_by_turn`: a beam started at the beginning of the
ring lattice, at the closed orbit plus an offset (e.g. a kicked beam), read
at the ring's BPMs. The same BPM PVs as the BESSY II injection twin, where
the beam comes from the transfer line instead (``custom_facility/bessyii_injection``):

* ``TBT:offset:{x,px,y,py,delta,ct}``: start offset from the closed orbit
  (without a closed orbit: the start itself)
* ``TBT:n_turns``: turns tracked (up to ``MAX_TURNS``, as the BPM electronics)
* ``TBT:stop_at``: the element the beam ends at (:mod:`dt4acc.custom_epics.ioc.stop_at`)
* ``TBT:start:{x,px,y,py,delta,ct}``: the start state tracked
* ``TBT:count``: number of computations
* ``<bpm>:signal:tbt:X``, ``<bpm>:signal:tbt:Y``: one BPM, turn after turn [mm]
  (:mod:`dt4acc.custom_epics.ioc.bpm_pvs`)
* ``<bpm>:signal:tbt:survived``: one BPM, particles still there, turn after turn

The coordinates are named as dt4acc-lib's ``ParticleState``
(``COORDINATES``). Recomputed when one of the settings changes and after
each new closed orbit (lattice change). (The injection twin's hand over is
fired on demand instead, ``INJ:trigger``.)

Todo: revisit the conversion of the turn by turn data (m -> mm by a fixed
      factor, ``bpm_pvs.M2MM``): use translation objects there too, as for
      the supplies and magnets?
"""
import asyncio
import logging
import time
from typing import Optional, Sequence

import numpy as np
from softioc import builder as softioc_builder

from dt4acc.core.bl.noise import GaussianAdditiveNoise
from dt4acc.core.bl.shared_event_loop import get_shared_event_loop
from dt4acc.core.bl.turn_by_turn import COORDINATES, MAX_TURNS, UNITS, RingTurnByTurn, TurnByTurnResult
from dt4acc.custom_epics.ioc.bpm_pvs import M2MM, TBT_FIELDS, TBT_SURVIVED_FIELD
from dt4acc.custom_epics.ioc.stop_at import stop_at_record

logger = logging.getLogger("dt4acc")


class TurnByTurnPVs:
    """Turn by turn data; recomputed after orbit updates or TBT setting changes."""

    def __init__(
        self,
        tbt: RingTurnByTurn,
        builder=softioc_builder,
        noise: Optional[GaussianAdditiveNoise] = None,
        min_update_interval: float = 0.5,
    ):
        """``noise`` [m]: on the BPMs' turn by turn readings (``BpmNoise.tbt``)"""
        if min_update_interval <= 0:
            raise ValueError("min_update_interval must be positive")
        self.tbt = tbt
        self.noise = noise
        self.min_update_interval = min_update_interval
        self._last_triggered = None
        self._dirty = False
        self._running = False
        self.count = 0
        self.rec = {}
        for name in COORDINATES:
            self.rec[f"offset:{name}"] = builder.aOut(
                f"TBT:offset:{name}", initial_value=getattr(tbt.offset, name), PREC=6, EGU=UNITS[name],
                on_update=lambda val, name=name: self._set_offset(name, val),
            )
            self.rec[f"start:{name}"] = builder.aIn(f"TBT:start:{name}", initial_value=0.0, PREC=9, EGU=UNITS[name])
        self.rec["n_turns"] = builder.longOut(
            "TBT:n_turns", initial_value=tbt.n_turns, DRVL=1, DRVH=MAX_TURNS, on_update=self._set_n_turns
        )
        self.rec["stop_at"] = stop_at_record("TBT:stop_at", tbt.backend, self._set_stop_at, builder=builder)
        for bpm in tbt.monitors:
            for plane, field in TBT_FIELDS:
                self.rec[f"{bpm}:{plane}"] = builder.WaveformIn(
                    f"{bpm}:{field}", initial_value=np.zeros(1), length=MAX_TURNS, EGU="mm"
                )
            self.rec[f"{bpm}:survived"] = builder.WaveformIn(
                f"{bpm}:{TBT_SURVIVED_FIELD}", initial_value=np.zeros(1), length=MAX_TURNS
            )
        self.rec["count"] = builder.longIn("TBT:count", initial_value=0)

    # --- settings
    def _set_offset(self, coordinate: str, value: float):
        self.tbt.set_offset(coordinate, value)
        self.trigger()

    def _set_n_turns(self, value: int):
        self.tbt.n_turns = value
        self.trigger()

    def _set_stop_at(self, element: Optional[str]):
        self.tbt.set_stop_at(element)
        self.trigger()

    # --- recompute, coalescing requests that arrive while it runs
    def trigger(self):
        self._dirty = True
        self._last_triggered = time.monotonic()
        if not self._running:
            self._running = True
            try:
                current_loop = asyncio.get_running_loop()
            except RuntimeError:
                asyncio.run_coroutine_threadsafe(self._run(), get_shared_event_loop())
            else:
                current_loop.create_task(self._run())

    async def _run(self):
        try:
            while self._dirty:
                wait = self.min_update_interval - (time.monotonic() - self._last_triggered)
                if wait > 0:
                    await asyncio.sleep(wait)
                    continue
                self._dirty = False
                try:
                    snapshot = self.tbt.snapshot()
                    result = await asyncio.to_thread(self.tbt.compute, **snapshot)
                    self.publish(result)
                except Exception as exc:
                    logger.error("turn by turn: tracking failed: %s", exc)
        finally:
            self._running = False

    def _add_noise_if_active(self, values: np.ndarray) -> np.ndarray:
        """``values`` [m] as the BPMs measure them"""
        return values if self.noise is None else self.noise.apply(values)

    def publish(self, r: TurnByTurnResult):
        for name, value in zip(COORDINATES, r.start):
            self.rec[f"start:{name}"].set(value)
        # all BPMs and turns at once, in m; mm only for the PVs
        x, y = self._add_noise_if_active(r.x), self._add_noise_if_active(r.y)
        for k, bpm in enumerate(r.monitors):
            self.rec[f"{bpm}:x"].set(x[:, k] * M2MM)
            self.rec[f"{bpm}:y"].set(y[:, k] * M2MM)
            self.rec[f"{bpm}:survived"].set(r.survived[:, k])
        self.count += 1
        self.rec["count"].set(self.count)
        logger.info("turn by turn: %d turns, survived at the last BPM %s", r.n_turns, r.survived[-1, -1])


def hook_track_updates(view, tbt: TurnByTurnPVs):
    """After every closed-orbit update, recompute turn by turn data."""
    update_track = view.update_track

    def update_track_and_tbt(var, pkg):
        update_track(var, pkg)
        (reading,) = pkg.readings
        if reading.payload is not None:
            tbt.trigger()

    view.update_track = update_track_and_tbt
    return view


__all__: Sequence[str] = ["TurnByTurnPVs", "hook_track_updates"]
