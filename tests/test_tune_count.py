"""``TUNEZR:count`` goes up once per optics/tune refresh.

In twins with separate read schedules, the orbit can reflect newer settings
than the tune count and optics.
"""
import asyncio
import math
from types import SimpleNamespace

import pytest
# loads the EPICS record types, before any module that imports softioc's records
from softioc import builder as _softioc_builder  # noqa: F401

from dt4acc.core.bl.controller import Controller, ReadGroup
from dt4acc.custom_epics.ioc.view import View
from dt4acc_lib.interfaces.backend.calculation_states import CalculationStates
from dt4acc_lib.model.output.result import SingleReading, TranslatedReading
from dt4acc_lib.model.utils.command import ReadCommand

COUNT = ReadCommand("tune", "count")
TWISS = ReadCommand("twiss", "parameters")
TRACK = ReadCommand("track", "pos")


class Record:
    def __init__(self, value=None):
        self.value = value

    def set(self, value, *args, **kwargs):
        self.value = value

    def get(self):
        return self.value


def reading(rcmd, payload):
    return TranslatedReading(rcmd, [SingleReading(cmd=rcmd, name="test", payload=payload)])


def twiss(nu_x, nu_y):
    last = SimpleNamespace(x=SimpleNamespace(nu=nu_x), y=SimpleNamespace(nu=nu_y))
    return reading(TWISS, SimpleNamespace(twiss=[last]))


@pytest.fixture
def view():
    view = View()
    records = {ReadCommand("tune", p): Record(0.0) for p in ("flq_x", "flq_y", "x", "y")}
    records[COUNT] = Record(0)
    records[ReadCommand("master_clock", "freq")] = Record(500e6)
    records[ReadCommand("ring", "n_rf_buckets")] = Record(400)
    view.update_process_variables(records)
    return view, records


def test_count_up_once_per_computation(view):
    view, records = view
    view.update_tune(TWISS, twiss(2 * math.pi * 6.75, 2 * math.pi * 2.8))
    assert records[COUNT].get() == 1
    assert records[ReadCommand("tune", "flq_x")].get() == pytest.approx(6.75)
    view.update_tune(TWISS, twiss(2 * math.pi * 6.76, 2 * math.pi * 2.8))
    assert records[COUNT].get() == 2


def test_count_up_also_without_tunes(view):
    """no closed orbit: tunes NaN, but the computation is done"""
    view, records = view
    view.update_tune(TWISS, reading(TWISS, None))
    assert math.isnan(records[ReadCommand("tune", "flq_x")].get())
    assert records[COUNT].get() == 1


def test_no_count_record_no_error():
    view = View()
    view.update_process_variables({ReadCommand("tune", p): Record(0.0) for p in ("flq_x", "flq_y", "x", "y")})
    view.update_tune(TWISS, reading(TWISS, None))


def test_read_groups_cannot_be_combined_with_legacy_reads():
    with pytest.raises(ValueError, match="either read_groups"):
        Controller(
            name="test",
            mexec=Engine(),
            view=RecordingView(),
            default_delayed_reads=[TRACK],
            read_groups=[ReadGroup("orbit", [TRACK])],
        )

    controller = Controller(
        name="test",
        mexec=Engine(),
        view=RecordingView(),
        default_delayed_reads=[],
        read_groups=[ReadGroup("optics", [TWISS], min_interval=0.5)],
    )
    assert controller.default_delayed_reads == [TWISS]


class RecordingView:
    def __init__(self):
        self.order = []

    async def dispatch(self, rcmd, result):
        self.order.append(rcmd)

    async def push_invalid(self):
        pass


class Engine:
    def get_state(self):
        return CalculationStates.finished

    async def trigger_read(self, rcmds):
        return SimpleNamespace(data=[reading(r, None) for r in rcmds])

    async def set(self, commands):
        pass


def test_read_group_filter_defaults_to_all_settings():
    controller = Controller(
        name="test",
        mexec=Engine(),
        view=RecordingView(),
        default_delayed_reads=[],
        read_groups=[ReadGroup("optics", [TWISS])],
    )
    assert controller.read_groups[0].affected_by is None


