"""What a helper process does before anything else: it ends with the process that started it, and it takes no more memory than it was given.

On Linux both are the kernel's work, so they hold while a native library computes and no line of Python runs.  Elsewhere the kernel offers neither: there the look
at the starter every second and the look at the memory from outside are all there is.

Nothing here can end or limit a GROUP of processes as one: that takes a control group of its own, which a program inside a container may not make.  So every process
of a run follows its own starter, and the memory limit is one for each process; whoever hands these limits out makes them add up (``field3d.settings.limits``)."""
from __future__ import annotations

import os
import sys
import threading
import time

#: exit code of a helper that ended because its starter was gone
ORPHAN = 4
_PR_SET_PDEATHSIG, _SIGKILL = 1, 9


def _gone(starter: int, direct: bool) -> bool:
    if os.name != "posix":
        import psutil
        return not psutil.pid_exists(starter)
    if direct:
        return os.getppid() != starter                       # the kernel hands an orphan on at once, also while its dead starter is still in the list
    try:
        os.kill(starter, 0)                                  # a wrapper stands between the two: then only whether the starter is there at all
    except ProcessLookupError:
        return True
    except PermissionError:
        pass
    return False


def follow(starter: int, every_s: float = 1.0) -> None:
    """Looks every second whether process ``starter`` is still there and ends this one when it is not."""
    direct = os.name == "posix" and os.getppid() == starter

    def look() -> None:
        while not _gone(starter, direct):
            time.sleep(every_s)
        os._exit(ORPHAN)

    threading.Thread(target=look, daemon=True, name="follow-the-starter").start()


def die_with(starter: int) -> bool:
    """The kernel kills this process as soon as the THREAD that started it ends: for a helper started by the main thread, or by a thread that waits for it.  The
    starter may have gone before this call, then no signal would come any more: that is looked at right after.  ``False``: this system cannot do it."""
    if not sys.platform.startswith("linux"):
        return False
    import ctypes
    direct = os.getppid() == starter
    if ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_PDEATHSIG, _SIGKILL, 0, 0, 0) != 0:
        return False
    if _gone(starter, direct):
        os._exit(ORPHAN)
    return True


def limit_memory(gb: float) -> bool:
    """The most this process may ask for, and every process it starts from now on may ask for the same: the request that goes beyond fails with a MemoryError
    there and then.  What it only reads (programs, mapped files) does not count.  ``False``: this system cannot do it, or there is a lower limit already."""
    if not sys.platform.startswith("linux") or not gb or gb <= 0:
        return False
    import resource
    want, (soft, hard) = int(gb * 1e9), resource.getrlimit(resource.RLIMIT_DATA)
    if any(v != resource.RLIM_INFINITY and v <= want for v in (soft, hard)):
        return False
    resource.setrlimit(resource.RLIMIT_DATA, (want, want))
    return True
