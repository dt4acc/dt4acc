# Digital twin Version 2.0: status

What is planned for Version 2.0, what of it is implemented, and which pull
request / commit does it. Keep it up to date: when a PR is merged, add its
merge commit; when an issue is opened, add its number.

Sources:

* `Functional_Specifications_for_digital_twin_brainstorming.pdf` (section 3,
  "Ideas and Opinions for Version 2.0")
* `minutes-30-09-2026-twin-workshop-hzb.md` (twin workshop, HZB, 30.09.2026)
* requests from the facilities since (marked *request*)

Out of scope here: Version 3.0 (hardware in the loop, power converter
response functions), and the minutes' "further requirements" (time dependent
behaviour of power converters: ramp, overshoot, ringing), which is the same
topic.

Status: **done** (merged), **in review** (PR open), **partial**, **open**
(nothing yet), **needs a user story** (not clear what it shall provide).
Commits are merge commits on `dev/main`; for a PR still in review, its
commits (see *Pull requests in review*). `lib` is dt4acc-lib.

Release: dt4acc 2.0.0a0 (`v2.0.0a0`, `f11a00d`, 2026-12-22) is on PyPI as an
alpha, with the SOLEIL images `v0.4.0-soleil-ring` / `-tl` / `-injection`
(container repository `pyat-tango-digital-twin`) for SOLEIL to test; 2.0.0
after their feedback.

## Overview

