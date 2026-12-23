# tango_device_setup.py
from tango import Database, DbDevInfo, DevFailed

import importlib
import os
import time
from dataclasses import dataclass, field
from typing import Any, Sequence, Tuple
from dt4acc.core.utils.logger import get_logger
from dt4acc.config.data.querries import (
    get_unique_magnet_power_converters,
    get_elements_per_power_converter,
    get_unique_power_converters_for_types,
    get_bpms,
)

from dt4acc.custom_tango.ioc.devices.multipole_device import MultipoleDevice
from dt4acc.custom_tango.ioc.devices.steerer_device import HorizontalSteererDevice, VerticalSteererDevice
from dt4acc.custom_tango.ioc.devices.skew_quad_device import SkewQuadDevice
from dt4acc.custom_tango.ioc.devices.cavity_device import CavityDevice
from dt4acc.custom_tango.ioc.devices.virtual_devices import RingSimulatorDevice, RING_SIM_DEV
from dt4acc.custom_tango.ioc.devices.power_converter_device import PowerConverterDevice, CavityPowerConverterDevice
from dt4acc.custom_tango.ioc.devices.bpm_device import BPMDevice
from dt4acc.custom_tango.ioc.devices.pinhole_camera_device import PinholeCameraDevice
from dt4acc.custom_tango.ioc.mexec_client import (
    expected_view,
    lattice_properties_for_device,
)
from dt4acc_lib.model.utils.tango_resource_locator import TangoResourceLocator
from dt4acc.custom_tango.ioc.devices.server_grouping import server_for

logger = get_logger()



@dataclass
class DeviceCheckReport:
    present: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    #: registered in another server than server_grouping.server_for() gives (also in errors)
    other_server: list[str] = field(default_factory=list)


class DevicesInAnotherServer(RuntimeError):
    """The Tango database was registered with another server grouping: the
    devices are in servers that the twin does not start."""


@dataclass
class DeviceExpected:
    kind: str
    name: str
    class_name: str
    server_name: str
    instance_name: str
    properties: dict[str, list[str]] = field(default_factory=dict)

    @property
    def server_str(self) -> str:
        return f"{self.server_name}/{self.instance_name}"


@dataclass
class DevicePlan:
    devices: list[DeviceExpected] = field(default_factory=list)
    servers: set[tuple[str, str]] = field(default_factory=set)


def _add_expected_device(
    plan: DevicePlan,
    kind: str,
    name: str,
    class_name: str,
    server_name: str,
    instance_name: str,
    properties: dict[str, list[str]] | None = None,
) -> None:
    if not name:
        return
    plan.devices.append(
        DeviceExpected(
            kind=kind,
            name=name,
            class_name=class_name,
            server_name=server_name,
            instance_name=instance_name,
            properties=properties or {},
        )
    )
    plan.servers.add((server_name, instance_name))


def _bpm_lattice_positions() -> dict[str, tuple[int, float]]:
    """Map element UUID → (AT element index, s position) from the lattice."""
    import at as _at
    from dt4acc.core.bl.handle_lattice import lattice_loader

    lattice = lattice_loader.load()
    s_pos = _at.get_s_pos(lattice, range(len(lattice)))
    by_uuid: dict[str, tuple[int, float]] = {}
    for i, elem in enumerate(lattice):
        uuid = getattr(elem, "UUID", None)
        if uuid:
            by_uuid[uuid] = (i, float(s_pos[i]))
    return by_uuid


def _bpm_orbit_index_and_s_pos(bpm: dict, positions: dict[str, tuple[int, float]]) -> tuple[int, float]:
    """Orbit index (-1 if not in the lattice) and s position of a setup BPM entry.
    A s_pos of 0.0 in the setup file is taken as unknown and filled from the lattice."""
    orbit_index, lattice_s_pos = positions.get(bpm.get("uuid"), (-1, 0.0))
    if orbit_index < 0 and positions:
        # catalogue and lattice do not match: the BPM device would never move
        logger.warning(
            "BPM %s: uuid %r not found in the lattice, its x/y will stay at 0",
            bpm.get("name"), bpm.get("uuid"),
        )
    s_pos = float(bpm.get("s_pos", 0.0)) or lattice_s_pos
    return orbit_index, s_pos


