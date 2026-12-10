"""Turn by turn data of the BESSY II ring alone (dt4acc.core.bl.turn_by_turn):
a beam off the closed orbit oscillates around it with the ring's tunes"""
import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from dt4acc.custom_facility.bessyii.provide_lattice import provide_backend_encapsulating_lattice
from dt4acc.core.bl.emittance import ring_emittance
from dt4acc.core.bl.physics_workers import physics_workers
from dt4acc.core.bl.turn_by_turn import (
    MAX_TURNS, LatestTurnByTurn, RingTurnByTurn, compute_tbt_snapshot, parse_stop_at, without_lattice, ring_monitors,
)
from dt4acc.custom_facility.bessyii.run_bessyii_twin import BPM_PREFIX
from dt4acc.custom_epics.ioc.turn_by_turn import hook_track_updates

#: design tunes of the BESSY II twin (TUNEZR:flq:rdH / rdV)
Q = (17.8481, 6.7268)


@pytest.fixture(scope="module")
def backend():
    return provide_backend_encapsulating_lattice()


def ring_tbt(backend, **kwargs) -> RingTurnByTurn:
    return RingTurnByTurn(backend, ring_monitors(backend, BPM_PREFIX), **kwargs)


def run(backend, offset, n_turns=128):
    return ring_tbt(backend, offset=offset, n_turns=n_turns).compute()


def peak_tune(signal) -> float:
    """fractional tune of the strongest line, folded into [0, 0.5]"""
    s = np.asarray(signal) - np.mean(signal)
    n = 16 * len(s)
    spectrum = np.abs(np.fft.rfft(s * np.hanning(len(s)), n))
    return np.fft.rfftfreq(n)[np.argmax(spectrum)]


def test_shapes_and_survival(backend):
    r = run(backend, [1e-3, 0, 1e-3, 0, 0, 0], n_turns=64)
    assert len(r.monitors) == 123
    assert r.x.shape == (64, 123) and r.y.shape == (64, 123)
    assert np.all(r.survived == 1)
    assert np.all(np.isfinite(r.x))


def test_no_offset_stays_on_the_closed_orbit(backend):
    # the closed orbit is not zero (6D: off momentum orbit), but the same every turn
    r = run(backend, [0.0] * 6, n_turns=16)
    assert np.max(np.abs(r.x - r.x[0])) < 1e-9 and np.max(np.abs(r.y - r.y[0])) < 1e-9


@pytest.mark.parametrize("plane", [0, 1])
def test_oscillates_with_the_tune(backend, plane):
    offset = [1e-4, 0, 0, 0, 0, 0] if plane == 0 else [0, 0, 1e-4, 0, 0, 0]
    r = run(backend, offset)
    signal = (r.x if plane == 0 else r.y)[:, 0]
    frac = Q[plane] % 1
    assert peak_tune(signal) == pytest.approx(min(frac, 1 - frac), abs=2e-3)


def test_start_is_closed_orbit_plus_offset(backend):
    offset = np.array([2e-4, 0, -1e-4, 0, 0, 0])
    r = run(backend, offset, n_turns=2)
    co = ring_tbt(backend).closed_orbit()
    np.testing.assert_allclose(r.start, co + offset, rtol=0, atol=1e-15)


def test_at_one_bpm(backend):
    r = run(backend, [1e-3, 0, 1e-3, 0, 0, 0], n_turns=8)
    x, y = r.at(r.monitors[3])
    np.testing.assert_array_equal(x, r.x[:, 3])
    np.testing.assert_array_equal(y, r.y[:, 3])


def test_latest_tracks_again_only_after_a_change(backend):
    tbt = ring_tbt(backend, n_turns=4)
    latest = LatestTurnByTurn(tbt)
    first = latest.get()
    assert latest.get() is first, "nothing changed: the same result"
    tbt.set_offset("px", 1e-5)
    second = latest.get()
    assert second is not first and second.start[1] == pytest.approx(first.start[1] + 1e-5)
    tbt.n_turns = 6
    assert latest.get().n_turns == 6


def test_compute_always_tracks(backend):
    tbt = ring_tbt(backend, n_turns=4)
    assert tbt.compute() is not tbt.compute()


def test_snapshot_computation_uses_a_copied_lattice(backend):
    tbt = ring_tbt(backend, n_turns=4)
    snapshot = tbt.snapshot()
    assert snapshot["backend_snapshot"].lattice is not backend.acc.acc
    result = tbt.compute(snapshot=snapshot)
    assert result.n_turns == 4
    assert result.x.shape == (4, len(tbt.monitors))
    assert np.all(np.isfinite(result.x))


