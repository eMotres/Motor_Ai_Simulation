"""The day of a test: the UTC day, as the program counts it, and one and the same from the first to the last line of the test.

``day(n)`` asks the clock when it is called - a constant taken at import is yesterday once midnight passed during the run.  A module that compares days also imports
``one_day``: a test that would start in the last seconds before midnight UTC waits for the new day."""
from __future__ import annotations

import datetime
import time

import pytest

#: no test of these files takes longer
LONGEST_S = 45


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def day(n: int = 0) -> str:
    return (_now().date() + datetime.timedelta(days=n)).isoformat()


def left(now: datetime.datetime) -> float:
    """The seconds to midnight."""
    return 86400 - (now - now.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds()


@pytest.fixture(autouse=True)
def one_day():
    rest = left(_now())
    if rest < LONGEST_S:
        time.sleep(rest + 0.1)
