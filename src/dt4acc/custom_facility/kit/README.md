# KIT storage ring (KARA) twin

KARA's storage ring as an EPICS soft IOC (Channel Access and PV Access), on
pyAT through dt4acc-lib.

**KIT's data are not in this repository.** The twin reads them when it starts,
from a directory of its own, and builds everything from them: lattice, device
database (held in memory), liaison and translation managers.

## Data

`DT4ACC_KIT_DATA_DIR` points to a directory holding what KIT's MATLAB Middle
Layer (MML) gives:

| file | what the twin takes from it |
|---|---|
| `*savemml*.mat` (anywhere below; or `DT4ACC_KIT_MAT`) | MML's accelerator object `AO`: families, devices, channel names, setpoint ranges, lattice indices; `AD`; the AT lattice `THEMODEL` (its energy as saved) |
| `anka_magnetconfig.m` (anywhere below, e.g. `Archiv/private/`) | per family the calibration polynomial of `anka_amp2k.m` and its sign |

Nothing else of MML is needed to run the twin. `anka_magnetconfig.m` is
MATLAB code: only what it says per family is read (the coefficients, the
sign, single devices scaled by a factor); a family whose coefficients are not
found stops the twin, nothing is guessed.

## Run

```bash
DT4ACC_KIT_DATA_DIR=~/Documents/dt4acc_config_data_kit dt4acc_kit
DT4ACC_PREFIX= DT4ACC_KIT_DATA_DIR=... dt4acc_kit     # the machine's PV names, no prefix
```

## What is controlled

| MML family | twin | lattice |
|---|---|---|
| Q1 ... Q5 | one supply per family | quadrupoles, `PolynomB[1]` |
| SH, SV1, SV2 | one supply per family | sextupoles, `PolynomB[2]` |
| HCM, VCM | one supply per corrector | correctors, `KickAngle` |
| RF | frequency | the cavities |

Magnets are named `<family>-S<sector>-<NN>` (KIT's MML has no per magnet
names); the lattice element at the device's `AT.ATIndex` gets that name, the
BPMs the name of their channel.

Calibration, as MML's `anka_amp2k.m`: `K = polyval(PolyCoeffs, I) / E`, E in
GeV (a corrector: its kick [rad]); in dt4acc's terms `K * Brho =
polyval(PolyCoeffs * 1e9 / c, I)` (dt4acc-lib's `PolynomCoefficients`,
`polynomial_of="device"`). The current for a strength: the real root within
MML's setpoint range, as `anka_k2amp.m`.

## PVs

Prefixed with `DT4ACC_PREFIX` (`<P>`, default: the user name). Named as MML's
channel names:

| PVs | what |
|---|---|
| `<P>:<supply>:Current:Setpoint`, `<P>:<supply>:Current:Readback` | supply current [A]; a write to `Setpoint` acts, `Readback` follows |
| `<P>:<bpm>:SA:X`, `<P>:<bpm>:SA:Y` | closed orbit at the BPMs [mm] |
| MML's RF channel | RF frequency in MML's hardware unit; acts |
| MML's DCCT channel | beam current (not computed) |

Twin only: magnets (`<P>:<magnet>:Cm:set`, `Cm:rdbk`, `im:I`, `x:set`,
`y:set`), the model (`beam:orbit:*`, `beam:twiss:*`, `survey:*`, tunes,
`ORBITCCP:rdBpm` / `rdModel` over PVA), turn by turn data at the BPMs
(`<P>:<bpm>:signal:tbt:X` / `Y`, `<P>:TBT:*`) and noise on the BPMs
(`<P>:noise:bpm:*`), as the MLS and BESSY II ring twins.

## To be confirmed by KIT

* SV1 and SV2: MML's lattice has one family SV; which magnets each supply
  drives is not in MML's data. The twin assumes SV1 drives the first SV of
  each pair, SV2 the second (`twin_setup.SPLIT_INDICES`). Both use the
  calibration of SV (`anka_magnetconfig.m` knows no SV1 / SV2).

## Not yet

* the dipole supply (BEND): MML converts its current to the beam energy
  (`bend2gev.m`), the bending angle stays; needs an energy setpoint in the twin
* MML forces K to its sign (`physicsSign`) and to 0 below 1 uA of a unipolar
  supply; the twin uses the polynomial as it is
* the machine's names of the turn by turn (`TT:WFX`), tune and
  orbit check PVs

Tests: `tests/kit/test_kit_twin.py`: on a small ring of their own always; on
KIT's data (calibration as `anka_amp2k.m`, design currents within MML's
setpoint ranges, PV names, optics) with `DT4ACC_KIT_DATA_DIR` set.
