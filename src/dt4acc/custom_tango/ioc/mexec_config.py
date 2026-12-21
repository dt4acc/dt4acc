import os
import socket
import sys

MEXEC_PORT_ENV = "DT4ACC_MEXEC_PORT"
_MANAGER_HOST = "127.0.0.1"
_MANAGER_PORT = int(os.environ.get(MEXEC_PORT_ENV, "50200"))
_MANAGER_AUTHKEY = b"dt4acc-tango-secret"

#: WSAEACCES: the port is in a range Windows has reserved
_WINDOWS_RESERVED_PORT = 10013


def free_port_if_reserved(port: int, host: str = _MANAGER_HOST, platform: str = sys.platform) -> int:
    """``port``, or on Windows a free one if Windows has reserved it.

    Windows reserves blocks of its dynamic ports (49152-65535) for Hyper-V, WSL or
    Docker, at boot and differently on each one (``netsh interface ipv4 show
    excludedportrange protocol=tcp``): the default 50200 can then not be bound
    (WinError 10013). Only that case gets a free port; a port in use (another
    twin) or any other failure is left to the MexecService's own error.
    """
    if platform != "win32":
        return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((host, port))
            return port
        except OSError as exc:
            if getattr(exc, "winerror", None) != _WINDOWS_RESERVED_PORT:
                return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as free:
        free.bind((host, 0))
        return free.getsockname()[1]


#: the simulator device of this twin. Default for all twins; only where two twins share a
#: Tango database, each needs its own (the SOLEIL injection twin: its transfer line)
SIMULATOR_DEVICE = os.environ.get("DT4ACC_SIM_DEVICE", "simulator/ringsimulator/ringsimulator")

#: injection on demand (set by an injection twin only; the twins on their own: off)
#: a ring: its turn by turn data are tracked only for a shot (``Inject`` of the
#: simulator device), not after each change: the injected beam is seen only then
TBT_ON_DEMAND = os.environ.get("DT4ACC_TBT_ON_DEMAND", "") == "1"
#: a transfer line: it carries beam only during a shot, its BPMs follow what the last
#: shot showed (``Fire`` of the simulator device: ``shot_x`` / ``shot_y``), not the model
SINGLE_PASS = os.environ.get("DT4ACC_SINGLE_PASS", "") == "1"
