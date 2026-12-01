"""Check a running KIT twin against KIT's MATLAB Middle Layer (MML)

MML's answers come from ``kit_twin_oracle.m`` (run with MATLAB on KIT's MML
data: the same lattice and calibration as the twin), a JSON file:

* design: the lattice's magnets -> MML's supply currents (``anka_k2amp``):
  the twin's supply setpoints at start
* conversion: supply currents over MML's setpoint range -> K (``anka_amp2k``):
  the twin's magnets after a write to their supply
* orbit: one horizontal, one vertical corrector a step: the change of the
  closed orbit at the BPMs [mm]
* tune: the model's tunes, and with Q1 +1 A

Writes to the twin's supplies; puts the currents back. Exit code 0 when all agree.

    DT4ACC_PREFIX=... python scripts/kit/check_against_mml.py kit_oracle.json <data dir>/accelerator_setup.json
"""
import argparse
import json
import os
import sys
import time

import numpy as np
from p4p.client.thread import Context

#: relative: MML divides by the beam's energy, dt4acc by its momentum (Brho):
#: (m c^2 / E)^2 / 2, 2e-8 at 2.5 GeV
RTOL = 1e-7
#: tunes (see below)
TUNE_ATOL = 5e-4

failures = []
ctx = Context("pva")
PREFIX = os.environ.get("DT4ACC_PREFIX", "")


def pv(name: str) -> str:
    return f"{PREFIX}:{name}" if PREFIX else name


def get(name: str):
    value = ctx.get(pv(name), timeout=10)
    return np.asarray(value, dtype=float) if np.ndim(value) else float(value)


def put(name: str, value: float):
    ctx.put(pv(name), value, timeout=30)


