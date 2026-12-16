"""KIT storage ring (KARA) twin: EPICS soft IOC (CA and PVA)

    dt4acc_kit [--data-dir DIR] [--setup accelerator_setup.json] [--lattice kit_lattice.json]

Built when it starts from its two files in the data directory
(``DT4ACC_KIT_DATA_DIR``, default ``~/Documents/dt4acc_config_data_kit``),
made from KIT's MML data by :mod:`.make_accelerator_setup`. The PVs are
named as MML's channel names (``<P>`` is ``DT4ACC_PREFIX``, default: the
user name; empty: the machine's names):

* supplies: ``<P>:<supply>:Current:Setpoint`` (acts), ``<P>:<supply>:Current:Readback`` [A]
* BPMs: ``<P>:<bpm>:SA:X``, ``<P>:<bpm>:SA:Y`` [mm]
* RF: MML's RF channel (acts), in MML's hardware unit
* beam current: MML's DCCT channel (not computed)
* twin only: magnets ``<P>:<magnet>:Cm:set``, ``Cm:rdbk``, ``im:I``, ``x:set``,
  ``y:set``; the model (``beam:orbit:*``, ``beam:twiss:*``, ``survey:*``,
  tunes, ``ORBITCCP:rdBpm`` / ``rdModel`` over PVA); turn by turn data at the
  BPMs (``<P>:<bpm>:signal:tbt:X``, ``signal:tbt:Y`` [mm]; ``<P>:TBT:*``, as
  the BESSY II ring twin)
"""
import argparse
import asyncio
import getpass
import logging
import os
from typing import Any, Dict, Optional

from softioc import builder, softioc

from dt4acc.config.data.querries import configure_data
from dt4acc.core.bl import random_numbers
from dt4acc.core.bl.controller import Controller, read_and_dispatch
from dt4acc.core.bl.noise import BpmNoise, GaussianAdditiveNoise
from dt4acc.core.bl.translating_command_execution_engine import TranslatingCommandExecutionEngine
from dt4acc.core.bl.turn_by_turn import RingTurnByTurn
from dt4acc.core.interfaces.controller_interface import ControllerInterface
from dt4acc.custom_epics.ioc.bpm_pvs import initialize_bpm_pvs
from dt4acc.custom_epics.ioc.controller import dispatcher
from dt4acc.custom_epics.ioc.noise_pvs import initialize_bpm_noise_pvs
from dt4acc.custom_epics.ioc.orbit_pva import OrbitTwinServer
from dt4acc.custom_epics.ioc.pv_setup import (
    PVFields,
    initialize_calculation_state_pvs,
    initialize_cavity_pvs,
    initialize_machine_info_pvs,
    initialize_master_clock_pvs,
    initialize_orbit_pvs,
    initialize_other_pvs,
    initialize_power_converter_pvs,
    initialize_survey_info_pvs,
    initialize_tune_pvs,
    initialize_twiss_pvs,
)
from dt4acc.custom_epics.ioc.turn_by_turn import TurnByTurnPVs, hook_track_updates
from dt4acc.custom_epics.ioc.view import View
from dt4acc.custom_facility.kit.twin_setup import KitTwinSetup, build_managers, load_setup
from dt4acc_lib.bl.command_rewritter import CommandRewriter
from dt4acc_lib.model.utils.command import ReadCommand
from dt4acc_lib.pyat_simulator.accelerator_simulator import PyATAcceleratorSimulator
from dt4acc_lib.pyat_simulator.simulator_backend import SimulatorBackend

logging.basicConfig(level=logging.WARNING)
logging.getLogger("transitions").setLevel(level=logging.WARNING)
logger = logging.getLogger("dt4acc-kit")

#: KIT's supply PV fields (MML's channel names); the magnets' are the twin's own
KIT_FIELDS = PVFields(supply_set="Current:Setpoint", supply_rdbk="Current:Readback")
#: KIT's BPM slow acquisition fields
BPM_FIELDS = (("x", "SA:X"), ("y", "SA:Y"))
DELAYED = [ReadCommand("track", "pos"), ReadCommand("twiss", "parameters")]


def make_controller(backend, view, setup: KitTwinSetup, name="kit") -> Controller:
    lm, ts = build_managers(setup)
    mexec = TranslatingCommandExecutionEngine(
        backend=backend,
        cmd_rewriter=CommandRewriter(liaison_manager=lm, translation_service=ts),
        expected_view_for_output="device",
        num_readings=1,
    )
    return Controller(name=name, mexec=mexec, view=view, default_delayed_reads=DELAYED)


