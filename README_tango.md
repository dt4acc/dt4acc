# dt4acc — TANGO Digital Twin Server (SOLEIL II)

A TANGO-based digital twin of the SOLEIL II storage ring, built on top of pyAT
and the `dt4acc_lib` accelerator model library.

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
            │     Exposes SyncMexecProxy via TCP socket (port 50200).
            │
            ├── TangoServerProcess × N  (one per domain/family)
            │     Each connects to MexecService.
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
dt4acc_soleil_register --register-devices --tango-host localhost:10000 \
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

# The full SOLEIL II lattice: start the device servers one by one
export DT4ACC_TANGO_START_BATCH_SIZE=1

# Lattice and catalogue are mandatory (or DT4ACC_LATTICE_FILE / DT4ACC_ACCELERATOR_SETUP_FILE)
dt4acc_soleil --lattice "$LATTICE" --accelerator-setup-file "$CATALOGUE"
# same as: python -m dt4acc.custom_facility.soleil.run_soleil_twin ...

# Custom TANGO host (wins over TANGO_HOST)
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

Reset reloads the nominal lattice from the `.m` file and restores all magnet
devices to their nominal values within ~1 second.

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

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `DT4ACC_LATTICE_FILE` | none (mandatory unless `--lattice`) | AT lattice file path |
| `DT4ACC_ACCELERATOR_SETUP_FILE` | none (mandatory unless `--accelerator-setup-file`) | dt4acc device catalogue |
| `DT4ACC_TANGO_HOST`, then `TANGO_HOST` | `localhost:10000` | Default of `--tango-host`, which wins over both |
| `DT4ACC_TANGO_START_BATCH_SIZE` | `0` (all at once) | Servers started together; `1` for the full SOLEIL II lattice |
| `DT4ACC_VIEW` | `design` | Command view (`design` or `device`) |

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
│       ├── register_devices.py           ← Tango DB registration (dt4acc_soleil_register)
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