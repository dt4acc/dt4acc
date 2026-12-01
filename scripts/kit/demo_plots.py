"""Plays with a running KIT twin over its PVs and plots it (for a demo)

1. beta functions around the ring
2. one horizontal and one vertical corrector a step: the orbit change at the BPMs
3. Q1's supply scanned: the tunes follow
4. the closed orbit around the ring with the corrector on

Only the twin's PVs (prefix ``DT4ACC_PREFIX``, default the user name, as the
twin); names from its ``accelerator_setup.json``. Puts all currents back.

    DT4ACC_PREFIX=KT python scripts/kit/demo_plots.py [setup.json] [out.png]
"""
import getpass
import json
import os
import sys
import time

import matplotlib.pyplot as plt
import numpy as np
from p4p.client.thread import Context

DEFAULT_DIR = os.path.expanduser("~/Documents/dt4acc_config_data_kit")
PREFIX = os.environ.get("DT4ACC_PREFIX", getpass.getuser())
ctx = Context("pva")


def pv(name):
    return f"{PREFIX}:{name}" if PREFIX else name


def get(name):
    value = ctx.get(pv(name), timeout=10)
    return np.asarray(value, dtype=float) if np.ndim(value) else float(value)


def put(name, value):
    ctx.put(pv(name), float(value), timeout=30)


def computed(after, timeout=30.0):
    """waits until the twin computed again (its tune counter moved) and settled"""
    start = time.time()
    while get("TUNEZR:count") == after and time.time() - start < timeout:
        time.sleep(0.1)
    time.sleep(1.0)


def set_current(supply, value):
    count = get("TUNEZR:count")
    put(f"{supply}:Current:Setpoint", value)
    computed(count)


def main(setup_file, out_file):
    records = json.load(open(setup_file))
    magnets = [r for r in records if "pc" in r]
    bpms = [r for r in records if r["type"] == "BPM"]
    hcm = next(r for r in magnets if r["family"] == "HCM")
    vcm = next(r for r in magnets if r["family"] == "VCM")
    q1 = next(r for r in magnets if r["family"] == "Q1")["pc"]
    print(f"twin {PREFIX!r}: {len(magnets)} magnets, {len(bpms)} BPMs")

    s = get("survey:s")
    s_bpm = np.array([s[b["index"]] for b in bpms])
    s_quad = [s[r["index"]] for r in magnets if r["type"] == "Quadrupole"]
    circumference = s[-1]

    supplies = [hcm["pc"], vcm["pc"], q1]
    start = {pc: get(f"{pc}:Current:Setpoint") for pc in supplies}
    try:
        # 1. optics
        beta_x, beta_y = get("beam:twiss:x:beta"), get("beam:twiss:y:beta")
        tunes0 = np.array([get("TUNEZR:flq:rdH"), get("TUNEZR:flq:rdV")])

        # 2. orbit response of a corrector step
        def bpm_orbit(plane):
            return np.array([get(f"{b['name']}:SA:{plane}") for b in bpms])

        x0, y0 = bpm_orbit("X"), bpm_orbit("Y")
        set_current(hcm["pc"], start[hcm["pc"]] + 0.5)
        dx = bpm_orbit("X") - x0
        orbit_x_ring = get("beam:orbit:x") * 1e3      # m -> mm, every element
        set_current(hcm["pc"], start[hcm["pc"]])
        set_current(vcm["pc"], start[vcm["pc"]] + 1.0)
        dy = bpm_orbit("Y") - y0
        orbit_y_ring = get("beam:orbit:y") * 1e3
        set_current(vcm["pc"], start[vcm["pc"]])

        # 3. Q1 scan
        steps = np.linspace(-3.0, 3.0, 7)
        tunes = []
        for d in steps:
            set_current(q1, start[q1] + d)
            tunes.append([get("TUNEZR:flq:rdH"), get("TUNEZR:flq:rdV")])
            print(f"  Q1 {d:+.1f} A: tunes {tunes[-1][0]:.5f} {tunes[-1][1]:.5f}")
        tunes = np.array(tunes) % 1
    finally:
        for pc, value in start.items():
            put(f"{pc}:Current:Setpoint", value)
        print("currents back:", ", ".join(f"{pc} {v:.4f} A" for pc, v in start.items()))

    fig, ax = plt.subplots(2, 2, figsize=(14, 8.5))
    fig.suptitle(f"KIT storage ring (KARA) twin, from its PVs - tunes "
                 f"{tunes0[0]:.4f} / {tunes0[1]:.4f}", fontsize=13)

    a = ax[0, 0]
    a.plot(s[:len(beta_x)], beta_x, label=r"$\beta_x$")
    a.plot(s[:len(beta_y)], beta_y, label=r"$\beta_y$")
    for sq in s_quad:
        a.axvline(sq, color="0.85", lw=0.5, zorder=0)
    a.set(xlabel="s [m]", ylabel=r"$\beta$ [m]", title="beta functions (grey: quadrupoles)",
          xlim=(0, circumference))
    a.legend(loc="upper right")

    a = ax[0, 1]
    a.plot(s_bpm, dx, "o-", label=f"x: {hcm['name']} +0.5 A")
    a.plot(s_bpm, dy, "s-", label=f"y: {vcm['name']} +1.0 A")
    a.axvline(s[hcm["index"]], color="C0", ls="--", lw=1)
    a.axvline(s[vcm["index"]], color="C1", ls="--", lw=1)
    a.axhline(0, color="0.6", lw=0.5)
    a.set(xlabel="s [m]", ylabel="orbit change at the BPMs [mm]",
          title=f"orbit response, {len(bpms)} BPMs (dashed: the corrector)", xlim=(0, circumference))
    a.legend(loc="upper right")

    a = ax[1, 0]
    a.plot(steps, tunes[:, 0], "o-", label=r"$Q_x$ (fractional)")
    a.plot(steps, tunes[:, 1], "s-", label=r"$Q_y$ (fractional)")
    a.set(xlabel="Q1 supply: change of current [A]", ylabel="tune",
          title=f"tunes, Q1 scanned (start {start[q1]:.2f} A)")
    a.legend()

    a = ax[1, 1]
    a.plot(s[:len(orbit_x_ring)], orbit_x_ring, label=f"x, {hcm['name']} +0.5 A")
    a.plot(s[:len(orbit_y_ring)], orbit_y_ring, label=f"y, {vcm['name']} +1.0 A")
    a.plot(s_bpm, dx, "o", ms=4, color="C0", label="x at the BPMs")
    a.plot(s_bpm, dy, "s", ms=4, color="C1", label="y at the BPMs")
    a.set(xlabel="s [m]", ylabel="closed orbit [mm]", title="closed orbit around the ring",
          xlim=(0, circumference))
    a.legend(loc="upper right", fontsize=8)

    fig.tight_layout()
    fig.savefig(out_file, dpi=130)
    print("wrote", out_file)


if __name__ == "__main__":
    setup = sys.argv[1] if len(sys.argv) > 1 else os.path.join(DEFAULT_DIR, "accelerator_setup.json")
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(DEFAULT_DIR, "kit_twin_demo.png")
    main(setup, out)
