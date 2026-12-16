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


#: the twins stop their own processes (physics engine, Tango servers) first: what is still
#: running after this is killed, with its processes. Most of the ring's about 140 end
#: within seconds; a Tango server still waiting for the stopped physics engine never does
STOP_TIMEOUT_S = 20.0


def _die_with_parent():
    """Linux: the child gets SIGTERM when this launcher ends, also when it is killed (SIGKILL,
    the IDE's stop button) and its own cleanup cannot run; else the twins keep their ports."""
    import ctypes
    ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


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
    else:
        process.terminate()


def _kill(process):
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], check=False)
    else:
        os.killpg(process.pid, signal.SIGKILL)


def stop_processes(processes, timeout_s: float = STOP_TIMEOUT_S):
    """ask all to stop, wait until they have (``timeout_s`` in total), kill the others"""
    for process in processes:
        if process.poll() is None:
            _ask_to_stop(process)
    deadline = time.monotonic() + timeout_s
    for process in processes:
        try:
            process.wait(max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            print(f"process {process.pid} still running after {timeout_s:.0f} s: killed", file=sys.stderr)
            _kill(process)


def _exit(*_):
    sys.exit(0)  # unwinds main() to its cleanup


def main():
    args = build_args_parser().parse_args()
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
    finally:
        # a second Ctrl+C must not interrupt the cleanup
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        stop_processes(processes)


if __name__ == "__main__":
    main()