#: "module:attribute", a sequence of dt4acc.core.bl.pinhole.PinholeCamera: the
#: pinhole cameras of the ring (their element: a UUID of the lattice); set by a
#: facility's launcher (e.g. SOLEIL's); unset or empty: none
PINHOLE_CAMERAS_ENV = "DT4ACC_PINHOLE_CAMERAS"


def pinhole_cameras() -> tuple:
    """the pinhole cameras named by :data:`PINHOLE_CAMERAS_ENV`; () if none"""
    spec = os.environ.get(PINHOLE_CAMERAS_ENV, "").strip()
    if not spec:
        return ()
    module, _, name = spec.partition(":")
    return tuple(getattr(importlib.import_module(module), name))


def _camera_properties(camera, positions: dict[str, tuple[int, float]]) -> dict[str, list[str]]:
    """the database properties of a pinhole camera device (element index -1 if not in the lattice)"""
    index, s_pos = positions.get(camera.element, (-1, 0.0))
    if index < 0 and positions:
        logger.warning("pinhole camera %s: element %r not in the lattice: it shows no beam",
                       camera.name, camera.element)
    geometry = camera.geometry
    return {
        "element_uuid": [camera.element],
        "element_index": [str(index)],
        "s_pos": [str(s_pos)],
        "image_width": [str(geometry.width)],
        "image_height": [str(geometry.height)],
        "pixel_size": [str(geometry.pixel)],
    }


