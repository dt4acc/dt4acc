"""Measure the BESSY II fast orbit path under 10 Hz steerer writes.

Run with ``DT4ACC_RUN_ORBIT_RATE=1 pytest -q -s tests/bessyii/test_orbit_rate.py``.
The host-dependent test exercises the translated set, controller queue, PyAT
orbit read, BPM dispatch, and the turn-by-turn hook used by the running IOC.
The closed orbit runs in a process of its own, optics, emittance and
turn-by-turn in worker processes, as in the twin
(:func:`dt4acc.core.bl.physics_workers.physics_workers`), throttled to 0.5 s.
"""
import asyncio
import math
import os
import time

import pytest
# Load EPICS record types before importing modules that use them.
from softioc import builder as _softioc_builder  # noqa: F401

from dt4acc.core.bl.controller import Controller, ReadGroup, read_and_dispatch
from dt4acc.core.bl.physics_workers import freeze_startup_objects, ring_workers
from dt4acc.core.bl.translating_command_execution_engine import TranslatingCommandExecutionEngine
from dt4acc.custom_epics.ioc.turn_by_turn import hook_track_updates
from dt4acc.custom_epics.ioc.view import View
from dt4acc.custom_facility.bessyii.liasion_translator_setup import load_managers
from dt4acc.custom_facility.bessyii.provide_lattice import provide_backend_encapsulating_lattice
from dt4acc.custom_facility.bessyii.run_bessyii_twin import (
    BPM_PREFIX,
    initialise_pinhole_pvs,
    initialise_pvs,
    initialise_turn_by_turn_pvs,
)
from dt4acc.core.bl.turn_by_turn import ring_monitors
from dt4acc_lib.bl.command_rewritter import CommandRewriter
from dt4acc_lib.model.utils.command import Command, ReadCommand

from tests.recording_builder import RecordingBuilder

TRACK = ReadCommand("track", "pos")
#: 5 s of writes at 10 Hz: slow reads (0.5 s) refresh several times during it
N_WRITES = 50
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
    orbit_worker, workers = ring_workers(backend)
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
        read_groups=[
            ReadGroup("orbit", [TRACK], max_concurrent=2),
            ReadGroup("optics", [ReadCommand("twiss", "parameters")], min_interval=0.5),
        ],
    )
    builder = RecordingBuilder()
    builder.SetDeviceName("TEST")
    bpms = ring_monitors(backend, BPM_PREFIX)

    async def measure():
        view.update_process_variables(
            await initialise_pvs(builder=builder, controller=controller, bpms=bpms)
        )
        # Set up emittance PVs so the orbit view follows the normal IOC path.
        initialise_pinhole_pvs(builder, view, backend, executor=workers)
        tbt = initialise_turn_by_turn_pvs(
            builder, backend, bpms, min_update_interval=0.5, executor=workers
        )
        hook_track_updates(view, tbt)
        view.updated = asyncio.Event()
        controller.start_obsolete()
        try:
            current_result = await mexec.trigger_read(
                [ReadCommand(STEERER_SUPPLY, "set_current")]
            )
            current = float(current_result.all_readings()[0].payload)

            # Run the same initial read path as the IOC before timing writes.
            await read_and_dispatch(controller, view, [TRACK, ReadCommand("twiss", "parameters")])
            tbt_deadline = asyncio.get_running_loop().time() + 5.0
            while tbt.count < 1:
                assert asyncio.get_running_loop().time() < tbt_deadline
                await asyncio.sleep(0.01)
            controller.mark_group_refreshed("orbit")
            controller.mark_group_refreshed("optics")
            tbt_publish_times = []
            publish_tbt = tbt.calculation.publish
            publish_durations = []
            publish_result = tbt.publish

            def timed_tbt_publish(result):
                started = time.monotonic()
                publish_result(result)
                publish_durations.append(time.monotonic() - started)

            tbt.publish = timed_tbt_publish

            def record_tbt_publish(result):
                tbt_publish_times.append(time.monotonic())
                publish_tbt(result)

            tbt.calculation.publish = record_tbt_publish
            view.update_times.clear()
            freeze_startup_objects()  # as the twin, once set up
            scan_start = time.monotonic()
            write_times = []
            for index in range(N_WRITES):
                target_time = scan_start + index * 0.1
                await asyncio.sleep(max(0.0, target_time - time.monotonic()))
                await controller.update(
                    cmd=Command(STEERER_SUPPLY, "set_current", current + (index + 1) * 1e-6, None),
                    reads=[],
                )
                write_times.append(time.monotonic())
            scan_end = time.monotonic()
            # Let the final queued orbit reach the BPM view.
            deadline = asyncio.get_running_loop().time() + 1.0
            while len(view.update_times) < N_WRITES or len(tbt_publish_times) < 2:
                remaining = deadline - asyncio.get_running_loop().time()
                assert remaining > 0, (
                    f"only {len(view.update_times)} orbit updates reached the BPM view; "
                    f"TBT publishes={len(tbt_publish_times)}; "
                    f"TBT publish durations={[round(t, 3) for t in publish_durations]}; "
                    f"write_times={[round(t - scan_start, 3) for t in write_times]}; "
                    f"orbit_times={[round(t - scan_start, 3) for t in view.update_times]}"
                )
                view.updated.clear()
                try:
                    await asyncio.wait_for(view.updated.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    raise AssertionError(
                        f"only {len(view.update_times)} orbit updates reached the BPM view; "
                        f"TBT publishes={len(tbt_publish_times)}; "
                        f"TBT publish durations={[round(t, 3) for t in publish_durations]}; "
                        f"write_times={[round(t - scan_start, 3) for t in write_times]}; "
                        f"orbit_times={[round(t - scan_start, 3) for t in view.update_times]}"
                    ) from None
            assert math.isfinite(builder.records[BPM_X].get())
            assert view.process_variables[ReadCommand("beam", "orbit_count")].get() >= N_WRITES
            assert tbt_publish_times[1] <= scan_end, "turn-by-turn did not refresh during the 10 Hz scan"
            assert len(view.update_times) == N_WRITES, (
                f"{len(view.update_times)} orbit updates for {N_WRITES} writes at 10 Hz"
            )
            # one orbit per write, each within 100 ms of its write
            latencies = [done - written for done, written in zip(view.update_times, write_times)]
            assert all(0 <= t <= 0.1 for t in latencies), (
                f"orbit latencies per write: {[round(t, 3) for t in latencies]}"
            )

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
            await asyncio.gather(controller.pending_task, return_exceptions=True)
            tbt_deadline = asyncio.get_running_loop().time() + 2.0
            while tbt._running:
                assert asyncio.get_running_loop().time() < tbt_deadline, "turn-by-turn task did not finish"
                await asyncio.sleep(0.01)

    try:
        asyncio.run(measure())
    finally:
        for pool in (orbit_worker, workers):
            pool.shutdown(wait=True, cancel_futures=True)
