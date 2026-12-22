# dt4acc — TANGO Digital Twin Server (SOLEIL II)

A TANGO-based digital twin of the SOLEIL II storage ring, built on top of pyAT
and the `dt4acc_lib` accelerator model library.

To start and use the SOLEIL twins: the [SOLEIL II user guide](src/dt4acc/custom_facility/soleil/README.md).
This file has the details of the Tango layer.

The transfer line TL2 alone (`src/dt4acc/custom_facility/soleil_tl2/README.md`) and TL2 with the
ring, the beam handed over (`src/dt4acc/custom_facility/soleil_injection/README.md`: how to run,
containers, what moves what, what to take care of) are set up the same way.

Turn by turn data: the BPM devices' `XPosDDC`, `YPosDDC` [mm], `DDBufferSize` (turns, shared by all
BPMs) and the ring simulator's `tbt_*` (`dt4acc.custom_tango.ioc.turn_by_turn`).

---

## Architecture Overview

```
src/dt4acc/custom_facility/soleil/run_soleil_twin.py  ← SOLEIL launch script (facility config)
    │
    └── dt4acc.custom_tango.ioc.server_manager.main()
            │
            ├── MexecService  (mp.Process, daemon)
            │     Loads the AT lattice once from a .m file.
            │     Runs TranslatingCommandExecutionEngine (mexec).
            │     Exposes SyncMexecProxy via TCP socket (port 50200, see DT4ACC_MEXEC_PORT).
            │
            ├── TangoServerProcess × N  (SOLEIL: one per cell, e.g. DT4ACCTwin/AN01)
            │     Each connects to MexecService and asks it what it needs
            │     from the lattice (no pyAT in a server process).
            │     Runs tango.server.run([MultipoleDevice, ...])
            │
            └── calculation-heartbeat-thread
                  Calls RingSimulatorDevice.Recalculate() every second.
                  No lattice writes — zero noise.
```

### Device classes

| Class | JSON type | Attributes |
|---|---|---|
| `MultipoleDevice` | Quadrupole, Sextupole, Octupole | `magnetic_strength`, `magnetic_strength_readback` |
| `HorizontalSteererDevice` | Steerer (CDLH/CDRH) | `x_kick` |
| `VerticalSteererDevice` | Steerer (CDLV/CDRV) | `y_kick` |
| `SkewQuadDevice` | SkewQuadrupole (CQLN/CQLT) | `skew_quad_strength` |
| `CavityDevice` | RFCavity | `frequency` |
| `RingSimulatorDevice` | — | `orbit_x/y`, `beta/alpha/nu_x/y`, `bpm_x/y_attr`, `hor`, `vert`, `reference_frequency` |

### Single virtual device

All physics results are published to one device:

```
simulator/ringsimulator/ringsimulator  (RingSimulatorDevice)
```

Commands: `Recalculate`, `Reset`

---

## Prerequisites

- Python 3.10+
- pyAT, PyTango, `dt4acc_lib` installed in virtualenv
- SOLEIL II lattice `.m` file and the matching dt4acc device catalogue (JSON).
  Both are shipped by the `soleil-ii-lattice` conda package (channel `soleil-dev`):
  `lattices["<STEM>.m"]` and `configurations["dt4acc/<STEM>_dt4acc_tango_pc-family.json"]`.
  The catalogue is generated upstream by `pyaml-soleil generate-dt4acc`
  (`yml2json_soleil.py` is deprecated and will be removed).
- A running Tango database (see below)

---

## Step 1 — Start the Tango Database

The Tango database runs inside an Apptainer container provided by SOLEIL:

```bash
apptainer run oras://gitlab-registry.synchrotron-soleil.fr/software-control-system/containers/apptainer/tango:latest
```

Verify it is reachable:

```bash
export TANGO_HOST=localhost:10000
tango_admin --ping-database
```

---

## Step 2 — Get the lattice and the device catalogue

There is no default path: both files are passed explicitly (`--lattice`,
`--accelerator-setup-file`, or `DT4ACC_LATTICE_FILE`, `DT4ACC_ACCELERATOR_SETUP_FILE`).