def build_device_plan(bpm_positions: bool = True) -> DevicePlan:
    """
    Build the expected device inventory from the same source data used by
    registration.

    bpm_positions=False leaves the BPMs' orbit_index and s_pos out (-1, the
    catalogue's s_pos): they need the lattice, and check_devices() does not
    compare properties.
    """
    plan = DevicePlan()

    # Magnets
    for pc_name in get_unique_magnet_power_converters():
        for m in get_elements_per_power_converter(pc_name):
            magnet_name = m["name"]
            magnet_uuid = m.get("uuid", "")
            magnet_type = m.get("type", "")

            server_name, instance_name = server_for(magnet_name)

            if magnet_type == "Steerer":
                class_name = _steerer_class(magnet_name)
            else:
                class_name = _TYPE_TO_CLASS.get(magnet_type, "MultipoleDevice")

            lattice_prop = _lattice_property_for_magnet(magnet_name)

            props: dict[str, list[str]] = {}
            if magnet_uuid:
                props["element_uuid"] = [magnet_uuid]
            if pc_name:
                props["power_supply"] = [pc_name]
            props["lattice_property"] = [lattice_prop]

            _add_expected_device(
                plan,
                "magnet",
                magnet_name,
                class_name,
                server_name,
                instance_name,
                props,
            )

    # Power converters
    if expected_view() == "device":
        seen = set()
        for pc_name in get_unique_magnet_power_converters():
            if pc_name in seen:
                continue
            seen.add(pc_name)

            server_name, instance_name = server_for(pc_name)
            pc_magnet_names = [m["name"] for m in get_elements_per_power_converter(pc_name)]

            props: dict[str, list[str]] = {}
            if pc_magnet_names:
                props["magnets"] = pc_magnet_names

            _add_expected_device(
                plan,
                "power_converter",
                pc_name,
                "PowerConverterDevice",
                server_name,
                instance_name,
                props,
            )

    # Cavities
    for pc_name in get_unique_power_converters_for_types(["RFCavity"]):
        for m in get_elements_per_power_converter(pc_name):
            dev_name = m["name"]
            dev_uuid = m.get("uuid", "")
            dev_type = m.get("type", "")
            class_name = _TYPE_TO_CLASS.get(dev_type, "MultipoleDevice")

            server_name, instance_name = server_for(dev_name)

            props: dict[str, list[str]] = {}
            if dev_uuid:
                props["element_uuid"] = [dev_uuid]

            _add_expected_device(
                plan,
                "cavity",
                dev_name,
                class_name,
                server_name,
                instance_name,
                props,
            )

    # Ring simulator
    _add_expected_device(
        plan,
        "ring_simulator",
        RING_SIM_DEV,
        "RingSimulatorDevice",
        *server_for(RING_SIM_DEV),
        {},
    )

    # Cavity power converter — one shared PC for all cavities
    for cavity_pc_name in get_unique_power_converters_for_types(["RFCavity"]):
        _add_expected_device(
            plan,
            "cavity_power_converter",
            cavity_pc_name,
            "CavityPowerConverterDevice",
            *server_for(cavity_pc_name),
            {},
        )

    # BPMs
    positions: dict = {}
    if bpm_positions:
        try:
            positions = _bpm_lattice_positions()
        except Exception as e:
            logger.warning("BPM plan: could not build orbit index map: %s", e)

    for bpm in get_bpms():
        bpm_name = bpm.get("name")
        bpm_uuid = bpm.get("uuid")
        if not bpm_name:
            continue

        orbit_index, bpm_spos = _bpm_orbit_index_and_s_pos(bpm, positions)
        try:
            server_name, instance_name = server_for(bpm_name)

            props = {
                "lattice_id": [bpm_uuid] if bpm_uuid else [],
                "s_pos": [str(bpm_spos)],
                "orbit_index": [str(orbit_index)],
            }

            _add_expected_device(
                plan,
                "bpm",
                bpm_name,
                "BPMDevice",
                server_name,
                instance_name,
                props,
            )
        except Exception as e:
            logger.warning("BPM plan: skipping %s: %s", bpm_name, e)

    # Pinhole cameras (a facility's, see PINHOLE_CAMERAS_ENV)
    for camera in pinhole_cameras():
        _add_expected_device(
            plan,
            "pinhole_camera",
            camera.name,
            "PinholeCameraDevice",
            *server_for(camera.name),
            _camera_properties(camera, positions),
        )

    return plan


def check_devices() -> DeviceCheckReport:
    """
    Read-only validation entry point.

    This version checks whether Tango can resolve each expected device with
    get_device_info(), and that it is registered in the server that serves
    it (server_grouping.server_for). It does not validate properties yet.
    """
    db = Database()
    report = DeviceCheckReport()
    t0 = time.perf_counter()
    plan = build_device_plan(bpm_positions=False)
    t_plan = time.perf_counter()

    for expected in plan.devices:
        try:
            info = db.get_device_info(expected.name)
            if info is None:
                report.missing.append(f"{expected.kind}: {expected.name}")
            elif getattr(info, "ds_full_name", expected.server_str) != expected.server_str:
                # registered with another server grouping (server_grouping)
                report.other_server.append(f"{expected.kind}: {expected.name}")
                report.errors.append(
                    f"{expected.kind}: {expected.name}: registered in server "
                    f"{info.ds_full_name}, expected {expected.server_str} "
                    "(recreate the Tango database, e.g. --force-kill-db)"
                )
            else:
                report.present.append(f"{expected.kind}: {expected.name}")
        except Exception as e:
            report.errors.append(f"{expected.kind}: {expected.name}: {e}")

    logger.warning(
        "Device check: plan of %d devices in %.1f s, database checked in %.1f s",
        len(plan.devices), t_plan - t0, time.perf_counter() - t_plan,
    )
    return report
