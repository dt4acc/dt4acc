"""A shot through a transfer line: a bunch, shot to shot jitter and static errors

Independent of the control system and of the facility. The line's model (its
optics, the trajectory its devices show) stays the design one: errors act only
on the beam of a shot, as at the machine, where the magnets' setpoints are what
the operators see and the beam sees the real fields.

* bunch (:class:`BunchSettings`): Gaussian, matched to the beam entering the line
  (``twiss_in``: beta, alpha, dispersion), emittances and energy spread; one
  particle: the centroid only
* jitter (:class:`JitterSettings`), drawn anew at each shot: the centroid
  entering the line (x, x', y, y'), the amplitude and the roll of each pulsed
  magnet (kickers, septa)
* static errors (:class:`StaticErrorSettings`), drawn once from a seed: the
  gradient of some quadrupoles (e.g. a final triplet), the roll of all
  quadrupoles, the field of the pulsed magnets. The same seed gives the same
  pattern, an rms only scales it.

Which elements are pulsed magnets or carry the gradient errors is the facility's
choice (:class:`ErrorElements`, family names).

A shot (:meth:`LineShot.fire`) tracks the bunch once through a copy of the line
with the errors of that shot: the centroid along the line (its BPMs) and the
particles leaving it (NaN: lost in the line).
"""
import math
import warnings
from dataclasses import dataclass, fields, replace
from typing import Dict, List, Optional, Sequence

import at
import numpy as np

#: (x, x', y, y', delta, ct), as ``dt4acc.core.bl.turn_by_turn.COORDINATES``
N_COORDINATES = 6
#: most particles of a shot
MAX_PARTICLES = 100_000


@dataclass(frozen=True)
class BunchSettings:
    #: 1: the centroid only
    n_particles: int = 1
    #: (horizontal, vertical) [m rad]
    emittance: Sequence[float] = (0.0, 0.0)
    #: rms relative energy spread
    sigma_delta: float = 0.0


@dataclass(frozen=True)
class JitterSettings:
    """rms values, drawn at each shot"""

    #: centroid entering the line: x [m], x' [rad], y [m], y' [rad]
    entry: Sequence[float] = (0.0, 0.0, 0.0, 0.0)
    #: relative field of each pulsed magnet
    pulsed_amplitude: float = 0.0
    #: roll of each pulsed magnet [rad]
    pulsed_roll: float = 0.0


@dataclass(frozen=True)
class StaticErrorSettings:
    """rms values, drawn once from ``seed``"""

    seed: int = 0
    #: relative gradient of the ``ErrorElements.gradient`` quadrupoles
    gradient: float = 0.0
    #: roll of all quadrupoles [rad]
    quadrupole_roll: float = 0.0
    #: relative field of each pulsed magnet
    pulsed_field: float = 0.0


@dataclass(frozen=True)
class ErrorElements:
    """family names (``FamName``) of the elements the errors act on"""

    #: pulsed magnets: kickers, septa (dipoles: their bending angle, else their kick angle)
    pulsed: Sequence[str] = ()
    #: quadrupoles with gradient errors (e.g. a final triplet)
    gradient: Sequence[str] = ()


@dataclass
class ShotResult:
    #: centroid at the entrance of each element and the end of the line [m]; NaN: none left
    x: np.ndarray
    y: np.ndarray
    #: (n_particles, 6) leaving the line; NaN rows: lost in the line
    exit: np.ndarray


def _floats(values, n, name):
    values = tuple(float(v) for v in values)
    if len(values) != n:
        raise ValueError(f"{name}: expected {n} values, got {len(values)}")
    return values


def _integer(value, name: str) -> int:
    """``value`` as an int: an integer (2.0 too), not a bool, nothing to round"""
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{name} {value!r}: expected an integer")
    try:
        r = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} {value!r}: expected an integer") from None
    if r != value:
        raise ValueError(f"{name} {value!r}: expected an integer")
    return r


def _check(settings):
    """the settings, checked: finite, rms and emittances not negative"""
    if isinstance(settings, BunchSettings):
        n = _integer(settings.n_particles, "n_particles")
        if not 1 <= n <= MAX_PARTICLES:
            raise ValueError(f"n_particles {n}: expected 1 .. {MAX_PARTICLES}")
        settings = replace(settings, n_particles=n, emittance=_floats(settings.emittance, 2, "emittance"))
    elif isinstance(settings, JitterSettings):
        settings = replace(settings, entry=_floats(settings.entry, 4, "jitter entry"))
    elif isinstance(settings, StaticErrorSettings):
        settings = replace(settings, seed=_integer(settings.seed, "seed"))
    for f in fields(settings):
        value = getattr(settings, f.name)
        for v in (value if isinstance(value, tuple) else (value,)):
            if f.name != "seed" and not (math.isfinite(v) and v >= 0):
                raise ValueError(f"{type(settings).__name__}.{f.name}: expected finite and >= 0, got {value}")
    return settings


