"""Where the server waits for a model or a translator, which answer in seconds: in threads of their own, so that the threads of all other requests stay free."""
from __future__ import annotations

from functools import partial
from typing import Any, Callable

from anyio import CapacityLimiter, to_thread
from anyio.lowlevel import RunVar

#: so many answers are waited for at once; the next request waits for a place here, not for a thread of the others
PLACES = 16
_places: RunVar[CapacityLimiter] = RunVar("_places")


async def in_waiting_thread(call: Callable[..., Any], *args: Any, **given: Any) -> Any:
    """``fastapi.concurrency.run_in_threadpool``, with the threads of the waiting."""
    try:
        places = _places.get()
    except LookupError:                                          # the first one of this event loop
        places = CapacityLimiter(PLACES)
        _places.set(places)
    return await to_thread.run_sync(partial(call, *args, **given), limiter=places)