# Map JSON "type" field → Tango device class name
_TYPE_TO_CLASS = {
    "Quadrupole":              "MultipoleDevice",
    "Sextupole":               "MultipoleDevice",
    "Octupole":                "MultipoleDevice",
    "Multipole":               "MultipoleDevice",
    "Steerer":                 None,
    "QuadrupoleCorrector":     "SkewQuadDevice",
    "SkewQuadrupoleCorrector": "SkewQuadDevice",
    "RFCavity":                "CavityDevice",
}

def _lattice_property_for_magnet(name: str) -> str:
    """The AT lattice property this magnet device controls (e.g.
    "main_strength", "B1", "A1", "B2", "A2", "B4"), from the active
    facility's liaison manager (lattice_properties_for_device) — not
    re-derived from device-name patterns or a type/subtype dict.
    """
    props = lattice_properties_for_device(name)
    return props[0] if props else "main_strength"


def _steerer_class(name: str) -> str:
    """Horizontal vs vertical steerer class, from the magnet's actual
    lattice property (B1 = normal/horizontal kick, A1 = skew/vertical
    kick; x_kick / y_kick on an at.Corrector) rather than a subtype field
    or device name patterns.
    """
    if _lattice_property_for_magnet(name) in ("A1", "y_kick"):
        return "VerticalSteererDevice"
    return "HorizontalSteererDevice"


def _register_dservers(db: Database, servers: set[tuple[str, str]]):
    """
    Ensure a DServer device exists for each (server_name, instance_name).

    For (AN10-AR, EM) we create:
      name   = dserver/AN10-AR/EM
      server = AN10-AR/EM
      class  = DServer
    """
    for server_name, instance_name in sorted(servers):
        dserver_name = f"dserver/{server_name}/{instance_name}"
        server_str = f"{server_name}/{instance_name}"

        db_dev = DbDevInfo()
        db_dev._class = "DServer"
        db_dev.server = server_str
        db_dev.name = dserver_name

        try:
            db.add_device(db_dev)
            logger.info(f"🧱 Registered DServer device {dserver_name} (server={server_str})")
        except DevFailed as e:
            # Ignore 'already exists' style errors, log others
            msg = str(e)
            if "DB_DuplicateKey" in msg or "already" in msg or "Duplicate" in msg:
                logger.debug(f"DServer {dserver_name} already exists, skipping.")
            else:
                logger.error(f"❌ Failed to register DServer {dserver_name}: {e}")



def _register_magnets(db: Database, unique_servers: set[tuple[str, str]]):
    """Register magnet devices and properties."""
    # ------------------------------------------------------------
    # 1) Magnets — registered by Tango name (magnet TRL)
    #    UUID stored as DB property for AT element lookup.
    # ------------------------------------------------------------
    for pc_name in get_unique_magnet_power_converters():
        magnets = get_elements_per_power_converter(pc_name)
        for m in magnets:
            magnet_name = m["name"]
            magnet_uuid = m.get("uuid", "")
            magnet_type = m.get("type", "")
            try:
                server_name, instance_name = server_for(magnet_name)
                server_str    = f"{server_name}/{instance_name}"
                unique_servers.add((server_name, instance_name))

                # Pick the correct Tango class for this physical type
                if magnet_type == "Steerer":
                    class_name = _steerer_class(magnet_name)
                else:
                    class_name = _TYPE_TO_CLASS.get(magnet_type, "MultipoleDevice")

                lattice_prop = _lattice_property_for_magnet(magnet_name)

                db_dev        = DbDevInfo()
                db_dev._class = class_name
                db_dev.server = server_str
                db_dev.name   = magnet_name
                try:
                    db.add_device(db_dev)
                except DevFailed as e:
                    msg = str(e)
                    if "DB_DuplicateKey" not in msg and "already" not in msg:
                        raise

                # Always set properties — even if device already existed
                props = {}
                if magnet_uuid:
                    props["element_uuid"] = [magnet_uuid]
                if pc_name:
                    props["power_supply"] = [pc_name]
                props["lattice_property"] = [lattice_prop]
                db.put_device_property(magnet_name, props)

                logger.info("🧲 Registered magnet %s uuid=%s lattice_property=%s (server=%s)",
                            magnet_name, magnet_uuid, lattice_prop, server_str)
            except Exception as e:
                logger.error("❌ Failed to register magnet %s: %s", magnet_name, e)

