"""
bpm_device.py
=============

Read-only Tango device for a single Beam Position Monitor.

Subscribes to change events on RingSimulatorDevice.orbit_x / orbit_y
and caches its own x/y by index. No polling of the backend — one event
subscription per BPM, values updated on every heartbeat calculation.

Attributes (read-only, polled every 1s from local cache):

- ``x`` — horizontal closed-orbit position at this BPM [m]
- ``y`` — vertical closed-orbit position at this BPM [m]

As the Libera Brilliance Plus electronics' Tango devices of SOLEIL II:
``XPos<source>`` / ``YPos<source>`` [mm] and ``Sum<source>`` for the data
sources:

- ``SA`` — slow acquisition (orbit, SOFB): the closed orbit
- ``FA`` — fast acquisition (FOFB, fast response matrices): the twin serves
  the same as SA
- ``DDC`` — turn by turn, Digital Down Conversion: the ring simulator's latest
  turn by turn result at this BPM (custom_tango/ioc/turn_by_turn)
- ``TDP`` — turn by turn, Time Domain Processing (no turn mixing): the twin
  serves the same as DDC

and:

- ``Sum`` — DDC / TDP: the particles still there at this BPM, turn after
  turn (a beam loss shows); SA / FA: 1 with a closed orbit, else 0.
  Not yet scaled to a beam current.

Beam loss (no closed orbit, the ring simulator in ALARM): the simulator
publishes an orbit of NaN (``push_no_beam``); x / y and the SA / FA positions
are then NaN and the SA / FA sums 0, until an orbit is found again (Reset,
Reinit). An orbit too short for this BPM's index counts as no beam too.
- ``DDBufferSize`` — turns; the twin tracks one beam for all BPMs, so a
  write sets it for all of them (ring simulator's tbt_n_turns)

Noise (#82, :mod:`dt4acc.custom_tango.ioc.devices.bpm_noise`): the ring
simulator's ``bpm_noise_*`` settings, followed by change events. When on, the
positions (SA / FA, DDC / TDP) get a new sample with each new orbit or turn by
turn result, and at once when a setting changes; x and y (the model) and the
sums stay exact. The noise works in m (:mod:`dt4acc.core.bl.noise`).

Single pass (``mexec_config.SINGLE_PASS``, a transfer line of an injection
twin): x / y follow the simulator's ``shot_x`` / ``shot_y``, the trajectory at
the last shot, instead of ``orbit_x`` / ``orbit_y``: a line carries beam only
during a shot, its BPMs keep the shot's reading until the next.
"""
import numpy as np
from tango import AttrWriteType, AttrDataFormat, DevState, DevDouble, EventType
from tango.server import Device, attribute, device_property
from tango import DeviceProxy

from dt4acc.core.bl.noise import BpmNoise
from dt4acc.core.utils.logger import get_logger
from dt4acc.custom_tango.ioc.devices.bpm_noise import NOISE_ATTRIBUTES, apply_setting
from dt4acc.custom_tango.ioc.devices.virtual_devices import RING_SIM_DEV
from dt4acc.custom_tango.ioc.mexec_config import SINGLE_PASS
from dt4acc.custom_tango.ioc.turn_by_turn import M2MM, MAX_TURNS

logger = get_logger()

#: what the position attributes of the device serve
BPM_UNIT = "mm"
#: the simulator's attributes x / y follow: the model, or in single pass the last shot
POSITION_ATTRIBUTES = ("shot_x", "shot_y") if SINGLE_PASS else ("orbit_x", "orbit_y")


def unit_mismatches(properties, expected: str = BPM_UNIT) -> list:
    """the unit settings of an attribute that are not ``expected``. Tango's standard and display
    units are conversion factors or, in the Libera devices' configuration, names: names are compared"""
    def is_other_name(value: str) -> bool:
        value = value.strip()
        if not value or value.lower().startswith("no ") or value == expected:
            return False
        try:
            float(value)
        except ValueError:
            return True
        return False

    out = [] if properties.unit.strip() == expected else [f"unit {properties.unit!r}"]
    for field in ("standard_unit", "display_unit"):
        value = getattr(properties, field)
        if is_other_name(value):
            out.append(f"{field} {value!r}")
    return out


