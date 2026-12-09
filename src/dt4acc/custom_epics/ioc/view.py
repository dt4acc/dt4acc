from copy import copy as _copy
import math
from typing import Dict, Optional, Sequence

import numpy as np
# softioc.builder is imported first by the package (ioc/__init__.py)
from softioc import pythonSoftIoc

from dt4acc.core.bl.noise import GaussianAdditiveNoise
from dt4acc.core.interfaces.view_interface import ViewInterface
from dt4acc.core.utils.logger import get_logger
from dt4acc_lib.model.output.result import TranslatedReading, SingleReading
from dt4acc_lib.model.output.result import TranslatedReading
from .bpm_pvs import M2MM
from .orbit_pva import OrbitTwinServer
from dt4acc_lib.model.utils.command import ReadCommand

logger = get_logger()

#: EPICS string PVs (DBF_STRING) cannot hold more than 39 characters.
MAX_EPICS_STRING_LENGTH = 39

#: beam current [mA] while the beam is stored (zero order: no lifetime, no
#: injection), see :meth:`View.update_beam_survival`
DEFAULT_BEAM_CURRENT = 300.0


def orbit_found(x: Sequence[float], y: Sequence[float]) -> bool:
    """a closed orbit: finite at every element"""
    return len(x) > 0 and bool(np.all(np.isfinite(x)) and np.all(np.isfinite(y)))


def assert_epics_string_lengths(values, *, context: str) -> None:
    """Raise a clear error if any string exceeds the EPICS PV limit.

    Silently truncating (the previous behaviour) risks turning distinct
    uids into duplicates and hides a data problem that should be fixed
    at the source instead.
    """
    too_long = [v for v in values if len(v) > MAX_EPICS_STRING_LENGTH]
    if too_long:
        raise ValueError(
            f"{context}: {len(too_long)} value(s) exceed the EPICS string "
            f"limit of {MAX_EPICS_STRING_LENGTH} characters: {too_long}. "
            "Fix the source lattice/element data instead of truncating."
        )


