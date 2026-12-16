"""KIT storage ring (KARA): the twin's files, device database, lattice, liaison
and translation

Nothing of KIT's data is in this repository. The twin reads two files of a
local data directory (``DT4ACC_KIT_DATA_DIR``, default
``~/Documents/dt4acc_config_data_kit``):

* ``accelerator_setup.json``: the device database (magnets with their supply,
  calibration and range; BPMs; cavities; beam current)
* ``kit_lattice.json``: the lattice (pyAT's JSON), its magnets and BPMs
  named as the device database

Both are made once from KIT's MATLAB Middle Layer (MML) data by
:mod:`.make_accelerator_setup` (:func:`make_files`), with Python only: who
runs the twin needs neither MML nor MATLAB.

Devices, as MML's accelerator object (``AO``) knows them:

* supplies: the channel name of the setpoint without ``:Current:Setpoint``
  (e.g. one supply per quadrupole family, one per corrector)
* magnets: ``<family>-S<sector>-<NN>`` (KIT's MML has no per magnet names);
  the lattice element at the device's ``AT.ATIndex`` gets that name
* BPMs: the channel name of the horizontal slow acquisition without ``:SA:X``

Calibration, as MML's ``anka_amp2k.m``: ``K = polyval(amp2k, I) / E``, E in
GeV (``anka_magnetconfig.m``; ``amp2k`` in the device database, highest order
first). In dt4acc's terms ``K * Brho = polyval(amp2k * 1e9 / c, I)``:
dt4acc-lib's ``PolynomCoefficients`` with ``polynomial_of="device"``, the
current for a strength the real root within MML's setpoint range (as
``anka_k2amp.m``). A corrector: its kick [rad] instead of K.

Not as in MML (yet): MML forces K to its sign (``physicsSign``) and to 0
below 1 uA of a unipolar supply; the twin uses the polynomial as it is.
"""
import json
import os
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import at
import numpy as np
from scipy.constants import c as SPEED_OF_LIGHT

from dt4acc.core.utils.energy import energy_to_brho
from dt4acc_lib.bl.liaison_manager import LiaisonManager
from dt4acc_lib.bl.translator_service import TranslatorService
from dt4acc_lib.model.utils.identifiers import ConversionID, DevicePropertyID, LatticeElementPropertyID
from dt4acc_lib.model.utils.liaison_manager_lookup_table import (
    LiaisonManagerForwardLookupElement,
    LiaisonManagerForwardLookupTable,
    LiaisonManagerInverseLookupElement,
    LiaisonManagerInverseLookupTable,
)
from dt4acc_lib.model.utils.translator_manager_lookup_table import (
    IdentityMapper,
    PolynomCoefficients,
    Range,
    TranslatorLookupTable,
    TranslatorLookupTableElement,
)

#: environment variable: the twin's data directory
DATA_DIR_ENV = "DT4ACC_KIT_DATA_DIR"
DEFAULT_DATA_DIR = Path.home() / "Documents" / "dt4acc_config_data_kit"
SETUP_FILE = "accelerator_setup.json"
LATTICE_FILE = "kit_lattice.json"

#: Brho [T m] per GeV/c: K * E[GeV] (MML) = K * Brho / BRHO_PER_GEV
BRHO_PER_GEV = 1e9 / SPEED_OF_LIGHT

#: MML family -> (device type, lattice property)
MAGNET_FAMILIES: Dict[str, Tuple[str, str]] = {
    "Q1": ("Quadrupole", "B2"),
    "Q2": ("Quadrupole", "B2"),
    "Q3": ("Quadrupole", "B2"),
    "Q4": ("Quadrupole", "B2"),
    "Q5": ("Quadrupole", "B2"),
    "SH": ("Sextupole", "B3"),
    "SV1": ("Sextupole", "B3"),
    "SV2": ("Sextupole", "B3"),
    "HCM": ("Steerer", "x_kick"),
    "VCM": ("Steerer", "y_kick"),
}
MAGNET_TYPES = ("Quadrupole", "Sextupole", "Steerer")
#: families MML's calibration (``anka_magnetconfig.m``) knows by another name
CALIBRATION_FAMILY = {"SV1": "SV", "SV2": "SV"}
#: families without lattice indices in AO: (the family holding them, first, step).
#: Todo: to be confirmed by KIT: SV1 drives the first SV of each pair, SV2 the second
SPLIT_INDICES = {"SV1": ("SV", 0, 2), "SV2": ("SV", 1, 2)}

SUPPLY_SUFFIX = ":Current:Setpoint"
BPM_SUFFIX = ":SA:X"
BPM_FAMILY = "BPMx"
RF_FAMILY = "RF"
DCCT_FAMILY = "DCCT"

