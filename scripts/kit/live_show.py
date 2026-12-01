"""Moves a few supplies of a running KIT twin slowly, to watch in live_plot.py

a horizontal corrector up and back, a vertical one, then the Q1 supply up and
back (the tunes and beta functions follow). Puts all currents back.

    DT4ACC_PREFIX=KT python scripts/kit/live_show.py [setup.json] [pause s]
"""
import getpass
import json
import os
import sys
import time

from p4p.client.thread import Context

DEFAULT_DIR = os.path.expanduser("~/Documents/dt4acc_config_data_kit")
PREFIX = os.environ.get("DT4ACC_PREFIX", getpass.getuser())
ctx = Context("pva")


def sp(supply):
    name = f"{supply}:Current:Setpoint"
    return f"{PREFIX}:{name}" if PREFIX else name


def main(setup_file, pause):
    records = json.load(open(setup_file))
    magnets = [r for r in records if "pc" in r]
    hcm = next(r for r in magnets if r["family"] == "HCM")
    vcm = next(r for r in magnets if r["family"] == "VCM")
    q1 = next(r for r in magnets if r["family"] == "Q1")
    start = {r["pc"]: float(ctx.get(sp(r["pc"]), timeout=10)) for r in (hcm, vcm, q1)}

    def step(record, delta, what):
        ctx.put(sp(record["pc"]), start[record["pc"]] + delta, timeout=30)
        print(f"{time.strftime('%H:%M:%S')}  {record['family']} ({record['pc']}) "
              f"{delta:+.2f} A  {what}", flush=True)
        time.sleep(pause)

    try:
        for d in (0.2, 0.4, 0.6, 0.4, 0.2, 0.0):
            step(hcm, d, "horizontal orbit")
        for d in (0.5, 1.0, 1.5, 1.0, 0.5, 0.0):
            step(vcm, d, "vertical orbit")
        for d in (1.0, 2.0, 3.0, 4.0, 2.0, 0.0):
            step(q1, d, "tunes, beta functions")
    finally:
        for pc, value in start.items():
            ctx.put(sp(pc), value, timeout=30)
        print("currents back", flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(DEFAULT_DIR, "accelerator_setup.json"),
         float(sys.argv[2]) if len(sys.argv) > 2 else 4.0)
