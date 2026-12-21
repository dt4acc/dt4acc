"""SOLEIL injection twin: the hand over as a Tango device, ``simulator/injection/injection``,
the role of the BESSY II injection twin's ``INJ:`` PVs

    Inject     command: fire a shot (the BESSY II twin's INJ:trigger)
    geometry   (x, px, y, py, delta, ct)  line against ring at the injection point, writable
    n_turns    turns tracked in the ring (the ring simulator's ``tbt_n_turns``), writable
    line_exit  centroid leaving TL2 at the last shot (line frame)
    injected   the same in the ring's frame
    n_injected particles injected at the last shot (those not lost in TL2)
    survived   particles still there after each turn
    count      shots computed so far

The beam of a shot (``dt4acc.core.bl.line_shot``), as SOLEIL's injection loss study
(S. Habet et al., IPAC'26, WEP5008, Table 1), all acting at the next shot:

    n_particles      1: the centroid (default); more: a Gaussian bunch, matched to the beam
                     entering TL2
    emittance        (horizontal, vertical) [m rad], the booster's: 5e-9, 0.5e-9
    sigma_delta      rms energy spread (default 0)
    jitter_enabled   shot to shot jitter (default off), rms ``jitter_rms``: the booster's
                     extracted beam x [m], x' [rad], y [m], y' [rad]; amplitude [1] and
                     roll [rad] of each pulsed magnet of TL2 (kickers, septa)
    errors_enabled   static errors of TL2 (default off), rms ``errors_rms``: gradient of
                     the final triplet [1], roll of the quadrupoles [rad], field of the
                     pulsed magnets [1]
    seed             the static errors' pattern; writing it also restarts the jitter's
                     random sequence (shots then reproducible)

The errors act on the beam only: the devices' setpoints and TL2's model (``orbit_*``,
optics) stay the design ones, TL2's BPMs show the bunch's centroid at each shot.

As at the machine, the injection is fired on demand: a shot passes TL2 (its BPMs show
the trajectory: TL2 simulator's ``Fire``, single pass), leaves it and is tracked in
the ring (ring simulator's ``Inject``: its BPMs' ``XPosDDC`` / ``YPosDDC``). Changes of
TL2, the ring, ``geometry`` or ``n_turns`` act at the next shot; TL2's model
(``orbit_*``, optics) and the ring's closed orbit (``XPosSA``) follow every change.
"""
import json
import logging
import os
import threading

import numpy as np
from tango import AttrWriteType, DeviceProxy, DevState, DevDouble
from tango.server import AttrDataFormat, Device, attribute, command, run

from dt4acc.core.bl.line_shot import LineShot, MAX_PARTICLES
from dt4acc.core.bl.turn_by_turn import COORDINATES, MAX_TURNS
from dt4acc.custom_facility.soleil_injection.handover import DEFAULT_TURNS, InjectionHandover
from dt4acc.custom_facility.soleil_injection.utils.command_line_interface import TL_SIM_DEV
from dt4acc.custom_tango.ioc import mexec_config
from dt4acc.custom_tango.ioc.mexec_server_for_physics_engine import MexecManagerService

logger = logging.getLogger("dt4acc-soleil-injection")

INJECTION_DEV = "simulator/injection/injection"
SERVER = ("simulator", "injection")
RING_SIM_DEV = "simulator/ringsimulator/ringsimulator"
PERIOD_S = 1.0

# The beam of a shot, SOLEIL's injection loss study (IPAC'26, WEP5008, Table 1)
#: booster's extracted beam [m rad]
EMITTANCE = (5e-9, 0.5e-9)
#: x [m], x' [rad], y [m], y' [rad] of the booster's extracted beam; amplitude [1] and
#: roll [rad] of the pulsed magnets
JITTER_RMS = (20e-6, 2.5e-6, 2e-6, 1e-6, 2e-4, 0.05e-3)
#: gradient of the final triplet [1], roll of TL2's quadrupoles [rad], field of the pulsed
#: magnets [1] (LPM, train length)
ERRORS_RMS = (0.01, 0.2e-3, 4.7e-4)
#: TL2's pulsed magnets (lattice family names): the booster's extraction kickers and
#: septum, the injection septa
PULSED_FAMILIES = ("BEND_FastKickerKick", "SEP_extraction", "SEP_injection", "SEP_thin")
#: TL2's final triplet: its last three quadrupoles (to be confirmed by SOLEIL)
TRIPLET_FAMILIES = ("Q10", "Q11", "Q12")


