import asyncio
import argparse
import getpass
import logging
import os
from concurrent.futures import Executor
from importlib import resources
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from softioc import builder, softioc

from dt4acc.core.bl.controller import Controller, ReadGroup, read_and_dispatch
from dt4acc.core.bl.physics_workers import freeze_startup_objects, ring_workers
from dt4acc.core.bl.shared_event_loop import get_shared_event_loop
from dt4acc.core.bl.translating_command_execution_engine import (
    TranslatingCommandExecutionEngine,
)
from dt4acc.config.data.querries import configure_data_file
from dt4acc.core.interfaces.controller_interface import ControllerInterface
from dt4acc.custom_epics.ioc.pv_setup import (
    initialize_master_clock_pvs,
    initialize_cavity_pvs,
    initialize_power_converter_pvs,
    initialize_machine_info_pvs,
    initialize_survey_info_pvs,
    initialize_orbit_object_pvs,
    initialize_orbit_pvs,
    initialize_twiss_pvs,
    initialize_tune_pvs,
    initialize_other_pvs,
    initialize_calculation_state_pvs,
)
from dt4acc.custom_epics.ioc.bpm_pvs import initialize_bpm_pvs
from dt4acc.custom_epics.ioc.noise_pvs import initialize_bpm_noise_pvs
from dt4acc.core.bl import random_numbers
from dt4acc.core.bl.noise import BpmNoise, GaussianAdditiveNoise
from dt4acc.custom_facility.bessyii.provide_lattice import (
    LATTICE_FILE,
    bessyii_pyat_lattice,
    provide_backend,
    provide_lattice,
)
from dt4acc.custom_epics.ioc.lattice_pvs import (
    LatticeSwitch,
    after_load_refresh,
    initialize_lattice_pvs,
    replacement_check,
    required_elements,
)
from dt4acc_lib.bl.command_rewritter import CommandRewriter
from dt4acc_lib.model.utils.command import ReadCommand
from dt4acc.custom_epics.ioc.orbit_pva import OrbitTwinServer
from dt4acc.custom_epics.ioc.controller import dispatcher
from dt4acc.custom_epics.ioc.view import View
from dt4acc.custom_facility.bessyii.liasion_translator_setup import load_managers
from dt4acc.core.bl.turn_by_turn import RingTurnByTurn, ring_monitors
from dt4acc.custom_epics.ioc.turn_by_turn import TurnByTurnPVs, hook_track_updates
from dt4acc.custom_epics.ioc.pinhole_pvs import BeamEmittance, RingEmittancePVs, hook_emittance, initialize_pinhole_pvs
from dt4acc.custom_facility.bessyii.pinholes import PINHOLE_FAMILY, pinholes
from dt4acc_lib.pyat_simulator.simulator_backend import SimulatorBackend

logging.basicConfig(level=logging.WARNING)
logging.getLogger("dt4acc_lib").setLevel(level=logging.WARNING)
logging.getLogger("transitions").setLevel(level=logging.WARNING)
logging.getLogger("transitions.core").setLevel(level=logging.WARNING)
logging.getLogger("lat2db").setLevel(level=logging.WARNING)
logger = logging.getLogger("dt4acc-bessyii")

