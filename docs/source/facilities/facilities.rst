Facility twins
==============

Runnable twins shipped with ``dt4acc``. Each guide below is a **symlink to the
facility's README in the source tree**, so it is exactly what the code ships
with and never goes stale. The ``pv_list`` pages document every process
variable the twin serves.

Start the twins
---------------

The ``[project.scripts]`` section of ``pyproject.toml`` installs one command
per twin (control system verified against the run scripts):

+------------+------------------------------+------------------------+----------------+
| twin       | command                      | machine                | control system |
+============+==============================+========================+================+
| BESSY II   | ``dt4acc_bessyii``           | storage ring           | EPICS          |
+------------+------------------------------+------------------------+----------------+
| BESSY II   | ``dt4acc_bessytl``           | transfer line          | EPICS          |
+------------+------------------------------+------------------------+----------------+
| BESSY II   | ``dt4acc_bessyii_injection`` | ring + line + handover | EPICS          |
+------------+------------------------------+------------------------+----------------+
| MLS        | ``dt4acc_mls``               | storage ring           | EPICS          |
+------------+------------------------------+------------------------+----------------+
| KIT        | ``dt4acc_kit``               | storage ring (KARA)    | EPICS          |
+------------+------------------------------+------------------------+----------------+
| SOLEIL     | ``dt4acc_soleil``            | storage ring           | TANGO          |
+------------+------------------------------+------------------------+----------------+
| MAXIV R1   | ``dt4acc_maxiv_r1``          | storage ring           | TANGO          |
+------------+------------------------------+------------------------+----------------+

Auxiliary commands: ``dt4acc_bessyii_injection_mockup`` (offline mockup),
``dt4acc_kit_make_files`` (KIT MML data → setup files),
``dt4acc_maxiv_r1_register`` (register the MAXIV R1 Tango devices).

User guides
-----------

.. toctree::
   :maxdepth: 1
   :caption: BESSY II:

   bessyii/README
   bessytl/README
   bessyii_injection/README
   bessyii/resources/storage_ring/input/README

.. toctree::
   :maxdepth: 1
   :caption: Other facilities:

   mls/README
   kit/README
   maxiv_r1/README
   generic/README

PV lists
--------

.. toctree::
   :maxdepth: 1

   bessyii/pv_list
   bessytl/pv_list
   bessyii_injection/pv_list
