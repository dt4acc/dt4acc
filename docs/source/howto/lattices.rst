Lattices
========

The twin's physics is a pyAT lattice. This page covers where lattice
files come from, how to start the twin with your own, and — where the
twin supports it — how to switch the lattice while it runs.

Format
------

pyAT's own JSON format (``at.save`` / ``at.load_lattice``) is the
exchange format of the shipped twins. pyAT can also read Accelerator
Toolbox ``.m`` files, but only when they are stored in a very specific
manner; when in doubt, export to JSON first.

At start: ``DT4ACC_LATTICE_FILE``
---------------------------------

The lattice loader
(:mod:`dt4acc.core.bl.handle_lattice`) takes the lattice file from the
environment variable ``DT4ACC_LATTICE_FILE`` when no facility default
is set; each facility's run script otherwise starts with its own
reference lattice (e.g. the BESSY II ring with
``resources/storage_ring/input/bessy2_storage_ring.json``, where it
comes from is documented in the
:doc:`input data page <../facilities/bessyii/resources/storage_ring/input/README>`).

While the twin runs (BESSY II ring)
-----------------------------------

The ring twin loads a new lattice at run time. Write a plain file name
(its search directory is the built in input directory, or
``DT4ACC_LATTICE_DIR`` set **before** starting the twin) to
``<prefix>:simulator_ring:lattice`` and always read ``:message`` back —
it says ``loaded ...`` or ``refused: ...`` (then the old lattice stays)::

    caput -S BT:simulator_ring:lattice bessy2_storage_ring_wls.json
    caget -S BT:simulator_ring:lattice:message   # loaded ...: 1255 elements
    caput -S BT:simulator_ring:lattice ""        # back to the start lattice

**Your settings are not kept.** A load sets every supply, magnet and RF
PV to the new lattice's values. Note your settings before, write them
again after. New files can be added to the lattice directory while the
twin runs.

Making a lattice of your own
----------------------------

With pyAT, e.g. the BESSY II ring with one quadrupole 0.1 mm off in x::

    import os
    import at
    from importlib import resources

    src = resources.files("dt4acc") / "custom_facility/bessyii/resources/storage_ring/input/bessy2_storage_ring.json"
    ring = at.load_lattice(str(src))
    quad = next(e for e in ring if e.FamName == "Q3M1D1R")
    at.shift_elem(quad, 1e-4, 0.0)             # x, y [m]
    ring.save(os.path.expanduser("~/bessyii_lattices/q3_shifted.json"))
