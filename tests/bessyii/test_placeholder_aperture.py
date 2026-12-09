"""The BESSY II ring lattice has a (placeholder) vacuum chamber: lost particles
are decided by it, the beam at nominal is stored"""
import asyncio

import numpy as np

from dt4acc.custom_facility.bessyii.provide_lattice import PLACEHOLDER_APERTURE, provide_backend, provide_lattice
from dt4acc_lib.pyat_simulator.apertures import has_aperture


def test_every_element_has_an_aperture():
    lattice = provide_lattice()
    assert all(has_aperture(e) for e in lattice)
    x, y = PLACEHOLDER_APERTURE
    assert list(lattice[0].RApertures) == [-x, x, -y, y]


def test_stored_at_nominal():
    backend = provide_backend(provide_lattice())
    r = asyncio.run(backend.read("beam_survival", "stored"))
    assert r.stored and r.closed_orbit and not any(r.lost)


def test_lost_at_the_chamber():
    # the chamber narrowed to less than the particles at +- 5 sigma in x: they are lost at it
    lattice = provide_lattice()
    r = asyncio.run(provide_backend(lattice).read("beam_survival", "stored"))
    a = r.offsets[1][0] / 2
    for e in lattice:
        e.RApertures = np.array([-a, a, -1.0, 1.0])
    r = asyncio.run(provide_backend(lattice).read("beam_survival", "stored"))
    assert not r.stored and r.closed_orbit
    assert r.lost == [False, True, True, False, False]
