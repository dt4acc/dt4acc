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
- SOLEIL II lattice `.m` file
- SOLEIL II `accelerator_setup.json` (generated from the YAML by `yml2json_soleil.py`)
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

## Step 2 — Prepare the JSON database

If you have updated the YAML lattice file, regenerate the JSON:

```bash
cd src/dt4acc/custom_facility/soleil
python yml2json_soleil.py
# Output: accelerator_setup.json
# Move it to ~/Documents/dt4acc_soleil_twin_data/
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

# Default — uses the standard lattice path:
# ~/Documents/dt4acc_soleil_twin_data/SOLEIL_II_V3635_...m
python -m dt4acc.custom_facility.soleil.run_soleil_twin

# Custom lattice file
python -m dt4acc.custom_facility.soleil.run_soleil_twin \
    --lattice /path/to/SOLEIL_II_lattice.m

# Custom TANGO host
python -m dt4acc.custom_facility.soleil.run_soleil_twin \
    --tango-host tango-db.soleil.fr:10000

# Slower heartbeat (recalculate every 5s instead of 1s)
python -m dt4acc.custom_facility.soleil.run_soleil_twin --heartbeat-period 5

# Disable heartbeat entirely (manual Recalculate only)
python -m dt4acc.custom_facility.soleil.run_soleil_twin --heartbeat-period 0
```

On startup the server prints:

```
SOLEIL twin server starting
  Lattice          : /home/.../SOLEIL_II_V3635_...m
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
| `DT4ACC_LATTICE_FILE` | `~/Documents/dt4acc_soleil_twin_data/SOLEIL_II_...m` | AT lattice file path |
| `DT4ACC_TANGO_HOST` | `localhost:10000` | Overrides `--tango-host` |
| `DT4ACC_VIEW` | `design` | Command view (`design` or `device`) |
| `DT4ACC_TANGO_SERVER_GROUPING` | `family`; `cell` for the SOLEIL twins | Devices per server process: `cell` (an arc and its straight section, `DT4ACCTwin/AN01`), `domain` (`DT4ACCTwin/AN01-AR`) or `family` (`AN01-AR/EM-COR`, the former grouping). `cell` fits SOLEIL's names only: elsewhere the part of the domain before `-` can be the whole machine. Changing it needs a new Tango database (`--force-kill-db`): a twin started with another grouping than the database's stops with an error, as one whose devices are not registered |
| `DT4ACC_TANGO_START_BATCH_SIZE` | `0` | Servers started together (`0`: all at once) |
| `DT4ACC_MEXEC_PORT` | `50200` (`--port`) | MexecService port. On Windows, a port Windows has reserved for Hyper-V / WSL / Docker (`netsh interface ipv4 show excludedportrange protocol=tcp`, WinError 10013) is replaced by a free one, logged by the launcher |
| `DT4ACC_DEVICE_VIEW_READBACK`, `DT4ACC_SUPPLY_READBACK` | unset | `1`: set by a twin's run script through `single_server.enable_device_view_readback()` / `enable_supply_readback()` (TL2, MAX IV), for its server processes; not to be set by hand |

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
│       ├── yml2json_soleil.py            ← YAML → JSON converter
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
    └── yml2json_soleil.py        ← YAML → JSON converter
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