def _register_power_converters(db: Database, unique_servers: set[tuple[str, str]]):
    """Register power converter devices and properties."""
    # ------------------------------------------------------------
    # 2) Power converters — device view only.
    #    In design view the magnet device is the control source — no PC devices.
    # ------------------------------------------------------------
    if expected_view() == "device":
        registered_pcs = set()
        for pc_name in get_unique_magnet_power_converters():
            if pc_name in registered_pcs:
                continue
            registered_pcs.add(pc_name)
            try:
                server_name, instance_name = server_for(pc_name)
                server_str    = f"{server_name}/{instance_name}"
                unique_servers.add((server_name, instance_name))

                db_dev        = DbDevInfo()
                db_dev._class = "PowerConverterDevice"
                db_dev.server = server_str
                db_dev.name   = pc_name
                try:
                    db.add_device(db_dev)
                except DevFailed as e:
                    msg = str(e)
                    if "DB_DuplicateKey" not in msg and "already" not in msg:
                        raise

                # Always set properties
                pc_magnet_names = [m["name"] for m in get_elements_per_power_converter(pc_name)]
                if pc_magnet_names:
                    db.put_device_property(pc_name, {"magnets": pc_magnet_names})

                logger.info("⚡ Registered PC %s (server=%s)", pc_name, server_str)
            except Exception as e:
                logger.warning("Skipping PC %s (not a valid TRL?): %s", pc_name, e)

def _register_cavities(db: Database, unique_servers: set[tuple[str, str]]):
    """Register cavity devices."""
    # 2) Cavities — registered as typed devices
    # ------------------------------------------------------------
    for pc_name in get_unique_power_converters_for_types(["RFCavity"]):
        for m in get_elements_per_power_converter(pc_name):
            dev_name  = m["name"]
            dev_uuid  = m.get("uuid", "")
            dev_type  = m.get("type", "")
            class_name = _TYPE_TO_CLASS.get(dev_type, "MultipoleDevice")
            try:
                server_name, instance_name = server_for(dev_name)
                server_str    = f"{server_name}/{instance_name}"
                unique_servers.add((server_name, instance_name))

                db_dev        = DbDevInfo()
                db_dev._class = class_name
                db_dev.server = server_str
                db_dev.name   = dev_name
                db.add_device(db_dev)

                if dev_uuid:
                    try:
                        db.put_device_property(dev_name, {"element_uuid": [dev_uuid]})
                    except Exception as e:
                        logger.warning("Could not set uuid for %s: %s", dev_name, e)

                logger.info("📡 Registered %s %s uuid=%s (server=%s)",
                            class_name, dev_name, dev_uuid, server_str)
            except Exception as e:
                logger.error("❌ Failed to register %s %s: %s", dev_type, dev_name, e)

def _register_ring_simulator(db: Database, unique_servers: set[tuple[str, str]]):
    """Register the RingSimulatorDevice."""
    # 3) Single RingSimulatorDevice — the twin's physics (orbit, tunes, ...)
    # ------------------------------------------------------------
    try:
        server_name, instance_name = server_for(RING_SIM_DEV)
        server_str    = f"{server_name}/{instance_name}"
        unique_servers.add((server_name, instance_name))

        db_dev        = DbDevInfo()
        db_dev._class = "RingSimulatorDevice"
        db_dev.server = server_str
        db_dev.name   = RING_SIM_DEV
        db.add_device(db_dev)
        logger.info("🔭 Registered RingSimulatorDevice %s (server=%s)", RING_SIM_DEV, server_str)
    except Exception as e:
        logger.error("❌ Failed to register RingSimulatorDevice: %s", e)


