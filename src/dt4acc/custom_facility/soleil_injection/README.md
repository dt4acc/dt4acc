# SOLEIL injection twin: TL2 and storage ring together

To start and use the SOLEIL twins: the [user guide](../soleil/README.md). This README has the details.

The TL2 twin (`../soleil_tl2`) and the storage ring twin (`../soleil`) on one Tango
database, with the beam handed from the line to the ring, as the BESSY II injection
twin (`../bessyii_injection`).

## How they are put together

* **Two models, two submachines.** Each twin keeps its devices, its liaison and its
  physics engine, and runs as it does on its own. TL2's simulator device is
  `simulator/tlsimulator/tlsimulator` (`DT4ACC_SIM_DEVICE`, set by this twin only: on
  their own, all twins keep `simulator/ringsimulator/ringsimulator`).
* **Stages.** The beam leaving TL2, plus the injection geometry (a difference state),
  is the beam entering the ring (`handover.py`).
* **Injection point.** TL2 ends at the middle of the injection straight, the ring
  lattice starts at its centre, `SD01ICENTER`. To be confirmed by SOLEIL, as the
  geometry there: a placeholder (no offset) until then, settable at run time.
* **Injection on demand.** As at the machine, where the injection timing fires the shot
  and triggers the BPMs, an injection is fired by the command `Inject` of
  `simulator/injection/injection` (the BESSY II twin's `INJ:trigger`). A shot:
  1. passes TL2: its BPMs show the trajectory as it is now (`Fire` of TL2's simulator,
     whose `shot_x` / `shot_y` they follow: single pass, `DT4ACC_SINGLE_PASS`),
  2. leaves TL2, plus the geometry: `line_exit`, `injected`,
  3. is tracked in the ring (`Inject` of the ring's simulator, `DT4ACC_TBT_ON_DEMAND`):
     start = `injected`, against the closed orbit as it is now; the ring's BPMs'
     `XPosDDC` / `YPosDDC` show it.

  Until the next shot they keep it. What follows every change, as before: TL2's model
  (`orbit_*`, optics of its simulator) and the ring's stored beam (closed orbit, its
  BPMs' `XPosSA` / `YPosSA`, optics). Nothing is injected at start up (`count` 0). The
  twins on their own do not get these settings and behave as before. As in BESSY II,
  kickers and septa do not act on the beam yet (#77).

## Run

Three ways to run them, all need a Tango database, one per set of twins (SOLEIL's
`tango_db` image: `apptainer run oras://registry.synchrotron-soleil.fr/software_control_system_public/tango_db`;
it keeps `tango_database.db` in the folder it starts from, a file of an older image gives
`Incompatible SQLite schema`: start it from another folder).

SOLEIL's files are not in the repository, nor in the containers. Defaults:
`~/Documents/dt4acc_config_data` (ring: lattice `.m`, `accelerator_setup.json`) and its
`soleilii-tl` (TL2: `tl2_lattice_uuid.json`, `tl2_database.yaml`, `twiss_in.yaml`).
Elsewhere: the options of each script (`--help`).

TL2's device database is generated once, in the folder of its files:

```bash
cd ~/Documents/dt4acc_config_data/soleilii-tl
python -m dt4acc.custom_facility.soleil_tl2.yml2json_soleil_tl2
```

Registering is once per Tango database, then the twin starts in about a minute (ring:
over 130 servers); it is ready when the log says `All Tango processes ready`, once per
twin.

| twin | register | run |
|---|---|---|
| ring | `python -m dt4acc.custom_facility.soleil.register_devices --register-devices --tango-host H:P` | `python -m dt4acc.custom_facility.soleil.run_soleil_twin --tango-host H:P` |
| TL2 | `python -m dt4acc.custom_facility.soleil_tl2.register_devices --register-devices --tango-host H:P` | `python -m dt4acc.custom_facility.soleil_tl2.run_soleil_tl2_twin --tango-host H:P` |
| both, with the hand over | `python -m dt4acc.custom_facility.soleil_injection.register_devices --tango-host H:P` | `python -m dt4acc.custom_facility.soleil_injection.run_soleil_injection_twin --tango-host H:P` |

`export TANGO_HOST=H:P` first (the ring's registration reads it). In PyCharm: the same
files as scripts, the same parameters. If one process of the injection twin ends, all end.
If the launcher itself is killed, its twins are stopped too (Linux: `PR_SET_PDEATHSIG`;
Windows: a job object).

In a container, one image per row (`pyat-tango-digital-twin`, `recipies/soleil-*.sdef`), one
step: `apptainer run IMAGE` generates TL2's device database if missing, registers the twin's
devices if they are not in the database yet, then starts the twin (database: `--tango-host H:P`,
else `TANGO_HOST`, else `localhost:10000`). See that repository's README.

## Injecting

The twin injects only when told to, as the machine does on an injection trigger:

* **How:** run the command `Inject` (no argument) of `simulator/injection/injection`, from
  any Tango client. It returns at once; the shot is done when that device's `count` has
  gone up by one (a few seconds for a few turns, longer for many). Use this device's
  `Inject` only: the `Inject` of the ring's simulator and the `Fire` of TL2's are steps of
  the shot, not meant to be called by hand.
* **When:** after every change you want to see on the BPMs, once it has settled (TL2: 1 to
  2 s, the ring: about 20 s, see "What moves what"). Nothing is injected at start up: until
  the first `Inject`, TL2's BPMs read 0 and the ring's `XPosDDC` / `YPosDDC` are empty.
* **What it updates:** TL2's BPMs (`XPosSA` / `YPosSA`), the ring's BPMs' turn by turn data
  (`XPosDDC` / `YPosDDC`), and `line_exit`, `injected`, `survived`, `count`. They keep these
  values until the next `Inject`.
* **What does not wait for it:** TL2's trajectory and optics (`orbit_*`, `beta_*`, ... of
  `simulator/tlsimulator/tlsimulator`) and the ring's stored beam (closed orbit `orbit_*`,
  its BPMs' `XPosSA` / `YPosSA`, tunes): they follow every change, as before.
* **Settings** `geometry` and `n_turns` of `simulator/injection/injection` are used by the
  next `Inject`; writing them injects nothing.

## Devices

All of a kind: `tango.Database().get_device_exported_for_class("BPMDevice")`, or Jive; the full
lists are in the `accelerator_setup.json` of each twin (`name`: the magnet, `pc`: its supply).

| | TL2 | ring (examples) |
|---|---|---|
| BPMs | `LT2/DG-EPOS/BPM.01` ... `BPM.06` | `AN01-AR/DG-EPOS/BPM.02` |
| horizontal steerers | `LT2/EM-COR/COR.H.01` ... `COR.H.05` | `AN01-AR/EM-COR/SHF.01-CDLH.01` |
| vertical steerers | `LT2/EM-COR/COR.V.01` ... `COR.V.04` | `AN01-AR/EM-COR/SHF.01-CDLV.01` |
| quadrupoles | `LT2/EM-QP/QP.01` ... `QP.12` | `AN01-AR/EM-QP/QF01.01` |
| their supplies, `--view device` of TL2 alone | `LT2/AE-COR/COR.H.05`, `LT2/AE-QP/QP.12`, ... | |
| not controlled | bends `LT2/EM-DIP/DIP.01` ... `DIP.04`, kickers `BO-SDE/EM-EP/KEXT.01` ... `KEXT.04`, septa `LT2/EM-EP/SEP-EP.01`, `SEP-MI.01` | bends `AN01-AR/EM-DIP/DNC.01`, ... |

| device | attributes |
|---|---|
| `simulator/injection/injection`: the hand over | see below |
| `simulator/ringsimulator/ringsimulator`: ring | `orbit_x`, `orbit_y` [m], `beta_*`, `alpha_*`, `nu_*`, tunes `hor`, `vert`, chromaticity `xi_x`, `xi_y`, turn by turn `tbt_*`; command `Inject` (used by the shot) |
| `simulator/tlsimulator/tlsimulator`: TL2 | the same along the line: `orbit_*` is its trajectory (the model); tunes and chromaticity NaN, no turn by turn: a line has none. `shot_x`, `shot_y`: the trajectory at the last shot, what its BPMs show; command `Fire` (used by the shot) |
| magnets | `magnetic_strength`: TL2 quadrupoles K [1/m^2], steerers [rad]; the ring's integrated (K1 L, kick angle [rad], ...: `../soleil/README.md`) |
| BPMs | `XPosSA`, `YPosSA`: position [mm] (TL2: at the last shot); ring also `XPosDDC`, `YPosDDC`: turn after turn at the last shot [mm], `DDBufferSize`: turns |
| supplies, `--view device` of the TL2 twin alone | `current_set`, `current_readback` |

`simulator/injection/injection`:

| attribute / command | what |
|---|---|
| `Inject` | command: fire a shot (returns at once; `count` + 1 once the ring tracked it) |
| `geometry` | (x, px, y, py, delta, ct) line against ring at the injection point [m, rad, 1, m], writable; acts at the next shot |
| `n_turns` | turns tracked in the ring, writable (default 2); acts at the next shot |
| `line_exit` | centroid leaving TL2 at the last shot, line frame |
| `injected` | the same in the ring's frame: `line_exit` + `geometry` |
| `n_injected` | particles injected at the last shot (those not lost in TL2) |
| `survived` | particles still there after each turn |
| `count` | shots computed so far |
| `n_particles` | particles of a shot, writable: 1 (default) the centroid, more a Gaussian bunch |
| `emittance` | of the bunch entering TL2 [m rad], horizontal, vertical (default 5e-9, 0.5e-9) |
| `sigma_delta` | rms energy spread of the bunch (default 0) |
| `jitter_enabled`, `jitter_rms` | shot to shot jitter, off by default; rms: booster's beam x [m], x' [rad], y [m], y' [rad], pulsed magnets' amplitude [1] and roll [rad] |
| `errors_enabled`, `errors_rms` | static errors of TL2, off by default; rms: gradient of the final triplet [1], roll of the quadrupoles [rad], field of the pulsed magnets [1] |
| `seed` | pattern of the static errors; writing it restarts the jitter's random sequence |
| `static_errors` | the static errors now, per kind and element (JSON) |

### Bunch, jitter and errors

As SOLEIL's injection loss study (S. Habet et al., IPAC'26, WEP5008, Table 1; #114). The
defaults of the rms values are that study's; all act at the next shot:

| | rms (default) | on |
|---|---|---|
| booster's extracted beam (jitter) | x 20 um, x' 2.5 urad, y 2 um, y' 1 urad | the bunch entering TL2 |
| pulsed magnets' amplitude (jitter) | 2e-4 | each of TL2's kickers and septa |
| pulsed magnets' roll (jitter) | 0.05 mrad | the same |
| final triplet's gradient (static) | 1 % | `QP.10` ... `QP.12` (family `Q10` ... `Q12`; to be confirmed by SOLEIL) |
| quadrupoles' roll (static) | 0.2 mrad | all of TL2's quadrupoles |
| pulsed magnets' field (static) | 4.7e-4 | each of TL2's kickers and septa |

* The bunch is tracked through TL2 once per shot; TL2's BPMs show its centroid. Particles
  lost in TL2 are not injected (`n_injected`); the ring's `SumDDC` / `SumTDP` count those
  left turn after turn.
* The errors act on the beam only: the magnets' setpoints and TL2's model (`orbit_*`, optics)
  stay the design ones, as the operators see them at the machine.
* A shot of 1000 particles takes about 2 s with 2 turns, about 60 s with 100 turns (z3):
  the ring's time grows with particles times `n_turns`.
* Not yet: the MIK (#77), errors of the ring, the injection working point (`geometry`).
* Test: `TANGO_HOST=H:P python scripts/soleil_injection/check_errors.py` against a running
  twin (about a minute, puts the settings back); `pytest tests/test_line_shot.py` without one.

```python
injection.n_particles = 1000
injection.jitter_enabled = True
injection.errors_enabled = True
injection.errors_rms = [0.05, 0.2e-3, 4.7e-4]   # e.g. 5 % on the final triplet
injection.seed = 3                              # another error pattern
injection.Inject()
print(injection.n_injected, injection.survived[-1])
```

## What moves what

After a write allow 1 to 2 s for TL2. For the ring and what is computed from it allow about
20 s: its optics take seconds per cycle, and 5 s were not enough in the tests. Jive: refresh, the
arrays are not polled. "At the next shot": after `Inject` (a shot reads TL2 and the ring as
they are when fired; the ring's closed orbit needs its settling time first).

| write | moves at once | moves at the next shot | stays |
|---|---|---|---|
| TL2 steerer, e.g. `LT2/EM-COR/COR.H.05`, `magnetic_strength` | TL2's `orbit_*` | TL2's BPMs after it, `line_exit`, `injected`, the ring's `tbt_start`, `XPosDDC` / `YPosDDC` | TL2's optics; BPMs before it; the ring's closed orbit (`orbit_*`, `XPosSA`) |
| TL2 quadrupole, e.g. `LT2/EM-QP/QP.12`, `magnetic_strength` | TL2's `beta_*`, `alpha_*`, `nu_*` | `line_exit` and what follows only if the beam is off centre in it | the ring |
| `geometry` | | `injected`, `tbt_start`, `XPosDDC` / `YPosDDC` | TL2 |
| `n_turns` | | length of `XPosDDC` / `YPosDDC`, `survived` | |
| `n_particles`, `emittance`, `sigma_delta`, `jitter_*`, `errors_*`, `seed` | | TL2's BPMs, `line_exit`, `injected`, `n_injected`, the ring's turn by turn data and sums | TL2's model and optics, the setpoints |
| ring steerer, e.g. `AN01-AR/EM-COR/SHF.01-CDLH.01` | ring's `orbit_*`, `XPosSA` | turn by turn data around the new closed orbit | TL2, `line_exit`, `injected` |
| ring quadrupole, e.g. `AN01-AR/EM-QP/QF01.01` | ring's optics, tunes | `XPosDDC` / `YPosDDC`, if the injected beam is off the closed orbit (steer it, or set `geometry`, to see its oscillation change) | TL2, `line_exit`, `injected` |
| TL2 or ring bends, kickers, septa | nothing: not controlled, writes are refused (as the ring on its own) | | |

A first look: `Inject`, then `LT2/EM-COR/COR.H.05`, `magnetic_strength` = `1e-4`, `Inject`
again, then `injected` of `simulator/injection/injection` and `XPosDDC` of
`AN01-AR/DG-EPOS/BPM.02`; `n_turns` = `128` and `Inject` to see the oscillation. Vertical:
`LT2/EM-COR/COR.V.04`, `YPosDDC`. Back: `0`.

## What to take care of

* **Placeholders.** Injection point and `geometry` (0) are not SOLEIL's yet: absolute
  numbers of the injected beam are not machine values.
* **`tbt_offset` of the ring simulator** belongs to the hand over here: each shot sets it
  (injected - closed orbit). To change the beam use `geometry`.
* **`n_turns`** up to 64 * 1024, but tracking runs on the ring's physics engine: writes to
  ring magnets wait for it, and may hit their 30 s timeout during very long runs. Keep it
  small while steering. `DDBufferSize` on a BPM is the same setting, for all BPMs.
* **Beam loss.** `survived` drops to 0 and `XPosDDC` / `YPosDDC` read NaN; put the steerer or
  `geometry` back and `Inject` again after the settling time above. If TL2's optics fail, a
  shot injects nothing (its BPMs read NaN, the ring keeps the last shot's data). If the ring's own optics fail (no closed orbit): `Reset` or `Reinit` on its
  simulator.
* **Units.** BPM attributes `XPos*` / `YPos*` are mm, `orbit_*`, `line_exit`, `injected` m
  and rad, `x`, `y` of a BPM device m. Y is vertical (SOLEIL II's names).
* **Ports.** One database per set of twins, `--tango-host`; the physics engines' ports
  (`--ring-port`, `--tl-port`) differ per run on one machine. On Windows, a port that
  Windows has reserved (Hyper-V, WSL, Docker) is replaced by a free one, logged at the start.
* **Twins alone on one database.** Ring and TL2 alone register the same simulator
  device: use two databases; this twin uses one and renames TL2's.
* **Stale devices.** Delete a twin's servers from the database (or use a new one) when
  changing between layouts.
* **Reading from a client.** `TANGO_HOST` selects the database. A client in plain Python:

```python
import tango
injection = tango.DeviceProxy("simulator/injection/injection")
injection.n_turns = 128
injection.geometry = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
injection.Inject()           # a shot; count + 1 when the ring tracked it
print(injection.injected, injection.survived[-1])
tango.DeviceProxy("LT2/EM-COR/COR.H.05").magnetic_strength = 1e-4
injection.Inject()           # after TL2's settling time
bpm = tango.DeviceProxy("AN01-AR/DG-EPOS/BPM.02")
print(bpm.XPosDDC)
```

## Check

```bash
pytest tests/tango_tests/test_soleil_injection.py tests/tango_tests/test_turn_by_turn.py
TANGO_HOST=H:P python scripts/soleil_injection/check_twin.py   # against a running injection twin
```

The script fires shots and checks that a change of TL2 or the ring reaches the BPMs'
shot data only with the next shot, while the models and the ring's closed orbit follow
at once; it puts back what it changed.
