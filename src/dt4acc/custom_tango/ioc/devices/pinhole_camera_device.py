"""
pinhole_camera_device.py
========================

Read-only Tango device of a pinhole camera of a storage ring twin
(:mod:`dt4acc.core.bl.pinhole`): the beam at its source point, a lattice
element (``element_uuid``, at ``element_index`` of the ring simulator's
arrays).

Follows the change events of the ring simulator: ``orbit_x`` / ``orbit_y``
and ``beta_x`` / ``beta_y`` at its element, ``emittance_x`` /
``emittance_y`` (:mod:`dt4acc.custom_tango.ioc.emittance`), as a BPM device
its orbit.

Attributes (the twin's own, not those of a facility's camera devices):

- ``CenterX`` / ``CenterY`` [mm]: the beam centre, the closed orbit there
- ``SigmaX`` / ``SigmaY`` [mm]: the beam size ``sqrt(emittance * beta)``
- ``Image``: ``ImageHeight`` rows of ``ImageWidth`` pixels of ``PixelSize``
  mm, a Gaussian spot in the beam's coordinates (row 0 at the top, +y; the
  camera's magnification and resolution are not modelled,
  :mod:`dt4acc.core.bl.beam_spot`); a pixel holds the fraction of the beam
  that hits it
- ``SPos`` [m]: the source point's position along the ring

Without a closed orbit (a beam loss), or before the first calculation: NaN
and a dark image.
"""
import math
from typing import Optional

import numpy as np
from tango import AttrDataFormat, DevDouble, DevLong, DevState, EventType
from tango import DeviceProxy
from tango.server import Device, attribute, device_property

from dt4acc.core.bl.beam_spot import CameraGeometry, spot_image
from dt4acc.core.bl.pinhole import NO_BEAM, PLANES, BeamSpot, beam_spot
from dt4acc.core.utils.logger import get_logger
from dt4acc.custom_tango.ioc.devices.virtual_devices import RING_SIM_DEV
from dt4acc.custom_tango.ioc.emittance import EMITTANCE_ATTRIBUTES
from dt4acc.custom_tango.ioc.turn_by_turn import M2MM

logger = get_logger()

#: the largest image [pixels]
MAX_PIXELS = 2048

#: ring simulator attribute -> (what, plane)
FOLLOWED = {
    "orbit_x": ("orbit", "x"),
    "orbit_y": ("orbit", "y"),
    "beta_x": ("beta", "x"),
    "beta_y": ("beta", "y"),
    **{name: ("emittance", plane) for plane, name in EMITTANCE_ATTRIBUTES.items()},
}


def value_at(values, index: int) -> float:
    """``values[index]``; NaN if it has no such element (e.g. the short arrays published at a beam loss)"""
    if values is None or index < 0:
        return math.nan
    values = np.asarray(values, dtype=float).ravel()
    if index >= len(values):
        return math.nan
    return float(values[index])


class PinholeCameraState:
    """the latest orbit, beta and emittance of a camera, and its spot; no Tango here"""

    def __init__(self):
        self.values = {what: {plane: math.nan for plane in PLANES} for what in ("orbit", "beta", "emittance")}

    def set(self, what: str, plane: str, value: float) -> None:
        self.values[what][plane] = float(value)

    def spot(self) -> BeamSpot:
        orbit, beta, emittance = (self.values[w] for w in ("orbit", "beta", "emittance"))
        if not all(math.isfinite(orbit[p]) and math.isfinite(beta[p]) for p in PLANES):
            return NO_BEAM
        return beam_spot(orbit["x"], orbit["y"], beta, emittance)


