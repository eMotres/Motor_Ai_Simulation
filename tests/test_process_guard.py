"""A helper process ends with the process that started it, also while it computes in native code, and never holds more memory than it was given.

Every test works on real processes: one that starts a helper and is killed the hard way, as the kernel does it when the memory of a server runs out."""
from __future__ import annotations

import importlib.util
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the kernel's part of it exists on Linux only")
ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT), *filter(None, [os.environ.get("PYTHONPATH")])])}


@pytest.fixture
def start():
    """Starts a Python program and gives it with the numbers of its first line; whatever is left of it ends with the test."""
    mine = []

    def go(code, *args):
        p = subprocess.Popen([sys.executable, "-c", textwrap.dedent(code), *map(str, args)], stdout=subprocess.PIPE, text=True, env=ENV)
        mine.append(p)
        said = [int(q) for q in p.stdout.readline().split()]
        mine.extend(said)
        return p, said

    yield go
    for p in mine:
        try:
            os.kill(p if isinstance(p, int) else p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        if not isinstance(p, int):
            p.wait(20)
            p.stdout.close()


def alive(pid):
    try:
        return Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[0] not in "ZX"
    except (FileNotFoundError, ProcessLookupError):
        return False


def gone(pid, within_s=5.0):
    end = time.monotonic() + within_s
    while alive(pid) and time.monotonic() < end:
        time.sleep(0.05)
    return not alive(pid)


#: a helper that sits in native code and keeps the interpreter to itself: no other thread of it runs any more, so nothing written in Python could end it
STUCK = """
import ctypes, os, sys
from motor_ai_sim.process_guard import die_with, follow
{how}
print(os.getpid(), flush=True)
{then}
"""
STARTER = """
import subprocess, sys, threading, time
def helper():
    p = subprocess.Popen([sys.executable, "-c", sys.argv[1], str(__import__("os").getpid())], stdout=subprocess.PIPE, text=True)
    print(p.stdout.readline().strip(), flush=True)
if sys.argv[2] == "main":
    helper()
else:
    t = threading.Thread(target=helper); t.start(); t.join()
time.sleep(600)
"""


def test_a_helper_in_the_middle_of_native_code_ends_with_its_starter(start):
    p, (pid,) = start(STARTER, STUCK.format(how="assert die_with(int(sys.argv[1]))", then="ctypes.PyDLL(None).pause()"), "main")
    time.sleep(0.5)
    assert alive(pid)
    p.kill()
    assert gone(pid)


def test_a_helper_outlives_the_thread_that_started_it_but_not_the_process(start):
    """The threads of a server's pool come and go; what they started goes on for the next one."""
    p, (pid,) = start(STARTER, STUCK.format(how="follow(int(sys.argv[1]))", then="__import__('time').sleep(600)"), "a thread that ends")
    time.sleep(2.5)
    assert alive(pid)
    p.kill()
    assert gone(pid)


def test_a_helper_whose_starter_is_gone_already_does_not_begin():
    """Between the start of a process and its first line the starter may have died: no signal comes for that any more."""
    first = subprocess.Popen([sys.executable, "-c", "pass"])
    first.wait()
    for how in ("die_with(%d)", "follow(%d)"):
        r = subprocess.run([sys.executable, "-c", "import time\nfrom motor_ai_sim.process_guard import die_with, follow\n" + how % first.pid + "\ntime.sleep(3)\nprint('went on')"],
                           env=ENV, capture_output=True, text=True, timeout=60)
        assert r.returncode == 4 and r.stdout == "", (how, r)


MESHER = """
import sys, threading, time
from motor_ai_sim.simulation import gmsh_worker as W
pids = []
first = lambda: pids.append(W.handshake(timeout=120)["pid"])
if sys.argv[1] == "main":
    first()
else:
    t = threading.Thread(target=first); t.start(); t.join()
    time.sleep(2.0)
again = W.handshake(timeout=120)["pid"]
print(pids[0], again, flush=True)
W.call("tests._gmsh_worker_crash_helpers:sleep_forever", (600.0,), timeout=900)
"""


@pytest.mark.skipif(importlib.util.find_spec("gmsh") is None, reason="gmsh not installed")
@pytest.mark.parametrize("thread", ["main", "pool"])
def test_a_mesher_at_work_ends_with_the_process_that_waits_for_the_mesh(start, thread):
    """While it meshes it does not look at its pipe: before, it went on for minutes for nobody, with its memory.  Started by a thread of a pool it is still there for
    the next call when that thread has ended."""
    p, (pid, again) = start(MESHER, thread)
    assert pid == again
    time.sleep(1.0)
    assert alive(pid)
    p.kill()
    assert gone(pid)


GREEDY = """
import subprocess, sys
from motor_ai_sim.process_guard import limit_memory
ask = "try:\\n    bytearray(int(1e9)); print('given')\\nexcept MemoryError:\\n    print('refused')"
exec(ask)
assert limit_memory(0.7)
exec(ask)
print(subprocess.run([sys.executable, "-c", ask], capture_output=True, text=True).stdout, end="")
assert not limit_memory(5.0) and not limit_memory(0.0)
exec(ask)
"""


def test_a_process_and_what_it_starts_are_refused_more_memory_than_given():
    """At the moment of the request, not at the next look of a watcher; a higher limit does not lift a lower one."""
    r = subprocess.run([sys.executable, "-c", GREEDY], env=ENV, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.split() == ["given", "refused", "refused", "refused"]
