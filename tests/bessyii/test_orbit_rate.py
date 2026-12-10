"""Measure the BESSY II fast orbit path under 10 Hz steerer writes.

Run with ``DT4ACC_RUN_ORBIT_RATE=1 pytest -q -s tests/bessyii/test_orbit_rate.py``.
The host-dependent test exercises the translated set, controller queue, PyAT
orbit read, BPM dispatch, and the turn-by-turn hook used by the running IOC.
Turn-by-turn work is coalesced until the settings are quiet.
"""
import asyncio
import math
import os
import time

import pytest
# Load EPICS record types before importing modules that use them.
from softioc import builder as _softioc_builder  # noqa: F401

from dt4acc.core.bl.controller import Controller
from dt4acc.core.bl.translating_command_execution_engine import TranslatingCommandExecutionEngine
from dt4acc.custom_epics.ioc.turn_by_turn import hook_track_updates
from dt4acc.custom_epics.ioc.view import View
from dt4acc.custom_facility.bessyii.liasion_translator_setup import load_managers
from dt4acc.custom_facility.bessyii.provide_lattice import provide_backend_encapsulating_lattice
from dt4acc.custom_facility.bessyii.run_bessyii_twin import (
    BPM_PREFIX,
    command_affects_optics,
    initialise_pinhole_pvs,
    initialise_pvs,
    initialise_turn_by_turn_pvs,
)
from dt4acc.core.bl.turn_by_turn import ring_monitors
from dt4acc_lib.bl.command_rewritter import CommandRewriter
from dt4acc_lib.model.utils.command import Command, ReadCommand

from tests.recording_builder import RecordingBuilder

TRACK = ReadCommand("track", "pos")
STEERER_SUPPLY = "HS4P1D1R"
BPM_X = "TEST:BPMZ1D1R:signal:sa:X"


class OrbitTimingView(View):
    def __init__(self):
        super().__init__()
        self.updated = None
        self.update_times = []

    def update_track(self, var, pkg):
        try:
            super().update_track(var, pkg)
        finally:
            if self.updated is not None:
                self.update_times.append(time.monotonic())
                self.updated.set()


@pytest.mark.skipif(
    os.environ.get("DT4ACC_RUN_ORBIT_RATE") != "1",
    reason="set DT4ACC_RUN_ORBIT_RATE=1 to run the host-dependent 10 Hz measurement",
)
def test_10hz_settings_reach_the_bpm_view_within_100ms():
    backend = provide_backend_encapsulating_lattice()
    _, liaison_manager, translation_service, _ = load_managers()
    view = OrbitTimingView()
    mexec = TranslatingCommandExecutionEngine(
        backend=backend,
        cmd_rewriter=CommandRewriter(
            liaison_manager=liaison_manager,
            translation_service=translation_service,
        ),
        expected_view_for_output="device",
        num_readings=1,
    )
    controller = Controller(
        name="orbit-rate-check",
        mexec=mexec,
        view=view,
        default_delayed_reads=[],
        fast_delayed_reads=[TRACK],
        slow_delayed_reads=[ReadCommand("twiss", "parameters")],
        slow_read_interval=0.5,
        slow_read_filter=command_affects_optics,
    )
    builder = RecordingBuilder()
    builder.SetDeviceName("TEST")
    bpms = ring_monitors(backend, BPM_PREFIX)

    async def measure():
        view.update_process_variables(
            await initialise_pvs(builder=builder, controller=controller, bpms=bpms)
        )
        # Set up emittance PVs so the orbit view follows the normal IOC path.
        initialise_pinhole_pvs(builder, view, backend)
        tbt = initialise_turn_by_turn_pvs(
            builder, backend, bpms, min_update_interval=0.5
        )
        hook_track_updates(view, tbt)
        view.updated = asyncio.Event()
        controller.start_obsolete()
        try:
            current_result = await mexec.trigger_read(
                [ReadCommand(STEERER_SUPPLY, "set_current")]
            )
            current = float(current_result.all_readings()[0].payload)

            # Warm the orbit path before timing the scan.
            await backend.read("track", "pos")
            view.update_times.clear()
            scan_start = time.monotonic()
            for index in range(10):
                target_time = scan_start + index * 0.1
                await asyncio.sleep(max(0.0, target_time - time.monotonic()))
                await controller.update(
                    cmd=Command(STEERER_SUPPLY, "set_current", current + (index + 1) * 1e-6, None),
                    reads=[],
                )
            # Let the final queued orbit reach the BPM view.
            deadline = asyncio.get_running_loop().time() + 1.0
            while len(view.update_times) < 10:
                remaining = deadline - asyncio.get_running_loop().time()
                assert remaining > 0, f"only {len(view.update_times)} orbit updates reached the BPM view"
                view.updated.clear()
                try:
                    await asyncio.wait_for(view.updated.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    raise AssertionError(
                        f"only {len(view.update_times)} orbit updates reached the BPM view"
                    ) from None
            assert math.isfinite(builder.records[BPM_X].get())
            measured_rate = 9 / (view.update_times[9] - view.update_times[0])
            assert len(view.update_times) >= 10, (
                f"only {len(view.update_times)} orbit updates for 10 writes at 10 Hz"
            )
            assert measured_rate >= 10.0, f"orbit update rate: {measured_rate:.2f} Hz"

            # A single setting also has to reach the BPM within 100 ms.
            before = len(view.update_times)
            view.updated.clear()
            started = time.monotonic()
            await controller.update(
                cmd=Command(STEERER_SUPPLY, "set_current", current + 11e-6, None),
                reads=[],
            )
            await asyncio.wait_for(view.updated.wait(), timeout=0.1)
            latency = view.update_times[before] - started
            assert latency <= 0.1, f"single orbit update latency: {latency:.3f}s"
        finally:
            controller.pending_task.cancel()
            if controller._slow_task is not None:
                controller._slow_task.cancel()
            await asyncio.gather(controller.pending_task, return_exceptions=True)
            if controller._slow_task is not None:
                await asyncio.gather(controller._slow_task, return_exceptions=True)
            tbt_deadline = asyncio.get_running_loop().time() + 2.0
            while tbt._running:
                assert asyncio.get_running_loop().time() < tbt_deadline, "turn-by-turn task did not finish"
                await asyncio.sleep(0.01)

    asyncio.run(measure())


def test_slow_optics_reads_follow_optics_affecting_settings():
    assert not command_affects_optics(
        Command(STEERER_SUPPLY, "set_current", 1.0, None)
    )
    assert command_affects_optics(
        Command("Q1PDR", "set_current", 1.0, None)
    )
    assert command_affects_optics(
        Command("master_clock", "reference_frequency", 500e6, None)
    )
