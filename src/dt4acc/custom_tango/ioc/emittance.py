"""The ring simulator's emittance_x / emittance_y: the stored beam's emittance

Calculated by the physics engine from the ring's lattice
(:class:`dt4acc.core.bl.emittance.LatestEmittance`, about 0.3 s for SOLEIL
II), only after the lattice changed. The ring simulator asks in a thread of
its own (:class:`EmittanceFollower`) on each heartbeat, so that a calculation
never holds up its commands. The pinhole cameras
(:mod:`dt4acc.custom_tango.ioc.devices.pinhole_camera_device`) follow the
change events.
"""
import math
import threading
from typing import Callable, Dict, Sequence

from dt4acc.core.bl.emittance import NO_EMITTANCE, PLANES
from dt4acc.core.utils.logger import get_logger

logger = get_logger()

#: the ring simulator's attributes, per plane
EMITTANCE_ATTRIBUTES = {plane: f"emittance_{plane}" for plane in PLANES}


def _same(a: Dict[str, float], b: Dict[str, float]) -> bool:
    """equal, NaN equal to NaN"""
    return all(
        (math.isnan(a[p]) and math.isnan(b[p])) or a[p] == b[p] for p in PLANES
    )


class EmittanceFollower:
    """Ring simulator side: the latest emittance [m rad]

    ``proxy`` returns the physics engine's ``SyncMexecProxy`` (None while not
    connected); ``on_new(value)`` is called when the value changed.
    """

    def __init__(self, proxy: Callable[[], object], on_new: Callable[[Dict[str, float]], None]):
        self._proxy = proxy
        self._on_new = on_new
        self.value: Dict[str, float] = dict(NO_EMITTANCE)
        self._wake = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="emittance").start()

    def request(self) -> None:
        """ask again: calculated again only if the lattice changed"""
        self._wake.set()

    def _loop(self):
        while True:
            self._wake.wait()
            self._wake.clear()
            proxy = self._proxy()
            if proxy is None:
                continue
            try:
                value = {plane: float(v) for plane, v in proxy.sync_ring_emittance().items()}
            except Exception as exc:
                logger.warning("emittance: %s", exc)
                continue
            if not _same(value, self.value):
                self.value = value
                try:
                    self._on_new(value)
                except Exception as exc:
                    logger.warning("emittance: publishing failed: %s", exc)


__all__: Sequence[str] = ["EMITTANCE_ATTRIBUTES", "EmittanceFollower"]