#: results of the simulation engine, passed through unchanged
RESULT_ELEMENTS = (("twiss", "parameters"), ("track", "pos"), ("survey", "s"))


# --------------------------------------------------------------------------
# the twin's files, from KIT's MML data
# --------------------------------------------------------------------------
def _split(channel: str) -> Tuple[str, str]:
    base, _, field = channel.rpartition(":")
    return base, field


def magnet_name(family: str, device: Sequence[int]) -> str:
    sector, number = (int(v) for v in device)
    return f"{family}-S{sector}-{number:02d}"


def _indices(ao: dict, family: str) -> np.ndarray:
    from dt4acc.custom_facility.kit import data as kit_data

    indices = kit_data.at_indices(ao, family)
    if indices is not None:
        return indices
    if family not in SPLIT_INDICES:
        raise ValueError(f"MML family {family}: no lattice indices (AT.ATIndex)")
    holder, first, step = SPLIT_INDICES[family]
    held = kit_data.at_indices(ao, holder)
    if held is None:
        raise ValueError(f"MML family {family}: no lattice indices, nor in {holder}")
    return np.sort(held)[first::step]


def magnet_records(kd) -> List[dict]:
    """one record per magnet: type, family, name, pc (its supply), the lattice
    element's index, lattice property, calibration ``amp2k`` (highest order
    first, K * E[GeV]) and MML's setpoint range"""
    from dt4acc.custom_facility.kit import data as kit_data

    records = []
    for family, (kind, lattice_property) in MAGNET_FAMILIES.items():
        if family not in kd.ao:
            continue
        devices = kit_data.device_list(kd.ao, family)
        channels = kit_data.channel_names(kd.ao, family)
        indices = _indices(kd.ao, family)
        if not (len(devices) == len(channels) == len(indices)):
            raise ValueError(f"MML family {family}: {len(devices)} devices, {len(channels)} channels, "
                             f"{len(indices)} lattice indices")
        calibration_ = kd.calibrations.get(CALIBRATION_FAMILY.get(family, family))
        if calibration_ is None:
            raise ValueError(f"MML family {family}: no calibration in {kit_data.MAGNETCONFIG}")
        rng = kit_data.setpoint_range(kd.ao, family)
        for device, channel, index in zip(devices, channels, indices):
            if not channel.endswith(SUPPLY_SUFFIX):
                raise ValueError(f"MML family {family}: channel {channel!r}, expected ...{SUPPLY_SUFFIX}")
            records.append(dict(
                type=kind, family=family, name=magnet_name(family, device),
                device=[int(v) for v in device], pc=channel[: -len(SUPPLY_SUFFIX)], index=int(index),
                lattice_property=lattice_property, amp2k=list(calibration_.for_device(device)),
                range=list(rng) if rng else None,
            ))
    return records


def bpm_records(kd) -> List[dict]:
    from dt4acc.custom_facility.kit import data as kit_data

    channels = kit_data.channel_names(kd.ao, BPM_FAMILY, "Monitor")
    indices = kit_data.at_indices(kd.ao, BPM_FAMILY)
    devices = kit_data.device_list(kd.ao, BPM_FAMILY)
    if indices is None or not (len(indices) == len(channels) == len(devices)):
        raise ValueError(f"MML family {BPM_FAMILY}: channels and lattice indices do not match")
    return [dict(type="BPM", name=ch[: -len(BPM_SUFFIX)] if ch.endswith(BPM_SUFFIX) else ch,
                 device=[int(v) for v in dev], index=int(i))
            for ch, i, dev in zip(channels, indices, devices)]


def cavity_records(kd, ring: at.Lattice) -> List[dict]:
    """the cavities, named uniquely (``<FamName>-<n>`` where several share one:
    dt4acc-lib finds an element by its name, the first of that name); all
    driven by MML's RF channel"""
    from dt4acc.custom_facility.kit import data as kit_data

    channels = kit_data.channel_names(kd.ao, RF_FAMILY)
    if not channels:
        raise ValueError(f"MML family {RF_FAMILY}: no setpoint channel")
    base, field = _split(channels[0])
    hz_per_unit = float((kd.ao[RF_FAMILY].get("Setpoint") or {}).get("HW2PhysicsParams", 1.0))
    indices = [i for i, e in enumerate(ring) if isinstance(e, at.RFCavity)]
    counts = Counter(ring[i].FamName for i in indices)
    seen = Counter()
    records = []
    for i in indices:
        name = ring[i].FamName
        if counts[name] > 1:
            seen[name] += 1
            name = f"{name}-{seen[name]}"
        records.append(dict(type="RFCavity", name=name, index=i, rf_pv=base, rf_field=field,
                            hz_per_unit=hz_per_unit))
    return records


