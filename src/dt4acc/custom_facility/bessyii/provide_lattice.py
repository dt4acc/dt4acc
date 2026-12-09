from importlib import resources

import at

from dt4acc_lib.pyat_simulator.accelerator_simulator import PyATAcceleratorSimulator
from dt4acc_lib.pyat_simulator.apertures import add_placeholder_apertures
from dt4acc_lib.pyat_simulator.simulator_backend import SimulatorBackend

#: the storage ring's design energy [eV] (total energy, as pyAT's): the
#: lattice file has to be at it, the magnets' calibrations convert with its brho
ENERGY = 1.7185e9

#: BESSY II storage ring lattice, exported from bessy2reflat (pyAT JSON;
#: source in resources/storage_ring/input/README.md)
LATTICE_FILE = "custom_facility/bessyii/resources/storage_ring/input/bessy2_storage_ring.json"

#: placeholder vacuum chamber [m]: half width (x), half height (y) of a
#: rectangular aperture on every element without one of its own. The lattice
#: has no apertures yet; a lattice with apertures replaces this (its elements
#: keep their own). Lost particles (beam current) are decided by it.
PLACEHOLDER_APERTURE = (0.035, 0.015)


def provide_backend_encapsulating_lattice():
    lattice = provide_lattice()
    return provide_backend(lattice)


def provide_lattice() -> at.Lattice:
    with resources.as_file(resources.files("dt4acc").joinpath(LATTICE_FILE)) as filename:
        return bessyii_pyat_lattice(filename)


def provide_backend(lattice):
    backend = SimulatorBackend(
        name="BESSYII_on_PyAT",
        acc=PyATAcceleratorSimulator(at_lattice=lattice),
    )
    return backend


def bessyii_pyat_lattice(filename) -> at.Lattice:
    """The lattice in ``filename`` (pyAT JSON) as the twin uses it: 6D, the
    main cavities (CAV*) at the synchronous phase, the placeholder aperture
    (``PLACEHOLDER_APERTURE``) on the elements without one"""
    r = at.load_lattice(str(filename))
    assert r.energy == ENERGY, f"BESSY II lattice at {r.energy} eV, the twin expects {ENERGY}"
    r.enable_6d()
    r.cavpts = "CAV*"
    r.set_cavity_phase(cavpts=r.cavpts)
    add_placeholder_apertures(r, *PLACEHOLDER_APERTURE)
    return r
