"""SOLEIL II: the pinhole cameras' source points are in the lattice where SOLEIL
gave them (custom_facility/soleil/cameras), and the twin's emittance gives the
beam a size there. Offline: needs the V3636 lattice (DT4ACC_LATTICE_FILE)."""
import math

import at
import numpy as np
import pytest

from dt4acc.core.bl.emittance import ring_emittance
from dt4acc.core.bl.pinhole import beam_spot
from dt4acc.custom_facility.soleil.cameras import CAMERAS
from dt4acc.custom_tango.ioc.devices import tango_device_setup

from .conftest import LATTICE_FILE

#: as SOLEIL gave them: device -> marker
SOURCE_POINTS = {
    "AN08-AR/DG-EMIT/PHC-CAM": "PHC1",
    "AN18-AR/DG-EMIT/PHC-CAM": "PHC2",
    "AN01-AR/DG-EMIT/MRSV-CAM": "MRSV",
}


@pytest.fixture(scope="module")
def lattice():
    if LATTICE_FILE is None or not LATTICE_FILE.exists():
        pytest.skip(f"SOLEIL lattice not found: {LATTICE_FILE} (DT4ACC_LATTICE_FILE)")
    ring = at.load_lattice(str(LATTICE_FILE)) if LATTICE_FILE.suffix != ".m" else at.load_m(str(LATTICE_FILE))
    by_uuid = {getattr(e, "UUID", None) for e in ring}
    if not all(camera.element in by_uuid for camera in CAMERAS):
        pytest.skip(f"{LATTICE_FILE.name} has no camera markers (V3636 has them)")
    return ring


def test_the_source_points_are_the_markers_soleil_gave(lattice):
    by_uuid = {getattr(e, "UUID", None): i for i, e in enumerate(lattice)}
    assert {camera.name for camera in CAMERAS} == set(SOURCE_POINTS)
    for camera in CAMERAS:
        element = lattice[by_uuid[camera.element]]
        assert isinstance(element, at.Marker)
        assert element.FamName.startswith(SOURCE_POINTS[camera.name])


def test_the_device_setup_finds_the_source_points(lattice):
    positions = {getattr(e, "UUID", None): (i, s) for i, (e, s) in
                 enumerate(zip(lattice, lattice.get_s_pos(range(len(lattice)))))}
    for camera in CAMERAS:
        props = tango_device_setup._camera_properties(camera, positions)
        index, s = positions[camera.element]
        assert int(props["element_index"][0]) == index
        assert float(props["s_pos"][0]) == pytest.approx(s)


def test_the_beam_has_a_size_at_the_cameras(lattice):
    emittance = ring_emittance(lattice)
    # SOLEIL II: some 10 pm rad horizontally
    assert 1e-11 < emittance["x"] < 1e-9
    indices = [i for i, e in enumerate(lattice) if getattr(e, "UUID", None) in {c.element for c in CAMERAS}]
    _, __, data = lattice.get_optics(refpts=indices)
    for beta in data.beta:
        spot = beam_spot(0.0, 0.0, {"x": beta[0], "y": beta[1]}, emittance)
        # a few um: the cameras' placeholder images (2 um pixels) show it
        assert 1e-6 < spot.sigma_x < 5e-5
        assert math.isfinite(spot.sigma_y)