def _register_cavity_power_converter(db: Database, unique_servers: set[tuple[str, str]]):
    """Register the shared cavity power converter (one PC for all cavities)."""
    for cavity_pc_name in get_unique_power_converters_for_types(["RFCavity"]):
        try:
            server_name, instance_name = server_for(cavity_pc_name)
            server_str    = f"{server_name}/{instance_name}"
            unique_servers.add((server_name, instance_name))

            db_dev        = DbDevInfo()
            db_dev._class = "CavityPowerConverterDevice"
            db_dev.server = server_str
            db_dev.name   = cavity_pc_name
            db.add_device(db_dev)
            logger.info("⚡ Registered cavity PC %s (server=%s)", cavity_pc_name, server_str)
        except Exception as e:
            logger.error("❌ Failed to register cavity PC %s: %s", cavity_pc_name, e)

def _register_bpms(db: Database, unique_servers: set[tuple[str, str]]):
    """Register BPM devices and properties."""
    # 4) BPM devices — one per Monitor element, read-only
    # ------------------------------------------------------------
    # uuid → (AT element index, s position), loaded from the lattice directly
    bpm_positions: dict = {}
    try:
        bpm_positions = _bpm_lattice_positions()
    except Exception as e:
        logger.warning("BPM registration: could not build orbit index map: %s", e)

    for bpm in get_bpms():
        bpm_name = bpm.get("name")
        bpm_uuid = bpm.get("uuid")
        if not bpm_name:
            continue

        orbit_index, bpm_spos = _bpm_orbit_index_and_s_pos(bpm, bpm_positions)
        if orbit_index == -1:
            logger.warning("BPM %s: uuid=%s not found in lattice BPM map", bpm_name, bpm_uuid)

        try:
            server_name, instance_name = server_for(bpm_name)
            server_str    = f"{server_name}/{instance_name}"
            unique_servers.add((server_name, instance_name))

            db_dev        = DbDevInfo()
            db_dev._class = "BPMDevice"
            db_dev.server = server_str
            db_dev.name   = bpm_name
            db.add_device(db_dev)
            db.put_device_property(bpm_name, {
                "lattice_id":  [bpm_uuid],
                "s_pos":       [str(bpm_spos)],
                "orbit_index": [str(orbit_index)],
            })
            logger.info("📡 Registered BPMDevice %s uuid=%s s_pos=%.3f orbit_index=%d (server=%s)",
                        bpm_name, bpm_uuid, bpm_spos, orbit_index, server_str)
        except Exception as e:
            logger.error("❌ Failed to register BPMDevice %s: %s", bpm_name, e)

    logger.info("✔ Unique (server_name, instance_name) pairs: %s", unique_servers)
    logger.info("✔ Device registration DONE. We have %d servers to start.", len(unique_servers))

    # ------------------------------------------------------------
    # 5) Make sure dserver/<server_name>/<instance_name> exists
    # ------------------------------------------------------------
    _register_dservers(db, unique_servers)

    return sorted(unique_servers)

def _register_pinhole_cameras(db: Database, unique_servers: set[tuple[str, str]]):
    """Register the pinhole camera devices (see PINHOLE_CAMERAS_ENV) and their properties."""
    cameras = pinhole_cameras()
    if not cameras:
        return
    positions: dict = {}
    try:
        positions = _bpm_lattice_positions()
    except Exception as e:
        logger.warning("pinhole camera registration: could not read the lattice: %s", e)
    for camera in cameras:
        try:
            server_name, instance_name = server_for(camera.name)
            unique_servers.add((server_name, instance_name))
            db_dev = DbDevInfo()
            db_dev._class = "PinholeCameraDevice"
            db_dev.server = f"{server_name}/{instance_name}"
            db_dev.name = camera.name
            db.add_device(db_dev)
            props = _camera_properties(camera, positions)
            db.put_device_property(camera.name, props)
            logger.info("📷 Registered PinholeCameraDevice %s element=%s index=%s (server=%s)",
                        camera.name, camera.element, props["element_index"][0], db_dev.server)
        except Exception as e:
            logger.error("❌ Failed to register PinholeCameraDevice %s: %s", camera.name, e)


