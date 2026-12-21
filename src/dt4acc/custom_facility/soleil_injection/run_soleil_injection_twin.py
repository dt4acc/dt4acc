#!/usr/bin/env python3
"""SOLEIL injection twin: storage ring and TL2 together, the beam handed from the line to the
ring, as ``bessyii_injection``. See its README.

    python -m dt4acc.custom_facility.soleil_injection.register_devices --tango-host HOST:PORT
    python -m dt4acc.custom_facility.soleil_injection.run_soleil_injection_twin --tango-host HOST:PORT

Three processes on one Tango database: the ring twin and the TL2 twin, each with its own
physics engine, liaison and device database, and the hand over's device. If one ends, all end.
"""
import os
import signal
import subprocess
import sys
import time

from dt4acc.custom_facility.soleil_injection.utils.command_line_interface import build_args_parser, ring_env, tl_env
from dt4acc.custom_tango.ioc.mexec_config import free_port_if_reserved


#: the twins stop their own processes (physics engine, Tango servers) first: what is still
#: running after this is killed, with its processes. Most of the ring's about 140 end
#: within seconds; a Tango server still waiting for the stopped physics engine never does
STOP_TIMEOUT_S = 20.0


def _die_with_parent():
    """Linux: the child gets SIGTERM when this launcher ends, also when it is killed (SIGKILL,
    the IDE's stop button) and its own cleanup cannot run; else the twins keep their ports."""
    import ctypes
    ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


#: the Windows job holding this launcher and, by inheritance, every process it starts
_job = None


def kill_twins_with_this_launcher() -> None:
    """Windows: this launcher in a job object that kills all its processes when the last
    handle to it is closed, that is when this launcher ends, also when it is killed
    (TerminateProcess, the IDE's stop button) and its own cleanup cannot run; else the
    twins keep their ports. Linux does the same with ``_die_with_parent``. Done before
    the twins start: their processes (physics engines, Tango servers) inherit the job.
    A failure is reported, the twin starts anyway"""
    global _job
    if sys.platform != "win32" or _job is not None:
        return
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
        print(f"no job object for the twins (error {ctypes.get_last_error()}): if this launcher is "
              "killed, its twins keep running", file=sys.stderr)
        return
    _job = job  # never closed: its handle closes when this launcher ends


def popen_options() -> dict:
    """how the twins are started, per platform: each with its own processes as a group, so
    that they can be stopped (``_ask_to_stop``) or killed (``_kill``) together"""
    if sys.platform == "win32":  # refuses preexec_fn
        return dict(creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    if sys.platform.startswith("linux"):
        return dict(start_new_session=True, preexec_fn=_die_with_parent)
    return dict(start_new_session=True)


def _ask_to_stop(process):
    if sys.platform == "win32":
        # terminate() would end the twin's launcher only, not its servers: the whole group
        process.send_signal(signal.CTRL_BREAK_EVENT)
    elif process.poll() is None:
        process.terminate()  # the twin's launcher stops its own processes
    else:
        # the twin's launcher has ended (crashed, killed): its processes may still run
        os.killpg(process.pid, signal.SIGTERM)


def _kill(process):
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], check=False)
    else:
        os.killpg(process.pid, signal.SIGKILL)


def _running(process) -> bool:
    """is the twin still running: on POSIX any process of its group, also once its
    launcher has ended; elsewhere its launcher"""
    if sys.platform == "win32":
        return process.poll() is None
    process.poll()  # a launcher that has ended leaves the group
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _try(action, process) -> bool:
    """``action(process)``; False, reported, if it failed (the process ended meanwhile,
    no console for CTRL_BREAK_EVENT): one twin's failure must not keep the others running"""
    try:
        action(process)
        return True
    except (OSError, subprocess.SubprocessError) as exc:  # ProcessLookupError is an OSError
        print(f"process {process.pid}: {action.__name__} failed: {exc}", file=sys.stderr)
        return False


def stop_processes(processes, timeout_s: float = STOP_TIMEOUT_S):
    """ask all to stop, wait until they have (``timeout_s`` in total), kill the others"""
    for process in processes:
        if _running(process) and not _try(_ask_to_stop, process):
            _try(_kill, process)
    deadline = time.monotonic() + timeout_s
    for process in processes:
        while _running(process) and time.monotonic() < deadline:
            if process.poll() is not None:  # its launcher has ended, not yet all its processes
                time.sleep(0.1)
                continue
            try:
                process.wait(min(0.2, max(0.0, deadline - time.monotonic())))
            except subprocess.TimeoutExpired:
                pass
        if _running(process):
            print(f"process {process.pid} still running after {timeout_s:.0f} s: killed", file=sys.stderr)
            _try(_kill, process)


def use_free_ports_if_reserved(args) -> None:
    """Windows: a physics engine's port that Windows has reserved (Hyper-V, WSL, Docker) is
    replaced by a free one (``mexec_config.free_port_if_reserved``). Chosen here, before the
    twins start: the injection device must get the port TL2's engine listens on"""
    for name in ("ring_port", "tl_port"):
        port = getattr(args, name)
        free = free_port_if_reserved(port)
        if free != port:
            print(f"--{name.replace('_', '-')} {port} is reserved by Windows (see 'netsh interface ipv4 show "
                  f"excludedportrange protocol=tcp'): using the free port {free}", file=sys.stderr)
            setattr(args, name, free)


def _exit(*_):
    sys.exit(0)  # unwinds main() to its cleanup


def main() -> int:
    args = build_args_parser().parse_args()
    use_free_ports_if_reserved(args)
    kill_twins_with_this_launcher()
    commands = [
        (["-m", "dt4acc.custom_facility.soleil.run_soleil_twin",
          "--lattice", str(args.ring_lattice), "--tango-host", args.tango_host,
          "--port", str(args.ring_port)], ring_env(args)),
        (["-m", "dt4acc.custom_facility.soleil_tl2.run_soleil_tl2_twin",
          "--lattice", str(args.tl_lattice), "--twiss-in", str(args.tl_twiss_in),
          "--tango-host", args.tango_host, "--port", str(args.tl_port)], tl_env(args)),
        (["-m", "dt4acc.custom_facility.soleil_injection.injection_device"],
         {**ring_env(args), "DT4ACC_TL_MEXEC_PORT": str(args.tl_port)}),
    ]
    signal.signal(signal.SIGINT, _exit)
    signal.signal(signal.SIGTERM, _exit)
    processes = []
    try:
        for command, env in commands:
            processes.append(subprocess.Popen([sys.executable, *command], env=env, **popen_options()))
        while all(process.poll() is None for process in processes):
            time.sleep(2.0)
        print("One of the twin's processes ended: stopping", file=sys.stderr)
        return 1  # as server_manager: 1 when a process died, 0 when asked to stop
    finally:
        # a second Ctrl+C must not interrupt the cleanup
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        stop_processes(processes)


if __name__ == "__main__":
    sys.exit(main())
