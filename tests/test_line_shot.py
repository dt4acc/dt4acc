"""A shot through a transfer line (dt4acc.core.bl.line_shot): bunch, jitter, static errors;
on a small line of its own (no facility's data)"""
import at
import numpy as np
import pytest

from dt4acc.core.bl.line_shot import ErrorElements, LineShot, centroid, matched_bunch
from dt4acc_lib.model.input.twiss_in import TwissIn

ENERGY = 2.75e9
SEPTUM_ANGLE = 0.1


def line() -> at.Lattice:
    """a kicker-like septum, a triplet, drifts"""
    elements = [
        at.Dipole("SEP", 0.5, SEPTUM_ANGLE),
        at.Drift("D1", 2.0),
        at.Quadrupole("QA", 0.3, 1.2),
        at.Drift("D2", 0.5),
        at.Quadrupole("QB", 0.3, -1.4),
        at.Drift("D2", 0.5),
        at.Quadrupole("QC", 0.3, 1.2),
        at.Drift("D3", 5.0),
        at.Marker("END"),
    ]
    return at.Lattice(elements, energy=ENERGY)


TWISS_IN = TwissIn(beta=(10.0, 5.0), alpha=(0.5, -0.3), dispersion=(0.1, 0.01, 0.0, 0.0),
                   closed_orbit=(1e-4, 0.0, -1e-4, 0.0, 0.0, 0.0))
ELEMENTS = ErrorElements(pulsed=("SEP",), gradient=("QA", "QB", "QC"))


def shots(**settings) -> LineShot:
    s = LineShot(ELEMENTS)
    s.configure(jitter_seed=7, **settings)
    return s


def emittance(p, plane):
    return np.sqrt(np.linalg.det(np.cov(p[:, 2 * plane], p[:, 2 * plane + 1])))


def test_off_by_default_a_shot_is_the_design_trajectory():
    lat = line()
    s = LineShot(ELEMENTS)
    assert s.is_trivial
    _, _, el = at.get_optics(lat, refpts=range(len(lat) + 1), twiss_in=TWISS_IN.as_at())
    r = s.fire(lat, TWISS_IN)
    np.testing.assert_allclose(r.x, el.closed_orbit[:, 0], atol=1e-15)
    np.testing.assert_allclose(r.y, el.closed_orbit[:, 2], atol=1e-15)
    np.testing.assert_allclose(r.exit, el.closed_orbit[-1:], atol=1e-15)


def test_the_bunch_is_matched_to_the_beam_entering():
    rng = np.random.default_rng(1)
    p = matched_bunch(40000, TWISS_IN.beta, TWISS_IN.alpha, (0, 0, 0, 0), (5e-9, 0.5e-9), 0.0, rng)
    assert emittance(p, 0) == pytest.approx(5e-9, rel=0.03)
    assert emittance(p, 1) == pytest.approx(0.5e-9, rel=0.03)
    assert p[:, 0].std() == pytest.approx(np.sqrt(5e-9 * 10.0), rel=0.03)
    # alpha > 0: x and x' anti-correlated, <x x'> = -alpha * emittance
    assert np.mean(p[:, 0] * p[:, 1]) == pytest.approx(-0.5 * 5e-9, rel=0.05)


def test_dispersion_with_the_energy_spread():
    rng = np.random.default_rng(1)
    p = matched_bunch(40000, (10, 5), (0, 0), (0.1, 0, 0, 0), (0.0, 0.0), 1e-3, rng)
    np.testing.assert_allclose(p[:, 0], 0.1 * p[:, 4])
    assert p[:, 4].std() == pytest.approx(1e-3, rel=0.03)


def test_one_particle_is_the_centroid():
    p = matched_bunch(1, (10, 5), (0, 0), (0, 0, 0, 0), (5e-9, 5e-9), 1e-3, np.random.default_rng(1))
    np.testing.assert_array_equal(p, 0)


def test_a_bunch_through_the_line():
    lat = line()
    r = shots(bunch=dict(n_particles=2000, emittance=(5e-9, 0.5e-9))).fire(lat, TWISS_IN)
    assert r.exit.shape == (2000, 6) and np.all(np.isfinite(r.exit))
    assert emittance(r.exit, 0) == pytest.approx(5e-9, rel=0.1), "a linear line keeps the emittance"
    _, _, el = at.get_optics(lat, refpts=range(len(lat) + 1), twiss_in=TWISS_IN.as_at())
    assert r.x[-1] == pytest.approx(el.closed_orbit[-1, 0], abs=5e-6), "the centroid follows the trajectory"


def test_errors_act_on_a_copy_only():
    lat = line()
    k = [e.PolynomB[1] for e in lat if isinstance(e, at.Quadrupole)]
    shots(errors=dict(gradient=0.05, quadrupole_roll=1e-3, pulsed_field=1e-3)).fire(lat, TWISS_IN)
    assert [e.PolynomB[1] for e in lat if isinstance(e, at.Quadrupole)] == k
    assert all(getattr(e, "R1", None) is None for e in lat)


