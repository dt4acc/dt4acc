import asyncio
import itertools
import time
import traceback
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from dt4acc.core.interfaces.controller_interface import ControllerInterface
from dt4acc.core.interfaces.view_interface import ViewInterface
from dt4acc.core.utils.logger import get_logger
from dt4acc_lib.interfaces.backend.calculation_states import CalculationStates
from dt4acc_lib.interfaces.utils.command_execution_engine import CommandExecutionEngine
from dt4acc_lib.model.output.result import ReadTogetherAndTranslated
from dt4acc_lib.model.utils.command import Command, ReadCommand

logger = get_logger()


@dataclass(frozen=True)
class ReadGroup:
    """Delayed reads that share a refresh cadence and setting filter."""

    name: str
    reads: Sequence[ReadCommand]
    min_interval: float = 0.0
    affected_by: Optional[Callable[[Command], bool]] = None

    def __post_init__(self):
        if self.min_interval < 0:
            raise ValueError("read group min_interval must be non-negative")
        object.__setattr__(self, "reads", tuple(dict.fromkeys(self.reads)))


class Controller(ControllerInterface):
    def __init__(
        self,
        name: str,
        mexec: CommandExecutionEngine,
        view: ViewInterface,
        default_delayed_reads: Sequence[ReadCommand],
        fast_delayed_reads: Optional[Sequence[ReadCommand]] = None,
        slow_delayed_reads: Sequence[ReadCommand] = (),
        slow_read_interval: float = 1.0,
        slow_read_filter: Optional[Callable[[Command], bool]] = None,
        read_groups: Optional[Sequence[ReadGroup]] = None,
    ):
        split_reads = fast_delayed_reads is not None or bool(slow_delayed_reads)
        if read_groups is not None and (default_delayed_reads or split_reads):
            raise ValueError("pass either read_groups or delayed-read constructor arguments")
        if split_reads and default_delayed_reads:
            raise ValueError(
                "pass default_delayed_reads only when the controller does not split reads"
            )
        if split_reads and slow_delayed_reads and slow_read_interval <= 0:
            raise ValueError("slow_read_interval must be positive")
        self.name = name
        self.mexec = mexec
        self.view = view
        if read_groups is not None:
            self.read_groups = tuple(read_groups)
        elif split_reads:
            self.read_groups = (
                ReadGroup("fast", tuple(fast_delayed_reads or ())),
                ReadGroup(
                    "slow",
                    tuple(slow_delayed_reads),
                    slow_read_interval,
                    slow_read_filter,
                ),
            )
        else:
            self.read_groups = (ReadGroup("default", tuple(default_delayed_reads)),)
        names = [group.name for group in self.read_groups]
        if len(set(names)) != len(names):
            raise ValueError("read group names must be unique")
        self.default_delayed_reads = list(dict.fromkeys(
            read for group in self.read_groups for read in group.reads
        ))
        self._group_events = None
        self._group_tasks = []
        self._group_last_started = {}
        self._loop = None
        self._error_state_lock = asyncio.Lock()
        self.pending_task = None
        self.task_counter = itertools.count()

    def __repr__(self):
        return (
            f"{self.__class__.__name__}("
            f"name={self.name},"
            f" mexec={self.mexec},"
            f" view={self.view}"
            f" default_delayed_reads={self.default_delayed_reads}"
            ")"
        )

    def start_obsolete(self):
        """
        Todo:
            rework to be compatible to tango requirements

        """
        assert self.pending_task is None
        self._group_events = {group.name: asyncio.Event() for group in self.read_groups}
        task_count = next(self.task_counter)
        self.pending_task = asyncio.create_task(
            self._run_read_groups(),
            name=f"controller-delayed-execution-task-{task_count}",
        )

    def get_backend_state(self):
        return self.mexec.get_state()

    def get_default_delayed_reads(self) -> Sequence[ReadCommand]:
        return self.default_delayed_reads

    def start(self) -> None:
        """Start the delayed execution loop on the shared event loop."""
        assert (
            self.pending_task is None
        ), f"{self.__class__.__name__}.start() called twice"
        # Todo: should one assign some value to pending task (like true ?)
        #       just to minimise the time for race conditions

        from dt4acc.core.bl.shared_event_loop import get_shared_event_loop

        shared_loop = get_shared_event_loop()

        # Always use the shared loop — it's the one we control and is
        # guaranteed to be running. Tango's own loop is not reliable here.
        async def _prepare():
            self._loop = shared_loop
            self._group_events = {group.name: asyncio.Event() for group in self.read_groups}

        asyncio.run_coroutine_threadsafe(_prepare(), shared_loop).result(timeout=5)
        fut = asyncio.run_coroutine_threadsafe(self._run_read_groups(), shared_loop)
        # Todo: should this not assign to pending_task?
        #       compare to check at start
        self.pending_task = fut
        logger.info("%s delayed execution task started on shared loop", self.name)

    async def update(
        self,
        *,
        cmd: Command,
        reads: Sequence[ReadCommand],
        delayed_reads: Sequence[ReadCommand] = (),
    ) -> None:
        """
        Apply a command to the backend, push immediate reads to the view,
        then queue delayed reads (twiss, orbit, tune).

        Called from Tango device write handlers via _async().
        """
        # 1. Mutate the backend lattice
        await self.mexec.set([cmd])

        # 2. Immediate reads — e.g. readback current after setting a magnet
        if reads:
            read_result = await self.mexec.trigger_read(reads)
            for rcmd, translated in zip(reads, read_result.data):
                await self.view.dispatch(rcmd, translated)

        # 3. Mark matching read groups dirty. Each group coalesces updates
        # while it is calculating and applies its own minimum start interval.
        for group in self.read_groups:
            if group.affected_by is None or group.affected_by(cmd):
                self._mark_group_dirty(group.name)
        if delayed_reads:
            asyncio.create_task(self._execute_reads(tuple(dict.fromkeys(delayed_reads))))

    async def trigger_read(
        self, reads: Sequence[ReadCommand]
    ) -> ReadTogetherAndTranslated:
        """Direct read from the backend — used for initial value peek at startup."""
        return await self.mexec.trigger_read(reads)

    async def reread_default_readings(self) -> None:
        # Better fail if no default readings are available
        # most probably the whole system will not work as the
        # developer / user expects
        assert self.default_delayed_reads, "No delayed reads were provided"
        for group in self.read_groups:
            self._mark_group_dirty(group.name)

    async def _push_invalid(self) -> None:
        """
        Push NaN arrays to all virtual devices when backend calculation fails.
        This signals to clients that the data is invalid (beam lost).
        """
        try:
            await self.view.push_invalid()
        except Exception as exc:
            logger.error("%s: failed to push invalid state: %s", self.name, exc)

    def _mark_group_dirty(self, name: str) -> None:
        if self._group_events is None:
            logger.warning("%s: read groups are not running; update for %s dropped", self.name, name)
            return
        event = self._group_events[name]
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        if current_loop is self._loop:
            event.set()
        else:
            self._loop.call_soon_threadsafe(event.set)

    def mark_group_refreshed(self, name: str) -> None:
        """Record an initial read performed outside the delayed-read workers."""
        if name not in {group.name for group in self.read_groups}:
            raise KeyError(f"unknown read group {name!r}")
        self._group_last_started[name] = time.monotonic()

    async def _run_read_groups(self) -> None:
        self._loop = asyncio.get_running_loop()
        if self._group_events is None:
            self._group_events = {group.name: asyncio.Event() for group in self.read_groups}
        self._group_tasks = [
            asyncio.create_task(self._read_group_loop(group), name=f"{self.name}-{group.name}-reads")
            for group in self.read_groups
        ]
        try:
            await asyncio.gather(*self._group_tasks)
        finally:
            for task in self._group_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*self._group_tasks, return_exceptions=True)
            self._group_events = None

    async def _read_group_loop(self, group: ReadGroup) -> None:
        event = self._group_events[group.name]
        while True:
            await event.wait()
            last_started = self._group_last_started.get(group.name)
            if group.min_interval:
                if last_started is None:
                    last_started = time.monotonic()
                    self._group_last_started[group.name] = last_started
                wait = group.min_interval - (time.monotonic() - last_started)
                if wait > 0:
                    await asyncio.sleep(wait)
            # Events set during the wait are coalesced into this latest read.
            event.clear()
            self._group_last_started[group.name] = time.monotonic()
            try:
                await self._execute_reads(group.reads)
            except Exception as exc:
                logger.error("%s: read group %s failed: %s", self.name, group.name, exc)

    async def _execute_reads(self, t_rcmds):
        logger.debug("%s: executing delayed reads %s", self.name, t_rcmds)

        if self.mexec.get_state() == CalculationStates.error:
            await self._acknowledge_if_error()
            return

        try:
            read_result = await self.mexec.trigger_read(t_rcmds)
        except Exception as exc:
            logger.error("%s: backend read failed for %s: %s", self.name, t_rcmds, exc)
            traceback.print_exc()
            # Push NaN to all virtual devices so clients know data is invalid
            if self.mexec.get_state() == CalculationStates.error:
                await self._acknowledge_if_error()
            else:
                await self._push_invalid()
            return  # never kill the loop

        if self.mexec.get_state() in [CalculationStates.error]:
            await self._acknowledge_if_error()

        if len(read_result.data) != len(t_rcmds):
            logger.error(
                "%s: sent %d read commands, got %d results — skipping",
                self.name,
                len(t_rcmds),
                len(read_result.data),
            )
            await self._push_invalid()
            return

        for rcmd, translated in zip(t_rcmds, read_result.data):
            try:
                await self.view.dispatch(rcmd, translated)
            except Exception as exc:
                logger.error(
                    "%s: view dispatch failed for %s: %s", self.name, rcmd, exc
                )
                traceback.print_exc()
                # continue processing remaining results

    async def _acknowledge_if_error(self) -> None:
        """Publish invalid readings and acknowledge a backend error at most once."""
        async with self._error_state_lock:
            if self.mexec.get_state() != CalculationStates.error:
                return
            await self._push_invalid()
            if self.mexec.get_state() == CalculationStates.error:
                try:
                    await self.mexec.acknowledge()
                except Exception as exc:
                    logger.error(
                        "%s: backend error acknowledgement failed: %s", self.name, exc
                    )


