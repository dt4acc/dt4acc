"""Run expensive derived calculations at a bounded rate on an explicit loop."""

import asyncio
import inspect
import time
from typing import Callable, Optional


class ThrottledCalculation:
    """Coalesce triggers and run at most once per interval, without debounce."""

    def __init__(
        self,
        compute: Callable[[], object],
        publish: Callable[[object], None],
        min_interval: float,
        loop: asyncio.AbstractEventLoop,
        on_error: Optional[Callable[[Exception], object]] = None,
    ):
        if min_interval < 0:
            raise ValueError("min_interval must be non-negative")
        self.compute = compute
        self.publish = publish
        self.min_interval = min_interval
        self.loop = loop
        self.on_error = on_error
        self._dirty = False
        self._running = False
        self._last_started = None

    def trigger(self) -> None:
        self.loop.call_soon_threadsafe(self._mark_dirty)

    def _mark_dirty(self) -> None:
        self._dirty = True
        if not self._running:
            self._running = True
            self.loop.create_task(self._run())

    async def _run(self) -> None:
        try:
            while self._dirty:
                wait = 0.0 if self._last_started is None else (
                    self.min_interval - (time.monotonic() - self._last_started)
                )
                if wait > 0:
                    await asyncio.sleep(wait)
                    continue
                self._dirty = False
                self._last_started = time.monotonic()
                try:
                    if inspect.iscoroutinefunction(self.compute):
                        result = await self.compute()
                    else:
                        result = await asyncio.to_thread(self.compute)
                except Exception as exc:
                    if self.on_error is None:
                        raise
                    result = self.on_error(exc)
                self.publish(result)
        finally:
            self._running = False