def test_tbt_snapshot_tracks_a_new_steerer_orbit():
    backend = provide_backend_encapsulating_lattice()
    tbt = ring_tbt(backend, offset=[0.0] * 6, n_turns=2)
    before_snapshot = tbt.snapshot()
    before = tbt.compute(snapshot=before_snapshot)

    asyncio.run(backend.set("KIK3D1R", "x_kick", 1e-4))

    # An in-flight snapshot remains stable, while the next orbit-triggered
    # snapshot starts from the steerer-updated closed orbit.
    unchanged = tbt.compute(snapshot=before_snapshot)
    after = tbt.compute(snapshot=tbt.snapshot())
    np.testing.assert_array_equal(unchanged.x, before.x)
    assert abs(after.start[0] - before.start[0]) > 1e-4


def test_worker_processes_give_the_same_results():
    """turn by turn and emittance in a worker process (as the twin runs them)
    are those of this process, also after a setting"""
    backend = provide_backend_encapsulating_lattice()
    tbt = ring_tbt(backend, offset=[1e-4, 0, 0, 0, 0, 0], n_turns=8)
    tbt.set_stop_at(tbt.monitors[3])
    with physics_workers(1) as workers:
        for kick in (0.0, 1e-4):
            asyncio.run(backend.set("KIK3D1R", "x_kick", kick))
            snapshot = tbt.snapshot()
            remote = workers.submit(compute_tbt_snapshot, *without_lattice(snapshot)).result()
            local = tbt.compute(snapshot)
            np.testing.assert_allclose(remote.x, local.x, equal_nan=True)
            np.testing.assert_array_equal(remote.survived, local.survived)
            lattice = backend.snapshot().lattice
            assert workers.submit(ring_emittance, lattice).result() == pytest.approx(ring_emittance(lattice))


def test_tbt_recomputes_after_orbit_updates_not_only_twiss():
    class View:
        def on_track(self, callback):
            self.track_callback = callback

    class Tbt:
        triggers = 0

        def trigger(self):
            self.triggers += 1

    view, tbt = View(), Tbt()
    hook_track_updates(view, tbt)
    package = SimpleNamespace(readings=[SimpleNamespace(payload=object())])
    view.track_callback(None, package)
    assert tbt.triggers == 1
    invalid = SimpleNamespace(readings=[SimpleNamespace(payload=None)])
    view.track_callback(None, invalid)
    assert tbt.triggers == 1


def test_survived_per_bpm(backend):
    r = run(backend, [1e-3, 0, 1e-3, 0, 0, 0], n_turns=8)
    assert r.survived.shape == (8, 123) and np.all(r.survived == 1)
    lost = run(backend, [1.0, 0, 0, 0, 0, 0], n_turns=8)
    assert lost.survived.shape == (8, 123) and lost.survived[-1, -1] == 0


def test_n_turns_up_to_the_hardware():
    tbt = RingTurnByTurn.__new__(RingTurnByTurn)
    tbt.n_turns = MAX_TURNS
    assert MAX_TURNS == 64 * 1024
    for wrong in (0, MAX_TURNS + 1):
        with pytest.raises(ValueError):
            tbt.n_turns = wrong


def test_offset_named_as_particle_state(backend):
    with pytest.raises(ValueError):
        ring_tbt(backend).set_offset("xp", 1e-5)


def test_beam_ends_at_the_stop(backend):
    tbt = ring_tbt(backend, n_turns=4)
    free = tbt.compute()
    tbt.set_stop_at(tbt.monitors[10])
    r = tbt.compute()
    np.testing.assert_array_equal(r.x[0, :11], free.x[0, :11])
    assert np.isnan(r.x[0, 11:]).all() and np.isnan(r.x[1:]).all()
    assert r.survived[0, 10] == 1 and r.survived[0, 11:].sum() == 0 and r.survived[1:].sum() == 0
    tbt.set_stop_at(None)
    np.testing.assert_array_equal(tbt.compute().x, free.x)


def test_a_stop_is_a_change_for_the_latest_result(backend):
    tbt = ring_tbt(backend, n_turns=2)
    latest = LatestTurnByTurn(tbt)
    first = latest.get()
    tbt.set_stop_at(tbt.monitors[0])
    assert latest.get() is not first


def test_unknown_stop_is_rejected(backend):
    tbt = ring_tbt(backend)
    tbt.set_stop_at(tbt.monitors[0])
    with pytest.raises(ValueError, match="NOPE"):
        tbt.set_stop_at("NOPE")
    assert tbt.get_stop_at() == tbt.monitors[0], "unchanged"


def test_stop_at_from_text():
    assert parse_stop_at(" Q1 ") == "Q1" and parse_stop_at("") is None and parse_stop_at("  ") is None
