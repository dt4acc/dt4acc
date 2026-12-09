# BESSY II injection twin: transfer line and storage ring together

To start, use and test the BESSY II twins: [user guide](../bessyii/README.md).

The transfer line twin (`../bessytl`) and the storage ring twin (`../bessyii`)
in one IOC, with the beam handed from the line to the ring.

**Which injection.** At BESSY II the *injection line* is the line from the LINAC to the
booster. This twin does not model it. "Injection" here is the injection into the storage
ring: the beam extracted from the booster passes the *transfer line* (booster -> storage
ring) and enters the ring at the septa. So the twin's parts are named after what they
are: the transfer line's PVs are the transfer line twin's (devices by machine name, model
under `TL:`), and only the hand over into the ring is `INJ:`.

## How they are put together

* **Two models, two submachines.** As in MML (where a transfer line is a
  submachine of its own, next to the storage ring), each keeps its devices,
  its lookup tables and its simulation engine: the ring computes its closed
  orbit and tunes, the line its trajectory and optics from the entering beam.
* **Stages.** As in LUME's `StagedModel`: the beam leaving the first model is
  the beam entering the second. Each element belongs to one model only, and
  the element where the beam is handed over belongs to the downstream one:
  the line ends at the septum exit (after `SEK2D1R`); the screen `FOMZ2D1R`
  and the kickers `KIK3D1R`, `KIK4D1R` are the ring's.
* **Hand over** (`handover.py`): the centroid leaving the line (line frame,
  a 6D state), plus the injection geometry, is the injected beam at the ring's
  `MSEPEXIT`. The geometry is a difference state (x, x', y, y', delta, ct): the
  line's reference against the ring's at the septum exit; delta is a momentum
  offset of the injected beam (e.g. a booster energy that differs from the
  ring's). The injected beam is tracked from `MSEPEXIT` for `n_turns`
  (dt4acc-lib's turn by turn tracking starts at that element: turn 1 begins
  there) and read at the ring's BPMs.
* **Injection on demand**: a shot is fired by writing 1 to `INJ:trigger`,
  as at the machine, where the injection timing fires the booster extraction
  and triggers the single pass and turn by turn acquisition of the BPMs:

  | | follows every change | shows the beam only at a shot, keeps it until the next |
  |---|---|---|
  | transfer line | model: `TL:beam:orbit:*`, `TL:beam:twiss:*`, `TL:ORBITCC:rdModel` | monitors: `<bpm>:signal:sa:X` / `Y`, screens `<screen>:image` (and `x`, `y`, `sigma:*`), `TL:ORBITCC:rdBpm` (the line carries beam only during a shot) |
  | storage ring | stored beam: closed orbit, its BPMs' `<bpm>:signal:sa:*`, `ORBITCC:rdBpm`, optics | injected beam: `INJ:*`, `<bpm>:signal:tbt:X` / `Y` (turn by turn, triggered by the injection) |

  A shot reads the line as it is when fired, so a change followed at once by
  a trigger is seen. Changes of `INJ:geometry:*`, `INJ:n_turns` and
  `TL:beam:emittance:*` act at the next shot. Nothing is injected at start up:
  `INJ:count` is 0 until the first trigger. A trigger that arrives while a
  shot is computed is merged into one more shot.
* **Turns, not shots**: `INJ:n_turns` is how many turns in the ring *each shot*
  tracks the injected beam, i.e. the length of the turn by turn data
  (`INJ:tbt:*`, `<bpm>:signal:tbt:*`). The number of shots is `INJ:count`.
* **Shots from a client** (`mockup.py`, `InjectionMockup`): the twin injects one
  shot per trigger, as the machine per injection timing event. Shooting
  repeatedly, e.g. at a repetition rate as while filling or at top up, is the
  timing's job, so it is a client of the twin, distributed with it:

  ```bash
  DT4ACC_PREFIX=BI dt4acc_bessyii_injection_mockup --shots 10 --rate 1   # 10 shots at 1 Hz
  ```

  ```python
  from dt4acc.custom_facility.bessyii_injection.mockup import InjectionMockup
  InjectionMockup(prefix="BI").shots(10, rate=1.0)
  ```

  Each shot waits until the twin has computed it, so none is merged.

## Run

```bash
python src/dt4acc/custom_facility/bessyii_injection/run_bessyii_injection_twin.py
```

PVs, prefixed with `DT4ACC_PREFIX` (`<P>`, default: the user name):

| PVs | what |
|---|---|
| `<P>:Q1PDR:set`, `<P>:beam:orbit:x`, `<P>:ORBITCC:rdBpm`, ... | the storage ring, as the ring twin |
| `<P>:Q1PT:set`, `<P>:Q1MT:Cm:rdbk`, `<P>:BPMZ1T:signal:sa:X`, `<P>:FOMZ1T:image`, ... | the transfer line's supplies, magnets and monitors (up to the septum exit), machine names as in the transfer line twin; they do not clash with the ring's (line names end in T, ring names in R) |
| `<P>:TL:beam:orbit:*`, `<P>:TL:beam:twiss:*`, `<P>:TL:beam:emittance:*`, `<P>:TL:survey:*`, `<P>:TL:ORBITCC:*` | the transfer line's model PVs, the same names as in the transfer line twin (the ring's are without `TL:`) |
| `<P>:INJ:trigger` | write 1 to fire a shot (back at 0 once accepted); repeated shots: `dt4acc_bessyii_injection_mockup` |
| `<P>:INJ:geometry:{x,xp,y,yp,delta,ct}` | the line's reference against the ring's at the septum exit, a difference state [m, rad, 1, m] (writable) |
| `<P>:INJ:n_turns` | turns in the ring each shot tracks the injected beam (1 ... 256, writable); not a number of shots |
| `<P>:INJ:stop_at` | ring element the injected beam ends at, writable: `caput <P>:INJ:stop_at BPMZ5D1R`; empty: none |
| `<P>:INJ:line_exit:{x,xp,y,yp,delta,ct}` | centroid leaving the line, line frame |
| `<P>:INJ:injected:{x,xp,y,yp,delta,ct}` | the injected beam, ring frame, at `MSEPEXIT` |
| `<P>:INJ:tbt:x`, `<P>:INJ:tbt:y`, `<P>:INJ:tbt:names` | position at the ring BPMs: turn 1 at all BPMs, then turn 2, ... [m]; with the BPMs' noise when `noise:bpm:tbt:enable` is on |
| `<P>:<bpm>:signal:tbt:X`, `<P>:<bpm>:signal:tbt:Y` | one ring BPM, turn after turn [mm] |
| `<P>:INJ:survived` | particles still there after each turn |
| `<P>:INJ:count` | shots computed so far (the number of shots) |