def check(ok: bool, what: str):
    print(("ok   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        failures.append(what)


def settle(name: str, before, timeout=60.0, quiet=1.0):
    """waits until ``name`` changed from ``before`` and then stays for ``quiet`` s"""
    start = time.time()
    last = get(name)
    while np.array_equal(last, before) and time.time() - start < timeout:
        time.sleep(0.2)
        last = get(name)
    while time.time() - start < timeout:
        time.sleep(quiet)
        now = get(name)
        if np.array_equal(now, last):
            return now
        last = now
    return last


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("oracle", help="kit_twin_oracle.m's JSON")
    parser.add_argument("setup", help="the twin's accelerator_setup.json")
    args = parser.parse_args()
    with open(args.oracle) as fp:
        mml = json.load(fp)
    with open(args.setup) as fp:
        records = json.load(fp)
    magnets = {(r["family"], tuple(r["device"])): r for r in records if "pc" in r}
    bpm_by_device = {tuple(r["device"]): r["name"] for r in records if r["type"] == "BPM"}
    print(f"MML: energy {mml['energy_gev']} GeV, {mml['n_elements']} elements")

    def devices(entry):
        return [tuple(int(v) for v in d) for d in np.atleast_2d(entry["devices"])]

    # design currents: the twin's supplies at start
    design_current = {}
    for family, entry in mml["design"].items():
        if entry.get("error"):
            print(f"     design {family}: MML: {entry['error']}")
            continue
        currents = np.atleast_1d(np.asarray(entry["current"], dtype=float))
        diffs = []
        for device, current in zip(devices(entry), currents):
            record = magnets.get((family, device))
            if record is None:
                continue
            twin = get(f"{record['pc']}:Current:Setpoint")
            design_current[record["pc"]] = twin
            diffs.append(abs(twin - current) / max(abs(current), 1.0))
        if diffs:
            check(max(diffs) < RTOL, f"design currents {family}: {len(diffs)} magnets, max relative "
                                     f"|twin - MML| {max(diffs):.2e}")

    def conversion():
        """supply current -> the magnets' K, over MML's setpoint range: last, as
        a range's ends (e.g. a quadrupole at 0 A) make the ring unstable, the
        twin then waits for a reset"""
        clamped = 0
        for family, entry in mml["conversion"].items():
            if entry.get("error"):
                print(f"     conversion {family}: MML: {entry['error']}")
                continue
            devs, currents = devices(entry), np.asarray(entry["currents"], dtype=float)
            ks = np.atleast_2d(np.asarray(entry["k"], dtype=float))
            # one supply each: its magnets; per-magnet supplies (correctors): the first, last and scaled ones
            by_supply = {}
            for row, device in enumerate(devs):
                record = magnets.get((family, device))
                if record is not None:
                    by_supply.setdefault(record["pc"], []).append((row, record))
            supplies = list(by_supply)
            if len(supplies) > 3:
                scaled = [pc for pc in supplies
                          if not np.allclose(by_supply[pc][0][1]["amp2k"], by_supply[supplies[0]][0][1]["amp2k"])]
                supplies = list(dict.fromkeys([supplies[0], supplies[-1], *scaled]))
            worst = 0.0
            for pc in supplies:
                for j, current in enumerate(currents):
                    first = by_supply[pc][0][1]["name"]
                    before = get(f"{first}:Cm:rdbk")
                    put(f"{pc}:Current:Setpoint", float(current))
                    settle(f"{first}:Cm:rdbk", before, timeout=10)
                    for row, record in by_supply[pc]:
                        twin, ref = get(f"{record['name']}:Cm:rdbk"), ks[row, j]
                        if ref == 0.0 and twin != 0.0:
                            clamped += 1      # MML forces K to its sign / to 0 near 0 A
                            continue
                        worst = max(worst, abs(twin - ref) / max(abs(ref), 1e-12))
                put(f"{pc}:Current:Setpoint", float(design_current.get(pc, 0.0)))
            check(worst < RTOL, f"conversion {family}: {len(supplies)} supplies x {len(currents)} currents, "
                                f"max relative |twin - MML| {worst:.2e}")
        if clamped:
            print(f"     {clamped} points where MML forces K to 0 (its sign, or below 1 uA): not compared")
        # the design currents are back: the twin computes again
        put("simulator_ring:reset", 1)

    # orbit response
    bpm_devices = [tuple(int(v) for v in d) for d in np.atleast_2d(mml["bpm_devices"])]
    bpms = [bpm_by_device[d] for d in bpm_devices]

    def orbit(plane):
        return np.array([get(f"{b}:SA:{plane}") for b in bpms])

    for family, plane, key in (("HCM", "X", "dx_mm"), ("VCM", "Y", "dy_mm")):
        o = mml["orbit"][family]
        record = magnets[(family, tuple(int(v) for v in o["device"]))]
        pc = record["pc"]
        i0 = get(f"{pc}:Current:Setpoint")
        before = orbit(plane)
        first = get(f"{bpms[0]}:SA:{plane}")
        put(f"{pc}:Current:Setpoint", i0 + float(o["delta_current"]))
        settle(f"{bpms[0]}:SA:{plane}", first)
        time.sleep(2)
        delta = orbit(plane) - before
        ref = np.asarray(o[key], dtype=float)
        rel = np.max(np.abs(delta - ref)) / np.max(np.abs(ref))
        check(rel < 1e-3, f"orbit {record['name']} +{o['delta_current']} A: {plane} at {len(bpms)} BPMs, max "
                          f"|twin - MML| / max |MML| {rel:.2e} (MML max {np.max(np.abs(ref)):.4f} mm)")
        put(f"{pc}:Current:Setpoint", i0)
        settle(f"{bpms[0]}:SA:{plane}", get(f"{bpms[0]}:SA:{plane}"), timeout=15)

    # tunes: fractional parts. Open: MML's modeltune differs by 1 - 2e-4 although
    # the orbit response agrees to 2e-8 (the twin: 6D, its RF frequency sets a
    # small momentum offset; 4D it is closer, not equal): a looser tolerance
    def tunes():
        return np.array([get("TUNEZR:flq:rdH"), get("TUNEZR:flq:rdV")]) % 1

    t0 = tunes()
    ref0 = np.asarray(mml["tune"]["design"][:2], dtype=float) % 1
    check(np.allclose(t0, ref0, atol=TUNE_ATOL), f"tunes {t0.round(5).tolist()}, MML {ref0.round(5).tolist()}, "
                                                 f"diff {(t0 - ref0).round(6).tolist()}")
    q1 = sorted({r["pc"] for (fam, _), r in magnets.items() if fam == "Q1"})
    i0 = {pc: get(f"{pc}:Current:Setpoint") for pc in q1}
    count = get("TUNEZR:count")
    for pc in q1:
        put(f"{pc}:Current:Setpoint", i0[pc] + 1.0)
    settle("TUNEZR:count", count)
    t1 = tunes()
    ref1 = np.asarray(mml["tune"]["q1_plus_1A"][:2], dtype=float) % 1
    check(np.allclose(t1, ref1, atol=TUNE_ATOL), f"tunes with Q1 +1 A {t1.round(5).tolist()}, MML "
                                                 f"{ref1.round(5).tolist()}, diff {(t1 - ref1).round(6).tolist()}")
    # the tune change of Q1 +1 A
    check(np.allclose(t1 - t0, ref1 - ref0, atol=TUNE_ATOL),
          f"tune change of Q1 +1 A {(t1 - t0).round(5).tolist()}, MML {(ref1 - ref0).round(5).tolist()}")
    for pc in q1:
        put(f"{pc}:Current:Setpoint", i0[pc])

    conversion()
    print("failures:", len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
