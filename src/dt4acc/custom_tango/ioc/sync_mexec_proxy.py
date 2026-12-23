import asyncio
import math
import os
import traceback
from typing import Sequence

from dt4acc.core.utils.logger import get_logger
from dt4acc.core.bl.handle_lattice import lattice_loader
from dt4acc_lib.interfaces.backend.calculation_states import CalculationStates
from dt4acc_lib.interfaces.utils.command_execution_engine import CommandExecutionEngine
from dt4acc_lib.model.utils.command import Command, BehaviourOnError, ReadCommand

logger = get_logger()

#: the most turns of the largest lattice take about a minute
TBT_TIMEOUT_S = 600


class SyncMexecProxy:
    """Synchronous wrapper around mexec for crossing the process boundary.

    Todo:
        on which side are you running on?
    """

    def __init__(self,*, mexec: CommandExecutionEngine, service_loop: asyncio.AbstractEventLoop):
        self.mexec = mexec
        self.service_loop = service_loop
        logger.warning("SyncMexecProxy: running in pid = %d", os.getpid())

    def sync_set(self, cmd_id: str, cmd_property: str, value: float):
        cmd = Command(
            id=cmd_id,
            property=cmd_property,
            value=value,
            behaviour_on_error=BehaviourOnError.stop,
        )
        fut = asyncio.run_coroutine_threadsafe(
            self.mexec.set([cmd]), self.service_loop
        )
        return fut.result(timeout=30)

    def sync_peek(self, element_id: str, prop: str) -> float:
        """Read a single element property directly from AT backend,
        bypassing liaison and translator. Used by MultipoleDevice polling
        to stay in sync with PC writes in device view.
        element_id is the lattice element's uuid, prop is the AT
        property name (e.g. 'main_strength').
        """
        logger.debug("sync_peek: element_id=%r prop=%r", element_id, prop)

        async def _peek():
            return await self.mexec.backend.read(element_id, prop)

        fut = asyncio.run_coroutine_threadsafe(_peek(), self.service_loop)
        try:
            result = float(fut.result(timeout=5))
            logger.debug("sync_peek: element_id=%r -> %.6f", element_id, result)
            return result
        except Exception as exc:
            if prop == "main_strength" and element_id.startswith("B"):
                # Todo: delete this branch
                # currently only here for debug
                # it does the same as the code below
                logger.info("sync_peek failed for element_id=%r prop=%r: %s",
                                element_id, prop, exc)
                return 0.0
                # return math.nan

            tmp = traceback.format_exception(type(exc), exc, exc.__traceback__)  #: delete me
            logger.warning("sync_peek failed for element_id=%r prop=%r: %s",
                           element_id, prop, exc)
            # Todo: No value was retrieved: better return an invalid value
            # return math.nan
            return 0.0

    # -- what the device servers would otherwise compute from load_managers() --
    # The service already holds the liaison manager and the translation
    # service; a device-server process asks here instead of building them,
    # which would read the lattice and import pyAT in every server process.

    def sync_device_properties(self) -> dict:
        """device_name -> sorted list of the lattice properties it controls
        (see mexec_client.lattice_properties_for_device)."""
        from dt4acc.custom_tango.ioc.mexec_server_for_physics_engine import (
            local_device_to_lattice_properties,
        )
        return {name: list(props) for name, props in local_device_to_lattice_properties().items()}

    def sync_peek_device_value(self, element_id: str, prop: str) -> float:
        """sync_peek(), then the lattice value converted the way a device
        writing Command(element_id, prop) is translated: the element itself
        gets value / share, so its readback is the lattice value translated
        forward with the same conversion and reads back what was written.
        Without such a conversion (design view, plain elements) the lattice
        value is the device value."""
        value = self.sync_peek(element_id, prop)
        from dt4acc_lib.model.utils.identifiers import (
            ConversionID,
            DevicePropertyID,
            LatticeElementPropertyID,
        )
        try:
            conversion = self._translation_service().get(ConversionID(
                lattice_property_id=LatticeElementPropertyID(element_name=element_id, property=prop),
                device_property_id=DevicePropertyID(device_name=element_id, property=prop),
            ))
        except Exception:
            return value
        return float(conversion.forward(value))

    def sync_read_device_value(self, device_id: str, prop: str):
        """Present value of a device property from the lattice, through the
        liaison manager and translation service (see device_values); None if
        it can not be read or translated (e.g. design view)."""
        from dt4acc.custom_tango.ioc.device_values import device_value
        from dt4acc.custom_tango.ioc.mexec_server_for_physics_engine import _get_load_managers

        try:
            _, lm, ts = _get_load_managers()()
            return device_value(lm, ts, self.sync_peek, device_id, prop)
        except Exception as exc:
            logger.warning("sync_read_device_value(%s, %s) failed: %s", device_id, prop, exc)
            return None

    @staticmethod
    def _translation_service():
        from dt4acc.custom_tango.ioc.mexec_server_for_physics_engine import _get_load_managers

        _, _, ts = _get_load_managers()()
        return ts

    def sync_trigger_read(self, rcmd_ids: Sequence[str], rcmd_properties: Sequence[str]):
        rcmds = [
            ReadCommand(id=i, property=p)
            for i, p in zip(rcmd_ids, rcmd_properties)
        ]
        fut = asyncio.run_coroutine_threadsafe(
            self.mexec.trigger_read(rcmds), self.service_loop
        )
        result = fut.result(timeout=30)
        # the ids read: the requested ones (the device's, when the engine
        # translates), else the lattice element's
        requested = {(rcmd.id, rcmd.property) for rcmd in rcmds}
        out = []
        for translated in result.data:
            for reading in translated.readings:
                cmd = reading.cmd
                if cmd is None or (cmd.id, cmd.property) not in requested:
                    cmd = translated.cmd
                out.append((cmd.id, cmd.property, reading.payload))
        return out

    def sync_reset(self):
        """
        Clear backend error state and stored optics without reloading the lattice.
        """
        logger.warning("SyncMexecProxy.sync_reset: clearing backend state (pid = %d)", os.getpid())
        try:
            fut = asyncio.run_coroutine_threadsafe(
                self.mexec.backend.reset(), self.service_loop
            )
            fut.result(timeout=30)
            logger.warning("SyncMexecProxy.sync_reset: backend reset done")
        except Exception as exc:
            logger.error("SyncMexecProxy.sync_reset failed: %s", exc)
            raise

    def sync_reinit(self):
        """
        Reset backend to nominal state:
        1. Reload AT lattice from .m file
        2. Clear error state → pending
        3. Clear stored optics
        """
        logger.warning("SyncMexecProxy.sync_reinit: re-initialising back end")
        try:
            fut = asyncio.run_coroutine_threadsafe(
                self.mexec.backend.reinit(), self.service_loop
            )
            fut.result(timeout=30)
            logger.warning("SyncMexecProxy.sync_reinit: backend reinit done")
            # the reloaded lattice file is not at the supplies' nominal
            # currents: settle it again, as at start-up
            from dt4acc.custom_tango.ioc.mexec_server_for_physics_engine import (
                _settle_supplies,
                settle_supplies_enabled,
            )
            if settle_supplies_enabled():
                n = asyncio.run_coroutine_threadsafe(
                    _settle_supplies(self.mexec), self.service_loop
                ).result(timeout=600)
                logger.warning("SyncMexecProxy.sync_reinit: %d power supplies set to their nominal current", n)
        except Exception as exc:
            logger.error("SyncMexecProxy.sync_reinit failed: %s", exc)
            raise

    def sync_acknowledge(self):
        logger.warning("SyncMexecProxy.sync_acknowledge: acknowledging error")
        try:
            async def _acknowledge_if_error():
                state = self.mexec.backend.get_state()
                if state == CalculationStates.error:
                    await self.mexec.backend.acknowledge()
                    return True, state
                return False, state

            fut = asyncio.run_coroutine_threadsafe(_acknowledge_if_error(), self.service_loop)
            acknowledged, state = fut.result(timeout=30)
            if not acknowledged:
                logger.warning(
                    "SyncMexecProxy.sync_acknowledge: backend state is %s, nothing to acknowledge",
                    state,
                )
                return
            logger.warning("SyncMexecProxy.sync_acknowledge: backend acknowledge done")
        except Exception as exc:
            logger.error("SyncMexecProxy.sync_acknowledge failed: %s", exc)
            raise

    # --- turn by turn data (custom_tango/ioc/turn_by_turn)
    #     tracked on the service loop, as all other uses of the lattice: pyAT's
    #     tracking is not thread safe, optics and tracking in two threads crash
    #     the process. So the magnets' writes wait for it (many turns take long).
    def _turn_by_turn(self):
        """the turn by turn service; None for a transfer line (no turns)"""
        if not self.mexec.backend.acc.is_ring:
            return None
        if getattr(self, "_tbt", None) is None:
            from dt4acc.custom_tango.ioc.turn_by_turn import TurnByTurnService
            self._tbt = TurnByTurnService(self.mexec.backend)
        return self._tbt

    def sync_tbt_configure(self, offset: Sequence[float], n_turns: int) -> None:
        """start offset from the closed orbit (x, px, y, py, delta, ct) and turns"""
        tbt = self._turn_by_turn()
        if tbt is not None:
            tbt.configure(list(offset), int(n_turns))

    def sync_tbt_update(self) -> dict:
        """summary of the latest turn by turn data; tracks again only after a lattice
        or settings change; empty for a transfer line"""
        async def _update():
            tbt = self._turn_by_turn()
            return tbt.update() if tbt is not None else {}

        return asyncio.run_coroutine_threadsafe(_update(), self.service_loop).result(timeout=TBT_TIMEOUT_S)

    def sync_tbt_at(self, bpm_id: str) -> list:
        """the latest turn by turn data at one BPM, turn after turn: x [m], y [m], the particles there"""
        tbt = self._turn_by_turn()
        return tbt.at(bpm_id) if tbt is not None else []

    def sync_tbt_inject(self, start: Sequence[float], n_turns: int) -> dict:
        """a shot: tracks ``start`` (x, px, y, py, delta, ct, absolute) for ``n_turns``
        against the closed orbit as it is now; summary as :meth:`sync_tbt_update`, a new
        result every shot; empty for a transfer line"""
        async def _inject():
            tbt = self._turn_by_turn()
            return tbt.inject(list(start), int(n_turns)) if tbt is not None else {}

        return asyncio.run_coroutine_threadsafe(_inject(), self.service_loop).result(timeout=TBT_TIMEOUT_S)

    # --- the stored beam's emittance (core/bl/emittance), for the pinhole cameras
    def sync_ring_emittance(self) -> dict:
        """{"x": ..., "y": ...} [m rad] of the ring's lattice as it is now, calculated
        again only after a change; NaN without optics (beam loss) or for a transfer
        line. On the service loop, as all use of the lattice."""
        from dt4acc.core.bl.emittance import NO_EMITTANCE, LatestEmittance

        async def _emittance():
            backend = self.mexec.backend
            if not backend.acc.is_ring:
                return dict(NO_EMITTANCE)
            if getattr(self, "_emittance", None) is None:
                self._emittance = LatestEmittance(backend)
            return self._emittance.get()

        return asyncio.run_coroutine_threadsafe(_emittance(), self.service_loop).result(timeout=60)

    def sync_line_exit(self) -> list:
        """A transfer line: the centroid leaving it (x, px, y, py, delta, ct), the last point
        of its optics; empty without optics. On the service loop, as all use of the lattice."""
        async def _exit():
            _, __, optics = self.mexec.backend.get_optics()
            if optics is None:
                return []
            _, ___, elem_data = optics
            return [float(v) for v in elem_data.closed_orbit[-1]]

        return asyncio.run_coroutine_threadsafe(_exit(), self.service_loop).result(timeout=30)

    def _line_shot(self):
        """the shots of a transfer line (:mod:`dt4acc.core.bl.line_shot`), created on first use"""
        if getattr(self, "_shots", None) is None:
            from dt4acc.core.bl.line_shot import LineShot
            self._shots = LineShot()
            self._last_shot = None
        return self._shots

    def sync_line_shot_configure(self, settings: dict) -> None:
        """A transfer line: the settings of its shots (bunch, jitter, errors, elements,
        jitter_seed; :meth:`LineShot.configure`). Act at the next ``Fire``."""
        async def _configure():
            self._line_shot().configure(**settings)

        asyncio.run_coroutine_threadsafe(_configure(), self.service_loop).result(timeout=30)

    def sync_line_shot_static_errors(self) -> dict:
        """A transfer line: its static errors now (per kind, element -> value)"""
        async def _errors():
            return self._line_shot().static_errors(self.mexec.backend.acc.acc)

        return asyncio.run_coroutine_threadsafe(_errors(), self.service_loop).result(timeout=30)

    def sync_line_fire(self) -> list:
        """A transfer line: a shot passes, [x, y] of its centroid at every element as
        :meth:`sync_trajectory`. Without bunch, jitter and errors (the default) that
        trajectory itself; else the bunch tracked through the line with the errors of
        this shot, its particles leaving the line kept for :meth:`sync_line_shot_exit`"""
        shots = self._line_shot()
        if shots.is_trivial:
            self._last_shot = None
            return self.sync_trajectory()

        async def _fire():
            acc = self.mexec.backend.acc
            return shots.fire(acc.acc, acc.twiss_in)

        result = asyncio.run_coroutine_threadsafe(_fire(), self.service_loop).result(timeout=TBT_TIMEOUT_S)
        self._last_shot = result
        # as the optics: each element's entrance and the end of the line
        n = len(self.mexec.backend.get_element_uids())
        return [[float(v) for v in result.x[:n]], [float(v) for v in result.y[:n]]]

    def sync_line_shot_exit(self) -> list:
        """A transfer line: the particles leaving it at the last shot, flat (x, px, y, py,
        delta, ct per particle; NaN: lost in the line); without bunch, jitter and errors
        the centroid leaving it now (:meth:`sync_line_exit`)"""
        self._line_shot()
        if self._last_shot is None:
            return self.sync_line_exit()
        return [float(v) for v in self._last_shot.exit.ravel()]

    def sync_trajectory(self) -> list:
        """[x, y] at every element, as the simulator device's ``orbit_x`` / ``orbit_y``
        (a line: its trajectory), computed now if the lattice changed; [[], []] without
        optics. On the service loop, as all use of the lattice."""
        async def _trajectory():
            track = await self.mexec.backend.read("track", "pos")
            if track is None:
                return [[], []]
            return [[float(p.x) for p in track.track], [float(p.y) for p in track.track]]

        return asyncio.run_coroutine_threadsafe(_trajectory(), self.service_loop).result(timeout=30)

    def sync_get_state(self) -> CalculationStates:
        logger.debug("SyncMexecProxy.get_state: see what state ")
        r =  self.mexec.backend.get_state()
        return r


__all__  = ["SyncMexecProxy"]