## Try it

You need: dt4acc and dt4acc-lib (both `dev/feature/ring-tl-injection` or
later), lat2db (for the transfer line lattice), softioc and p4p (the twin),
EPICS base tools (`caget`, `caput`, `pvget`) and matplotlib (live plot).

**1. Start the twin** (one process: storage ring, transfer line, hand over).
On a shared network keep it on your machine:

```bash
export EPICS_CAS_INTF_ADDR_LIST=127.0.0.1 EPICS_CA_ADDR_LIST=127.0.0.1 EPICS_CA_AUTO_ADDR_LIST=NO
export EPICS_PVAS_INTF_ADDR_LIST=127.0.0.1 EPICS_PVA_ADDR_LIST=127.0.0.1 EPICS_PVA_AUTO_ADDR_LIST=NO
export DT4ACC_PREFIX=BI
python src/dt4acc/custom_facility/bessyii_injection/run_bessyii_injection_twin.py
```

It is up in a few seconds (`BI:INJ:count` answers, 0: no shot yet). Use the same EPICS
variables in every terminal that talks to it.

**2. Watch it** (second terminal): redraws on every shot.

```bash
python scripts/bessyii_injection/live_plot.py
```

1. transfer line: trajectory along the line
2. ring, x: the injected beam at the 123 ring BPMs, turn 1 from 0 to C
   (240 m), turn 2 from C to 2C, ...; dashed: the ring's closed orbit