class View(ViewInterface):
    """Key/value interface to process variables.

    Each key is a :class:`ReadCommand`; each value is the corresponding
    ``RecordWrapper`` from pythonSoftIoc.

    Special cases (twiss, track/orbit, tune) are dispatched explicitly.
    The orbit path additionally pushes to the PVA NTTable via
    :class:`OrbitTwinServer` when one is registered.
    """

    def __init__(
        self,
        *,
        orbit_server: Optional[OrbitTwinServer] = None,
        bpms: Sequence[str] = (),
        bpm_noise: Optional[GaussianAdditiveNoise] = None,
        beam_current: float = DEFAULT_BEAM_CURRENT,
    ):
        """``bpms``: their slow acquisition records (``bpm_pvs``) follow the track;
        ``bpm_noise`` [m]: on what the monitors measure of it (``BpmNoise.sa``);
        ``beam_current`` [mA]: while the beam is stored"""
        self.process_variables: Dict[ReadCommand, pythonSoftIoc.RecordWrapper] = dict()
        self.orbit_server = orbit_server
        self.bpms = set(bpms)
        self.bpm_noise = bpm_noise
        #: beam current [mA] while the beam is stored
        self.beam_current = beam_current
        # used for creating invalid data
        self.last_data_cache = dict()
        #: views of single elements (e.g. pinhole cameras): get their share of each new orbit and optics
        self.element_views = []
        #: the latest orbit and optics as published (NaN after a failed calculation): {element name: value}
        self._orbit_at: Dict[str, object] = {}
        self._twiss_at: Dict[str, object] = {}

    def add_element_views(self, views) -> None:
        """``views``: each has ``elements`` (lattice element names) and
        ``update(orbit, twiss)``, called with ``{name: position}`` and
        ``{name: twiss}`` of its elements after each new orbit or optics
        (positions with ``x``, ``y`` [m]; twiss with ``x`` / ``y`` ``.beta``,
        ``.alpha``; NaN without a closed orbit)"""
        self.element_views.extend(views)
        self.update_element_views()

    def update_element_views(self) -> None:
        for view in self.element_views:
            view.update(
                {name: self._orbit_at[name] for name in view.elements if name in self._orbit_at},
                {name: self._twiss_at[name] for name in view.elements if name in self._twiss_at},
            )

    def update_process_variables(
        self, variables: Dict[ReadCommand, pythonSoftIoc.RecordWrapper]
    ):
        self.process_variables.update(variables)

    async def push_invalid(self) -> None:
        rcmd = ReadCommand(id="twiss", property="transveral")
        self.update_twiss(
            rcmd,
            TranslatedReading(
                rcmd,
                [SingleReading(cmd=rcmd, name="invalidate-twiss", payload=None)]
            )
        )
        rcmd = ReadCommand(id="track", property="pos")
        self.update_track(
            rcmd,
            TranslatedReading(
                rcmd,
                [SingleReading(cmd=rcmd, name="invalidate-track", payload=None)]
            )
        )

    async def dispatch(self, var: ReadCommand, pkg):
        """Update the value of a process variable.

        Special-cased variables (tune, twiss, track) are dispatched to their
        own handlers; everything else takes the generic path.
        """
        if self.update_special_values(var, pkg):
            return

        record_wrapper = self.process_variables.get(var)
        (single_reading,) = pkg.readings
        value = single_reading.payload
        assert record_wrapper is not None, f"No process variable registered for {var}"
        record_wrapper.set(value)

    def update_special_values(self, var: ReadCommand, value) -> bool:
        if var.id == "tune":
            logger.warning("Tune not handled explicitly any more, but as part of twiss")
            return True
        elif var.id == "twiss":
            self.update_twiss(var, value)
            self.update_tune(var, value)
            return True
        elif var.id == "track":
            self.update_track(var, value)
            return True
        elif var.id == "turn_by_turn":
            self.update_turn_by_turn(var, value)
            return True
        elif var.id == "survey":
            self.update_survey(var, value)
            return True
        elif var.id == "beam_survival":
            self.update_beam_survival(var, value)
            return True
        return False

    def update_beam_survival(self, var: ReadCommand, pkg):
        """beam current: ``beam_current`` if the particles tracked around the
        closed orbit survived (dt4acc-lib's ``BeamSurvival``), else 0"""
        assert var.id == "beam_survival", f"Only prepared to process 'beam_survival' but got {var}"
        (single_reading,) = pkg.readings
        survival = single_reading.payload
        stored = survival is not None and survival.stored
        # Todo: decaying beam current (lifetime) and top-up mode: the current
        #       is now fixed (beam_current) or 0; lifetime from the lattice or
        #       a fixed value, top-up interval and step, per bunch / fill
        #       pattern. Needs a user story first (#84), can be a separate PR
        # Todo: beam loss monitors (#87): BeamSurvival.losses (dt4acc-lib's
        #       ParticleLosses) says per particle where (element) and when
        #       (turn) it is lost; serve it as BLM PVs at the facility's BLM
        #       positions, scaled to the beam current. Also for turn by turn
        #       tracking (compute_track(..., losses=True)) and the transfer line
        # Todo: fluorescent screens (real or artificial, #76): stop the beam
        #       (losses in the BLMs behind it) or observe it and let it pass
        self.set_beam_current(self.beam_current if stored else 0.0)

    def update_survey(self, var: ReadCommand, pkg):
        assert var.id == "survey"
        (single_reading,) = pkg.readings
        data = single_reading.payload

        rec_s = self.process_variables.get(ReadCommand(id="survey", property="s"))
        assert rec_s
        rec_s.set([datum.s for datum in single_reading.payload])

        rec_name = self.process_variables.get(ReadCommand(id="survey", property="names"))
        assert rec_name
        rec_name.set([datum.name for datum in single_reading.payload])

        rec_uid = self.process_variables.get(ReadCommand(id="survey", property="uids"))
        assert rec_uid
        uids = [datum.uid for datum in single_reading.payload]
        assert_epics_string_lengths(uids, context="survey uids")
        rec_uid.set(uids)

    def update_track(self, var: ReadCommand, pkg):
        assert var.id == "track", f"Only prepared to process 'track' but got {var}"
        (single_reading,) = pkg.readings
        value = single_reading.payload
        if value is None:
            ref_value = self.last_data_cache.get(ReadCommand("track", "pos"))
            if ref_value is None:
                logger.warning(
                    "%s.update_track got no data: calculation succeded?: but no reference data for producing invalid data",
                    self.__class__.__name__
                )
                self.set_beam_current(0.0)
                return
            # copies of the positions too: the cached ones stay the last good data
            value = _copy(ref_value)
            value.track = [_copy(pos) for pos in ref_value.track]
            for pos in value.track:
                pos.x = pos.y = math.nan
        else:
            self.last_data_cache[var] = value

        if var.property == "pos":
            x_vals = [pos.x for pos in value.track]
            y_vals = [pos.y for pos in value.track]
            names = [pos.fam_name for pos in value.track]
            uids = [pos.uid for pos in value.track]

            rw_x = self.process_variables.get(ReadCommand(id="beam", property="x"))
            rw_y = self.process_variables.get(ReadCommand(id="beam", property="y"))
            assert rw_x is not None
            assert rw_y is not None
            rw_x.set(x_vals)
            rw_y.set(y_vals)

            rw_names = self.process_variables.get(
                ReadCommand(id="beam", property="names")
            )
            if rw_names is not None:
                rw_names.set(names)

            rw_uids = self.process_variables.get(
                ReadCommand(id="beam", property="uids")
            )
            if rw_uids is not None:
                assert_epics_string_lengths(uids, context="track uids")
                rw_uids.set(uids)

            rw_found = self.process_variables.get(
                ReadCommand(id="beam", property="found")
            )
            found = orbit_found(x_vals, y_vals)
            if rw_found is not None:
                rw_found.set(found)
            # without a closed orbit no beam; with one: beam_survival decides
            if not found:
                self.set_beam_current(0.0)

            self.update_monitors(value.track)
            self._orbit_at = {pos.fam_name: pos for pos in value.track}
            self.update_element_views()
        else:
            raise AssertionError(f"Don't know track property {var.property}")

    def set_beam_current(self, value: float) -> None:
        """every beam current PV (``ReadCommand(id="beam_current", ...)``) [mA]"""
        for rc, record in self.process_variables.items():
            if rc.id == "beam_current":
                record.set(value)

    def update_monitors(self, track) -> None:
        """What the beam position monitors measure of the track: their records
        (``update_bpms``) and the BPM structure (``ORBITCC:rdBpm``)

        A view whose monitors see the beam only when it passes (single pass,
        e.g. a transfer line fired on demand) overrides this.
        """
        track = self._add_noise_if_active(track)
        self.update_bpms(track)
        # PVA NTTable
        if self.orbit_server is not None:
            try:
                # BPM readings are in nanometer
                self.orbit_server.push(
                    x=[pos.x * 1e9 for pos in track],
                    y=[pos.y * 1e9 for pos in track],
                    names=[pos.fam_name for pos in track],
                )
            except Exception as exc:
                logger.error("OrbitTwinServer.push failed: %s", exc)

    def republish_monitors(self) -> None:
        """What the monitors measure of the latest track again, e.g. after the
        noise was switched on or off (nothing before the first track)"""
        latest = self.last_data_cache.get(ReadCommand("track", "pos"))
        if latest is not None:
            self.update_monitors(latest.track)

    def _add_noise_if_active(self, track):
        """``track`` as the monitors measure it: with ``bpm_noise`` [m] (one
        sample per position and plane, drawn at once for each plane), the
        model's ``track`` itself without"""
        if self.bpm_noise is None or not self.bpm_noise.active:
            return track
        xs = self.bpm_noise.apply([pos.x for pos in track])
        ys = self.bpm_noise.apply([pos.y for pos in track])
        noisy = []
        for pos, x, y in zip(track, xs, ys):
            pos = _copy(pos)
            pos.x, pos.y = float(x), float(y)
            noisy.append(pos)
        return noisy

    def update_bpms(self, track) -> None:
        """``<bpm>:signal:sa:X`` / ``Y`` [mm] of the BPMs in the track"""
        for pos in track:
            if pos.fam_name not in self.bpms:
                continue
            for plane, value in (("x", pos.x), ("y", pos.y)):
                rec = self.process_variables.get(ReadCommand(id=pos.fam_name, property=plane))
                if rec is not None:
                    rec.set(value * M2MM)

    def update_turn_by_turn(self, var: ReadCommand, pkg):
        assert (
            var.id == "turn_by_turn"
        ), f"Only prepared to work on turn by turn data {var}"
        (single_reading,) = pkg.readings
        tbt_data = single_reading.payload
        for elem_tbt in tbt_data.per_element:
            # Assuming that the element names correspond to
            # id uses for the record names
            rcmd = ReadCommand(id=elem_tbt.uid.device_name, property="tbt_x")
            rc = self.process_variables.get(rcmd)
            x = elem_tbt.get_x().nanmean_per_turn()
            if rc is None:
                logger.warning("%s: no record for %s", self.__class__.__name__, rcmd)
            else:
                rc.set(x)
            rcmd = ReadCommand(id=elem_tbt.uid.device_name, property="tbt_y")
            rc = self.process_variables.get(rcmd)
            y = elem_tbt.get_y().nanmean_per_turn()
            if rc is None:
                logger.warning("%s: no record for %s", self.__class__.__name__, rcmd)
            else:
                rc.set(y)

            # Todo: handle sum signal in a smarter way
            #       should it be calculated in view ?
            #
            #       factor in the beam current: now it is the number of
            #       particles survived per turn; shall be proportional to
            #       beam_current (the fraction survived after a loss).
            #       Together with the closed orbit sum signal (#78)
            survived = elem_tbt.get_survived()
            n_particles = survived.get_n_particles_survived_per_turn()
            rcmd = ReadCommand(id=elem_tbt.uid.device_name, property="tbt_sum")
            rc = self.process_variables.get(rcmd)
            if rc is None:
                logger.warning("%s: no record for %s", self.__class__.__name__, rcmd)
            else:
                rc.set(n_particles)

    def master_clock_record(self):
        """The master clock's frequency record

        PVs made from the device database (``pv_setup``) key it
        ``master_clock:freq``, PVs made from the device model
        ``master_clock:reference_frequency``.
        """
        for prop in ("freq", "reference_frequency"):
            rec = self.process_variables.get(ReadCommand("master_clock", prop))
            if rec is not None:
                return rec
        raise KeyError("no master clock record (master_clock:freq or master_clock:reference_frequency)")

    def update_tune(self, var: ReadCommand, pkg):
        """Sets the tunes from the twiss, then counts ``TUNEZR:count`` up

        The count goes up once per computation, also when it gave no
        tunes (NaN): a client that changed a magnet waits for it to move,
        then reads the tunes, the orbit and the optics of that change.
        """
        try:
            self._set_tunes(var, pkg)
        finally:
            self._count_up(ReadCommand(id="tune", property="count"))

    def _count_up(self, var: ReadCommand):
        """the counter ``var`` one up, if this twin serves it"""
        rec = self.process_variables.get(var)
        if rec is not None:
            rec.set((rec.get() or 0) + 1)

    def _set_tunes(self, var: ReadCommand, pkg):
        assert (
            var.id == "twiss"
        ), f"Only prepared to extract tune from 'twiss' but got {var}"
        (single_reading,) = pkg.readings
        value = single_reading.payload

        if value is None:
            for plane in ("x", "y"):
                rec = self.process_variables[
                    ReadCommand(id="tune", property=f"flq_{plane}")
                ]
                rec.set(math.nan)
                rec = self.process_variables[
                    ReadCommand(id="tune", property=f"{plane}")
                ]
                rec.set(math.nan)
            return

        for plane in ("x", "y"):
            twiss_data_of_last_element = getattr(value.twiss[-1], plane)
            # Hard coded dependency for AT: returns phase advance times 2pi
            flq = twiss_data_of_last_element.nu / (2 * math.pi)
            rec = self.process_variables[
                ReadCommand(id="tune", property=f"flq_{plane}")
            ]
            rec.set(flq)

            mc_rec = self.master_clock_record()
            # Todo: need to read the correct values e.g. from a variable
            n_buckets_rec = self.process_variables.get(
                ReadCommand("ring", "n_rf_buckets")
            )
            assert n_buckets_rec is not None
            n_buckets = n_buckets_rec.get()
            # todo: is this calculation in bact_math_utils ...
            #       then copy it together with tests
            #       further watch out ...
            #       some can do the whole integer fraction
            flq_frac = flq % 1.0
            rev_freq = mc_rec.get() / n_buckets
            tune_freq = flq_frac * rev_freq
            # Todo: need to readress where the scale should go
            #       perhaps tune should be handled over virtual devices
            tune_freq = tune_freq / 1000.0
            rec = self.process_variables[ReadCommand(id="tune", property=f"{plane}")]
            rec.set(tune_freq)
            logger.debug(f"Updated Tune for plane {plane}")
            pass


    def update_twiss(self, var: ReadCommand, pkg):
        """
        Todo:
            export uids too
        """
        assert var.id == "twiss", f"Only prepared to process 'twiss' but got {var}"

        (single_reading,) = pkg.readings
        value = single_reading.payload
        if value is None:
            ref_value = self.last_data_cache.get(ReadCommand("twiss", "parameters"))
            if ref_value is None:
                logger.warning(
                    "%s.update_twiss got no data: calculation succeded?: but no reference data for producing invalid data",
                    self.__class__.__name__
                )
                return
            # copies of the entries too: the cached ones stay the last good data
            value = _copy(ref_value)
            value.twiss = [_copy(item) for item in ref_value.twiss]
            for item in value.twiss:
                item.x, item.y = _copy(item.x), _copy(item.y)
                for vals_plane in item.x, item.y:
                    vals_plane.beta = vals_plane.alpha = vals_plane.mu = math.nan
            del item, vals_plane
        else:
            self.last_data_cache[var] = value

        for plane in ("x", "y"):

            rw = self.process_variables.get(ReadCommand("twiss", f"{plane}:nu"))
            assert rw is not None
            rw.set([getattr(pos, plane).nu / (2 * math.pi) for pos in value.twiss])

            for param in ("beta", "alpha"):
                rw = self.process_variables.get(
                    ReadCommand("twiss", f"{plane}:{param}")
                )
                assert rw is not None
                rw.set([getattr(getattr(pos, plane), param) for pos in value.twiss])

        rw_names = self.process_variables.get(ReadCommand("twiss", "names"))
        assert rw_names is not None
        rw_names.set([pos.fam_name for pos in value.twiss])

        rw_names = self.process_variables.get(ReadCommand("twiss", "uids"))
        assert rw_names is not None
        twiss_uids = [pos.uid for pos in value.twiss]
        assert_epics_string_lengths(twiss_uids, context="twiss uids")
        rw_names.set(twiss_uids)

        self._twiss_at = {pos.fam_name: pos for pos in value.twiss}
        self.update_element_views()

        pi2 = 2 * math.pi

        if self.orbit_server is not None:
            rec_s = self.process_variables.get(ReadCommand("survey", "s"))
            s_pos = rec_s.get()

            try:
                self.orbit_server.push_model_data(
                    bpm_names=[pos.fam_name for pos in value.twiss],
                    beta_hor=[pos.x.beta for pos in value.twiss],
                    beta_vert=[pos.y.beta for pos in value.twiss],
                    phase_advance_hor=[pos.x.nu / (pi2) for pos in value.twiss],
                    phase_advance_vert=[pos.y.nu / (pi2) for pos in value.twiss],
                    s_pos=s_pos,
                )
            except Exception as exc:
                logger.error("OrbitTwinServer.push failed: %s", exc)