async def initialise_pvs(builder, controller: ControllerInterface, setup: KitTwinSetup) -> Dict[ReadCommand, Any]:
    """PVs of the KIT ring; the names are the twin's interface (``tests/kit/test_kit_twin.py``)"""
    # the supplies' and magnets' PVs are made from the device database
    configure_data(setup.records)
    n_elements = len(setup.lattice) + 1
    rf_name, rf_field, _ = setup.rf
    pvs = {
        **await initialize_master_clock_pvs(builder, controller=controller, master_clock_pv_name=rf_name,
                                            set_field=rf_field),
        **await initialize_cavity_pvs(builder, controller=controller, cavity_names=setup.cavities),
        **await initialize_power_converter_pvs(builder, controller=controller, fields=KIT_FIELDS),
        **initialize_bpm_pvs(setup.bpms, builder=builder, fields=BPM_FIELDS),
        **initialize_machine_info_pvs(builder, n_ref_buckets=setup.harmonic_number),
        **initialize_survey_info_pvs(builder, n_elements=n_elements),
        **initialize_orbit_pvs(builder, n_elements=n_elements),
        **initialize_twiss_pvs(builder, n_elements=n_elements),
        **initialize_tune_pvs(builder),
        **initialize_calculation_state_pvs(builder, controller),
    }
    if setup.dcct is not None:
        pvs.update(initialize_other_pvs(builder, current_pv_name=setup.dcct[0], current_field=setup.dcct[1]))
    return pvs


def initialise_turn_by_turn_pvs(
    builder, backend: SimulatorBackend, setup: KitTwinSetup, noise: Optional[GaussianAdditiveNoise] = None
) -> TurnByTurnPVs:
    """Turn by turn PVs (``TBT:...``, ``<bpm>:signal:tbt:X`` / ``Y``), as the BESSY II ring twin"""
    return TurnByTurnPVs(RingTurnByTurn(backend, setup.bpms), builder=builder, noise=noise)


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KIT storage ring (KARA) twin: EPICS soft IOC")
    parser.add_argument("--data-dir", default=None,
                        help="the twin's data directory (DT4ACC_KIT_DATA_DIR, default ~/Documents/dt4acc_config_data_kit)")
    parser.add_argument("--setup", default=None, help="the device database (default: <data dir>/accelerator_setup.json)")
    parser.add_argument("--lattice", default=None, help="the lattice (default: <data dir>/kit_lattice.json)")
    return parser.parse_args(argv)


async def main(args: Optional[argparse.Namespace] = None):
    args = args or parse_args([])
    setup = load_setup(args.data_dir, setup_file=args.setup, lattice_file=args.lattice)
    ring = setup.lattice
    backend = SimulatorBackend(name="KIT_on_PyAT", acc=PyATAcceleratorSimulator(at_lattice=ring))
    prefix = os.environ.get("DT4ACC_PREFIX", getpass.getuser())
    pva_prefix = prefix + ":" if prefix else ""
    orbit_server = OrbitTwinServer(pva_prefix + "ORBITCCP:rdBpm", pva_prefix + "ORBITCCP:rdModel")
    orbit_server.start()
    # the twin's random numbers, made now: a bad DT4ACC_SEED stops the twin here
    random_numbers.generator()
    # noise on the BPMs' readings: off at start (noise:bpm:...)
    noise = BpmNoise()
    view = View(bpms=setup.bpms, orbit_server=orbit_server, bpm_noise=noise.sa)
    controller = make_controller(backend, view, setup)
    controller.start()
    if prefix:
        builder.SetDeviceName(prefix)

    view.update_process_variables(await initialise_pvs(builder, controller, setup))
    tbt = initialise_turn_by_turn_pvs(builder, backend, setup, noise=noise.tbt)
    hook_track_updates(view, tbt)
    initialize_bpm_noise_pvs(noise, builder=builder, on_change={"sa": view.republish_monitors, "tbt": tbt.trigger})
    await read_and_dispatch(
        controller=controller, view=view, rcmds=[ReadCommand("survey", "s")] + list(controller.default_delayed_reads)
    )
    builder.LoadDatabase()
    softioc.iocInit(dispatcher)
    logger.warning("KIT twin: %d elements, %d supplies, %d BPMs, prefix %s", len(ring),
                   len({r["pc"] for r in setup.magnets}), len(setup.bpms), prefix)
    softioc.interactive_ioc(globals())


def run():
    """console script: the twin runs until its IOC shell ends"""
    asyncio.run(main(parse_args()))


if __name__ == "__main__":
    run()