def shot_settings(*, n_particles, emittance, sigma_delta, jitter_rms, errors_rms, seed) -> dict:
    """the settings of the line's shots (``LineShot.configure``); rms values of what is off: 0"""
    return dict(
        bunch=dict(n_particles=n_particles, emittance=tuple(float(v) for v in emittance),
                   sigma_delta=float(sigma_delta)),
        jitter=dict(entry=tuple(float(v) for v in jitter_rms[:4]), pulsed_amplitude=float(jitter_rms[4]),
                    pulsed_roll=float(jitter_rms[5])),
        errors=dict(seed=seed, gradient=float(errors_rms[0]), quadrupole_roll=float(errors_rms[1]),
                    pulsed_field=float(errors_rms[2])),
        elements=dict(pulsed=PULSED_FAMILIES, gradient=TRIPLET_FAMILIES),
    )


def _line_engine():
    """the transfer line's physics engine (its port: DT4ACC_TL_MEXEC_PORT)"""
    MexecManagerService.register("get_mexec_proxy")
    client = MexecManagerService(
        address=(mexec_config._MANAGER_HOST, int(os.environ["DT4ACC_TL_MEXEC_PORT"])),
        authkey=mexec_config._MANAGER_AUTHKEY,
    )
    client.connect()
    return client.get_mexec_proxy()