def matched_bunch(n: int, beta, alpha, dispersion, emittance, sigma_delta, rng) -> np.ndarray:
    """(n, 6) offsets from the centroid: Gaussian, matched to beta, alpha [x, y], dispersion
    (eta_x, eta_x', eta_y, eta_y'); one particle: none (the centroid)"""
    out = np.zeros((n, N_COORDINATES))
    if n == 1:
        return out
    delta = rng.standard_normal(n) * sigma_delta
    for plane in (0, 1):
        b, a, e = float(beta[plane]), float(alpha[plane]), float(emittance[plane])
        u, v = rng.standard_normal(n), rng.standard_normal(n)
        pos = math.sqrt(e * b) * u
        ang = math.sqrt(e / b) * (v - a * u)
        eta, eta_p = float(dispersion[2 * plane]), float(dispersion[2 * plane + 1])
        out[:, 2 * plane] = pos + eta * delta
        out[:, 2 * plane + 1] = ang + eta_p * delta
    out[:, 4] = delta
    return out


def _indices(lattice: at.Lattice, families: Sequence[str]) -> List[int]:
    wanted = set(families)
    return [k for k, e in enumerate(lattice) if e.FamName in wanted]


def _quadrupoles(lattice: at.Lattice) -> List[int]:
    return [k for k, e in enumerate(lattice) if isinstance(e, at.Quadrupole)]


def _scale_field(element, relative: float) -> None:
    """a dipole's field (its bending angle) or a kicker's kick, by 1 + relative"""
    if relative == 0.0:
        return
    angle = getattr(element, "BendingAngle", None)
    if angle is not None and element.Length > 0:
        polynom_b = np.array(element.PolynomB, dtype=float)
        # field beyond the design bend: the particle is bent by relative * angle more
        polynom_b[0] += relative * angle / element.Length
        element.PolynomB = polynom_b
    elif getattr(element, "KickAngle", None) is not None:
        element.KickAngle = np.asarray(element.KickAngle, dtype=float) * (1.0 + relative)


def _scale_gradient(element, relative: float) -> None:
    if relative == 0.0:
        return
    polynom_b = np.array(element.PolynomB, dtype=float)
    polynom_b[1] *= 1.0 + relative
    element.PolynomB = polynom_b


def _roll(element, angle: float) -> None:
    if angle != 0.0:
        at.tilt_elem(element, angle)