```bash
conda install -c https://condaforge.synchrotron-soleil.fr/get/soleil-dev "soleil-ii-lattice>=1.1.0dev11"
STEM=SOLEIL_II_V3636_sym1_SB3_mult9_v001_GMAO_Nomenclature
LATTICE=$(python -c "from soleil_ii_lattice import lattices; print(lattices['$STEM.m'])")
CATALOGUE=$(python -c "from soleil_ii_lattice import configurations; print(configurations['dt4acc/${STEM}_dt4acc_tango_pc-family.json'])")
```

Then register the devices (once per Tango database, and again after a device class change):

```bash
python -m dt4acc.custom_facility.soleil.register_devices --register-devices \
    --lattice "$LATTICE" --accelerator-setup-file "$CATALOGUE"
```

---

## Step 3 — Clean the Tango database (on restart)

When device names or types have changed, wipe all existing dt4acc devices before restarting:

```bash
# Preview what will be deleted (safe — no changes)
python src/dt4acc/custom_facility/soleil/cleanup_tango_db.py --dry-run

# Delete everything
python src/dt4acc/custom_facility/soleil/cleanup_tango_db.py --yes
```

This removes all `MultipoleDevice`, `HorizontalSteererDevice`, `VerticalSteererDevice`,
`SkewQuadDevice`, `CavityDevice`, and `RingSimulatorDevice` registrations, plus their
server entries. Old class names (`MagnetDevice`, `TwissOrbitDevice`, etc.) are also
cleaned up.

---

## Step 4 — Start the digital twin

```bash
# Activate your virtualenv
source venv_acc/bin/activate

# Lattice and catalogue are mandatory (or DT4ACC_LATTICE_FILE / DT4ACC_ACCELERATOR_SETUP_FILE)
dt4acc_soleil --lattice "$LATTICE" --accelerator-setup-file "$CATALOGUE"
# same as: python -m dt4acc.custom_facility.soleil.run_soleil_twin ...

# Custom TANGO host
dt4acc_soleil --lattice "$LATTICE" --accelerator-setup-file "$CATALOGUE" \
    --tango-host tango-db.soleil.fr:10000

# Slower heartbeat (recalculate every 5s instead of 1s), or 0 to disable it
dt4acc_soleil --lattice "$LATTICE" --accelerator-setup-file "$CATALOGUE" --heartbeat-period 5
```

On startup the server prints:

```
SOLEIL twin server starting
  Lattice          : /.../SOLEIL_II_V3636_sym1_SB3_mult9_v001_GMAO_Nomenclature.m
  Accelerator setup: /.../SOLEIL_II_V3636_..._dt4acc_tango_pc-family.json
  TANGO            : localhost:10000
  Recalc period    : 1.0s (no lattice changes)
  MexecPort        : 50200
  View             : design
```

---

## Step 5 — Verify in Jive

Open Jive and browse to:

```
simulator/ringsimulator/ringsimulator
```

- Attributes tab: `orbit_x`, `orbit_y`, `beta_x`, `beta_y`, `hor`, `vert`, ...
- Commands tab: `Recalculate`, `Reset`

Browse to any magnet, e.g.:

```
AN01-AR/EM-COR/SCD.06-CDLV.04   (VerticalSteererDevice)
```

Write `y_kick = 1e-6` and watch `orbit_y` update in `RingSimulatorDevice`.

---

## Reset after beam loss

If the backend enters error state (e.g. after writing a large kick that causes
AT tracking to diverge), the heartbeat will log:

```
WARNING: SimulatorBackend is in error state — call Reset before writing
```

Recover by calling Reset on the simulator device:

```python
import tango
dp = tango.DeviceProxy("simulator/ringsimulator/ringsimulator")
dp.command_inout("Reset")
```

Or from Jive: `simulator/ringsimulator/ringsimulator → Commands → Reset`.