@pytest.mark.parametrize("queued", [[TRACK, TWISS], [TRACK, TWISS, TRACK, TWISS, TRACK]])
def test_default_read_group_preserves_read_order(queued):
    """the orbit is out before the optics (and their tune count)"""
    view = RecordingView()
    controller = Controller(name="test", mexec=Engine(), view=view, default_delayed_reads=queued)

    async def step():
        controller.start_obsolete()
        await controller.reread_default_readings()
        deadline = asyncio.get_running_loop().time() + 1
        while len(view.order) < len(set(queued)):
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.001)
        controller.pending_task.cancel()
        await asyncio.gather(controller.pending_task, return_exceptions=True)

    asyncio.run(step())
    assert view.order == list(dict.fromkeys(queued))


def test_slow_group_runs_while_fast_group_is_busy():
    view = RecordingView()

    class SlowOrbitEngine(Engine):
        async def trigger_read(self, rcmds):
            if TRACK in rcmds:
                await asyncio.sleep(0.1)
            return await super().trigger_read(rcmds)

    controller = Controller(
        name="test",
        mexec=SlowOrbitEngine(),
        view=view,
        default_delayed_reads=[],
        read_groups=[ReadGroup("orbit", [TRACK]), ReadGroup("optics", [TWISS])],
    )

    async def step():
        controller.start_obsolete()
        await controller.reread_default_readings()
        deadline = asyncio.get_running_loop().time() + 1
        while set(view.order) != {TRACK, TWISS}:
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.001)
        controller.pending_task.cancel()
        await asyncio.gather(controller.pending_task, return_exceptions=True)

    asyncio.run(step())
    assert set(view.order) == {TRACK, TWISS}


def test_concurrent_error_reads_acknowledge_only_once():
    class ErrorEngine(Engine):
        def __init__(self):
            self.state = CalculationStates.error
            self.acknowledgements = 0

        def get_state(self):
            return self.state

        async def trigger_read(self, rcmds):
            await asyncio.sleep(0)
            return await super().trigger_read(rcmds)

        async def acknowledge(self):
            await asyncio.sleep(0)
            if self.state != CalculationStates.error:
                raise RuntimeError("backend is no longer in error state")
            self.acknowledgements += 1
            self.state = CalculationStates.acknowledged

    engine = ErrorEngine()
    controller = Controller(name="test", mexec=engine, view=RecordingView(), default_delayed_reads=[TRACK, TWISS])

    async def run_reads():
        await asyncio.gather(
            controller._execute_reads((TRACK,)),
            controller._execute_reads((TWISS,)),
        )

    asyncio.run(run_reads())
    assert engine.acknowledgements == 1
    assert engine.state == CalculationStates.acknowledged


def test_concurrent_reads_start_at_once_and_only_newer_results_are_published():
    """max_concurrent=2: the read of a second setting starts while the first
    is still running; the first finishes later and is dropped"""
    durations = iter([0.3, 0.05, 0.05])
    started, payloads = [], []

    class Engine2(Engine):
        async def trigger_read(self, rcmds):
            number = len(started)
            started.append(asyncio.get_running_loop().time())
            await asyncio.sleep(next(durations))
            return SimpleNamespace(data=[reading(r, number) for r in rcmds])

    class View2(RecordingView):
        async def dispatch(self, rcmd, result):
            payloads.append(result.readings[0].payload)

    controller = Controller(name="test", mexec=Engine2(), view=View2(),
                            read_groups=[ReadGroup("orbit", [TRACK], max_concurrent=2)])

    async def step():
        controller.start_obsolete()
        await asyncio.sleep(0)
        controller._mark_group_dirty("orbit")
        await asyncio.sleep(0.02)
        controller._mark_group_dirty("orbit")
        await asyncio.sleep(0.5)
        controller.pending_task.cancel()
        await asyncio.gather(controller.pending_task, return_exceptions=True)

    asyncio.run(step())
    assert len(started) == 2 and started[1] - started[0] < 0.1, "the second read waited for the first"
    assert payloads == [1], "the first, older result must not overwrite the newer one"


def test_max_concurrent_must_be_positive():
    with pytest.raises(ValueError):
        ReadGroup("orbit", [TRACK], max_concurrent=0)