async def consume(
    queue: asyncio.Queue, delay: float, max_items: Optional[int] = None
) -> Sequence[ReadCommand]:
    """Drain the queue, waiting up to `delay` seconds for the first item."""
    rcmds = []
    while max_items is None or len(rcmds) < max_items:
        try:
            rcmd = await asyncio.wait_for(queue.get(), timeout=delay)
        except asyncio.TimeoutError:
            break
        rcmds.append(rcmd)
        queue.task_done()
    return rcmds


async def read_and_dispatch(
    controller: ControllerInterface, view: ViewInterface, rcmds: Sequence[ReadCommand]
):
    read_result = [await read_one_by_one(controller, rcmd) for rcmd in rcmds]
    # Need to combine translated...
    for rcmd, translated in read_result:
        if translated is None:
            logger.warning(f"Omitting pushing {rcmd} to view as no translated data available")
            continue
        for data in translated.data:
            await view.dispatch(rcmd, data)
        logger.debug(f"Controller/View: successful startup at {rcmd}")


async def read_one_by_one(controller: ControllerInterface, rcmd: ReadCommand):
    # so that we can log the ones that fail
    try:
        r = await controller.trigger_read([rcmd])
    except Exception as ex:
        logger.warning(f"{controller} failed to retrieve data for {rcmd}. Reason {ex}")
        # can be still useful to report in one batch
        return rcmd, None
    return rcmd, r


__all__ = ["Controller", "read_and_dispatch", "read_one_by_one"]