def beam_current_records(kd) -> List[dict]:
    from dt4acc.custom_facility.kit import data as kit_data

    if DCCT_FAMILY not in kd.ao:
        return []
    channels = kit_data.channel_names(kd.ao, DCCT_FAMILY, "Monitor")
    if not channels:
        return []
    base, field = _split(channels[0])
    return [dict(type="BeamCurrent", name=base, field=field)]


def name_lattice_elements(ring: at.Lattice, records: Sequence[dict]) -> None:
    """the lattice elements of the devices get their names (``FamName``):
    MML's lattice names all magnets of a family alike"""
    for record in records:
        if "index" not in record:
            continue
        if not 0 <= record["index"] < len(ring):
            raise ValueError(f"{record['name']}: lattice index {record['index']}, the lattice has {len(ring)}")
        element = ring[record["index"]]
        kind = record["type"]
        if kind in MAGNET_TYPES:
            needs = "KickAngle" if record["lattice_property"].endswith("_kick") else "PolynomB"
            ok = hasattr(element, needs)
        elif kind == "BPM":
            needs, ok = "a monitor", isinstance(element, at.Monitor)
        elif kind == "RFCavity":
            needs, ok = "a cavity", isinstance(element, at.RFCavity)
        else:
            continue
        if not ok:
            raise ValueError(f"{record['name']}: lattice element {record['index']} ({element.FamName}, "
                             f"{type(element).__name__}) is not {needs}")
        element.FamName = record["name"]
    names = [r["name"] for r in records if "index" in r]
    if len(set(names)) != len(names):
        raise ValueError("KIT: device names are not unique")


def make_files(kd) -> Tuple[List[dict], at.Lattice]:
    """from KIT's MML data: the device database and the lattice, named as it"""
    ring = kd.lattice
    records = magnet_records(kd) + bpm_records(kd) + cavity_records(kd, ring) + beam_current_records(kd)
    name_lattice_elements(ring, records)
    return records, ring