`Reset` clears the error and computes again on the lattice as it is; `Reinit` reloads the
nominal lattice from its file. Both return once the physics engine has done it: about 1 s, on a
slow machine more than Tango's default client timeout of 3 s (`dp.set_timeout_millis(10000)`).
The magnet devices then take the lattice's values in the background. The simulator's
`devices_refreshing` is true until all have (SOLEIL II ring, about 2000 devices: 15 s to 2
minutes, depending on the machine). A value written to a device meanwhile is kept by that
device. After a write through a power supply, a magnet not yet refreshed may still show its
old setpoint; its readback is right. `devices_refresh_failed` counts the devices that may show
an old value after the last refresh (the twin's log names them; -1: the refresh itself failed).

---

## On-demand recalculation

To trigger a fresh twiss/orbit/tune calculation without changing the lattice:

```python
import tango
dp = tango.DeviceProxy("simulator/ringsimulator/ringsimulator")
dp.command_inout("Recalculate")
```

This is useful after a measurement campaign to confirm the current lattice state.

---

## Operation modes

An operation mode is a lattice from a known set: a working point, corrections,
chromaticity, or an error set for a study. On the machine a mode change means
killing the beam and cycling the magnets, so here you start the twin again
with the other mode. The settings are then the new lattice's values.

List the modes in a YAML file, next to the facility's data
(default `~/Documents/dt4acc_config_data/operation_modes.yaml`):

```yaml
modes:
  nominal:
    lattice: SOLEIL_II_V3635_STAB_SYM1_SB3_MULT7_4SX60_V001_Nomenclature.m
    description: the nominal working point
  errors_seed_1:
    lattice: errors/SOLEIL_II_seed_1.m
    description: field errors and misalignments, seed 1
  v3636:
    lattice: SOLEIL_II_V3636_sym1_SB3_mult10_v001_Nomenclature_close_nosplit.m
    accelerator_setup: accelerator_setup_v3636.json
    description: the next lattice version, with its own devices
```

`accelerator_setup` (optional) is the device catalogue that goes with the mode's lattice. It is
used instead of `DT4ACC_ACCELERATOR_SETUP_FILE`, and `--accelerator-setup-file` is then refused
with that mode (as `--lattice`): the catalogue must match the mode's lattice. A mode without it
takes `--accelerator-setup-file` or `DT4ACC_ACCELERATOR_SETUP_FILE`. If it lists other devices,
register them with the same mode before starting:
`python -m dt4acc.custom_facility.soleil.register_devices --mode v3636 --register-devices`.

Relative paths are found next to the modes file, which is read as UTF-8.
There is no default mode: a mode is run only when named with `--mode`.
Quote a mode name that YAML would read as something else (`"on"`, `"off"`,
`"yes"`, `"1"`); a malformed file is refused at start, with the file and mode named.

```bash
dt4acc_soleil --list-modes                    # the modes
dt4acc_soleil --mode errors_seed_1 --accelerator-setup-file "$CATALOGUE"   # that mode's lattice
dt4acc_soleil --modes /path/modes.yaml --mode nominal --accelerator-setup-file "$CATALOGUE"
dt4acc_soleil --mode v3636                    # lattice and catalogue from the mode
```

`--mode` and `--lattice` do not go together. Without `--mode` the twin starts
from `--lattice` (or `DT4ACC_LATTICE_FILE`): there is no default lattice.
The device catalogue has no default either: the mode's own, else
`--accelerator-setup-file` or `DT4ACC_ACCELERATOR_SETUP_FILE`.
The ring simulator device shows what it runs:
`operation_mode` (empty when started from a lattice file alone) and
`lattice_file`.

Insertion devices, switched on and off while the twin runs, are not a mode;
they come with AT's new insertion device interface (#81, #86).

## BPM devices: attributes

As the Libera Brilliance Plus electronics of SOLEIL II, in mm:

| data source | positions | sum | the twin serves |
|---|---|---|---|
| SA: slow acquisition (orbit, SOFB) | `XPosSA`, `YPosSA` | `SumSA` | the closed orbit; sum 1 with a closed orbit, else 0 |
| FA: fast acquisition (FOFB) | `XPosFA`, `YPosFA` | `SumFA` | as SA |
| DDC: turn by turn (Digital Down Conversion) | `XPosDDC`, `YPosDDC` | `SumDDC` | the latest turn by turn result; sum: the particles still there, turn after turn |
| TDP: turn by turn (Time Domain Processing) | `XPosTDP`, `YPosTDP` | `SumTDP` | as DDC |

`DDBufferSize`: the turns tracked, for all BPMs. `x` / `y` [m]: the model. The sums are
not yet scaled to a beam current.

## BPM readings with noise

The BPM devices read the model exactly. To make them read more like real BPMs, switch on
noise on the ring simulator: a random value (Gaussian) is added to each reading. Off at
start.

```python
import tango
sim = tango.DeviceProxy("simulator/ringsimulator/ringsimulator")
sim.bpm_noise_sa_sigma = 0.05     # size of the noise [mm]: 50 um (default 0.001)
sim.bpm_noise_sa_enable = True    # on: every BPM's XPosSA / YPosSA (and FA)
sim.bpm_noise_tbt_enable = True   # on: XPosDDC / YPosDDC (and TDP) (default 0.01 mm)
sim.bpm_noise_sa_enable = False   # off: exact again
```

| attribute of `simulator/ringsimulator/ringsimulator` | what |
|---|---|
| `bpm_noise_sa_enable`, `bpm_noise_sa_sigma` | slow and fast acquisition (`XPosSA` / `YPosSA`, `XPosFA` / `YPosFA`): on / off, size [mm] |
| `bpm_noise_tbt_enable`, `bpm_noise_tbt_sigma` | turn by turn (`XPosDDC` / `YPosDDC`, `XPosTDP` / `YPosTDP`): on / off, size [mm] |

One setting for all BPMs. A change acts at once on the latest readings; after that a BPM
gets new noise with each new orbit (each heartbeat) or turn by turn result. `x` / `y` (m),
the sums and the ring simulator's `orbit_x` / `orbit_y` stay exact. The noise works in m;
the sigma attributes show it in mm. The default sizes are placeholders, not the Libera
electronics' resolution. The EPICS twins have the same (`noise:bpm:...` PVs). All random
numbers of a process come from one generator, seeded once (`dt4acc.core.bl.random_numbers`).
Here each device server is a process of its own: leave `DT4ACC_SEED` unset for the Tango
twin for now, with it every process would draw the same numbers (todo: a stream per process).

---

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `TANGO_HOST` | `localhost:10000` | Tango database host:port |
| `DT4ACC_LATTICE_FILE` | none (mandatory without `--mode` or `--lattice`) | AT lattice file path |
| `DT4ACC_ACCELERATOR_SETUP_FILE` | none (mandatory unless `--accelerator-setup-file` or a mode with its own `accelerator_setup`) | dt4acc device catalogue |
| `DT4ACC_TANGO_HOST` | `localhost:10000` | Overrides `--tango-host` |
| `DT4ACC_TANGO_START_BATCH_SIZE` | `0` (all at once) | Servers started together; `1` (one at a time, slower) only as a fallback if a start fails |
| `DT4ACC_VIEW` | `design` | Command view (`design` or `device`) |
| `DT4ACC_OPERATION_MODES` | `~/Documents/dt4acc_config_data/operation_modes.yaml` | Operation modes file (`--modes`) |
| `DT4ACC_TANGO_SERVER_GROUPING` | `family`; `cell` for the SOLEIL twins | Devices per server process: `cell` (an arc and its straight section, `DT4ACCTwin/AN01`), `domain` (`DT4ACCTwin/AN01-AR`) or `family` (`AN01-AR/EM-COR`, the former grouping). `cell` fits SOLEIL's names only: elsewhere the part of the domain before `-` can be the whole machine. Changing it needs a new Tango database (`--force-kill-db`): a twin started with another grouping than the database's stops with an error, as one whose devices are not registered |
| `DT4ACC_MEXEC_PORT` | `50200` (`--port`) | MexecService port. On Windows, a port Windows has reserved for Hyper-V / WSL / Docker (`netsh interface ipv4 show excludedportrange protocol=tcp`, WinError 10013) is replaced by a free one, logged by the launcher |
| `DT4ACC_DEVICE_VIEW_READBACK`, `DT4ACC_SUPPLY_READBACK` | unset | `1`: set by a twin's run script through `single_server.enable_device_view_readback()` / `enable_supply_readback()` (TL2, MAX IV), for its server processes; not to be set by hand |
| `DT4ACC_LAUNCHER_PID` | set by the launcher | The launcher's pid, for its child processes: a child whose launcher has already ended stops at once (Linux) |

### Stopping

SIGTERM or SIGINT (Ctrl+C; on Windows also CTRL_BREAK_EVENT) stops the launcher and every
process it started, startup included. Killed hard (SIGKILL, a crash, the Task Manager or an
IDE's stop button), the launcher cannot stop them itself: they end with it anyway, through
`PR_SET_PDEATHSIG` on Linux and a job object on Windows
(`custom_tango/ioc/die_with_launcher.py`). Before, they kept running, with the MexecService's
port and the Tango devices still exported. On Linux the launcher forks its children, whatever
Python's default: through Python 3.14's default fork server, they would have the fork server for
parent, which outlives the launcher killed hard.

### Startup footprint

A device-server process imports neither pyAT nor the lattice: it asks the
MexecService for the device → lattice properties table and for converted
values. numpy's BLAS runs one thread in it (`OPENBLAS_NUM_THREADS`,
`OMP_NUM_THREADS`, `MKL_NUM_THREADS` set to 1 unless already set): numpy
otherwise commits about 240 MB per process for one thread per core, which
Windows counts against RAM + page file. With one server per cell the full
SOLEIL II V3636 twin (1844 devices, 22 servers) is ready in 32-36 s on
Linux (0.65 GB) and in about 120 s on a Windows workstation (2.9 GB
committed), all servers started at once.

---

## File layout

```
src/dt4acc/
├── config/
│   └── data/
│       └── querries.py               ← JSON database access
├── custom_facility/
│   └── soleil/
│       ├── run_soleil_twin.py            ← SOLEIL launch script
│       ├── cleanup_tango_db.py           ← wipe Tango DB before restart
│       ├── register_devices.py           ← Tango DB registration
│       ├── yml2json_soleil.py            ← DEPRECATED YAML → JSON converter
│       ├── liasion_translator_setup.py   ← SOLEIL liaison + translator
│       └── soleil_yellow_pages.py        ← SOLEIL element name registry
└── custom_tango/
    └── ioc/
        ├── server_manager.py             ← facility-agnostic process manager
        ├── single_server.py              ← per-process Tango server
        ├── tango_controller.py           ← backend update + queue loop
        └── devices/
            ├── base_magnet_device.py
            ├── multipole_device.py
            ├── steerer_device.py
            ├── skew_quad_device.py
            ├── cavity_device.py
            ├── virtual_devices.py        ← RingSimulatorDevice
            └── tango_device_setup.py     ← DB registration

src/dt4acc/custom_facility/soleil/
    ├── run_soleil_twin.py        ← SOLEIL launch script
    ├── cleanup_tango_db.py       ← wipe Tango DB before restart
    ├── register_devices.py       ← Tango DB registration
    └── yml2json_soleil.py        ← DEPRECATED (use pyaml-soleil generate-dt4acc)
```

---

## Adding a new facility

To run the digital twin for a different facility:

1. Create `src/dt4acc/custom_facility/<facility>/run_<facility>_twin.py` — set `LATTICE_FILE`,
   `LOAD_MANAGERS_FN`, and `HEARTBEAT_PERIOD`.
2. Add `src/dt4acc/custom_facility/<facility>/liasion_translator_setup.py`
   with facility-specific `build_managers()` and `load_managers()`.
3. Create `src/dt4acc/custom_facility/<facility>/<facility>_yellow_pages.py`
   with element name lists.
4. Register any facility-specific addon proxy types in `ADDON_PROXY_REGISTRY`
   inside `load_managers()`.

No core files need to change.