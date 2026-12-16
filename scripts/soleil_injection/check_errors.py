"""Check a running SOLEIL injection twin over Tango: bunch, jitter and static errors (#114)

The settings of ``simulator/injection/injection`` as SOLEIL's injection loss study
(IPAC'26 WEP5008, Table 1):

* off by default: a shot is one particle, the centroid, as before
* ``n_particles`` 1000: the bunch is injected (``n_injected``), TL2's BPMs show its
  centroid, the ring's ``SumDDC`` counts the particles left
* ``jitter_enabled``: TL2's BPMs change shot to shot; the same ``seed`` gives the same shots
* ``errors_enabled``: gradient errors on the final triplet (``static_errors``), the
  magnets' setpoints unchanged

The settings it changes are put back. Exit code 0 when everything agrees. About a minute.

    TANGO_HOST=H:P python scripts/soleil_injection/check_errors.py
"""
import json
import sys
import time

import numpy as np
import tango

INJECTION = "simulator/injection/injection"
TL_BPM = "LT2/DG-EPOS/BPM.06"
RING_BPM = "AN01-AR/DG-EPOS/BPM.02"
TL_QUADRUPOLE = "LT2/EM-QP/QP.12"
SETTINGS = ("n_particles", "emittance", "sigma_delta", "jitter_enabled", "jitter_rms",
            "errors_enabled", "errors_rms", "seed", "n_turns")
#: the bunch's centroid against one particle at TL2's last BPM [mm]: sigma_x / sqrt(1000) is a few um
CENTROID_MM = 0.02

failures = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        failures.append(what)


def proxy(name):
    p = tango.DeviceProxy(name)
    p.set_timeout_millis(60000)
    return p


inj, tl_bpm, ring_bpm, quadrupole = proxy(INJECTION), proxy(TL_BPM), proxy(RING_BPM), proxy(TL_QUADRUPOLE)


def shot(timeout=300):
    """fire and wait until the ring tracked it; the time it took [s]"""
    count, start = inj.count, time.time()
    inj.Inject()
    while inj.count == count:
        if time.time() - start > timeout:
            raise TimeoutError(f"no shot within {timeout} s")
        time.sleep(0.2)
    return time.time() - start


before = {name: inj.read_attribute(name).value for name in SETTINGS}
try:
    inj.n_particles, inj.jitter_enabled, inj.errors_enabled, inj.n_turns = 1, False, False, 2
    shot()
    one = tl_bpm.XPosSA
    check(inj.n_injected == 1 and inj.survived[-1] == 1, "off: one particle injected, still there")

    inj.n_particles = 1000
    took = shot()
    check(inj.n_injected == 1000, f"bunch of 1000 injected ({took:.1f} s)")
    check(abs(tl_bpm.XPosSA - one) < CENTROID_MM,
          f"{TL_BPM}: the bunch's centroid {tl_bpm.XPosSA:.4f} mm, one particle {one:.4f} mm")
    sums = np.asarray(ring_bpm.SumDDC)
    check(len(sums) == 2 and 0 < sums[-1] <= 1000, f"{RING_BPM} SumDDC {sums.tolist()}")

    inj.jitter_enabled = True
    shot()
    a = tl_bpm.XPosSA
    shot()
    b = tl_bpm.XPosSA
    check(a != b, f"jitter: {TL_BPM} {a:.4f} -> {b:.4f} mm shot to shot")
    inj.seed = 5
    shot()
    a = tl_bpm.XPosSA
    inj.seed = 5
    shot()
    check(tl_bpm.XPosSA == a, "the same seed: the same shot")

    k = quadrupole.magnetic_strength
    inj.errors_enabled = True
    gradient = json.loads(inj.static_errors)["gradient"]
    check(sorted(name.split("[")[0] for name in gradient) == ["Q10", "Q11", "Q12"]
          and all(v != 0 for v in gradient.values()), f"gradient errors on the final triplet {gradient}")
    shot()
    check(quadrupole.magnetic_strength == k, f"{TL_QUADRUPOLE} setpoint unchanged ({k})")
    print(f"     with errors: {inj.n_injected} injected, {inj.survived[-1]:.0f} at the end")

    try:
        inj.n_particles = 0
        check(False, "n_particles 0 refused")
    except tango.DevFailed:
        check(inj.n_particles == 1000, "n_particles 0 refused, nothing changed")
finally:
    for name, value in before.items():
        inj.write_attribute(name, value)
    shot()

print("failures:", len(failures))
sys.exit(1 if failures else 0)
