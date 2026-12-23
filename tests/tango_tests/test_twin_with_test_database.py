"""A small Tango twin from its launcher, on a Tango database made for the test

pytango-db provides the database: in memory, on a free port, so neither a Tango
installation nor a facility's files are needed, and a database or a twin already running
on this machine is left alone. The twin is the SOLEIL one (registration, launcher, one
process per server) with a small ring instead of SOLEIL's lattice, started in an
operation mode (#81).

The tests use Tango from a process of their own (:class:`Client`): other test modules run a
Tango server inside pytest's process, after which Tango cannot be used there any more.
"""
import json
import multiprocessing
import os
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pytest

tango = pytest.importorskip("tango")
pytest.importorskip("databaseds", reason="needs pytango-db (the extra 'tango-test')")
at = pytest.importorskip("at")

# for pytest-timeout, if it is installed: starting the twin takes longer than pytest.ini's limit
pytestmark = pytest.mark.timeout(240)

START_TIMEOUT_S = 120.0
N_CELLS = 8
RING_SIM = "simulator/ringsimulator/ringsimulator"
QUADRUPOLE = "AN01-AR/EM-QP/QF.01"
STEERER_H = "AN01-AR/EM-COR/SX.01-CDLH.01"
STEERER_V = "AN01-AR/EM-COR/SX.01-CDLV.01"
BPM = "AN01-AR/DG-EPOS/BPM.01"
MODE = "studies"
#: focusing strength of the modes' lattices [1/m^2]
K_FOCUS = {"nominal": 1.2, MODE: 1.25}


def small_ring(k_focus: float) -> "at.Lattice":
    cells = []
    for n in range(1, N_CELLS + 1):
        bend = dict(length=1.0, bending_angle=np.pi / N_CELLS)
        cells += [
            at.Quadrupole(f"QF_{n}", 0.4, k_focus, UUID=f"QF_{n}"),
            at.Drift("D", 0.3),
            at.Sextupole(f"SX_{n}", 0.1, 0.0, UUID=f"SX_{n}"),
            at.Dipole("B", **bend),
            at.Drift("D", 0.4),
            at.Quadrupole("QD", 0.4, -1.2),
            at.Drift("D", 0.4),
            at.Dipole("B", **bend),
            at.Monitor(f"BPM_{n}", UUID=f"BPM_{n}"),
            at.Drift("D", 0.4),
        ]
    return at.Lattice(cells, name="small ring", energy=1.7e9, periodicity=1)


def device_list() -> list:
    def magnet(name, uuid, type_):
        return dict(name=name, uuid=uuid, type=type_, FamName=uuid, pc=f"{name}-pc", magnetic_strength=1.0, k=1.0)

    return [
        magnet(QUADRUPOLE, "QF_1", "Quadrupole"),
        magnet(STEERER_H, "SX_1", "Steerer"),
        magnet(STEERER_V, "SX_1", "Steerer"),
        dict(name=BPM, uuid="BPM_1", type="BPM", FamName="BPM"),
    ]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TangoError(RuntimeError):
    """a DevFailed's description: can be passed between processes"""


# --- in the client's process
_database = None


def _start_database() -> str:
    from databaseds.fixtures import run_pytango_db

    global _database
    # PyDatabaseds is installed next to python, also where the environment is not activated
    os.environ["PATH"] = os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")
    os.environ["PYTANGO_DATABASE_NAME"] = ":memory:"
    _database = run_pytango_db()
    return next(_database)  # sets TANGO_HOST of this process


def _stop_database() -> None:
    _database.close()


def _call(function, *args):
    try:
        return function(*args)
    except tango.DevFailed as exc:
        raise TangoError(exc.args[0].desc) from None


def _read(device, attribute):
    return tango.DeviceProxy(device).read_attribute(attribute).value


def _write(device, attribute, value):
    tango.DeviceProxy(device).write_attribute(attribute, value)


def _is_on(device) -> bool:
    return tango.DeviceProxy(device).state() == tango.DevState.ON