def test_static_errors_fixed_by_the_seed_scaled_by_the_rms():
    lat = line()
    a = shots(errors=dict(gradient=0.01, seed=3)).static_errors(lat)["gradient"]
    b = shots(errors=dict(gradient=0.02, seed=3)).static_errors(lat)["gradient"]
    c = shots(errors=dict(gradient=0.01, seed=4)).static_errors(lat)["gradient"]
    assert list(a) == ["QA[2]", "QB[4]", "QC[6]"]
    np.testing.assert_allclose([2 * v for v in a.values()], list(b.values()))
    assert list(a.values()) != list(c.values())


def test_a_gradient_error_mismatches_the_bunch():
    lat = line()
    bunch = dict(n_particles=4000, emittance=(5e-9, 0.5e-9))
    ideal = shots(bunch=bunch).fire(lat, TWISS_IN).exit
    wrong = shots(bunch=bunch, errors=dict(gradient=0.05, seed=3)).fire(lat, TWISS_IN).exit
    assert abs(wrong[:, 2].std() / ideal[:, 2].std() - 1) > 0.05, "the beam size at the end changes"
    assert emittance(wrong, 1) == pytest.approx(emittance(ideal, 1), rel=0.1), "not the emittance"


def test_a_pulsed_field_error_kicks_by_its_share_of_the_angle():
    """through the septum alone, on axis: the angle leaving it is eps * its bending angle"""
    sep = at.Lattice([at.Dipole("SEP", 0.5, SEPTUM_ANGLE)], energy=ENERGY)
    s = shots(errors=dict(pulsed_field=1e-3, seed=0))
    eps = s.static_errors(sep)["pulsed_field"]["SEP[0]"]
    kicked = s.fire(sep, TwissIn(beta=(10.0, 5.0))).exit[0]
    assert abs(kicked[1]) == pytest.approx(abs(eps) * SEPTUM_ANGLE, rel=0.02)


def test_a_quadrupole_roll_couples_an_offset_beam():
    lat = line()
    exit_state = shots(errors=dict(quadrupole_roll=1e-3, seed=1)).fire(lat, TWISS_IN).exit[0]
    ideal = shots().fire(lat, TWISS_IN).exit[0]
    assert abs(exit_state[2] - ideal[2]) > 1e-8


def test_jitter_differs_shot_to_shot_reproducible_from_its_seed():
    lat = line()
    jitter = dict(entry=(20e-6, 2.5e-6, 2e-6, 1e-6), pulsed_amplitude=2e-4, pulsed_roll=5e-5)
    a = shots(jitter=jitter)
    first, second = a.fire(lat, TWISS_IN).exit[0], a.fire(lat, TWISS_IN).exit[0]
    assert not np.allclose(first, second)
    b = shots(jitter=jitter)
    np.testing.assert_array_equal(b.fire(lat, TWISS_IN).exit[0], first)


@pytest.mark.parametrize("settings", [
    dict(bunch=dict(n_particles=0)),
    dict(bunch=dict(n_particles=1.5)),
    dict(bunch=dict(n_particles=True)),
    dict(bunch=dict(n_particles="10")),
    dict(errors=dict(seed=2.5)),
    dict(bunch=dict(emittance=(-1e-9, 0))),
    dict(bunch=dict(emittance=(1e-9,))),
    dict(jitter=dict(pulsed_amplitude=float("nan"))),
    dict(errors=dict(gradient=-0.01)),
])
def test_bad_settings_change_nothing(settings):
    s = shots(bunch=dict(n_particles=10))
    with pytest.raises(ValueError):
        s.configure(**settings)
    assert s.bunch.n_particles == 10 and s.errors.gradient == 0 and s.jitter.pulsed_amplitude == 0


def test_particles_lost_in_the_line():
    lat = line()
    lat.insert(2, at.Aperture("AP", [-1e-3, 1e-3, -1e-3, 1e-3]))
    r = shots(bunch=dict(n_particles=2000, emittance=(5e-7, 5e-9))).fire(lat, TWISS_IN)
    lost = ~np.all(np.isfinite(r.exit), axis=1)
    assert 0 < lost.sum() < 2000
    assert np.all(np.isnan(r.exit[lost]))
    np.testing.assert_allclose(centroid(r.exit), r.exit[~lost].mean(axis=0))
    assert len(centroid(np.full((3, 6), np.nan))) == 0


def test_integer_settings():
    # integers as other types than int: taken, as int
    s = shots(bunch=dict(n_particles=np.int64(10)), errors=dict(seed=3.0))
    assert s.bunch.n_particles == 10 and type(s.bunch.n_particles) is int
    assert s.errors.seed == 3 and type(s.errors.seed) is int