class BPMDevice(Device):
    """Read-only Tango device for a single BPM.
    Subscribes to orbit change events from RingSimulatorDevice.
    """

    lattice_id  = device_property(dtype=str, default_value="")
    s_pos       = device_property(dtype=float, default_value=0.0)
    orbit_index = device_property(dtype=int, default_value=-1)

    def init_device(self):
        super().init_device()
        self._x = 0.0
        self._y = 0.0
        #: what the BPM measures of x / y [mm]: with noise when it is on
        self._sa_x = 0.0
        self._sa_y = 0.0
        #: a copy of the ring simulator's noise settings, followed by events
        self._noise = BpmNoise()
        self._noise_subscribed = False
        #: turn by turn data of the ring simulator's result tbt_count: the
        #: model's [m] and what the BPM measures [mm]; the particles there
        self._tbt_count = None
        self._tbt_model_x = np.zeros(0)
        self._tbt_model_y = np.zeros(0)
        self._tbt_x = np.zeros(0)
        self._tbt_y = np.zeros(0)
        self._tbt_sum = np.zeros(0)
        self._units_checked = set()
        self._event_ids = []
        self._ringsim = None
        self._subscribed = False
        self.set_state(DevState.ON)
        logger.info("Initializing BPMDevice: %s lattice_id=%s orbit_index=%d",
                    self.get_name(), self.lattice_id, self.orbit_index)
        self._subscribe_orbit_events()
        self._subscribe_noise_events()

    def always_executed_hook(self):
        """Retry subscription if not yet connected — ringsimulator may not
        have been running when init_device was called."""
        if not self._subscribed:
            self._subscribe_orbit_events()
        if not self._noise_subscribed:
            self._subscribe_noise_events()

    def _subscribe_noise_events(self):
        """Follow the ring simulator's bpm_noise_* settings; retried as the orbit's.
        A ring simulator without them: no noise"""
        try:
            # a proxy of its own: kept only once subscribed, as the orbit's
            ringsim = DeviceProxy(RING_SIM_DEV)
            ringsim.set_timeout_millis(3000)
            ids = [
                ringsim.subscribe_event(
                    name, EventType.CHANGE_EVENT, lambda event, name=name: self._on_noise(name, event)
                )
                for name in NOISE_ATTRIBUTES
            ]
            self._noise_event_ids = ids
            self._noise_proxy = ringsim
            self._noise_subscribed = True
        except Exception as exc:
            logger.debug("BPMDevice %s: noise subscription failed (will retry): %s", self.get_name(), exc)

    def _on_noise(self, name: str, event):
        """a setting changed: taken, and acts at once on the latest readings"""
        if event.err or event.attr_value is None:
            return
        try:
            apply_setting(self._noise, name, event.attr_value.value)
        except Exception as exc:
            logger.info("BPMDevice %s: noise setting %s not taken: %s", self.get_name(), name, exc)
            return
        self._measure_sa()
        self._measure_tbt()

    def _measure_sa(self):
        """the slow acquisition's reading of the model's x / y [mm]: one draw for both planes"""
        x, y = self._noise.sa.apply(np.array([self._x, self._y]))
        self._sa_x, self._sa_y = float(x) * M2MM, float(y) * M2MM

    def _measure_tbt(self):
        """the turn by turn reading of the model's [mm]"""
        self._tbt_x = self._noise.tbt.apply(self._tbt_model_x) * M2MM
        self._tbt_y = self._noise.tbt.apply(self._tbt_model_y) * M2MM

    def _subscribe_orbit_events(self):
        """Subscribe to orbit_x / orbit_y (single pass: shot_x / shot_y) change events on RingSimulatorDevice.
        Called at init and retried via always_executed_hook until successful."""
        try:
            logger.info("BPMDevice %s: subscribing to %s orbit events (index=%d s_pos=%.3f)",
                        self.get_name(), RING_SIM_DEV, self.orbit_index, self.s_pos)
            ringsim = DeviceProxy(RING_SIM_DEV)
            ringsim.set_timeout_millis(3000)
            attr_x, attr_y = POSITION_ATTRIBUTES
            eid_x = ringsim.subscribe_event(
                attr_x, EventType.CHANGE_EVENT, self._on_orbit_x
            )
            eid_y = ringsim.subscribe_event(
                attr_y, EventType.CHANGE_EVENT, self._on_orbit_y
            )
            self._event_ids += [eid_x, eid_y]
            self._ringsim = ringsim  # keep reference alive
            self._subscribed = True
            logger.info("BPMDevice %s: subscribed OK (eid_x=%s eid_y=%s)",
                        self.get_name(), eid_x, eid_y)
        except Exception as exc:
            logger.debug("BPMDevice %s: subscription attempt failed (will retry): %s",
                         self.get_name(), exc)

    def _on_orbit_x(self, event):
        if event.err:
            logger.info("BPMDevice %s: orbit_x event error: %s",
                           self.get_name(), event.errors)
            return
        if self.orbit_index < 0:
            logger.info("BPMDevice %s: orbit_index=-1, cannot index orbit array",
                           self.get_name())
            return
        try:
            arr = event.attr_value.value
            if arr is None:
                logger.info("BPMDevice %s: orbit_x event value is None", self.get_name())
                return
            logger.debug("BPMDevice %s: orbit_x event len=%d index=%d",
                         self.get_name(), len(arr), self.orbit_index)
            if self.orbit_index >= len(arr):
                logger.debug("BPMDevice %s: orbit_index=%d >= orbit_x len=%d: no beam",
                             self.get_name(), self.orbit_index, len(arr))
            self._x = self._position_in(arr)
            self._sa_x = float(self._noise.sa.apply(self._x)) * M2MM
        except Exception as exc:
            logger.info("BPMDevice %s: _on_orbit_x failed: %s", self.get_name(), exc)

    def _on_orbit_y(self, event):
        if event.err:
            return
        if self.orbit_index < 0:
            return
        try:
            arr = event.attr_value.value
            if arr is not None:
                self._y = self._position_in(arr)
                self._sa_y = float(self._noise.sa.apply(self._y)) * M2MM
        except Exception as exc:
            logger.info("BPMDevice %s: _on_orbit_y failed: %s", self.get_name(), exc)

    def _position_in(self, arr) -> float:
        """this BPM's position in the simulator's orbit [m]; NaN (no beam) when the
        orbit does not reach this BPM's index (an orbit not calculated yet or lost)"""
        if self.orbit_index < len(arr):
            return float(arr[self.orbit_index])
        return float("nan")

    def delete_device(self):
        for proxy, ids in ((getattr(self, "_ringsim", None), getattr(self, "_event_ids", [])),
                           (getattr(self, "_noise_proxy", None), getattr(self, "_noise_event_ids", []))):
            try:
                if proxy is not None:
                    for eid in ids:
                        proxy.unsubscribe_event(eid)
            except Exception:
                pass

    @attribute(dtype=DevDouble, label="Horizontal position", unit="m",
               polling_period=1000)
    def x(self) -> float:
        return self._x

    @attribute(dtype=DevDouble, label="Vertical position", unit="m",
               polling_period=1000)
    def y(self) -> float:
        return self._y

    # --- as the Libera Brilliance Plus devices of SOLEIL II [mm]
    # slow acquisition (SA) and fast acquisition (FA): the closed orbit
    def _sa(self, name: str, value: float) -> float:
        self._check_units(name)
        return value

    def _orbit_sum(self) -> float:
        """1 with a closed orbit, else 0 (no beam: NaN positions)"""
        return float(np.isfinite(self._x) and np.isfinite(self._y))

    @attribute(dtype=DevDouble, label="X.Pos.SA", unit="mm", format="%8.4f",
               description="Slow Acquisition: X (closed orbit)")
    def XPosSA(self) -> float:
        return self._sa("XPosSA", self._sa_x)

    @attribute(dtype=DevDouble, label="Y.Pos.SA", unit="mm", format="%8.4f",
               description="Slow Acquisition: Y (closed orbit)")
    def YPosSA(self) -> float:
        return self._sa("YPosSA", self._sa_y)

    @attribute(dtype=DevDouble, label="Sum SA", format="%8.4f",
               description="Slow Acquisition: sum; the twin: 1 with a closed orbit, else 0")
    def SumSA(self) -> float:
        return self._orbit_sum()

    @attribute(dtype=DevDouble, label="X.Pos.FA", unit="mm", format="%8.4f",
               description="Fast Acquisition: X; the twin: as XPosSA")
    def XPosFA(self) -> float:
        return self._sa("XPosFA", self._sa_x)

    @attribute(dtype=DevDouble, label="Y.Pos.FA", unit="mm", format="%8.4f",
               description="Fast Acquisition: Y; the twin: as YPosSA")
    def YPosFA(self) -> float:
        return self._sa("YPosFA", self._sa_y)

    @attribute(dtype=DevDouble, label="Sum FA", format="%8.4f",
               description="Fast Acquisition: sum; the twin: as SumSA")
    def SumFA(self) -> float:
        return self._orbit_sum()

    # turn by turn: DDC and TDP serve the same in the twin
    def _tbt(self, name: str, which: str):
        if name.startswith(("X", "Y")):
            self._check_units(name)
        self._update_turn_by_turn()
        return getattr(self, which)

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, max_dim_x=MAX_TURNS,
               label="DDC X Pos.", unit="mm", format="%8.4f",
               description="Turn by turn (Digital Down Conversion): X Pos.")
    def XPosDDC(self):
        return self._tbt("XPosDDC", "_tbt_x")

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, max_dim_x=MAX_TURNS,
               label="DDC Y Pos.", unit="mm", format="%8.4f",
               description="Turn by turn (Digital Down Conversion): Y Pos.")
    def YPosDDC(self):
        return self._tbt("YPosDDC", "_tbt_y")

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, max_dim_x=MAX_TURNS,
               label="DDC Sum", format="%8.4f",
               description="Turn by turn (Digital Down Conversion): sum; the twin: the particles still there")
    def SumDDC(self):
        return self._tbt("SumDDC", "_tbt_sum")

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, max_dim_x=MAX_TURNS,
               label="TDP X Pos.", unit="mm", format="%8.4f",
               description="Turn by turn (Time Domain Processing): X Pos.; the twin: as XPosDDC")
    def XPosTDP(self):
        return self._tbt("XPosTDP", "_tbt_x")

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, max_dim_x=MAX_TURNS,
               label="TDP Y Pos.", unit="mm", format="%8.4f",
               description="Turn by turn (Time Domain Processing): Y Pos.; the twin: as YPosDDC")
    def YPosTDP(self):
        return self._tbt("YPosTDP", "_tbt_y")

    @attribute(dtype=DevDouble, dformat=AttrDataFormat.SPECTRUM, max_dim_x=MAX_TURNS,
               label="TDP Sum", format="%8.4f",
               description="Turn by turn (Time Domain Processing): sum; the twin: as SumDDC")
    def SumTDP(self):
        return self._tbt("SumTDP", "_tbt_sum")

    @attribute(dtype=int, access=AttrWriteType.READ_WRITE, min_value=1, max_value=MAX_TURNS,
               label="DD Buffer Size", unit="turns",
               description="The number of samples to be read on DD data source (the twin: for all BPMs)")
    def DDBufferSize(self) -> int:
        return int(self._ring_simulator().read_attribute("tbt_n_turns").value)

    @DDBufferSize.write
    def DDBufferSize(self, value: int):
        self._ring_simulator().write_attribute("tbt_n_turns", int(value))

    def _check_units(self, attribute_name: str) -> None:
        """once per attribute: its configured units (e.g. changed in the database) are
        not what it serves"""
        if attribute_name in self._units_checked:
            return
        self._units_checked.add(attribute_name)
        try:
            properties = self.get_device_attr().get_attr_by_name(attribute_name).get_properties()
            mismatches = unit_mismatches(properties)
        except Exception as exc:
            logger.info("BPMDevice %s: units of %s not checked: %s", self.get_name(), attribute_name, exc)
            return
        if mismatches:
            logger.warning("BPMDevice %s: %s serves %s, but is configured with %s",
                           self.get_name(), attribute_name, BPM_UNIT, ", ".join(mismatches))

    def _ring_simulator(self) -> DeviceProxy:
        if self._ringsim is None:
            self._ringsim = DeviceProxy(RING_SIM_DEV)
            self._ringsim.set_timeout_millis(3000)
        return self._ringsim

    def _update_turn_by_turn(self):
        """fetch this BPM's share once per new result of the ring simulator"""
        if not self.lattice_id:
            return
        ringsim = self._ring_simulator()
        count = ringsim.read_attribute("tbt_count").value
        if count == self._tbt_count:
            return
        data = np.asarray(ringsim.command_inout("TurnByTurnAt", self.lattice_id), dtype=np.float64)
        n = len(data) // 3
        self._tbt_model_x, self._tbt_model_y, self._tbt_sum = data[:n], data[n:2 * n], data[2 * n:]
        self._measure_tbt()
        self._tbt_count = count