def _state(device) -> str:
    return str(tango.DeviceProxy(device).state())


def _command(device, command):
    tango.DeviceProxy(device).command_inout(command)


def _device_class(device) -> str:
    return tango.Database().get_device_info(device).class_name


def _device_property(device, name) -> list:
    return list(tango.Database().get_device_property(device, name)[name])


class Client:
    """Tango as a user's program sees it: in a process of its own, with a database made for it"""

    def __init__(self, pool):
        self._pool = pool
        self.tango_host = self(_start_database)

    def __call__(self, function, *args):
        return self._pool.submit(_call, function, *args).result(timeout=60)


@pytest.fixture(scope="module")
def client():
    # spawn: a new interpreter, nothing of pytest's process in it
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        tango_client = Client(pool)
        try:
            yield tango_client
        finally:
            tango_client(_stop_database)


@pytest.fixture(scope="module")
def twin_files(tmp_path_factory):
    path = tmp_path_factory.mktemp("small_twin")
    for mode, k_focus in K_FOCUS.items():
        at.save_json(small_ring(k_focus), str(path / f"{mode}.json"))
    (path / "modes.yaml").write_text(
        "modes:\n  nominal: nominal.json\n"
        f"  {MODE}:\n    lattice: {MODE}.json\n    accelerator_setup: devices_{MODE}.json\n"
    )
    (path / f"devices_{MODE}.json").write_text(json.dumps(device_list()))
    # the twin's catalogue without a mode: not all of the devices
    (path / "devices.json").write_text(json.dumps(device_list()[:1]))
    return path


@pytest.fixture(scope="module")
def twin_environment(client, twin_files):
    # none of the settings of the shell that runs the tests
    env = {k: v for k, v in os.environ.items() if not k.startswith("DT4ACC_")}
    env.update(TANGO_HOST=client.tango_host, DT4ACC_ACCELERATOR_SETUP_FILE=str(twin_files / "devices.json"))
    return env


def twin_command(module: str, twin_files, tango_host: str, *args) -> list:
    return [
        sys.executable, "-m", f"dt4acc.custom_facility.soleil.{module}",
        "--modes", str(twin_files / "modes.yaml"), "--mode", MODE, "--tango-host", tango_host, *args,
    ]


