Building a twin for a machine
=============================

.. toctree::
   :maxdepth: 3
   :caption: Contents:

   twin_info_prerequisites
   twin_info_mml

The two subpages below describe the preparation (lattice identifiers,
device names, the MML import). A complete, recent worked example is the
:doc:`KIT twin <../facilities/kit/README>`: its lattice, device database
and managers are built from KIT's MML data when the twin starts.

Liaison management
------------------

Or: whom do I have to talk to. The :class:`Liaison Manager
<dt4acc_lib.bl.liaison_manager.LiaisonManager>` maps the devices'
identifiers (what the control system knows) to the lattice elements'
identifiers (what the simulation knows) and back.

Translation service
-------------------

Or: how do I convert my value. The :class:`Translator Service
<dt4acc_lib.bl.translator_service.TranslatorService>` converts values
between the device view and the lattice view (e.g. amperes to
quadrupole strength K, including the energy dependence).

Setting up the view: the control system interface to the devices
----------------------------------------------------------------

Currently 2 control systems are supported:

* EPICS — :mod:`dt4acc.custom_epics.ioc.controller`,
  :mod:`dt4acc.custom_epics.ioc.view`
* TANGO — :mod:`dt4acc.custom_tango.ioc.tango_controller`,
  :mod:`dt4acc.custom_tango.views.view`

Devices are set up by dedicated view components (e.g. for orbit, twiss
parameters or tune). The EPICS interface instantiates the process
variables from the :class:`~dt4acc.core.model.view.Monitor` and
:class:`~dt4acc.core.model.view.Setpoint` data models; see also
:doc:`run_a_twin` for the operator side.
