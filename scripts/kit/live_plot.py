"""Live view of a running KIT twin: refreshes from its PVs every second

* closed orbit x / y at the BPMs [mm]
* tunes over time
* beta functions around the ring
* closed orbit around the ring [mm]

Change a supply (caput / pvput, a script, Phoebus) and watch it follow.

    DT4ACC_PREFIX=KT python scripts/kit/live_plot.py [setup.json]
"""
import getpass
import json
import os
import sys
import time
from collections import deque

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.animation import FuncAnimation
from p4p.client.thread import Context

DEFAULT_DIR = os.path.expanduser("~/Documents/dt4acc_config_data_kit")
PREFIX = os.environ.get("DT4ACC_PREFIX", getpass.getuser())
ctx = Context("pva")


def get(name):
    value = ctx.get(f"{PREFIX}:{name}" if PREFIX else name, timeout=5)
    return np.asarray(value, dtype=float) if np.ndim(value) else float(value)


def main(setup_file):
    records = json.load(open(setup_file))
    bpms = [r for r in records if r["type"] == "BPM"]
    quads = [r for r in records if r["type"] == "Quadrupole"]
    s = get("survey:s")
    s_bpm = np.array([s[b["index"]] for b in bpms])
    circ = s[-1]

    fig, ax = plt.subplots(2, 2, figsize=(14, 8.5))
    title = fig.suptitle("")
    t0 = time.time()
    hist_t, hist_qx, hist_qy = deque(maxlen=600), deque(maxlen=600), deque(maxlen=600)

    a = ax[0, 0]
    lbx, = a.plot(s_bpm, np.zeros(len(bpms)), "o-", label="x")
    lby, = a.plot(s_bpm, np.zeros(len(bpms)), "s-", label="y")
    a.axhline(0, color="0.6", lw=0.5)
    a.set(xlabel="s [m]", ylabel="orbit [mm]", title=f"closed orbit at the {len(bpms)} BPMs (SA:X, SA:Y)",
          xlim=(0, circ))
    a.legend(loc="upper right")

    a = ax[0, 1]
    lqx, = a.plot([], [], label=r"$Q_x$ (fractional)")
    lqy, = a.plot([], [], label=r"$Q_y$ (fractional)")
    a.set(xlabel="time [s]", ylabel="tune", title="tunes")
    a.legend(loc="upper left")

    a = ax[1, 0]
    lbetx, = a.plot(s, np.zeros(len(s)), label=r"$\beta_x$")
    lbety, = a.plot(s, np.zeros(len(s)), label=r"$\beta_y$")
    for q in quads:
        a.axvline(s[q["index"]], color="0.88", lw=0.5, zorder=0)
    a.set(xlabel="s [m]", ylabel=r"$\beta$ [m]", title="beta functions (grey: quadrupoles)", xlim=(0, circ))
    a.legend(loc="upper right")

    a = ax[1, 1]
    lox, = a.plot(s, np.zeros(len(s)), label="x")
    loy, = a.plot(s, np.zeros(len(s)), label="y")
    a.axhline(0, color="0.6", lw=0.5)
    a.set(xlabel="s [m]", ylabel="orbit [mm]", title="closed orbit around the ring", xlim=(0, circ))
    a.legend(loc="upper right")

    def fit(axis, *arrays, pad=0.1, floor=1e-3):
        lo = min(np.nanmin(v) for v in arrays)
        hi = max(np.nanmax(v) for v in arrays)
        span = max(hi - lo, floor)
        axis.set_ylim(lo - pad * span, hi + pad * span)

    def update(_):
        try:
            bx = np.array([get(f"{b['name']}:SA:X") for b in bpms])
            by = np.array([get(f"{b['name']}:SA:Y") for b in bpms])
            qx, qy = get("TUNEZR:flq:rdH"), get("TUNEZR:flq:rdV")
            betx, bety = get("beam:twiss:x:beta"), get("beam:twiss:y:beta")
            ox, oy = get("beam:orbit:x") * 1e3, get("beam:orbit:y") * 1e3
        except Exception as exc:
            title.set_text(f"KIT twin {PREFIX!r}: no answer ({exc.__class__.__name__})")
            return
        lbx.set_ydata(bx)
        lby.set_ydata(by)
        fit(ax[0, 0], bx, by, floor=0.02)
        hist_t.append(time.time() - t0)
        hist_qx.append(qx % 1)
        hist_qy.append(qy % 1)
        lqx.set_data(hist_t, hist_qx)
        lqy.set_data(hist_t, hist_qy)
        ax[0, 1].set_xlim(hist_t[0], max(hist_t[-1], hist_t[0] + 10))
        fit(ax[0, 1], np.array(hist_qx), np.array(hist_qy), floor=0.01)
        n = min(len(s), len(betx))
        lbetx.set_data(s[:n], betx[:n])
        lbety.set_data(s[:n], bety[:n])
        fit(ax[1, 0], betx, bety, pad=0.05)
        n = min(len(s), len(ox))
        lox.set_data(s[:n], ox[:n])
        loy.set_data(s[:n], oy[:n])
        fit(ax[1, 1], ox, oy, floor=0.02)
        title.set_text(f"KIT storage ring (KARA) twin, live - tunes {qx:.5f} / {qy:.5f} - "
                       f"{time.strftime('%H:%M:%S')}")

    anim = FuncAnimation(fig, update, interval=1000, cache_frame_data=False)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    plt.show()
    return anim


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(DEFAULT_DIR, "accelerator_setup.json"))
