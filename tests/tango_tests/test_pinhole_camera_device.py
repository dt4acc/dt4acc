"""Pinhole cameras of a Tango ring twin, without a running twin: the camera's
state (custom_tango/ioc/devices/pinhole_camera_device), the emittance the ring
simulator publishes (custom_tango/ioc/emittance, core/bl/emittance) and the
cameras' device setup (tango_device_setup)"""
import math
import threading

import numpy as np
import pytest

pytest.importorskip("tango")

from dt4acc.core.bl.beam_spot import CameraGeometry
from dt4acc.core.bl.emittance import NO_EMITTANCE, LatestEmittance
from dt4acc.core.bl.pinhole import PinholeCamera
from dt4acc.custom_tango.ioc.devices import tango_device_setup
from dt4acc.custom_tango.ioc.devices.pinhole_camera_device import PinholeCameraState, value_at
from dt4acc.custom_tango.ioc.emittance import EmittanceFollower

EMITTANCE = {"x": 9e-11, "y": 9e-12}


def camera_state(x=1e-4, y=-2e-5, beta=(1.3, 4.6), emittance=EMITTANCE) -> PinholeCameraState:
    state = PinholeCameraState()
    for plane, value in zip("xy", (x, y)):
        state.set("orbit", plane, value)
    for plane, value in zip("xy", beta):
        state.set("beta", plane, value)
    for plane in "xy":
        state.set("emittance", plane, emittance[plane])
    return state


def test_the_spot_is_the_orbit_and_sqrt_emittance_beta():
    spot = camera_state().spot()
    assert (spot.x, spot.y) == (1e-4, -2e-5)
    assert spot.sigma_x == pytest.approx(math.sqrt(9e-11 * 1.3))
    assert spot.sigma_y == pytest.approx(math.sqrt(9e-12 * 4.6))


def test_before_the_first_calculation_there_is_no_beam():
    spot = PinholeCameraState().spot()
    assert all(math.isnan(v) for v in (spot.x, spot.y, spot.sigma_x, spot.sigma_y))


def test_without_emittance_the_centre_is_known_and_the_size_not():
    spot = camera_state(emittance=NO_EMITTANCE).spot()
    assert spot.x == 1e-4 and math.isnan(spot.sigma_x)


@pytest.mark.parametrize("values, index", [
    ([0.0], 7),                    # the short array published at a beam loss
    (np.full(10, np.nan), 7),      # a NaN orbit
    (np.arange(10.0), -1),         # the element is not in the lattice
    (None, 3),
])
def test_no_value_at_the_element_is_nan(values, index):
    assert math.isnan(value_at(values, index))


def test_the_value_at_the_element():
    assert value_at(np.arange(10.0), 7) == 7.0


def test_a_beam_loss_shows_no_beam():
    state = camera_state()
    for plane in "xy":
        state.set("orbit", plane, value_at([0.0], 120))
    spot = state.spot()
    assert math.isnan(spot.x) and math.isnan(spot.sigma_x)


class FakeBackend:
    """dt4acc-lib's SimulatorBackend as LatestEmittance uses it: new optics after each change"""

    def __init__(self, lattice):
        self.acc = type("Acc", (), {"acc": lattice})()
        self.optics = object()

    def get_optics(self):
        return None, None, self.optics


def test_the_emittance_is_calculated_again_only_after_a_change(monkeypatch):
    calls = []

    def ring_emittance(lattice):
        calls.append(lattice)
        return dict(EMITTANCE)

    monkeypatch.setattr("dt4acc.core.bl.emittance.ring_emittance", ring_emittance)
    backend = FakeBackend("lattice")
    latest = LatestEmittance(backend)
    assert latest.get() == EMITTANCE and latest.get() == EMITTANCE
    assert len(calls) == 1
    backend.optics = object()  # a change: new optics
    latest.get()
    assert len(calls) == 2
    backend.optics = None      # a beam loss: no optics
    assert all(math.isnan(v) for v in latest.get().values())


def test_the_ring_simulator_follows_the_emittance():
    published = []
    done = threading.Event()

    class Proxy:
        value = dict(EMITTANCE)

        def sync_ring_emittance(self):
            return dict(self.value)

    proxy = Proxy()

    def on_new(value):
        published.append(value)
        done.set()

    follower = EmittanceFollower(proxy=lambda: proxy, on_new=on_new)
    assert all(math.isnan(v) for v in follower.value.values())
    follower.request()
    assert done.wait(5)
    assert published == [EMITTANCE] and follower.value == EMITTANCE
    # the same again: not published again
    done.clear()
    follower.request()
    assert not done.wait(0.5)
    # a beam loss: NaN, published once
    proxy.value = dict(NO_EMITTANCE)
    follower.request()
    assert done.wait(5)
    assert len(published) == 2 and all(math.isnan(v) for v in published[-1].values())


CAMERAS = (
    PinholeCamera("AN08-AR/DG-EMIT/PHC-CAM", element="PHC1_001", geometry=CameraGeometry(200, 100, 0.002)),
    PinholeCamera("AN99-AR/DG-EMIT/NONE-CAM", element="NOT_THERE"),
)


def test_the_cameras_come_from_the_facility(monkeypatch):
    monkeypatch.delenv(tango_device_setup.PINHOLE_CAMERAS_ENV, raising=False)
    assert tango_device_setup.pinhole_cameras() == ()
    monkeypatch.setenv(tango_device_setup.PINHOLE_CAMERAS_ENV, f"{__name__}:CAMERAS")
    assert tango_device_setup.pinhole_cameras() == CAMERAS


def test_the_camera_properties_hold_its_element_and_image():
    positions = {"PHC1_001": (120, 42.5)}
    props = tango_device_setup._camera_properties(CAMERAS[0], positions)
    assert props == {
        "element_uuid": ["PHC1_001"], "element_index": ["120"], "s_pos": ["42.5"],
        "image_width": ["200"], "image_height": ["100"], "pixel_size": ["0.002"],
    }
    assert tango_device_setup._camera_properties(CAMERAS[1], positions)["element_index"] == ["-1"]


def test_the_servers_serve_the_camera_class():
    names = [cls.__name__ for cls in tango_device_setup.get_all_device_classes()]
    assert "PinholeCameraDevice" in names
