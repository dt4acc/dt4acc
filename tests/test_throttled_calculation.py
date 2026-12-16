"""Throttled calculations keep refreshing during continuous triggers."""

import asyncio
import time

from dt4acc.core.bl.throttled_calculation import ThrottledCalculation


def test_continuous_triggers_are_throttled_without_waiting_for_quiet():
    async def run_stream():
        starts = []
        published = []
        calculation = ThrottledCalculation(
            compute=lambda: starts.append(time.monotonic()) or len(starts),
            publish=published.append,
            min_interval=0.05,
            loop=asyncio.get_running_loop(),
        )
        for _ in range(10):
            calculation.trigger()
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.03)
        while calculation._running:
            await asyncio.sleep(0.001)
        return starts, published

    starts, published = asyncio.run(run_stream())

    assert len(starts) >= 2
    assert starts[1] - starts[0] >= 0.045
    assert starts[1] - starts[0] <= 0.08
    assert published == list(range(1, len(published) + 1))
