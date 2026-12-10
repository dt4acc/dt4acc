"""``TUNEZR:count`` goes up once per optics/tune refresh.

In twins with separate read schedules, the orbit can reflect newer settings
than the tune count and optics.
"""
import asyncio
import math
import time
from types import SimpleNamespace

import pytest
# loads the EPICS record types, before any module that imports softioc's records
from softioc import builder as _softioc_builder  # noqa: F401

from dt4acc.core.bl.controller import Controller
from dt4acc.custom_epics.ioc.view import View
from dt4acc_lib.interfaces.backend.calculation_states import CalculationStates
from dt4acc_lib.model.output.result import SingleReading, TranslatedReading
from dt4acc_lib.model.utils.command import Command, ReadCommand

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


def test_split_reads_require_default_list_to_be_empty():
    with pytest.raises(ValueError, match="only when the controller does not split"):
        Controller(
            name="test",
            mexec=Engine(),
            view=RecordingView(),
            default_delayed_reads=[TRACK],
            fast_delayed_reads=[],
            slow_delayed_reads=[TWISS],
        )

    controller = Controller(
        name="test",
        mexec=Engine(),
        view=RecordingView(),
        default_delayed_reads=[],
        fast_delayed_reads=[],
        slow_delayed_reads=[TWISS],
    )
    assert controller.fast_delayed_reads == []
    assert controller.slow_delayed_reads == [TWISS]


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


def test_slow_reads_are_filtered_by_setting():
    controller = Controller(
        name="test",
        mexec=Engine(),
        view=RecordingView(),
        default_delayed_reads=[],
        fast_delayed_reads=[TRACK],
        slow_delayed_reads=[TWISS],
        slow_read_filter=lambda cmd: cmd.id == "quadrupole",
    )

    async def update(command):
        controller.cmd_queue = asyncio.Queue()
        controller.slow_cmd_queue = asyncio.Queue()
        await controller.update(cmd=command, reads=[])
        return controller.cmd_queue.qsize(), controller.slow_cmd_queue.qsize()

    steerer = Command("steerer", "set_current", 1.0, None)
    quadrupole = Command("quadrupole", "set_current", 1.0, None)
    assert asyncio.run(update(steerer)) == (1, 0)
    assert asyncio.run(update(quadrupole)) == (1, 1)


@pytest.mark.parametrize("queued", [[TRACK, TWISS], [TRACK, TWISS, TRACK, TWISS, TRACK]])
def test_delayed_reads_dispatched_in_their_order(queued):
    """the orbit is out before the optics (and their tune count)"""
    view = RecordingView()
    controller = Controller(name="test", mexec=Engine(), view=view, default_delayed_reads=[])

    async def step():
        controller.cmd_queue = asyncio.Queue()
        for r in queued:
            controller.cmd_queue.put_nowait(r)
        await controller._queue_step()

    asyncio.run(step())
    assert view.order == [TRACK, TWISS]


def test_due_slow_reads_run_during_a_fast_queue_burst():
    view = RecordingView()
    controller = Controller(
        name="test",
        mexec=Engine(),
        view=view,
        default_delayed_reads=[],
        fast_delayed_reads=[TRACK],
        slow_delayed_reads=[TWISS],
    )

    async def step():
        controller.cmd_queue = asyncio.Queue()
        controller.slow_cmd_queue = asyncio.Queue()
        for _ in range(100):
            controller.cmd_queue.put_nowait(TRACK)
        controller.slow_cmd_queue.put_nowait(TWISS)
        controller._next_slow_read = time.monotonic() - 1
        await controller._queue_step()
        assert controller._slow_task is not None
        await controller._slow_task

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
    controller = Controller(name="test", mexec=engine, view=RecordingView(), default_delayed_reads=[])

    async def run_reads():
        await asyncio.gather(
            controller._execute_reads((TRACK,)),
            controller._execute_reads((TWISS,)),
        )

    asyncio.run(run_reads())
    assert engine.acknowledgements == 1
    assert engine.state == CalculationStates.acknowledged