@pytest.fixture(scope="module")
def registered(client, twin_files, twin_environment):
    """the devices registered, as a user does before the first start"""
    done = subprocess.run(
        twin_command("register_devices", twin_files, client.tango_host, "--register-devices"),
        env=twin_environment, capture_output=True, text=True, timeout=START_TIMEOUT_S,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def wait_for(condition, timeout_s: float, what: str, still_possible=lambda: True):
    end = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < end and still_possible():
        try:
            if condition():
                return
        except TangoError as exc:
            last = exc
        time.sleep(0.2)
    raise AssertionError(f"{what}: not within {timeout_s:.0f} s (last error: {last})")


def _own_process_group() -> dict:
    """Popen options: the twin's launcher and its servers as one process group, to be
    stopped together (Windows has neither start_new_session nor os.killpg)"""
    if sys.platform == "win32":
        return dict(creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    return dict(start_new_session=True)


def _stop_process_group(process: subprocess.Popen) -> None:
    """the launcher and its servers: Windows asks the group to stop (CTRL_BREAK_EVENT,
    as the twin's own stop) and kills what is left of the tree; elsewhere the group is killed"""
    if sys.platform == "win32":
        try:
            process.send_signal(signal.CTRL_BREAK_EVENT)
            process.wait(timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
        # the servers may outlive the launcher
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                       check=False, capture_output=True)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait()


@pytest.fixture(scope="module")
def twin(registered, client, twin_files, twin_environment):
    """the running twin, used through the client"""
    log_file = twin_files / "twin.log"
    with log_file.open("w") as log:
        process = subprocess.Popen(
            twin_command("run_soleil_twin", twin_files, client.tango_host, "--port", str(free_port())),
            env=twin_environment, stdout=log, stderr=subprocess.STDOUT, **_own_process_group(),
        )
        try:
            try:
                wait_for(lambda: (len(client(_read, RING_SIM, "beta_x")) > 1
                                  and all(client(_is_on, name) for name in (BPM, QUADRUPOLE, STEERER_H, STEERER_V))),
                         START_TIMEOUT_S, "twin started", lambda: process.poll() is None)
            except AssertionError as exc:
                pytest.fail(f"{exc}\n{log_file.read_text()[-5000:]}")
            yield client
        finally:
            # its servers too: they are processes of the launcher's group
            _stop_process_group(process)


def test_the_modes_devices_are_registered(registered, client):
    """those of the mode's catalogue, not of the environment's"""
    names = {QUADRUPOLE: "MultipoleDevice", STEERER_H: "HorizontalSteererDevice",
             STEERER_V: "VerticalSteererDevice", BPM: "BPMDevice", RING_SIM: "RingSimulatorDevice"}
    assert {name: client(_device_class, name) for name in names} == names
    assert client(_device_property, QUADRUPOLE, "element_uuid") == ["QF_1"]
    index = int(client(_device_property, BPM, "orbit_index")[0])
    assert small_ring(1.2)[index].FamName == "BPM_1"


def test_the_twin_runs_the_operation_mode(twin, twin_files):
    assert twin(_read, RING_SIM, "operation_mode") == MODE
    assert twin(_read, RING_SIM, "lattice_file") == str(twin_files / f"{MODE}.json")

    tune = {mode: small_ring(k).get_tune()[:2] for mode, k in K_FOCUS.items()}
    assert abs(tune[MODE][0] - tune["nominal"][0]) > 1e-3, "the modes differ"
    wait_for(lambda: np.allclose([twin(_read, RING_SIM, name) % 1 for name in ("hor", "vert")], tune[MODE], atol=1e-6),
             20, "the mode's tunes")


@pytest.mark.parametrize("steerer, position", [(STEERER_H, "XPosSA"), (STEERER_V, "YPosSA")])
def test_a_steerer_moves_the_beam_at_the_bpm(twin, steerer, position):
    """through every process: the steerer's server, the physics engine, the ring simulator's
    events and the BPM's server, which find each other in the database"""
    def reading():
        return twin(_read, BPM, position)   # [mm]

    wait_for(lambda: abs(reading()) < 1e-6, 20, "orbit at zero")
    twin(_write, steerer, "magnetic_strength", 1e-4)
    try:
        wait_for(lambda: abs(reading()) > 1e-2, 20, "orbit moved")
    finally:
        twin(_write, steerer, "magnetic_strength", 0.0)
    wait_for(lambda: abs(reading()) < 1e-6, 20, "orbit back")


def test_beam_loss_nan_at_the_bpm(twin):
    """a quadrupole far too strong: no closed orbit, the simulator in ALARM; the BPM
    reads NaN positions and a sum of 0, not the last orbit. Back with Reset"""
    def no_beam() -> bool:
        return (twin(_read, BPM, "SumSA") == 0.0
                and all(np.isnan(twin(_read, BPM, name)) for name in ("XPosSA", "YPosSA", "XPosFA", "YPosFA")))

    def beam() -> bool:
        return (twin(_state, RING_SIM) == "ON" and twin(_read, BPM, "SumSA") == 1.0
                and np.isfinite(twin(_read, BPM, "XPosSA")))

    wait_for(beam, 20, "beam at the BPM")
    nominal = twin(_read, QUADRUPOLE, "magnetic_strength")
    twin(_write, QUADRUPOLE, "magnetic_strength", 100 * nominal)
    try:
        wait_for(lambda: twin(_state, RING_SIM) == "ALARM", 20, "beam lost")
        wait_for(no_beam, 20, "no beam at the BPM")
        assert np.all(np.isnan(twin(_read, RING_SIM, "bpm_x_attr")))
    finally:
        twin(_write, QUADRUPOLE, "magnetic_strength", nominal)
        twin(_command, RING_SIM, "Reset")
    wait_for(beam, 60, "beam back at the BPM after Reset")
