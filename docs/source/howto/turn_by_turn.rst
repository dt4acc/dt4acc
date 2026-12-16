Turn by turn data
=================

A twin can track a single particle through the ring and publish its
position at every BPM, turn after turn. The tracking itself is control
system independent (:mod:`dt4acc.core.bl.turn_by_turn`); the control
systems only publish it:

* **EPICS**: the ``TBT:...`` PVs and ``<bpm>:signal:tbt:X`` / ``Y``
  (:mod:`dt4acc.custom_epics.ioc.turn_by_turn`) — BESSY II and MLS
* **Tango**: the ring simulator's ``tbt_*`` attributes and the BPM
  devices' ``XPosDDC`` / ``YPosDDC``
  (:mod:`dt4acc.custom_tango.ioc.turn_by_turn`) — SOLEIL

A kicked beam
-------------

In a ring twin the particle starts at the first lattice element, at the
closed orbit plus an offset, and is read at every BPM. Nothing has to be
triggered: a changed setting or a new closed orbit recomputes the data.
The phase space coordinates are named as
:class:`~dt4acc_lib.model.output.track.ParticleState`:
``x, px, y, py, delta, ct``.

Example (BESSY II ring twin, prefix ``BT`` — see
:doc:`section 5 of the guide <../facilities/bessyii/README>` for the
numbers to expect)::

    caput BT:TBT:n_turns 1024           # 1 ... 65536, default 128
    caput BT:TBT:offset:x 0.002         # start offset [m], default 1 mm in x and y
    caget BT:TBT:count                  # goes up when new data are there
    caget -# 5 BT:BPMZ1D1R:signal:tbt:X # first 5 turns [mm]

+-------------------------------------+------------------------------------+
| PV                                  | what                               |
+=====================================+====================================+
| ``TBT:n_turns``                     | number of turns                    |
+-------------------------------------+------------------------------------+
| ``TBT:offset:{x,px,y,py,delta,ct}`` | start offset from the closed orbit |
|                                     | [m, rad, 1]                        |
+-------------------------------------+------------------------------------+
| ``TBT:start:*``                     | the start state really tracked     |
+-------------------------------------+------------------------------------+
| ``<bpm>:signal:tbt:X`` / ``Y``      | one value per turn [mm], NaN once  |
|                                     | lost                               |
+-------------------------------------+------------------------------------+
| ``<bpm>:signal:tbt:survived``       | particles left per turn (1 or 0:   |
|                                     | one particle)                      |
+-------------------------------------+------------------------------------+

Ending the beam at an element
-----------------------------

Write an element's name to ``TBT:stop_at`` and the beam ends there: the
BPMs up to that element still see it in turn 1, the BPMs after it and
all later turns show NaN. An empty value removes the stop; a name the
lattice does not have is refused (the PV keeps its old value). One
element at a time. In the BESSY II injection twin the same PV is
``INJ:stop_at``, and the injection twin's turn by turn data
(``INJ:n_turns``, default 2) update only at a shot.