def register_all_devices():
    """
    Register ALL devices of the setup file in the Tango DB.

    - Device *names* are the facility's Tango names (domain/family/member).
    - For each device name:
        domain  -> server_name
        family  -> instance_name
        server  -> f"{server_name}/{instance_name}"
    - Also registers DServer devices for each (server_name, instance_name).

    Returns:
        list[(server_name, instance_name)] : all unique device servers to start.
    """
    db = Database()
    t0 = time.perf_counter()
    plan = build_device_plan()
    t_plan = time.perf_counter()
    unique_servers: set[tuple[str, str]] = set(plan.servers)

    logger.info("📝 Registering ALL devices into Tango DB...")
    logger.info("🧭 Planned %d devices across %d servers", len(plan.devices), len(plan.servers))

    _register_magnets(db, unique_servers)
    _register_power_converters(db, unique_servers)
    _register_cavities(db, unique_servers)
    _register_ring_simulator(db, unique_servers)
    _register_cavity_power_converter(db, unique_servers)
    _register_bpms(db, unique_servers)
    _register_pinhole_cameras(db, unique_servers)

    logger.info("✔ Unique (server_name, instance_name) pairs: %s", unique_servers)
    logger.info("✔ Device registration DONE. We have %d servers to start.", len(unique_servers))

    # ------------------------------------------------------------
    # 5) Make sure dserver/<server_name>/<instance_name> exists
    # ------------------------------------------------------------
    _register_dservers(db, unique_servers)

    logger.warning(
        "Device registration: plan of %d devices in %.1f s, %d servers registered in %.1f s",
        len(plan.devices), t_plan - t0, len(unique_servers), time.perf_counter() - t_plan,
    )
    return sorted(unique_servers)


def ensure_devices(register_missing: bool = False):
    """
    Unified public entrypoint.

    register_missing=False:
        run read-only checks

    register_missing=True:
        register missing devices (current behaviour)
    """
    if register_missing:
        return register_all_devices()

    report = check_devices()
    if report.other_server:
        # the twin would start other servers than those of the database: none of
        # these devices would be served, maybe not even the simulator (review of #134)
        from dt4acc.custom_tango.ioc.devices.server_grouping import SERVER_GROUPING_ENV, server_grouping

        raise DevicesInAnotherServer(
            f"{len(report.other_server)} devices are registered in other Tango servers than those of "
            f"{SERVER_GROUPING_ENV}={server_grouping()} (e.g. {report.errors[0]}): the database was "
            "registered with another grouping. Recreate it (--force-kill-db) and register the devices "
            f"again, or start with the grouping it was registered with"
        )
    if report.errors:
        logger.warning(
            "%d devices will not be served: %s%s",
            len(report.errors),
            "; ".join(report.errors[:3]),
            " ..." if len(report.errors) > 3 else "",
        )
    tmp = [family_trl_to_single_server_arguments(trl) for trl in report.present]
    single_server_args = list(set(tmp))
    return single_server_args


def family_trl_to_single_server_arguments(family_and_trl: Sequence[str]) -> Tuple[str, str]:
    """Todo: need to rework DeviceCheckReport to contain proper isolated TRL's
    """
    family, trl = family_and_trl.split(":")
    return server_for(trl.strip())


def get_all_device_classes():
    """Return all device classes used by the servers."""
    return [
        MultipoleDevice,
        HorizontalSteererDevice,
        VerticalSteererDevice,
        SkewQuadDevice,
        CavityDevice,
        PowerConverterDevice,
        CavityPowerConverterDevice,
        RingSimulatorDevice,
        BPMDevice,
        PinholeCameraDevice,
    ]