class PinholeCameraDevice(Device):
    """Read-only Tango device of a pinhole camera; follows the ring simulator's events"""

    element_uuid = device_property(dtype=str, default_value="")
    element_index = device_property(dtype=int, default_value=-1)
    s_pos = device_property(dtype=float, default_value=0.0)
    image_width = device_property(dtype=int, default_value=CameraGeometry().width)
    image_height = device_property(dtype=int, default_value=CameraGeometry().height)
    #: [mm]
    pixel_size = device_property(dtype=float, default_value=CameraGeometry().pixel)

    def init_device(self):
        super().init_device()
        self.geometry = CameraGeometry(width=self.image_width, height=self.image_height, pixel=self.pixel_size)
        self._state = PinholeCameraState()
        self._image: Optional[np.ndarray] = None
        self._image_for: Optional[BeamSpot] = None
        self._event_ids = []
        self._ringsim = None
        self._subscribed = False
        if self.element_index < 0:
            logger.warning("PinholeCameraDevice %s: element %r not in the lattice: no beam",
                           self.get_name(), self.element_uuid)
        self.set_state(DevState.ON)
        self.set_status(f"Source point {self.element_uuid} at s = {self.s_pos:.3f} m")
        self._subscribe()

    def always_executed_hook(self):
        """subscribe if not yet: the ring simulator may not have been running at init"""
        if not self._subscribed:
            self._subscribe()

    def _subscribe(self):
        try:
            ringsim = DeviceProxy(RING_SIM_DEV)
            ringsim.set_timeout_millis(3000)
            ids = [
                ringsim.subscribe_event(name, EventType.CHANGE_EVENT, lambda event, name=name: self._on_event(name, event))
                for name in FOLLOWED
            ]
        except Exception as exc:
            logger.debug("PinholeCameraDevice %s: subscription failed (will retry): %s", self.get_name(), exc)
            return
        self._event_ids, self._ringsim, self._subscribed = ids, ringsim, True

    def _on_event(self, name: str, event):
        if event.err or event.attr_value is None:
            return
        what, plane = FOLLOWED[name]
        value = event.attr_value.value
        if what == "emittance":
            self._state.set(what, plane, float(value) if value is not None else math.nan)
        else:
            self._state.set(what, plane, value_at(value, self.element_index))

    def delete_device(self):
        try:
            if self._ringsim is not None:
                for eid in self._event_ids:
                    self._ringsim.unsubscribe_event(eid)
        except Exception:
            pass

    def _mm(self, key: str) -> float:
        return getattr(self._state.spot(), key) * M2MM

    @attribute(dtype=DevDouble, unit="mm", format="%9.5f", label="Centre x",
               description="beam centre: the closed orbit at the source point")
    def CenterX(self) -> float:
        return self._mm("x")

    @attribute(dtype=DevDouble, unit="mm", format="%9.5f", label="Centre y",
               description="beam centre: the closed orbit at the source point")
    def CenterY(self) -> float:
        return self._mm("y")

    @attribute(dtype=DevDouble, unit="mm", format="%9.6f", label="Sigma x",
               description="beam size sqrt(emittance * beta) at the source point")
    def SigmaX(self) -> float:
        return self._mm("sigma_x")

    @attribute(dtype=DevDouble, unit="mm", format="%9.6f", label="Sigma y",
               description="beam size sqrt(emittance * beta) at the source point")
    def SigmaY(self) -> float:
        return self._mm("sigma_y")

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.IMAGE, max_dim_x=MAX_PIXELS, max_dim_y=MAX_PIXELS,
               label="Image", description="Gaussian spot in the beam's coordinates, row 0 at the top (+y); "
                                          "a pixel: the fraction of the beam on it")
    def Image(self):
        spot = self._state.spot()
        if self._image is None or spot != self._image_for:
            mm = {k: getattr(spot, k) * M2MM for k in ("x", "y", "sigma_x", "sigma_y")}
            self._image = spot_image(**mm, geometry=self.geometry)
            self._image_for = spot
        return self._image

    @attribute(dtype=DevLong, label="Image width", unit="pixel")
    def ImageWidth(self) -> int:
        return self.geometry.width

    @attribute(dtype=DevLong, label="Image height", unit="pixel")
    def ImageHeight(self) -> int:
        return self.geometry.height

    @attribute(dtype=DevDouble, unit="mm", label="Pixel size")
    def PixelSize(self) -> float:
        return self.geometry.pixel

    @attribute(dtype=DevDouble, unit="m", label="s", description="the source point's position along the ring")
    def SPos(self) -> float:
        return self.s_pos


__all__ = ["PinholeCameraDevice", "PinholeCameraState", "value_at"]