#: device database of the storage ring: magnets, their supplies
ACCELERATOR_SETUP = ("custom_epics", "data", "standard", "accelerator_setup.json")
#: the ring's BPMs: its monitors named so (the lattice has other monitors too)
BPM_PREFIX = "BPMZ"
async def main(slow_read_interval: Optional[float] = None):
    """Handle all startups

    * load liasion manager and translation service
      and build command rewriter from them
    * use a basic measurement execution engine should be
      (should be rather called "command execution engine).
      This currently uses an pyat based backend.

    * view is a key-value storage to access the proces variables
    * controller takes care to
        * build up all variables of the view (needed due to EPICS builder)
        * pass them to the view
        * handle delayed execution

    """
    lattice = provide_lattice()
    backend = provide_backend(lattice)
    # the closed orbit in two processes of its own, optics, emittance and
    # turn by turn in two others: this one only applies settings and serves the PVs
    # (dt4acc.core.bl.physics_workers)
    orbit_worker, workers = ring_workers(backend)
    _, lm, ts, _ = load_managers()

    command_rewriter = CommandRewriter(liaison_manager=lm, translation_service=ts)

    # Todo: review if a dedicated execution engine
    #       View gets an engine to execute
    #       each trigger calls to the engine. When something happens
    mexec = TranslatingCommandExecutionEngine(
        backend=backend,
        cmd_rewriter=command_rewriter,
        expected_view_for_output="device",
        num_readings=1,
    )

    prefix = os.environ.get("DT4ACC_PREFIX", getpass.getuser())
    if prefix:
        pva_prefix = prefix + ":"
    else:
        pva_prefix = ""
    orbit_server = OrbitTwinServer(
        pva_prefix + "ORBITCC:rdBpm",
        pva_prefix + "ORBITCC:rdModel",
    )

    orbit_server.start()
    bpms = ring_monitors(backend, BPM_PREFIX)
    # the twin's random numbers, made now: a bad DT4ACC_SEED stops the twin here
    random_numbers.generator()
    # noise on the BPMs' readings: off at start (noise:bpm:...)
    noise = BpmNoise()
    view = View(orbit_server=orbit_server, bpms=bpms, bpm_noise=noise.sa)
    view.defer_element_view_refresh_to_twiss()

    if slow_read_interval is None:
        slow_read_interval = float(os.environ.get("DT4ACC_SLOW_READ_INTERVAL", "0.5"))
    if slow_read_interval <= 0:
        raise ValueError("DT4ACC_SLOW_READ_INTERVAL must be positive")
    controller = Controller(
        name="epics-delegate-ctrller",
        mexec=mexec,
        view=view,
        default_delayed_reads=[],
        read_groups=[
            # two at a time: a setting's orbit starts while the last one is calculated
            ReadGroup("orbit", [ReadCommand("track", "pos")], max_concurrent=2),
            ReadGroup(
                "optics",
                [ReadCommand("twiss", "parameters")],
                min_interval=slow_read_interval,
            ),
        ],
    )
    controller.start()
    if prefix:
        builder.SetDeviceName(prefix)

    view.update_process_variables(
        await initialise_pvs(builder=builder, controller=controller, bpms=bpms)
    )
    view.update_process_variables(
        initialise_lattice_pvs(builder, backend=backend, lattice=lattice, liaison_manager=lm,
                               controller=controller, view=view, bpms=bpms)
    )
    # turn by turn data at the BPMs, recomputed after each fast orbit update
    tbt = initialise_turn_by_turn_pvs(
        builder,
        backend,
        bpms,
        noise=noise.tbt,
        min_update_interval=slow_read_interval,
        loop=get_shared_event_loop(),
        executor=workers,
    )
    hook_track_updates(view, tbt)
    initialize_bpm_noise_pvs(noise, builder=builder, on_change={"sa": view.republish_monitors, "tbt": tbt.trigger})
    # pinhole cameras: refresh optics and emittance with the slow read schedule
    initialise_pinhole_pvs(
        builder,
        view,
        backend,
        min_update_interval=slow_read_interval,
        loop=get_shared_event_loop(),
        executor=workers,
    )
    # Extra reads at startup
    await read_and_dispatch(
        controller=controller,
        view=view,
        rcmds=[ReadCommand("survey", "s")] + list(controller.default_delayed_reads),
    )
    builder.LoadDatabase()
    # set up: no garbage collection pauses of the orbit for these objects
    # (before the PVs are served: the collection here takes a moment)
    freeze_startup_objects()
    softioc.iocInit(dispatcher)
    try:
        softioc.interactive_ioc(globals())
    finally:
        for pool in (orbit_worker, workers):
            pool.shutdown(wait=True, cancel_futures=True)


async def initialise_pvs(
    builder, controller: ControllerInterface, bpms: Sequence[str]
) -> Dict[ReadCommand, Any]:
    """PVs of the storage ring

    Supplies (``<supply>:set``, ``<supply>:rdbk``) and the magnets they drive
    (``<magnet>:Cm:set``, ``Cm:rdbk``, ``im:I``, ``x:set``, ``y:set``) from the
    device database, master clock and cavities, the ``bpms``' slow
    acquisition (``<bpm>:signal:sa:X`` / ``Y``), then the model PVs. The PV
    names are the twin's interface (``pv_list.md``,
    ``tests/bessyii/test_ring_pvs.py``).
    """
    # the supplies' and magnets' PVs are made from the device database
    configure_data_file(resources.files("dt4acc").joinpath(*ACCELERATOR_SETUP))
    return {
        **await initialize_master_clock_pvs(builder, controller=controller),
        **await initialize_cavity_pvs(builder, controller=controller),
        **await initialize_power_converter_pvs(builder, controller=controller),
        **initialize_bpm_pvs(bpms, builder=builder),
        **initialize_machine_info_pvs(builder, n_ref_buckets=400),
        **initialize_survey_info_pvs(builder),
        **initialize_orbit_object_pvs(builder),
        **initialize_orbit_pvs(builder, include_update_count=True),
        **initialize_twiss_pvs(builder),
        **initialize_tune_pvs(builder),
        **initialize_other_pvs(builder),
        **initialize_calculation_state_pvs(builder, controller),
    }