class LineShot:
    """The settings and the shots of one line; all off by default: a shot is the centroid
    through the design line"""

    def __init__(self, elements: ErrorElements = ErrorElements()):
        self.bunch = BunchSettings()
        self.jitter = JitterSettings()
        self.errors = StaticErrorSettings()
        self.elements = elements
        self._rng = np.random.default_rng()
        self._units: Optional[Dict[str, np.ndarray]] = None
        self._units_for = None

    def configure(self, *, bunch: Optional[dict] = None, jitter: Optional[dict] = None,
                  errors: Optional[dict] = None, elements: Optional[dict] = None,
                  jitter_seed: Optional[int] = None) -> None:
        """change some settings (dicts of the fields); all checked before any is taken.
        ``jitter_seed``: the shots' random sequence starts anew from it (reproducible)"""
        new_bunch = _check(replace(self.bunch, **bunch)) if bunch else self.bunch
        new_jitter = _check(replace(self.jitter, **jitter)) if jitter else self.jitter
        new_errors = _check(replace(self.errors, **errors)) if errors else self.errors
        new_elements = replace(self.elements, **{k: tuple(v) for k, v in elements.items()}) if elements else self.elements
        self.bunch, self.jitter, self.errors, self.elements = new_bunch, new_jitter, new_errors, new_elements
        if jitter_seed is not None:
            self._rng = np.random.default_rng(_integer(jitter_seed, "jitter_seed"))

    @property
    def is_trivial(self) -> bool:
        """a shot is the centroid through the design line: nothing to track"""
        j, e = self.jitter, self.errors
        return (self.bunch.n_particles == 1 and not any(j.entry) and j.pulsed_amplitude == 0
                and j.pulsed_roll == 0 and e.gradient == 0 and e.quadrupole_roll == 0 and e.pulsed_field == 0)

    def _static_units(self, lattice: at.Lattice) -> Dict[str, np.ndarray]:
        """unit normal draws of the static errors, one per element, fixed by the seed"""
        key = (self.errors.seed, len(lattice), tuple(self.elements.pulsed), tuple(self.elements.gradient))
        if self._units_for != key:
            rng = np.random.default_rng(self.errors.seed)
            self._units = dict(
                gradient=rng.standard_normal(len(_indices(lattice, self.elements.gradient))),
                quadrupole_roll=rng.standard_normal(len(_quadrupoles(lattice))),
                pulsed_field=rng.standard_normal(len(_indices(lattice, self.elements.pulsed))),
            )
            self._units_for = key
        return self._units

    def static_errors(self, lattice: at.Lattice) -> Dict[str, Dict[str, float]]:
        """the static errors now: per kind, element family name (and index) -> value"""
        units = self._static_units(lattice)
        out = {}
        for kind, indices in (("gradient", _indices(lattice, self.elements.gradient)),
                              ("quadrupole_roll", _quadrupoles(lattice)),
                              ("pulsed_field", _indices(lattice, self.elements.pulsed))):
            rms = getattr(self.errors, kind)
            out[kind] = {f"{lattice[k].FamName}[{k}]": float(rms * u) for k, u in zip(indices, units[kind])}
        return out

    def _line_with_errors(self, lattice: at.Lattice) -> at.Lattice:
        """a copy of the line with the static errors and this shot's jitter"""
        line = lattice.deepcopy()
        units = self._static_units(lattice)
        e, j = self.errors, self.jitter
        for k, u in zip(_indices(line, self.elements.gradient), units["gradient"]):
            _scale_gradient(line[k], e.gradient * u)
        for k, u in zip(_quadrupoles(line), units["quadrupole_roll"]):
            _roll(line[k], e.quadrupole_roll * u)
        pulsed = _indices(line, self.elements.pulsed)
        amplitude = self._rng.standard_normal(len(pulsed)) * j.pulsed_amplitude
        roll = self._rng.standard_normal(len(pulsed)) * j.pulsed_roll
        for k, u, a, r in zip(pulsed, units["pulsed_field"], amplitude, roll):
            _scale_field(line[k], e.pulsed_field * u + a)
            _roll(line[k], r)
        return line

    def fire(self, lattice: at.Lattice, twiss_in) -> ShotResult:
        """a shot: the bunch tracked once through the line as it is now, with errors;
        ``twiss_in``: the beam entering it (beta, alpha, dispersion, closed_orbit)"""
        b = self.bunch
        centroid = np.array(twiss_in.closed_orbit, dtype=float)
        centroid[:4] += self._rng.standard_normal(4) * np.asarray(self.jitter.entry)
        particles = centroid + matched_bunch(b.n_particles, twiss_in.beta, twiss_in.alpha, twiss_in.dispersion,
                                             b.emittance, b.sigma_delta, self._rng)
        line = self._line_with_errors(lattice)
        refpts = np.arange(len(line) + 1)
        # (6, n, refpts, 1); lost particles: NaN from where they are lost
        r_out = at.lattice_pass(line, np.asfortranarray(particles.T.copy()), nturns=1, refpts=refpts)[:, :, :, 0]
        with warnings.catch_warnings():
            # a mean over no particle (all lost there): NaN, no warning
            warnings.simplefilter("ignore", category=RuntimeWarning)
            x = np.nanmean(r_out[0], axis=0)
            y = np.nanmean(r_out[2], axis=0)
        exit_state = r_out[:, :, -1].T.copy()
        exit_state[~np.all(np.isfinite(exit_state), axis=1)] = np.nan
        return ShotResult(x=x, y=y, exit=exit_state)


def centroid(particles: np.ndarray) -> np.ndarray:
    """mean of the particles not lost; empty if all are lost"""
    particles = np.asarray(particles, dtype=float).reshape(-1, N_COORDINATES)
    alive = particles[np.all(np.isfinite(particles), axis=1)]
    return alive.mean(axis=0) if len(alive) else np.zeros(0)


__all__: Sequence[str] = [
    "BunchSettings", "ErrorElements", "JitterSettings", "LineShot", "MAX_PARTICLES", "ShotResult",
    "StaticErrorSettings", "centroid", "matched_bunch",
]
