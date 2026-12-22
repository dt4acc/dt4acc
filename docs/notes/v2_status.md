# Digital twin Version 2.0: status

What is planned for Version 2.0, what of it is implemented, and which pull
request / commit does it. Keep it up to date: when a PR is merged, add its
merge commit; when an issue is opened, add its number.

Sources:

* `Functional_Specifications_for_digital_twin_brainstorming.pdf` (section 3,
  "Ideas and Opinions for Version 2.0")
* `minutes-30-09-2026-twin-workshop-hzb.md` (twin workshop, HZB, 30.09.2026)

Out of scope here: Version 3.0 (hardware in the loop, power converter
response functions), and the minutes' "further requirements" (time dependent
behaviour of power converters: ramp, overshoot, ringing), which is the same
topic.

Status: **done** (merged), **in review** (PR open), **partial**, **open**
(nothing yet), **needs a user story** (not clear what it shall provide).
Commits are merge commits on `dev/main`; for a PR still in review, its
commits (see *Pull requests in review*). `lib` is dt4acc-lib.

## Overview

| # | Item | Source | Status | PR / commit | Issue |
|---|---|---|---|---|---|
| 1 | Machine complex: BESSY II transfer line + storage ring, tracking from the line into the ring | PDF, minutes | done (BESSY II) | dt4acc#66 `d2d4b55`, #67 `0fd645a`, #68 `85b81a9`; lib#32 `0b370bb`, lib#33 `29bd38d` | |
| 1s | the same for SOLEIL | minutes | partial: TL2 and injection twins; open: the injection geometry (a placeholder) | dt4acc#93 | #72 |
| 1h | hand-over from the line to the ring as a core component, reviewed together with how the ring is organised; now one per facility: `bessyii_injection/handover.py` (EPICS), `soleil_injection/handover.py` (Tango) | review of dt4acc#93 | open | todo in `soleil_injection/handover.py` | |
| 1g | guide: setting up the complex for another facility | minutes | open | | #73 |
| 1a | single machines next to the whole complex | minutes | done | `dt4acc_bessyii`, `dt4acc_bessytl`, `dt4acc_bessyii_injection` (dt4acc#67 `0fd645a`) | |
| 1b | injection line to booster, booster | minutes (optional) | open | | #74 |
| 1c | kicker strength variations, start distribution at injection | PDF (discuss) | needs a user story | | #84 |
| 1u | BESSY II: undulators (gap, phase) and their effect on the beam | request for BESSY II | open | | #86 |
| 2 | Turn by turn data: turns, start vector, start element, where to output | PDF | done | lib#27 `fe31346`, lib#33 `29bd38d` (start_at) | |
| 2a | track an ensemble of particles; BPM centre of mass and sum (particles survived) | minutes | done | lib#27 `fe31346` (survived), BPM `tbt_x` / `tbt_y` / `tbt_sum` (view) | |
| 2b | arbitrary stops for the beam | minutes | done (a single stop, `stop_at`) | dt4acc#109, lib#37 | #75 |
| 2c | fluorescent screens: stop the beam or observe | minutes | done (BESSY II transfer line: observe, out, stop; artificial screen `TL:screen:*`); open in #137: other facilities, the machine's PVs, losses behind a stopping screen (BLMs, #87) | dt4acc#103 `724edd7` (observe), dt4acc#112 `7204d46` (out / observe / stop) | #76 (closed), #137 |
| 2d | fault injection for turn by turn data | minutes | needs a user story | | #84 |
| 2e | kickers (injection, extraction) in turn by turn | minutes | open | | #77 |
| 2f | beam loss monitors: where and when particles are lost | review of dt4acc#71 | partial (in review) | lib#35 `00180b6`: `ParticleLosses` (pyAT's loss map), `compute_track(..., losses=True)`, `BeamSurvival.losses`; BLM PVs: todo in dt4acc#71 `df18a75` (`view.update_beam_survival`) | #87 |
| 3 | Beam current measurement: fixed value, ≈ 0 if the beam is lost | PDF, minutes, dt4acc#33 | in review | dt4acc#71 `369255f`, `466ea37`, `df18a75`; lib#35 `d0efe75`, `00180b6` | #33 |
| 3a | current decay (lifetime) and top-up | minutes | needs a user story | todo in dt4acc#71 `466ea37` | #84 |
| 3b | different lifetimes per bunch; fill pattern | minutes | needs a user story | | #84 |
| 3c | BPM sum signal for the closed orbit (reflecting the current) | minutes | open | turn by turn sum exists (2a); todo in dt4acc#71 `466ea37`: the turn by turn sum shall factor in the beam current | #78 |
| 4 | Pinhole camera: centre x, y and size σx, σy; image of the Gaussian beam from twiss and emittance | PDF, minutes | done (BESSY II: `PINH3FD2L`, `PINH9FD5L`, ring and injection twins); open in #138: the source points, the energy spread term, noise | dt4acc#105 `0bd9e3a` | #79 (closed), #138 |
| 5 | Inputs validated by hardware limits (static: power converter min / max current) | PDF | open | limits in the device data for MLS (dt4acc#69, `range`) | #80 |
| 6 | Different lattices (with errors, with corrections) loaded at run time | PDF | partial | lattice file at start: `DT4ACC_LATTICE_FILE` (`core/bl/handle_lattice.py`); no switch at run time | #81 |
| 7 | Output with noise (BPM readings, pinhole, beam current) | PDF, minutes | open | | #82 |
| 8 | Configuration needs to get better | minutes | needs a user story | | #84 |
| 9 | Mark clearly the PVs only provided by the twin | minutes | done (BESSY II) | dt4acc#64 `4dc7120`, #68 `85b81a9` (`pv_list.md`: column *machine*) | |
| 9a | the same for the other twins | minutes | done | PV wiki (dt4acc_agent `scripts/pv_wiki`: every PV a twin serves, live) | |
| 10 | Improve documentation | minutes | partial | dt4acc#29 `d80c8b1` (published doc), `pv_list.md` | |
| 11 | Better names: ring simulator reset → reinject beam, reinit → reset lattice to nominal | PDF | not planned (decided 2026-10-30) | | |

## Pull requests in review

| PR | What | Commits | Review |
|---|---|---|---|
| lib#34 | polynomial calibrations (MML's amp2k), e.g. the MLS sextupoles | `b85abb0`; review `89ebd75`: `PolynomialCalibration` merged into `PolynomCoefficients` (`polynomial_of` lattice / device, coeffs lowest order first) | changes requested, addressed |
| dt4acc#69 | MLS storage ring twin; needs lib#34 | `82577b9`, `3f103db` (amp2k for every magnet as `PolynomCoefficients(polynomial_of="device")`) | changes requested, addressed |
| lib#35 | beam survival (3) | `d0efe75`; review `00180b6`: tracked with `compute_track`, computations in `bl/beam_survival.py`, `ParticleLosses` | changes requested, addressed |
| dt4acc#71 | beam current PVs (3); needs lib#35 | `369255f`; review `466ea37` (todos: BLMs, screens, decay / top-up, turn by turn sum), `df18a75` | changes requested, addressed |

## Found while implementing (bugs)

| Item | Status | PR / commit | Issue |
|---|---|---|---|
| `beam:orbit:found` never set back to False | in review | dt4acc#71 `369255f` | |
| `simulator_ring:reset` / `reinit` do not refresh the model PVs | in review | dt4acc#71 `369255f` | |
| BESSY II: steerer `<magnet>:Cm:set` raises `KeyError` (no `main_strength_rdbk`); sextupole magnets have no `main_strength` lookup entry (the S1 family and its supply S1PR were missing in the inputs) | in review | branch `dev/feature/issue-83-steerer-sextupole-lookups` | #83 |
| unstable ring (pyAT `AtError`) not handled as failed optics | in review | lib#35 `d0efe75` | |

## Log

* 2026-10-30: document started; status checked against `dev/main` (dt4acc,
  dt4acc-lib) and the issues and PRs of both repositories. Issues #72 - #84
  opened; #86 (BESSY II undulators). Not planned: renaming reset / reinit. Twin only PVs: done with
  the PV wiki.
* 2026-10-30: reviews of lib#34, dt4acc#69, lib#35, dt4acc#71 addressed
  (commits above); beam loss monitors (2f, #87) added from the review of
  dt4acc#71. Tests on z3: dt4acc-lib, dt4acc offline, MLS,
  live BESSY II twin (beam current) pass.
* 2026-12-22: screens (2c, #76) and pinhole cameras (4, #79) done for
  BESSY II, the issues closed; what is left continues in #137 (screens) and
  #138 (pinhole cameras).