class InjectionDevice(Device):
    #: proxies of the twins' simulators, created once and kept, also over Init
    _ring = None
    _line = None
    _proxies_lock = threading.Lock()

    def init_device(self):
        super().init_device()
        self._engine = None
        self._handover = None
        self._count = 0
        self._ring_count = None
        self._geometry = np.zeros(len(COORDINATES))
        self._n_turns_set = False
        self._n_particles = 1
        self._emittance = np.array(EMITTANCE)
        self._sigma_delta = 0.0
        self._jitter_enabled = False
        self._jitter_rms = np.array(JITTER_RMS)
        self._errors_enabled = False
        self._errors_rms = np.array(ERRORS_RMS)
        self._seed = 1
        self._stop = threading.Event()
        self._shots = threading.Event()
        #: both threads connect
        self._connecting = threading.Lock()
        self.set_state(DevState.ON)
        # the threads get this Init's events: those of an earlier one see theirs set, and end
        threading.Thread(target=self._loop, args=(self._stop,), daemon=True, name="injection").start()
        threading.Thread(target=self._shot_loop, args=(self._stop, self._shots), daemon=True,
                         name="injection-shots").start()

    def delete_device(self):
        self._stop.set()
        self._shots.set()

    def _ring_proxy(self):
        with self._proxies_lock:
            if self._ring is None:
                self._ring = self._new_proxy(RING_SIM_DEV)
            return self._ring

    def _line_proxy(self):
        with self._proxies_lock:
            if self._line is None:
                self._line = self._new_proxy(TL_SIM_DEV)
            return self._line

    @staticmethod
    def _new_proxy(name):
        proxy = DeviceProxy(name)
        proxy.set_timeout_millis(10000)
        return proxy

    def _connect(self):
        with self._connecting:
            self._connect_once()

    def _connect_once(self):
        if self._handover is None:
            self._engine = _line_engine()
            self._engine.sync_line_shot_configure(dict(self._shot_settings(), jitter_seed=self._seed))
            self._handover = InjectionHandover(line_exit=self._engine.sync_line_shot_exit, ring=self._ring_proxy())
            self._handover.set_geometry(self._geometry)
        if not self._n_turns_set:
            self._ring_proxy().tbt_n_turns = DEFAULT_TURNS
            self._n_turns_set = True

    def _loop(self, stop):
        """count: follows the ring's results, one per shot"""
        while not stop.wait(PERIOD_S):
            try:
                self._connect()
                ring_count = self._ring_proxy().tbt_count
                if ring_count != self._ring_count:
                    self._ring_count = ring_count
                    self._count = ring_count  # the ring's results since the twin started
            except Exception as exc:  # the twins may still be starting, or restarting
                self._handover = None
                logger.info("injection: %s", exc)

    def _shot_loop(self, stop, shots):
        """one shot per Inject; those arriving while one is fired are merged into the next"""
        while True:
            shots.wait()
            shots.clear()
            if stop.is_set():
                return
            try:
                self._connect()
                self.shot()
            except Exception as exc:
                self._handover = None
                logger.warning("injection: shot failed: %s", exc)

    def shot(self):
        """TL2's BPMs see the beam pass, then it leaves TL2 into the ring"""
        self._line_proxy().Fire()
        if self._handover.shot() is None:
            logger.warning("injection: no beam leaves TL2 (its optics failed): nothing injected")

    @command
    def Inject(self):
        """Fire a shot: TL2's BPMs show the beam passing, the ring tracks it (count + 1 when done)"""
        self._shots.set()

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, access=AttrWriteType.READ_WRITE,
               max_dim_x=len(COORDINATES), label="Injection geometry",
               description="line against ring at the injection point: " + ", ".join(COORDINATES))
    def geometry(self):
        return self._geometry

    @geometry.write
    def geometry(self, values):
        values = np.asarray(values, dtype=float)
        if values.shape != (len(COORDINATES),):
            raise ValueError(f"geometry: expected {len(COORDINATES)} values ({', '.join(COORDINATES)})")
        self._geometry = values
        if self._handover is not None:
            self._handover.set_geometry(values)

    @attribute(dtype=int, access=AttrWriteType.READ_WRITE, min_value=1, max_value=MAX_TURNS, label="Turns")
    def n_turns(self):
        return int(self._ring_proxy().tbt_n_turns)

    @n_turns.write
    def n_turns(self, value):
        self._ring_proxy().tbt_n_turns = int(value)

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, max_dim_x=len(COORDINATES),
               label="Leaving the line", description="centroid leaving TL2 at the last shot, line frame")
    def line_exit(self):
        return self._handover.line_exit if self._handover else np.zeros(0)

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, max_dim_x=len(COORDINATES),
               label="Injected", description="the beam entering the ring, ring frame")
    def injected(self):
        return self._handover.injected if self._handover else np.zeros(0)

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, max_dim_x=MAX_TURNS,
               label="Survived", description="particles still there after each turn")
    def survived(self):
        return np.asarray(self._ring_proxy().tbt_survived, dtype=float)

    @attribute(dtype=int, label="Shots", description="shots computed so far")
    def count(self):
        return self._count

    @attribute(dtype=int, label="Injected particles",
               description="particles injected into the ring at the last shot (those not lost in TL2)")
    def n_injected(self):
        return self._handover.n_injected if self._handover else 0

    # The beam of a shot: checked, then handed to TL2's physics engine; acts at the next shot
    def _shot_settings(self) -> dict:
        return shot_settings(
            n_particles=self._n_particles, emittance=self._emittance, sigma_delta=self._sigma_delta,
            jitter_rms=self._jitter_rms if self._jitter_enabled else np.zeros(len(JITTER_RMS)),
            errors_rms=self._errors_rms if self._errors_enabled else np.zeros(len(ERRORS_RMS)),
            seed=self._seed,
        )

    def _change(self, name: str, value, restart_jitter: bool = False):
        """set ``self._<name>``: checked first (ValueError: nothing changed), then handed to
        TL2's engine if connected (else at connecting)"""
        old = getattr(self, "_" + name)
        setattr(self, "_" + name, value)
        try:
            settings = self._shot_settings()
            LineShot().configure(**settings)
        except (TypeError, ValueError):
            setattr(self, "_" + name, old)
            raise
        if restart_jitter:
            settings["jitter_seed"] = self._seed
        if self._engine is not None:
            try:
                self._engine.sync_line_shot_configure(settings)
            except Exception as exc:  # TL2 restarting: handed over at connecting again
                logger.warning("injection: settings not handed to TL2 yet: %s", exc)
                self._handover = None

    @attribute(dtype=int, access=AttrWriteType.READ_WRITE, min_value=1, max_value=MAX_PARTICLES,
               label="Particles", description="particles of a shot; 1: the centroid")
    def n_particles(self):
        return self._n_particles

    @n_particles.write
    def n_particles(self, value):
        self._change("n_particles", int(value))

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, access=AttrWriteType.READ_WRITE, max_dim_x=2,
               unit="m rad", label="Emittance", description="of the bunch entering TL2: horizontal, vertical")
    def emittance(self):
        return self._emittance

    @emittance.write
    def emittance(self, values):
        self._change("emittance", np.asarray(values, dtype=float))

    @attribute(dtype=DevDouble, access=AttrWriteType.READ_WRITE, label="Energy spread",
               description="rms relative energy spread of the bunch")
    def sigma_delta(self):
        return self._sigma_delta

    @sigma_delta.write
    def sigma_delta(self, value):
        self._change("sigma_delta", float(value))

    @attribute(dtype=bool, access=AttrWriteType.READ_WRITE, label="Jitter",
               description="shot to shot jitter of the booster's beam and TL2's pulsed magnets (jitter_rms)")
    def jitter_enabled(self):
        return self._jitter_enabled

    @jitter_enabled.write
    def jitter_enabled(self, value):
        self._change("jitter_enabled", bool(value))

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, access=AttrWriteType.READ_WRITE,
               max_dim_x=len(JITTER_RMS), label="Jitter rms",
               description="booster's beam x [m], x' [rad], y [m], y' [rad]; pulsed magnets' amplitude [1], roll [rad]")
    def jitter_rms(self):
        return self._jitter_rms

    @jitter_rms.write
    def jitter_rms(self, values):
        values = np.asarray(values, dtype=float)
        if values.shape != (len(JITTER_RMS),):
            raise ValueError(f"jitter_rms: expected {len(JITTER_RMS)} values")
        self._change("jitter_rms", values)

    @attribute(dtype=bool, access=AttrWriteType.READ_WRITE, label="Static errors",
               description="static errors of TL2 (errors_rms)")
    def errors_enabled(self):
        return self._errors_enabled

    @errors_enabled.write
    def errors_enabled(self, value):
        self._change("errors_enabled", bool(value))

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, access=AttrWriteType.READ_WRITE,
               max_dim_x=len(ERRORS_RMS), label="Static errors rms",
               description="final triplet's gradient [1], quadrupoles' roll [rad], pulsed magnets' field [1]")
    def errors_rms(self):
        return self._errors_rms

    @errors_rms.write
    def errors_rms(self, values):
        values = np.asarray(values, dtype=float)
        if values.shape != (len(ERRORS_RMS),):
            raise ValueError(f"errors_rms: expected {len(ERRORS_RMS)} values")
        self._change("errors_rms", values)

    @attribute(dtype=int, access=AttrWriteType.READ_WRITE, label="Seed",
               description="pattern of the static errors; writing it restarts the jitter's random sequence")
    def seed(self):
        return self._seed

    @seed.write
    def seed(self, value):
        self._change("seed", int(value), restart_jitter=True)

    @attribute(dtype=str, label="Static errors now",
               description="TL2's static errors now, per kind and element (JSON); empty while not connected")
    def static_errors(self):
        if self._engine is None:
            return ""
        return json.dumps(self._engine.sync_line_shot_static_errors())


def main():
    run((InjectionDevice,), args=list(SERVER))


if __name__ == "__main__":
    main()