| # | Item | Source | Status | PR / commit | Issue |
|---|---|---|---|---|---|
| 1 | Machine complex: BESSY II transfer line + storage ring, tracking from the line into the ring | PDF, minutes | done (BESSY II) | dt4acc#66 `d2d4b55`, #67 `0fd645a`, #68 `85b81a9`; lib#32 `0b370bb`, lib#33 `29bd38d` | |
| 1s | the same for SOLEIL | minutes | partial: TL2 and injection twins (Tango), an injected bunch, shot to shot jitter and static errors of TL2; open: the injection working point (x, x', a placeholder), the septum and the ring's apertures (from SOLEIL), an attribute list, a console script for the injection twin | dt4acc#93 `b8b9f89`, #115 `e87f849`, #135 `9fe8ac7`, #136 `f11a00d` | #72 |
| 1h | hand-over from the line to the ring as a core component, reviewed together with how the ring is organised; now one per facility: `bessyii_injection/handover.py` (EPICS), `soleil_injection/handover.py` (Tango) | review of dt4acc#93 | open | todo in `soleil_injection/handover.py` | |
| 1g | guide: setting up the complex for another facility | minutes | open | | #73 |
| 1a | single machines next to the whole complex | minutes | done | `dt4acc_bessyii`, `dt4acc_bessytl`, `dt4acc_bessyii_injection` (dt4acc#67 `0fd645a`); SOLEIL: ring, TL2 and injection twins each on their own (dt4acc#93 `b8b9f89`) | |
| 1b | injection line to booster, booster | minutes (optional) | open | | #74 |
| 1c | kicker strength variations, start distribution at injection | PDF (discuss) | needs a user story | | #84 |
| 1u | undulators / insertion devices (gap, phase, on / off) and their effect on the beam; BESSY II, and SOLEIL's IDs switched while the twin runs | request (BESSY II, SOLEIL) | open: waits for a pyAT release with atcollab/at#1124 (kickmap store per ID) | | #86 |
| 2 | Turn by turn data: turns, start vector, start element, where to output | PDF | done; SOLEIL (Tango) too, the computation shared by the EPICS and Tango twins | lib#27 `fe31346`, lib#33 `29bd38d` (start_at); dt4acc#92 `389be6c` (SOLEIL) | |
| 2a | track an ensemble of particles; BPM centre of mass and sum (particles survived) | minutes | done | lib#27 `fe31346` (survived), BPM `tbt_x` / `tbt_y` / `tbt_sum` (view) | |
| 2b | arbitrary stops for the beam | minutes | done (a single stop, `stop_at`) | dt4acc#109 `41fc708`, lib#37 `bf0e4fc` | #75 (closed) |
| 2c | fluorescent screens: stop the beam or observe | minutes | done (BESSY II transfer line: observe, out, stop; artificial screen `TL:screen:*`); open in #137: other facilities, the machine's PVs, losses behind a stopping screen (BLMs, #87) | dt4acc#103 `724edd7` (observe), dt4acc#112 `7204d46` (out / observe / stop) | #76 (closed), #137 |
| 2d | fault injection for turn by turn data | minutes | needs a user story | | #84 |
| 2e | kickers (injection, extraction) in turn by turn | minutes | open | | #77 |
| 2f | beam loss monitors: where and when particles are lost | review of dt4acc#71 | partial (in review) | lib#35: `ParticleLosses` (pyAT's loss map), `compute_track(..., losses=True)`, `BeamSurvival.losses`; BLM PVs: todo in dt4acc#71 (`view.update_beam_survival`) | #87 |
| 3 | Beam current measurement: fixed value, ≈ 0 if the beam is lost | PDF, minutes, dt4acc#33 | in review: decided by a placeholder vacuum chamber (±35 × ±15 mm) until the BESSY II aperture lattice is there | dt4acc#71 (`1fbd93a`); lib#35 | #33 |
| 3a | current decay (lifetime) and top-up | minutes | needs a user story | todo in dt4acc#71 | #84 |
| 3b | different lifetimes per bunch; fill pattern | minutes | needs a user story | | #84 |
| 3c | BPM sum signal for the closed orbit (reflecting the current) | minutes | open | turn by turn sum exists (2a); todo in dt4acc#71: the turn by turn sum shall factor in the beam current | #78 |
| 4 | Pinhole camera: centre x, y and size σx, σy; image of the Gaussian beam from twiss and emittance | PDF, minutes | done (BESSY II: `PINH3FD2L`, `PINH9FD5L`, ring and injection twins); open in #138: the source points, the energy spread term, noise | dt4acc#105 `0bd9e3a` | #79 (closed), #138 |
| 5 | Inputs validated by hardware limits (static: power converter min / max current) | PDF | open | limits in the device data for MLS (dt4acc#69 `db2393d`, `range`) | #80 |
| 6 | Different lattices (with errors, with corrections) loaded at run time | PDF | partial: BESSY II ring at run time (`simulator_ring:lattice`); SOLEIL: operation modes, a known set of lattices chosen at start (a restart changes the mode); open: the BESSY II injection twin, the Tango twins at run time, errors and corrections | dt4acc#98 `147898b`, lib#36 `aaa9363`; dt4acc#132 `dd7edc0`, #123 `5dae210` (operation modes) | #81 |
| 7 | Output with noise (BPM readings, pinhole, beam current) | PDF, minutes | partial: BPM readings (slow acquisition and turn by turn), EPICS and Tango twins; open: the pinhole cameras (#138), the beam current (waits for 3), a prefix for the twin's own inputs (`tw:`) | dt4acc#111 `755908b` (EPICS), #113 `0c2ee6d` (Tango) | #82 |
| 8 | Configuration needs to get better | minutes | needs a user story | | #84 |
| 9 | Mark clearly the PVs only provided by the twin | minutes | done (BESSY II) | dt4acc#64 `4dc7120`, #68 `85b81a9` (`pv_list.md`: column *machine*) | |
| 9a | the same for the other twins | minutes | done | PV wiki (dt4acc_agent `scripts/pv_wiki`: every PV a twin serves, live) | |
| 10 | Improve documentation | minutes | done: the documentation site (GitHub Pages), a user guide per facility, the core | dt4acc#29 `d80c8b1`, #107 `023536f` (BESSY II user guide), #118 `ce7199c` (docs CI), #120 `f832e73` (facilities), #121 `d1c45af` (core), #124 `80f357d` (README link) | |
| 11 | Better names: ring simulator reset → reinject beam, reinit → reset lattice to nominal | PDF | not planned (decided 2026-10-30) | | |
| 12 | Closed orbit at 10 Hz: the orbit calculated separately from optics and emittance (for a slow orbit feedback) | request (BESSY II) | in review (drafts) | lib#42, dt4acc#128 | #127 |
| 13 | SOLEIL II commissioning: a twin with a design and an error lattice | request (SOLEIL) | needs a user story | | #126 |

## Pull requests in review

| PR | What | Commits | Review |
|---|---|---|---|
| lib#35 | beam survival (3, 2f) | `d0efe75`; review `00180b6`: tracked with `compute_track`, computations in `bl/beam_survival.py`, `ParticleLosses` | changes requested, addressed |
| dt4acc#71 | beam current PVs (3); needs lib#35 | `369255f`; review `466ea37` (todos: BLMs, screens, decay / top-up, turn by turn sum), `df18a75`; `1fbd93a` (placeholder vacuum chamber) | changes requested, addressed; waits for the BESSY II aperture lattice |
| lib#42 | closed orbit separate from Twiss (12) | `65dc959`, `7830bcf`, `bd7e54d`, `c3e334c` (2.0.0a2) | draft; to be adjusted to lib#44 |
| dt4acc#128 | fast orbit, slow reads in worker processes (12); needs lib#42 | | draft |

## Found while implementing (bugs)

| Item | Status | PR / commit | Issue |
|---|---|---|---|
| `beam:orbit:found` never set back to False | in review | dt4acc#71 `369255f` | |
| `simulator_ring:reset` / `reinit` do not refresh the model PVs | in review | dt4acc#71 `369255f` | |
| BESSY II: steerer `<magnet>:Cm:set` raises `KeyError` (no `main_strength_rdbk`); sextupole magnets have no `main_strength` lookup entry (the S1 family and its supply S1PR were missing in the inputs) | done | dt4acc#104 `b26c9f0` | #83 (closed) |
| unstable ring (pyAT `AtError`) not handled as failed optics | done | lib#44 `785f42d` | |
| SOLEIL ring twin on its own: its server processes keep running when its launcher is killed hard (SIGKILL, Task Manager); a normal stop cleans up | in review | the injection twin's launcher: dt4acc#136 `f11a00d`; `server_manager`: `dev/fix/ring-launcher-killed-hard` (`PR_SET_PDEATHSIG` in `_child`, a job object on Windows) | |
| `scripts/soleil_injection/check_twin.py` gives up at once when its first connection fails: it catches `tango.DevFailed`, pytango raises `AttributeError` | open | | |

## Log

* 2026-10-30: document started; status checked against `dev/main` (dt4acc,
  dt4acc-lib) and the issues and PRs of both repositories. Issues #72 - #84
  opened; #86 (BESSY II undulators). Not planned: renaming reset / reinit. Twin only PVs: done with
  the PV wiki.
* 2026-10-30: reviews of lib#34, dt4acc#69, lib#35, dt4acc#71 addressed
  (commits above); beam loss monitors (2f, #87) added from the review of
  dt4acc#71. Tests on z3: dt4acc-lib, dt4acc offline, MLS,
  live BESSY II twin (beam current) pass.
* 2026-12-22: status checked again against `dev/main` and the issues and PRs
  of both repositories. Screens (2c, #76) and pinhole cameras (4, #79) done
  for BESSY II, the issues closed; what is left continues in #137 (screens)
  and #138 (pinhole cameras). Merged since: lib#34 `360a115` and dt4acc#69
  `db2393d` (MLS), the SOLEIL complex (1s), run-time lattices and operation
  modes (6), BPM noise (7), the documentation site (10). Added: 12 (#127), 13
  (#126) and two bugs found with the SOLEIL images. dt4acc 2.0.0a0 released
  for SOLEIL's tests.
