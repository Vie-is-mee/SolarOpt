"""The compute slot shared by an engineer's requests and by background what-if steps."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import os
from threading import BoundedSemaphore, Lock
from time import monotonic, sleep

compute_slots = BoundedSemaphore(max(1, int(os.getenv("SOLAROPT_MAX_COMPUTE", "1"))))
COMPUTE_WAIT_S = max(0.0, float(os.getenv("SOLAROPT_COMPUTE_WAIT_S", "25")))
_background = 0  # background/map tasks holding a slot; multiple worker threads update it under _background_lock
_background_lock = Lock()
_waiting = 0  # engineers waiting for one to finish; only the event loop writes it


async def take_slot() -> bool:
    """For a request: refuse at once when another request is computing, wait when only a background step is."""
    global _waiting
    if compute_slots.acquire(blocking=False):
        return True
    if not _background:
        return False
    deadline = monotonic() + COMPUTE_WAIT_S
    _waiting += 1
    try:
        while monotonic() < deadline:
            await asyncio.sleep(0.05)
            if compute_slots.acquire(blocking=False):
                return True
        return False
    finally:
        _waiting -= 1


@contextmanager
def background_slot():
    """For one background or map-inference step. Lets waiting engineers go first, since they poll and would lose every race."""
    global _background
    while _waiting:
        sleep(0.02)
    compute_slots.acquire()
    with _background_lock:
        _background += 1
    try:
        yield
    finally:
        with _background_lock:
            _background -= 1
        compute_slots.release()
