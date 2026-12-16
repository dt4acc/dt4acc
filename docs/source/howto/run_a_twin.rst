Running a facility twin
=======================

The common part of starting any twin shipped with ``dt4acc``: installation,
the PV prefix, and how the two supported control systems differ. The
machine-specific parts (which PV to move first, the machine's own names,
the tests to run) are in the :doc:`facility user guides
<../facilities/facilities>`.

Installation
------------

Until the next release, install ``dt4acc`` from git; pip takes what it
needs (``dt4acc-lib`` 2.0.0a1 or later) from PyPI::

    git clone -b dev/main https://github.com/dt4acc/dt4acc.git
    cd dt4acc
    python -m venv venv && source venv/bin/activate
    pip install -e "./dt4acc[epics,<facility>]"

``<facility>`` is the extra of the twin to run (``bessyii``, ``bessytl``,
``bessyii_injection``, ``kit``, ``mls`` for the EPICS twins). The
Tango twins need the ``tango`` extra (``pytango``) instead of ``epics``.
Each facility's README has its exact line, e.g. the
:doc:`KIT guide <../facilities/kit/README>`.

The commands
------------

One console command per twin (``dt4acc_bessyii``, ``dt4acc_kit``,
``dt4acc_soleil``, ...) — the full table is in the
:doc:`facility overview <../facilities/facilities>`. The BESSY II twins
also ship as one Apptainer container image; see
:doc:`section 2 of the BESSY II guide <../facilities/bessyii/README>`.

The PV prefix: ``DT4ACC_PREFIX``
--------------------------------

Every PV the twin serves starts with ``$DT4ACC_PREFIX`` (default: the
user's name). On a shared or control-room network set it to a short name
of your own and, if the twin shall stay on your machine, restrict the
EPICS interfaces to it. From a running twin's terminal, ``dbl()`` lists
its PVs, ``exit()`` (or Ctrl-D) stops it; without a terminal, keep its
stdin open (``tail -f /dev/null | dt4acc_bessyii``), otherwise it ends
at once.

EPICS vs Tango
--------------

* **EPICS twins** (BESSY II ring / transfer line / injection, MLS, KIT):
  a soft IOC (``softioc``). Talk to them with the EPICS command line
  tools, e.g. ``caget <prefix>:Q1PDR:set``, ``caput``, ``pvget`` (PVA).
* **Tango twins** (SOLEIL, MAXIV R1): device servers registered in a
  Tango database. Talk to them with ``tango_admin``, Jive, or a
  ``DeviceProxy``; ``TANGO_HOST`` selects the database (default
  ``localhost:10000``). The SOLEIL walkthrough, including starting the
  database and verifying in Jive, is in the
  :doc:`Tango README <../tango>`.

Both control systems serve the same model: the difference is the layer
between the view and the network
(:mod:`dt4acc.custom_epics.ioc.controller` vs
:mod:`dt4acc.custom_tango.ioc.tango_controller`).