def initialise_lattice_pvs(builder, *, backend, lattice, liaison_manager, controller, view, bpms):
    """``simulator_ring:lattice`` (``:message``): a lattice with small
    differences (e.g. the wavelength shifters inserted), loaded at run time
    from :func:`lattice_directory` (#81); after a load the settings' and the
    model's PVs follow the new lattice"""
    return initialize_lattice_pvs(builder, LatticeSwitch(
        backend=backend,
        lattice_dir=lattice_directory(),
        load_file=bessyii_pyat_lattice,
        start_lattice=lattice,
        check=replacement_check(lattice, required_elements(liaison_manager, lattice, bpms)),
        after_load=after_load_refresh(
            controller, view, [ReadCommand("survey", "s")] + list(controller.default_delayed_reads)
        ),
    ))


def lattice_directory() -> Path:
    """Where ``simulator_ring:lattice`` loads lattices from: ``DT4ACC_LATTICE_DIR``,
    else the directory of the bundled lattice"""
    configured = os.environ.get("DT4ACC_LATTICE_DIR")
    if configured:
        return Path(configured)
    return Path(str(resources.files("dt4acc").joinpath(LATTICE_FILE))).parent


def initialise_turn_by_turn_pvs(
    builder,
    backend: SimulatorBackend,
    bpms: Sequence[str],
    noise: Optional[GaussianAdditiveNoise] = None,
    min_update_interval: float = 0.5,
    loop=None,
    executor: Optional[Executor] = None,
) -> TurnByTurnPVs:
    """Turn by turn PVs of the ring alone (``TBT:...``, ``<bpm>:signal:tbt:X`` / ``Y``),
    :mod:`dt4acc.core.bl.turn_by_turn`; tracked in ``executor``'s process
    (:func:`~dt4acc.core.bl.physics_workers.physics_workers`), else in a thread

    Not part of :func:`initialise_pvs`: the injection twin uses those and
    serves the BPMs' turn by turn data of its own hand over.
    """
    return TurnByTurnPVs(
        RingTurnByTurn(backend, bpms),
        builder=builder,
        noise=noise,
        min_update_interval=min_update_interval,
        loop=loop or get_shared_event_loop(),
        executor=executor,
    )


def initialise_pinhole_pvs(
    builder,
    view,
    backend: SimulatorBackend,
    min_update_interval: float = 0.5,
    loop=None,
    executor: Optional[Executor] = None,
) -> RingEmittancePVs:
    """The pinhole cameras (``PINH...``: the yellow pages' family
    ``pinhole_cameras``), views of their elements handed to ``view``, and the
    stored beam's emittance (``beam:emittance:x`` / ``y``), calculated from
    ``backend``'s lattice after each slow optics refresh (in ``executor``'s
    process if given); also served by the injection twin"""
    yellow_pages = load_managers()[0]
    emittance = RingEmittancePVs(
        backend.snapshot,
        BeamEmittance(),
        builder=builder,
        min_update_interval=min_update_interval,
        loop=loop or get_shared_event_loop(),
        executor=executor,
    )
    cameras = pinholes(yellow_pages.get(PINHOLE_FAMILY))
    view.add_element_views(initialize_pinhole_pvs(cameras, emittance.emittance, builder=builder))
    hook_emittance(view, emittance)
    return emittance


def run():
    """console script: the twin runs until its IOC shell ends"""
    parser = argparse.ArgumentParser(description="Run the BESSY II storage-ring twin")
    parser.add_argument(
        "--slow-read-interval",
        type=float,
        default=None,
        help="minimum seconds between optics, emittance, and TBT refreshes (default: 0.5)",
    )
    args = parser.parse_args()
    asyncio.run(main(slow_read_interval=args.slow_read_interval))


if __name__ == "__main__":
    run()
