# SOLEIL II digital twin: user guide

Start, use and test the SOLEIL II twins on Tango: which device to move, what to read,
BPMs, injection, beam loss. Numbers in "you should see" were read from running twins
(dt4acc `99c07b6`, lattice V3635, z3 cluster, 2026-11-30).

1. [Which twin](#1-which-twin)
2. [Start it](#2-start-it)
3. [First five minutes: move a magnet, see the result](#3-first-five-minutes-move-a-magnet-see-the-result)
4. [BPMs](#4-bpms)
5. [Injection: from TL2 into the ring](#5-injection-from-tl2-into-the-ring)
6. [Beam loss: Reset and Reinit](#6-beam-loss-reset-and-reinit)
7. [Test the twin](#7-test-the-twin)
8. [Known limits](#8-known-limits)
9. [Where to read more](#9-where-to-read-more)

## 1. Which twin

| twin | what it has | start (Python) | container |
|---|---|---|---|
| ring | storage ring alone | `dt4acc_soleil` | - |
| TL2 | transfer line booster -> ring alone | `dt4acc_soleil_tl2` | - |
| injection | ring + TL2 + the beam handed over | `python -m dt4acc.custom_facility.soleil_injection.run_soleil_injection_twin` | `soleil-injection` image |

Start with the **injection** twin from the container: it has everything (ring, TL2, the
shot), in one step. Use the ring or TL2 alone from Python, e.g. for tests.

All twins are Tango device servers: they need a **Tango database** (section 2), and any
Tango client talks to them (Jive, PyTango, ...). Devices have SOLEIL's names
(`AN01-AR/DG-EPOS/BPM.02`, `LT2/EM-COR/COR.H.05`, ...).

## 2. Start it

### What you need

| what | why | where from |
|---|---|---|
| Apptainer (or SingularityCE), Linux | runs the images | your distribution |
| a Tango database | the twin's devices are registered and found there | SOLEIL's `tango_db` image, below |
| SOLEIL's data files | not in the repository nor the images | SOLEIL, in `~/Documents/dt4acc_config_data` |
| a Tango client | to look at the devices | Jive, PyTango |

```text
~/Documents/dt4acc_config_data/
    SOLEIL_II_V3635_STAB_SYM1_SB3_MULT7_4SX60_V001_Nomenclature.m   ring lattice
    SOLEIL_II_V3635_..._V001.yaml                                    SOLEIL's database (to make the device list)
    accelerator_setup.json                                          ring device list (generated, below)
    soleilii-tl/
        tl2_lattice_uuid.json                                       TL2 lattice
        tl2_database.yaml                                           TL2 devices
        twiss_in.yaml                                               beam entering TL2
        accelerator_setup.json                                      TL2 device list (generated at first start)
```

### The ring's device list, from SOLEIL's YAML

The twin makes a Tango device for each controllable magnet, BPM and cavity of the ring's
device list. Magnets marked `Controllable: false` in SOLEIL's YAML (the permanent magnets)
stay in the lattice but get **no device**. Generate the list once per lattice, in the data
folder (with the image, or from Python, which needs `pip install pymongo`):

```bash
cd ~/Documents/dt4acc_config_data
apptainer exec soleil-injection-twin.sif python3 -m dt4acc.custom_facility.soleil.yml2json_soleil \
    SOLEIL_II_V3635_STAB_SYM1_SB3_MULT7_4SX60_V001.yaml accelerator_setup.json
```

You should see `Generated 2150 magnet entries` (V3635: 685 of them not controllable). After
a new list, start against a **fresh** Tango database: an older one still has the devices
registered before.

### The Tango database

In a terminal of its own, from an empty folder (it keeps `tango_database.db` there; one of
an older image gives `Incompatible SQLite schema`):

```bash
mkdir -p ~/soleil-tango-db && cd ~/soleil-tango-db
apptainer run oras://registry.synchrotron-soleil.fr/software_control_system_public/tango_db
```

### A. With the container (Apptainer)

```bash
apptainer pull soleil-injection-twin.sif \
  oras://registry.hzdr.de/hzb/digital-twins/accelerator/containers/pyat-tango-digital-twin:soleil-injection-v0-3-3-soleil-injection.3837358
export TANGO_HOST=localhost:10000
apptainer run soleil-injection-twin.sif
```

`v0.3.3` is dt4acc `99c07b6`, dt4acc-lib `bf0e4fc`; the project's container registry lists
newer ones. At the first start in a database it generates TL2's device list if missing and
registers the devices, then starts the twin. Data elsewhere: `--ring-lattice`,
`--ring-setup`, `--tl-lattice`, `--tl-setup`, `--tl-twiss-in`, and `--bind <folder>` if the
container does not see it (your home it sees). More: the container repository's
`README-soleil-injection.md`.

### B. From Python

Python 3.10 or later, PyTango 10 but not 10.1:

```bash
python3 -m venv venv && source venv/bin/activate
pip install "dt4acc-lib @ git+https://github.com/dt4acc/dt4acc-lib.git" \
            "dt4acc[tango,test] @ git+https://github.com/dt4acc/dt4acc.git" pymongo
export TANGO_HOST=localhost:10000
```

Register once per database, then run (from a clone, the same modules work as scripts, e.g.
in PyCharm):

| twin | register | run |
|---|---|---|
| ring | `python -m dt4acc.custom_facility.soleil.register_devices --register-devices` | `dt4acc_soleil` |
| TL2 | `python -m dt4acc.custom_facility.soleil_tl2.register_devices --register-devices` | `dt4acc_soleil_tl2` |
| injection | `python -m dt4acc.custom_facility.soleil_injection.register_devices` | `python -m dt4acc.custom_facility.soleil_injection.run_soleil_injection_twin` |

TL2's device list is made once with `python -m dt4acc.custom_facility.soleil_tl2.yml2json_soleil_tl2`
in `soleilii-tl`. Ring and TL2 alone register the same simulator device: give each its own
database (the injection twin uses one and renames TL2's).

### Is it up? Stop it

The ring runs over 130 device servers: start up takes about a minute (on the first start in
a database a few minutes more). It is ready when the log says `All Tango processes ready`
(the injection twin: twice, ring and TL2). Then:

```python
import tango
tango.DeviceProxy("simulator/ringsimulator/ringsimulator").state()   # ON
```

Stop: Ctrl+C in the twin's terminal; all its processes end with it.

## 3. First five minutes: move a magnet, see the result

Write a magnet's `magnetic_strength`, read what follows. The ring's model takes about
**20 s** to follow a write, TL2 1 to 2 s. Jive: refresh, the arrays are not polled.

```python
import tango
steerer = tango.DeviceProxy("AN01-AR/EM-COR/SHF.01-CDLH.01")
bpm = tango.DeviceProxy("AN01-AR/DG-EPOS/BPM.02")
print(bpm.XPosSA)                       # 0.0 mm
steerer.magnetic_strength = 2e-5        # rad: a kick of 20 urad
# ~20 s later
print(bpm.XPosSA)                       # +0.198 mm
steerer.magnetic_strength = 0.0
```

| write | units | look at | you should see |
|---|---|---|---|
| ring steerer `AN01-AR/EM-COR/SHF.01-CDLH.01` = `2e-5` | rad | `AN01-AR/DG-EPOS/BPM.02` `XPosSA` [mm] | 0.000 -> +0.198 |
| TL2 steerer `LT2/EM-COR/COR.H.01` = `1e-4` | rad | `simulator/tlsimulator/tlsimulator` `orbit_x` at once; TL2's BPMs at the next shot (section 5) | up to 0.56 mm on TL2's BPMs |

Set each back before the next.

**The ring's strengths are integrated** (SOLEIL's convention, AT's normalisation): the
lattice coefficient times the magnet's length, steerers their kick angle [rad], quadrupoles
K1 L [1/m], sextupoles K2 L / 2, octupoles K3 L / 6. The main quadrupoles and the bends are
permanent magnets: no device. **TL2**: steerers [rad], quadrupoles K [1/m^2].
Nominal tunes of the ring (V3635): 54.2014, 18.3013.

What else to read, on `simulator/ringsimulator/ringsimulator` (TL2:
`simulator/tlsimulator/tlsimulator`):

| attribute | what |
|---|---|
| `orbit_x`, `orbit_y` | closed orbit at every element [m] (TL2: its trajectory) |
| `beta_x`, `alpha_x`, `nu_x` (and `y`) | optics at every element; tunes: `nu_x[-1] / 2 pi` |
| `xi_x`, `xi_y` | chromaticity (TL2: NaN) |
| `State()`, `Status()` | ON, or ALARM after a beam loss (section 6) |

All of a kind: `tango.Database().get_device_exported_for_class("BPMDevice")`, or Jive.

## 4. BPMs

As the Libera Brilliance+ electronics of SOLEIL II, positions in mm, X horizontal, Y vertical:

| data source | positions | sum | the twin serves |
|---|---|---|---|
| SA: slow acquisition (orbit, SOFB) | `XPosSA`, `YPosSA` | `SumSA` | the closed orbit (TL2: the last shot); sum 1 with beam, else 0 |
| FA: fast acquisition (FOFB) | `XPosFA`, `YPosFA` | `SumFA` | as SA |
| DDC: turn by turn | `XPosDDC`, `YPosDDC` | `SumDDC` | the last shot, turn after turn (ring); sum: the particles still there |
| TDP: turn by turn | `XPosTDP`, `YPosTDP` | `SumTDP` | as DDC |

`DDBufferSize`: turns, one setting for all BPMs. `x`, `y`: the model [m]. The sums are not
yet scaled to a beam current.

### BPM readings with noise

Off at start. On the simulator device (the ring's for the ring's BPMs, TL2's for TL2's):

```python
sim = tango.DeviceProxy("simulator/ringsimulator/ringsimulator")
sim.bpm_noise_sa_sigma = 0.005      # mm (default 0.001)
sim.bpm_noise_sa_enable = True      # XPosSA / YPosSA (and FA) get Gaussian noise
sim.bpm_noise_tbt_enable = True     # XPosDDC / YPosDDC (and TDP), default 0.01 mm
sim.bpm_noise_sa_enable = False     # exact again
```

A change acts at once; then each BPM draws new noise with each new orbit (about once a
second) or shot. The model (`orbit_*`, `x`, `y`) and the sums stay exact.

### Pinhole cameras

The ring's three cameras, as SOLEIL gave them; their source points are markers of the
lattice from V3636 on (an older lattice: the cameras show no beam, the twin's log says so):

| device | marker |
|---|---|
| `AN08-AR/DG-EMIT/PHC-CAM` | `PHC1` |
| `AN18-AR/DG-EMIT/PHC-CAM` | `PHC2` |
| `AN01-AR/DG-EMIT/MRSV-CAM` | `MRSV` |

Their positions come from the lattice (`SPos`).

The twin's own attributes (not those of SOLEIL's camera devices): `CenterX`, `CenterY`
(the closed orbit there) and `SigmaX`, `SigmaY` (`sqrt(emittance * beta)`), all in mm;
`Image`, a Gaussian spot in the beam's coordinates, `ImageHeight` rows of `ImageWidth`
pixels of `PixelSize` mm (a placeholder: 200 x 200 of 2 um; magnification and resolution
are not modelled); `SPos`. The emittance is the ring simulator's `emittance_x` /
`emittance_y` [m rad], calculated from the lattice after each change (about 0 vertically
without coupling). Without beam: NaN, a dark image.
The list: `custom_facility/soleil/cameras.py`.

## 5. Injection: from TL2 into the ring

Injection twin only. As at the machine, the twin injects when told to:

```python
injection = tango.DeviceProxy("simulator/injection/injection")
injection.n_turns = 128
injection.Inject()                  # a shot; injection.count + 1 when the ring tracked it
print(injection.injected, injection.survived[-1])
print(tango.DeviceProxy("AN01-AR/DG-EPOS/BPM.02").XPosDDC)   # 128 turns [mm]
```

* **A shot** passes TL2 (its BPMs show the trajectory), leaves it at the injection point
  `SD01ICENTER` (`line_exit`), plus `geometry` (`injected`, the ring's frame), and is tracked
  in the ring for `n_turns`: the ring's BPMs' `XPosDDC` / `YPosDDC` / `SumDDC` show it.
* **At once, without a shot:** TL2's trajectory and optics, the ring's closed orbit and its
  BPMs' `XPosSA` / `YPosSA`, tunes.
* **Only at the next shot:** TL2's BPMs, `line_exit`, `injected`, the ring's turn by turn
  data. They keep the last shot's values until the next one; nothing is injected at start up.
* **Settings** `geometry` (x, px, y, py, delta, ct, [m, rad, 1, m]) and `n_turns` (default 2)
  act at the next shot.
* **Beam loss** at injection: `survived` and `SumDDC` drop to 0, `XPosDDC` reads NaN.

### A bunch, jitter and errors (as SOLEIL's injection loss study)

By default a shot is one particle, the centroid, without errors. For injection losses as in
SOLEIL's study (IPAC'26 WEP5008), on the same device:

```python
injection.n_particles = 1000        # a Gaussian bunch, emittances 5 / 0.5 nm rad
injection.jitter_enabled = True     # shot to shot: booster's beam, TL2's kickers and septa
injection.errors_enabled = True     # static: 1 % on the final triplet, roll of the quadrupoles, ...
injection.Inject()
print(injection.n_injected, injection.survived[-1])   # particles injected, still there at the end
print(tango.DeviceProxy("AN01-AR/DG-EPOS/BPM.02").SumDDC)   # particles there, turn after turn
print(injection.static_errors)      # the errors drawn, per element (JSON)

injection.errors_rms = [0.05, 0.2e-3, 4.7e-4]   # e.g. 5 % on the final triplet, as the study
injection.seed = 3                  # another pattern of static errors; also: shots reproducible
injection.n_particles = 1           # back: one particle, as before
injection.jitter_enabled = injection.errors_enabled = False
```

| attribute | default | what |
|---|---|---|
| `n_particles` | 1 | 1: the centroid; more: a Gaussian bunch matched to the beam entering TL2 |
| `emittance` | 5e-9, 0.5e-9 | [m rad], horizontal, vertical |
| `sigma_delta` | 0 | rms energy spread |
| `jitter_enabled`, `jitter_rms` | off; 20 um, 2.5 urad, 2 um, 1 urad, 2e-4, 0.05 mrad | booster's beam x, x', y, y'; amplitude and roll of TL2's kickers and septa, drawn at each shot |
| `errors_enabled`, `errors_rms` | off; 1 %, 0.2 mrad, 4.7e-4 | final triplet's gradient, quadrupoles' roll, pulsed magnets' field, drawn once from `seed` |
| `seed` | 1 | pattern of the static errors; writing it restarts the jitter's sequence |
| `n_injected`, `static_errors` | | read: particles injected at the last shot (not lost in TL2); the errors drawn |

The errors act on the beam only: the setpoints and TL2's model stay the design ones, TL2's
BPMs show the bunch's centroid. A shot of 1000 particles takes about 2 s with 2 turns, about
60 s with 100 turns. No losses show up yet: the MIK, the septum's aperture and the injection
point's geometry are still missing (#114, #77). Test: section 7. Details: [`../soleil_injection/README.md`](../soleil_injection/README.md#bunch-jitter-and-errors).

Inject after a change has settled (TL2 1 to 2 s, the ring about 20 s). What moves what, in
detail: [`../soleil_injection/README.md`](../soleil_injection/README.md).

## 6. Beam loss: Reset and Reinit

When the ring's optics cannot be computed (no closed orbit, e.g. a too large steerer kick),
its simulator goes to **ALARM**, status `Beam loss: optics calculation failed`, and the
orbit and optics read NaN. TL2's simulator does the same if its optics fail.

| command on the simulator | what |
|---|---|
| `Reset` | clears the error, computes again on the lattice **as it is**: first undo the cause (put the magnet back), then `Reset` |
| `Reinit` | reloads the **nominal** lattice, sets every magnet device to its nominal value, computes again; recovers with the cause still written |

Both return within seconds; give the client a timeout above the default 3 s
(`dp.set_timeout_millis(10000)`). The magnet devices (about 2000 on the ring) then show the
lattice's values as they are refreshed, on the ring within 15 s to 2 minutes: the simulator's
`devices_refreshing` is true until all do. A value written to a device meanwhile is kept by
that device; after a write through a power supply, a magnet not yet refreshed may still show
its old setpoint, its readback is right. `devices_refresh_failed` counts the devices that may
show an old value after the last refresh (named in the twin's log). The simulator is ON again
once the optics are back (the ring: up to a minute).

## 7. Test the twin

Against a running injection twin, with the same `TANGO_HOST` (15 checks: shots, what moves
at once and what at the next shot; it puts back what it changes):

```bash
python scripts/soleil_injection/check_twin.py        # from a clone; in the image:
apptainer exec soleil-injection-twin.sif python3 /twin/python/src/dt4acc/scripts/soleil_injection/check_twin.py
```

The bunch, jitter and errors (section 5), the same way, about a minute (it puts the settings
back):

```bash
python scripts/soleil_injection/check_errors.py
```

Without a running twin, on a small line of its own (no SOLEIL data needed):

```bash
pytest tests/test_line_shot.py
```

From a clone, with SOLEIL's files (`DT4ACC_LATTICE_FILE`, `DT4ACC_ACCELERATOR_SETUP_FILE`):

```bash
pytest tests/soleil                     # ring: offline, and against a running ring twin (about 30 min)
pytest tests/tango_tests/test_soleil_injection.py tests/tango_tests/test_soleil_tl2.py
pytest tests/tango_tests/test_turn_by_turn.py    # a run of its own: it starts a device server
```

## 8. Known limits

* **Injection geometry** is 0 at `SD01ICENTER`, a placeholder: absolute numbers of the
  injected beam are not machine values yet.
* **Kickers and septa** do not act on the beam; SOLEIL II's multipole injection kicker (MIK)
  is not modelled yet (#77). Without it a realistic geometry is lost at turn 0.
* **Errors** only of TL2 and the booster's beam (#114); the ring is the design lattice, and
  its apertures (septum, where the beam is lost) are not modelled yet.
* **Sums** count tracked particles, not scaled to a beam current.
* **Supplies** (`--view device`, TL2): no current to strength data yet, the value is the
  magnet's strength.
* **Timing**: the ring's model follows a write in about 20 s; writes to ring magnets wait
  for a long turn by turn run (keep `n_turns` small while steering).

## 9. Where to read more

* [`../soleil_injection/README.md`](../soleil_injection/README.md): the injection twin in
  detail: devices, what moves what, what to take care of
* [`../soleil_tl2/README.md`](../soleil_tl2/README.md): TL2 alone
* [`README_tango.md`](../../../../README_tango.md): the Tango twins in general (Reset,
  Reinit, environment variables, BPM noise)
* container: `README-soleil-injection.md` of the
  [container repository](https://codebase.helmholtz.cloud/digital-twins-for-accelerators/containers/pyat-tango-digital-twin)