3. ring, y: the same
4. the beam leaving the line, the geometry, the injected beam, particles left

**3. Inject, change something, inject again** (third terminal), e.g.:

```bash
caput BI:INJ:trigger 1            # a shot: the line's BPMs and the ring's turn by turn data show it
caput BI:H5PT:set 0.4             # transfer line steerer supply [A]: the line's model follows,
caget BI:BPMZ1T:signal:sa:X       #   its BPMs still show the last shot
caput BI:INJ:trigger 1            # the next shot shows the change
caget BI:FOMZ3T:x BI:FOMZ3T:sigma:x   # a screen: beam centre and size [mm] (image: FOMZ3T:image)
caput BI:INJ:geometry:x -0.002    # line axis against ring axis [m]
caput BI:INJ:n_turns 5            # turns tracked in the ring per shot
caput BI:Q1PDR:set 220.64         # ring quadrupole supply [A] (was 218.46)
caput BI:INJ:trigger 1
pvget BI:INJ:injected:x BI:INJ:survived
```

or let `scripts/bessyii_injection/demo.py` do these one by one (it says what to
expect, prints what came out, and puts everything back).

What to expect after the trigger that follows each change (as the twin is
now: entering beam and geometry are placeholders):

| change | transfer line | injected beam | ring BPMs (x rms per turn) |
|---|---|---|---|
| none | on axis | 0 | ~0.01 mm: the beam follows the closed orbit (it differs a little from the ideal axis in 6D) |
| `H5PT:set` 0.4 A | bends from H5MT on, -3.5 mm at 19.7 m | x -1.17 mm, x' +0.66 mrad | 6.0, 5.6 mm: betatron oscillation, a different pattern every turn |
| + `INJ:geometry:x` -2 mm, `xp` 0.1 mrad | unchanged | x -3.17 mm, x' +0.76 mrad | 7.4, 6.6, 6.8, 7.0, 6.6 mm (5 turns) |
| + `Q1PDR:set` +1 % | unchanged | unchanged | 7.8, 9.6 mm, then NaN: the horizontal tune moves from .85 to ~.96, close to an integer; the oscillation grows and the beam hits the (placeholder) vacuum chamber in turn 3 (`INJ:survived` 0) |
| steerer and geometry back to 0 | on axis | 0 | ~0.01 mm again |

![steered: H5PT 0.4 A, geometry -2 mm, 3 turns](docs/steered.png)

Any supply of the line or the ring can be set the same way (lists:
`../bessytl/pv_list.md`, `../bessyii/pv_list.md`); `BI:<bpm>:signal:tbt:X` gives one
ring BPM turn after turn.

All PVs of this twin, by part (ring, transfer line, its model under `TL:`, hand
over): [pv_list.md](pv_list.md) (`scripts/bessyii/dump_twin_pvs.sh` with each of
the injection, ring and transfer line twins running, then
`scripts/bessyii_injection/make_pv_list.py`). `tests/bessyii_injection/test_injection_pvs.py`
checks that the twin serves exactly these PVs.

## Check

```bash
pytest tests/bessyii_injection                                     # no EPICS
DT4ACC_PREFIX=<P> python scripts/bessyii_injection/check_twin.py  # against a running twin
```

Both compare with plain pyAT: the line tracked up to the septum exit, the
ring tracked from `MSEPEXIT` (the ring lattice rotated to start there).
`check_twin.py` and `demo.py` fire their shots with the `InjectionMockup`.

## Not yet known (placeholders)

* **Injection geometry**: 0 (the line's axis on the ring's axis). Needs the
  septum position and angle against the ring axis.
* **Entering beam of the line**: see `../bessytl/README.md`.
* **One particle**: the centroid. The emittance only sets the beam size on the
  transfer line's screens. A bunch tracked into the ring (emittance, energy
  spread of the booster beam) and apertures (so that particles can be lost)
  are next.
* **Kickers**: `KIK1D1R` ... `KIK4D1R` are correctors in the ring lattice,
  but not fired (`KickAngle` 0): no injection bump; the injected beam
  oscillates around the closed orbit.
