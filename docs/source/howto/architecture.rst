Architecture in five minutes
============================

This page orients you in the code; the full description with pattern
explanations and scientific references is in the
:doc:`detailed documentation <../details>`.

Two repositories
----------------

* **dt4acc-lib** — the core library: the architectural patterns (Command
  / ReadCommand, Translator Service, Liaison Manager, Yellow Pages),
  the backend and simulator interfaces, and the data models.
* **dt4acc** — the runnable application layer: the business logic, the
  control system interfaces (EPICS / Tango), and the facility twins.

The interaction model
---------------------

The control system and the simulation talk to each other through two
kinds of request:

* **ReadCommands** read system state (an orbit, a twiss, a tune)
* **Commands** change state (a magnet current, a cavity frequency)

A write from the control system is a ``Command`` in *device view* (e.g.
``Q1PDR:set`` in amperes). The **Liaison Manager**
(:mod:`dt4acc_lib.bl.liaison_manager`) maps device identifiers to
lattice element identifiers, the **Translator Service**
(:mod:`dt4acc_lib.bl.translator_service`) converts the values between
device and lattice units (A to K, including the energy dependence), and
the **Command Execution Engine**
(:class:`dt4acc.core.bl.translating_command_execution_engine.TranslatingCommandExecutionEngine`)
applies the result to the **backend** — the pyAT lattice via
:mod:`dt4acc_lib.pyat_simulator` — and schedules the reads.

The views
---------

A **view** publishes the backend state to one control system. The EPICS
views build the soft IOC's PVs
(:mod:`dt4acc.custom_epics.ioc.controller`,
:mod:`dt4acc.custom_epics.ioc.view`); the Tango views register the
device servers (:mod:`dt4acc.custom_tango.ioc.tango_controller`,
:mod:`dt4acc.custom_tango.views.view`). The data they publish — orbit,
twiss, tune, track — are the model classes of
:mod:`dt4acc.core.model.view` (``Monitor`` / ``Setpoint``) and
:mod:`dt4acc_lib.model.output`.

A facility twin is these pieces with machine-specific data: the
lattice, the device database, the lookup tables and the conversion
objects — see, e.g., the :doc:`BESSY II guide
<../facilities/bessyii/README>` and the
:doc:`building-a-twin how-tos <build_twin_for_machine>`.
