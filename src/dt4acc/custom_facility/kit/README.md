# KIT storage ring (KARA) twin: user guide

KARA's storage ring as an EPICS soft IOC (Channel Access and PV Access), on
pyAT through dt4acc-lib: its supplies, BPMs and RF named as KIT's MATLAB
Middle Layer (MML) names them, the closed orbit, optics, tunes and turn by
turn data computed by the model.

**KIT's data are not in this repository nor in the container.** You keep them
locally; the twin reads two files made from them.

## 1. What you need

| what | why | where from |
|---|---|---|
| KIT's MML data | to make the twin's files, once | KIT: a `*savemml*.mat` file and MML's `anka_magnetconfig.m` |
| the container (Apptainer / SingularityCE) or a Python environment with dt4acc | runs the twin | the project's container registry (`kit-twin-...` tags), or dt4acc and dt4acc-lib from git (section 3 B) |
| an EPICS client | to look at the PVs | `caget` / `pvget`, Phoebus, p4p, pyepics |

MATLAB is **not** needed: the files are made with Python.

## 2. The data folder

Default `~/Documents/dt4acc_config_data_kit` (or `DT4ACC_KIT_DATA_DIR`):

```text
~/Documents/dt4acc_config_data_kit/
    25_gev_savemml.mat           KIT's MML: accelerator object AO, AD, the lattice THEMODEL
    Archiv/private/anka_magnetconfig.m     KIT's MML: the magnets' calibration (anywhere below)
    accelerator_setup.json       the twin's device database (generated, below)
    kit_lattice.json             the twin's lattice, pyAT JSON (generated, below)
```

The twin needs only the two generated files. Keep them local: they are KIT's data.

### Make the twin's files

Once, and again whenever KIT gives new MML data:

```bash
# with the container
apptainer exec kit-twin.sif dt4acc_kit_make_files ~/Documents/dt4acc_config_data_kit
# or from Python
python -m dt4acc.custom_facility.kit.make_accelerator_setup ~/Documents/dt4acc_config_data_kit
```

You should see something like

```text
wrote .../accelerator_setup.json: 108 magnets on 52 supplies, 39 BPMs, 4 cavities
wrote .../kit_lattice.json: 426 elements, 2.4996 GeV
```

A second argument writes the files elsewhere (e.g. to give them to someone
without the MML data). The generator reads the `.mat` file with scipy and only
the calibration of each family out of `anka_magnetconfig.m` (its coefficients,
sign and single devices scaled by a factor): a family whose coefficients it
cannot find stops it, nothing is guessed.

## 3. Run the twin

### A. With the container

```bash
apptainer pull kit-twin.sif oras://registry.hzdr.de/hzb/digital-twins/accelerator/containers/pyat-softioc-digital-twin:<kit-twin tag>
apptainer run kit-twin.sif                                  # files in ~/Documents/dt4acc_config_data_kit
DT4ACC_PREFIX=KT apptainer run kit-twin.sif                 # PV prefix (default: your user name)
apptainer run --bind /data/kit kit-twin.sif --data-dir /data/kit   # files elsewhere
```

The container sees your home; other folders need `--bind`.

### B. From Python

> **Not released yet.** The KIT twin is not in a PyPI release: `pip install
> dt4acc` gives an older dt4acc (0.9.1) without it, and dt4acc-lib 0.9.0 on
> PyPI lacks what the twin needs (turn by turn stops). Until both are
> released, clone the two repositories and install them, the lib first.

```bash
git clone -b dev/main https://github.com/dt4acc/dt4acc-lib.git
git clone -b dev/main https://github.com/dt4acc/dt4acc.git   # until the KIT twin is merged: -b dev/feature/kit-twin
python -m venv venv-kit
source venv-kit/bin/activate
pip install -e ./dt4acc-lib
pip install -e "./dt4acc[epics,kit]"
```

Then, in that environment:

```bash
dt4acc_kit                                            # ~/Documents/dt4acc_config_data_kit
dt4acc_kit --data-dir /data/kit                       # elsewhere
dt4acc_kit --setup my_setup.json --lattice my_lattice.json
```

`DT4ACC_PREFIX` sets the PVs' prefix (default: the user name; empty: KIT's
names as they are, only for a network of its own, never next to the
machine). It ends with its IOC shell (`exit` or Ctrl-D).

## 4. PVs

`<P>` is `DT4ACC_PREFIX`. As MML's channel names:

| PVs | what |
|---|---|
| `<P>:<supply>:Current:Setpoint`, `<P>:<supply>:Current:Readback` | supply current [A]; a write to `Setpoint` acts, `Readback` follows. One supply per quadrupole and sextupole family, one per corrector |
| `<P>:<bpm>:SA:X`, `<P>:<bpm>:SA:Y` | closed orbit at the BPM [mm] |
| `<P>:` + MML's RF channel | RF frequency, in MML's unit; a write acts |
| `<P>:` + MML's DCCT channel | beam current (not computed) |

The names are in `accelerator_setup.json`: supplies `pc`, BPMs and the RF
channel (`rf_pv`, `rf_field`).

Twin only, as the MLS and BESSY II ring twins:

| PVs | what |
|---|---|
| `<P>:<magnet>:Cm:set`, `Cm:rdbk`, `im:I`, `x:set`, `y:set` | one magnet: strength (K, or kick for a corrector), its readback (follows its supply), offsets [m]. Magnets are named `<family>-S<sector>-<NN>` (`Q1-S1-01`, `HCM-S3-01`) |
| `<P>:beam:orbit:*`, `<P>:beam:twiss:*`, `<P>:survey:*` | closed orbit, optics, positions at every element |
| `<P>:TUNEZR:flq:rdH`, `rdV` | tunes (fractional part) |
| `<P>:<bpm>:signal:tbt:X` / `Y`, `<P>:TBT:*` | turn by turn data at the BPMs |
| `<P>:noise:bpm:sa:*`, `<P>:noise:bpm:tbt:*` | noise on the BPMs' readings (off by default) |
| `<P>:simulator_ring:reset`, `reinit` | the simulation's state |

Example (a second shell, the same `DT4ACC_PREFIX`):

```bash
pvget $DT4ACC_PREFIX:TUNEZR:flq:rdH $DT4ACC_PREFIX:TUNEZR:flq:rdV
# a corrector's current, look at the orbit at a BPM
caput $DT4ACC_PREFIX:<HCM supply>:Current:Setpoint 0.1
caget $DT4ACC_PREFIX:<bpm>:SA:X
```

### Demo: watch it live

With the twin running (a second shell, the same `DT4ACC_PREFIX`; needs p4p and matplotlib):

```bash
python scripts/kit/live_plot.py      # a window, refreshed every second: orbit at the BPMs, tunes, beta functions, orbit around the ring
python scripts/kit/live_show.py      # moves a horizontal, a vertical corrector and Q1 step by step, then puts them back
python scripts/kit/demo_plots.py     # the same once, as a picture (kit_twin_demo.png in the data folder)
```

They read the PV names from `accelerator_setup.json` (default the data
folder; give another as first argument) and write to the twin's supplies only.

## 5. How it works

* The device database (`accelerator_setup.json`): one record per magnet with
  its supply (`pc`), lattice element (`index`), MML family and device
  (`family`, `device`), calibration (`amp2k`) and MML's setpoint range
  (`range`); one per BPM, cavity and the beam current.
* Calibration as MML's `anka_amp2k.m`: `K = polyval(amp2k, I) / E`, E in GeV
  (a corrector: its kick [rad]). The current for a strength: the real root of
  the polynomial within MML's setpoint range, as `anka_k2amp.m`.
* The lattice (`kit_lattice.json`): MML's `THEMODEL`, each controlled magnet
  and BPM named as the device database (MML names all magnets of a family
  alike), the 4 cavities `RF-1` ... `RF-4` (one RF channel drives all).

## 6. Check it

```bash
# without KIT's data: a small ring of the tests' own
python -m pytest tests/kit
# with KIT's data: the files, calibration as anka_amp2k, design currents within MML's ranges, PVs
DT4ACC_KIT_MML_DIR=~/Documents/dt4acc_config_data_kit python -m pytest tests/kit
# the container
apptainer test kit-twin.sif
```

Against MML itself (MATLAB with KIT's MML; `dt4acc_agent`'s
`kit_twin_oracle.m`), a running twin: `scripts/kit/check_against_mml.py`
compares the design currents, the conversion over MML's setpoint ranges, the
orbit change of a corrector step and the tunes (with Q1 + 1 A).

What it found (KIT's MML data of 2026-12, mode 21 "2.5 GeV, Low Beta (Simulator)"):

* design currents of all quadrupoles, sextupoles (SH) and correctors, and the
  conversion over MML's setpoint ranges (the weaker corrector of sector 3
  too): as MML's to 2e-8 (relative). MML divides by the beam's energy, dt4acc
  by its momentum (Brho): (m c^2 / E)^2 / 2 = 2e-8 at 2.5 GeV
* closed orbit change of a horizontal (+0.1 A) and a vertical (+0.2 A)
  corrector at all 39 BPMs: as MML's to 2e-8
* tunes (open): 1e-4 off MML's `modeltune` at the design, 3.6e-4 with Q1
  +1 A; the tune change of Q1 +1 A is 1.5 % (H) and 4 % (V) larger in the
  twin. The orbit response agreeing to 2e-8 says the lattice model is MML's;
  the twin computes 6D (its RF frequency sets a momentum offset of 4e-5,
  vertical chromaticity 8.4), 4D it is closer but not equal: how MML's
  modeltune computes its tunes is still to be checked
* MML forces K to 0 near 0 A and to its sign; the twin does not (below)
* SV1 / SV2: MML's own `anka_amp2k` fails ("Unknown family"): nothing to compare

## 7. Limits, to be confirmed by KIT

* **SV1 and SV2**: MML's lattice has one family SV of 16 magnets; which 8 each
  supply drives is not in MML's data. The twin assumes SV1 drives the first SV
  of each pair, SV2 the second. Both use SV's calibration: KIT's
  `anka_magnetconfig.m` knows no SV1 / SV2 (MML's own `anka_amp2k` fails for
  them: "Unknown family").
* **the dipole supply (BEND)** is not controlled: MML converts its current to
  the beam energy (`bend2gev.m`), the bending angle stays. The twin runs at
  the lattice's energy.
* MML forces K to its sign (`physicsSign`) and to 0 below 1 uA of a unipolar
  supply; the twin uses the polynomial as it is (a quadrupole at 0 A: a small
  K of the polynomial's offset, MML: 0).
* turn by turn (`TT:WFX`), tune and orbit check PVs: the twin's names, not yet KIT's.