def write_files(kd, out_dir: "str | Path") -> Tuple[Path, Path]:
    out_dir = Path(out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    records, ring = make_files(kd)
    setup_file, lattice_file = out_dir / SETUP_FILE, out_dir / LATTICE_FILE
    with open(setup_file, "wt") as fp:
        json.dump(records, fp, indent=1)
    ring.save(str(lattice_file))
    return setup_file, lattice_file


# --------------------------------------------------------------------------
# the twin, from its files
# --------------------------------------------------------------------------
@dataclass
class KitTwinSetup:
    lattice: at.Lattice
    #: the device database (``accelerator_setup.json``)
    records: List[dict]
    bpms: List[str]
    cavities: List[str]
    #: RF: PV base name, field, Hz per PV unit (MML: ``HW2PhysicsParams``)
    rf: Tuple[str, str, float]
    #: beam current: PV base name, field
    dcct: Optional[Tuple[str, str]]
    harmonic_number: int
    brho: float

    @property
    def magnets(self) -> List[dict]:
        return [r for r in self.records if r["type"] in MAGNET_TYPES]


def data_dir(path: "str | Path | None" = None) -> Path:
    return Path(path or os.environ.get(DATA_DIR_ENV) or DEFAULT_DATA_DIR).expanduser()


def setup_from(records: Sequence[dict], ring: at.Lattice) -> KitTwinSetup:
    records = list(records)
    # names the lattice's elements if not yet (a lattice straight from MML)
    name_lattice_elements(ring, records)
    cavities = [r for r in records if r["type"] == "RFCavity"]
    if not cavities:
        raise ValueError(f"{SETUP_FILE}: no cavity")
    rf = cavities[0]
    dcct = next((r for r in records if r["type"] == "BeamCurrent"), None)
    return KitTwinSetup(
        lattice=ring, records=records,
        bpms=[r["name"] for r in records if r["type"] == "BPM"],
        cavities=[r["name"] for r in cavities],
        rf=(rf["rf_pv"], rf["rf_field"], float(rf["hz_per_unit"])),
        dcct=(dcct["name"], dcct["field"]) if dcct else None,
        harmonic_number=int(getattr(ring, "harmonic_number", 0) or 0),
        brho=energy_to_brho(ring.energy),
    )


def load_setup(path: "str | Path | None" = None, *, setup_file: "str | Path | None" = None,
               lattice_file: "str | Path | None" = None) -> KitTwinSetup:
    """the twin from its data directory (``DT4ACC_KIT_DATA_DIR``); either file
    can be given on its own (``DT4ACC_ACCELERATOR_SETUP_FILE``, ``DT4ACC_LATTICE_FILE``)"""
    root = data_dir(path)
    setup_file = Path(setup_file or os.environ.get("DT4ACC_ACCELERATOR_SETUP_FILE") or root / SETUP_FILE)
    lattice_file = Path(lattice_file or os.environ.get("DT4ACC_LATTICE_FILE") or root / LATTICE_FILE)
    for f, what in ((setup_file, "device database"), (lattice_file, "lattice")):
        if not f.is_file():
            raise FileNotFoundError(
                f"KIT twin: {what} {f} missing; make it from KIT's MML data with "
                f"python -m dt4acc.custom_facility.kit.make_accelerator_setup <KIT's MML directory> {root}")
    with open(setup_file, "rt") as fp:
        records = json.load(fp)
    return setup_from(records, at.load_lattice(str(lattice_file)))


# --------------------------------------------------------------------------
# liaison and translation
# --------------------------------------------------------------------------
def calibration(record: dict) -> PolynomCoefficients:
    """``K * Brho = polyval(amp2k * 1e9 / c, I)`` (lowest order first for dt4acc-lib)"""
    rng = Range(*record["range"]) if record.get("range") else None
    return PolynomCoefficients(
        coeffs=[float(v) * BRHO_PER_GEV for v in record["amp2k"][::-1]],
        energy_dependent=True,
        polynomial_of="device",
        range=rng,
    )


def build_lookup_tables(setup: KitTwinSetup):
    fwd = defaultdict(list)
    inv = defaultdict(list)
    conversions = []

    def add(dev_p, lat_p, conversion, *, forward: bool):
        if forward:
            fwd[lat_p].append(dev_p)
        inv[dev_p].append(lat_p)
        conversions.append(TranslatorLookupTableElement(ConversionID(lat_p, dev_p), conversion))

    same = PolynomCoefficients([0.0, 1.0], energy_dependent=False)
    for record in setup.magnets:
        name, pc = record["name"], record["pc"]
        lat_p = LatticeElementPropertyID(element_name=name, property=record["lattice_property"])
        per_current = calibration(record)
        add(DevicePropertyID(device_name=pc, property="set_current"), lat_p, per_current, forward=True)
        add(DevicePropertyID(device_name=pc, property="rdbk_current"), lat_p, per_current, forward=False)
        # the magnet in lattice units (twin only)
        add(DevicePropertyID(device_name=name, property="main_strength"), lat_p, same, forward=False)
        add(DevicePropertyID(device_name=name, property="main_strength_rdbk"), lat_p, same, forward=False)
        if record["type"] != "Steerer":
            for offset, lattice_offset in (("x", "dx"), ("y", "dy")):
                add(DevicePropertyID(device_name=name, property=offset),
                    LatticeElementPropertyID(element_name=name, property=lattice_offset), same, forward=False)

    per_unit = PolynomCoefficients([0.0, 1.0 / setup.rf[2]], energy_dependent=False)
    for cavity in setup.cavities:
        lat_p = LatticeElementPropertyID(element_name=cavity, property="frequency")
        add(DevicePropertyID(device_name="master_clock", property="frequency"), lat_p, per_unit, forward=True)
        add(DevicePropertyID(device_name="master_clock", property="reference_frequency"), lat_p, per_unit,
            forward=False)
        add(DevicePropertyID(device_name=cavity, property="frequency"), lat_p, per_unit, forward=False)

    for elem, prop in RESULT_ELEMENTS:
        add(DevicePropertyID(device_name=elem, property=prop),
            LatticeElementPropertyID(element_name=elem, property=prop), IdentityMapper(), forward=True)

    lut_fwd = [LiaisonManagerForwardLookupElement(lat_id=k, dev_ids=v) for k, v in fwd.items()]
    lut_inv = [LiaisonManagerInverseLookupElement(dev_id=k, lat_ids=v) for k, v in inv.items()]
    return lut_fwd, lut_inv, conversions


def build_managers(setup: KitTwinSetup) -> Tuple[LiaisonManager, TranslatorService]:
    lut_fwd, lut_inv, conversions = build_lookup_tables(setup)
    fwd = LiaisonManagerForwardLookupTable(lut_fwd)
    inv = LiaisonManagerInverseLookupTable(lut_inv)
    fwd.verify()
    inv.verify()
    lm = LiaisonManager(forward_lut=fwd, inverse_lut=inv)
    ts = TranslatorService(lut=TranslatorLookupTable(lut=conversions), brho=setup.brho)
    return lm, ts


__all__ = ["BRHO_PER_GEV", "DATA_DIR_ENV", "KitTwinSetup", "LATTICE_FILE", "MAGNET_FAMILIES", "SETUP_FILE",
           "build_managers", "calibration", "load_setup", "make_files", "magnet_name", "setup_from",
           "write_files"]
