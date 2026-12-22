import asyncio

import pytest

from assiduous_api.services.limits import BusyError, Gate


async def test_gate_queues_then_refuses() -> None:
    gate = Gate(1, wait_s=0.05)
    release = asyncio.Event()

    async def hold() -> None:
        async with gate.enter():
            await release.wait()

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0)
    with pytest.raises(BusyError):
        async with gate.enter():
            pass
    release.set()
    await holder
    async with gate.enter():  # the slot is free again
        pass
