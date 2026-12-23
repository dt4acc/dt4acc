"""A launcher's child processes end with it, also when it is killed hard.

A launcher stops its children itself on SIGTERM / SIGINT (``server_manager``, the SOLEIL
injection twin). Killed hard (SIGKILL, a crash, the Task Manager or an IDE's stop button),
its cleanup cannot run: without what follows, its children keep running, with their ports
(the MexecService, the Tango servers still exported), and the next twin cannot start.

- Linux: each child asks for a signal when its parent ends (``die_with_parent``).
- Windows: the launcher puts itself in a job object that kills every process of the job
  when its last handle closes, that is when the launcher ends
  (``kill_children_with_this_process``). The processes it starts afterwards inherit it.

Imported by every spawned Tango server (through ``server_manager._child``): standard
library only, ctypes imported where used.
"""

import os
import signal
import sys

#: Linux prctl option: the signal this process gets when its parent ends
_PR_SET_PDEATHSIG = 1


def die_with_parent(parent_pid: int | None = None, signum: int = signal.SIGTERM) -> None:
    """Linux, in a child process: get ``signum`` when the parent ends, killed hard too.

    The kernel sends it when the *thread* that started this process ends: start the
    children from the launcher's main thread. When the parent already ended before the
    request (``parent_pid`` given and no longer the parent), the signal is raised at once.
    Elsewhere, and when the request fails, nothing is done: the child then outlives a
    launcher killed hard, as before.
    """
    if not sys.platform.startswith("linux"):
        return
    import ctypes

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(_PR_SET_PDEATHSIG, int(signum), 0, 0, 0) != 0:
            return
    except (OSError, AttributeError):
        return
    if parent_pid is not None and os.getppid() != parent_pid:
        os.kill(os.getpid(), signum)  # the parent ended before the request


#: the Windows job holding this process and, by inheritance, every process it starts
_job = None


def kill_children_with_this_process() -> bool:
    """Windows: put this process in a job object that kills all its processes when the
    last handle to it is closed, that is when this process ends, also when it is killed
    (TerminateProcess) and its own cleanup cannot run. Call it before starting any child:
    the children inherit the job. A process already in a job gets a nested one
    (Windows 8 and later).

    Returns True when this process is in such a job (also when it already was). Elsewhere,
    or when it fails (reported on stderr: the launcher starts anyway), returns False.
    """
    global _job
    if sys.platform != "win32":
        return False
    if _job is not None:
        return True
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    job_object_extended_limit_information = 9
    job_object_limit_kill_on_job_close = 0x2000
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    job = kernel32.CreateJobObjectW(None, None)
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = job_object_limit_kill_on_job_close
    if not (job
            and kernel32.SetInformationJobObject(job, job_object_extended_limit_information,
                                                 ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())):
        print(f"no job object for the child processes (error {ctypes.get_last_error()}): if this "
              "launcher is killed, they keep running", file=sys.stderr)
        return False
    _job = job  # never closed: its handle closes when this process ends
    return True
