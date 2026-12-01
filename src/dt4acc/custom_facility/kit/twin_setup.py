"""KIT storage ring (KARA): device database, lattice, liaison and translation,
built when the twin starts from KIT's own data (:mod:`.data`)

Nothing of KIT's data is in this repository: the device database is held in
memory (:func:`dt4acc.config.data.querries.configure_data`), the managers are
made from it.

Devices, as MML's accelerator object (``AO``) knows them:

* supplies: the channel name of the setpoint without ``:Current:Setpoint``
  (e.g. one supply per quadrupole family, one per corrector)
* magnets: ``<family>-S<sector>-<NN>`` (KIT's MML has no per magnet names);
  the lattice element at the device's ``AT.ATIndex`` is given that name
* BPMs: the channel name of the horizontal slow acquisition without ``:SA:X``

Calibration, as MML's ``anka_amp2k.m``: ``K = polyval(PolyCoeffs, I) / E``,
E in GeV (``anka_magnetconfig.m``). In dt4acc's terms ``K * Brho =
polyval(PolyCoeffs * 1e9 / c, I)``: dt4acc-lib's ``PolynomCoefficients`` with
``polynomial_of="device"``, the current for a strength the real root within
MML's setpoint range (as ``anka_k2amp.m``). A corrector: its kick [rad]
instead of K.

Not as in MML (yet): MML forces K to its sign (``physicsSign``) and to 0
below 1 uA of a unipolar supply; the twin uses the polynomial as it is.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import at
import numpy as np
from scipy.constants import c as SPEED_OF_LIGHT

from dt4acc.core.utils.energy import energy_to_brho
from dt4acc.custom_facility.kit import data as kit_data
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


@dataclass
class KitTwinSetup:
    lattice: at.Lattice
    #: the device database (``accelerator_setup.json``'s records, in memory)
    records: List[dict]
    bpms: List[str]
    cavities: List[str]
    #: RF: PV base name, field, Hz per PV unit (MML: ``HW2PhysicsParams``)
    rf: Tuple[str, str, float]
    #: beam current: PV base name, field
    dcct: Optional[Tuple[str, str]]
    harmonic_number: int
    brho: float


def _split(channel: str) -> Tuple[str, str]:
    base, _, field = channel.rpartition(":")
    return base, field


def magnet_name(family: str, device: Sequence[int]) -> str:
    sector, number = (int(v) for v in device)
    return f"{family}-S{sector}-{number:02d}"


def _indices(ao: dict, family: str) -> np.ndarray:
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


def magnet_records(kd: kit_data.KitData) -> List[dict]:
    """one record per magnet: type, family, name, pc (its supply), the lattice
    element's index, lattice property, calibration (highest order first) and range"""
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
        calibration = kd.calibrations.get(CALIBRATION_FAMILY.get(family, family))
        if calibration is None:
            raise ValueError(f"MML family {family}: no calibration in {kit_data.MAGNETCONFIG}")
        rng = kit_data.setpoint_range(kd.ao, family)
        for device, channel, index in zip(devices, channels, indices):
            if not channel.endswith(SUPPLY_SUFFIX):
                raise ValueError(f"MML family {family}: channel {channel!r}, expected ...{SUPPLY_SUFFIX}")
            records.append(dict(
                type=kind, family=family, name=magnet_name(family, device),
                pc=channel[: -len(SUPPLY_SUFFIX)], index=int(index), lattice_property=lattice_property,
                coeffs=list(calibration.for_device(device)), range=list(rng) if rng else None,
            ))
    return records


def bpm_records(kd: kit_data.KitData) -> List[Tuple[str, int]]:
    channels = kit_data.channel_names(kd.ao, BPM_FAMILY, "Monitor")
    indices = kit_data.at_indices(kd.ao, BPM_FAMILY)
    if indices is None or len(indices) != len(channels):
        raise ValueError(f"MML family {BPM_FAMILY}: channels and lattice indices do not match")
    return [(ch[: -len(BPM_SUFFIX)] if ch.endswith(BPM_SUFFIX) else ch, int(i)) for ch, i in zip(channels, indices)]


def name_lattice_elements(ring: at.Lattice, records: Sequence[dict], bpms: Sequence[Tuple[str, int]]) -> None:
    """the lattice elements of the magnets and BPMs get their names (``FamName``):
    MML's lattice names all magnets of a family alike"""
    for record in records:
        element = ring[record["index"]]
        needs = "KickAngle" if record["lattice_property"].endswith("_kick") else "PolynomB"
        if not hasattr(element, needs):
            raise ValueError(f"{record['name']}: lattice element {record['index']} ({element.FamName}, "
                             f"{type(element).__name__}) has no {needs}")
        element.FamName = record["name"]
    for name, index in bpms:
        if not isinstance(ring[index], at.Monitor):
            raise ValueError(f"BPM {name}: lattice element {index} ({ring[index].FamName}) is no monitor")
        ring[index].FamName = name
    names = [r["name"] for r in records] + [name for name, _ in bpms]
    if len(set(names)) != len(names):
        raise ValueError("KIT: magnet and BPM names are not unique")


def name_cavities(ring: at.Lattice) -> List[str]:
    """the cavities' names, made unique (``<FamName>-<n>``) where several share
    one: dt4acc-lib finds an element by its name, the first of that name"""
    cavities = [e for e in ring if isinstance(e, at.RFCavity)]
    counts = Counter(e.FamName for e in cavities)
    seen = Counter()
    for element in cavities:
        if counts[element.FamName] > 1:
            seen[element.FamName] += 1
            element.FamName = f"{element.FamName}-{seen[element.FamName]}"
    return [e.FamName for e in cavities]


def calibration(record: dict) -> PolynomCoefficients:
    """``K * Brho = polyval(coeffs * 1e9 / c, I)`` (lowest order first for dt4acc-lib)"""
    rng = Range(*record["range"]) if record.get("range") else None
    return PolynomCoefficients(
        coeffs=[float(v) * BRHO_PER_GEV for v in record["coeffs"][::-1]],
        energy_dependent=True,
        polynomial_of="device",
        range=rng,
    )


def build_lookup_tables(records: Sequence[dict], cavities: Sequence[str], hz_per_unit: float):
    fwd = defaultdict(list)
    inv = defaultdict(list)
    conversions = []

    def add(dev_p, lat_p, conversion, *, forward: bool):
        if forward:
            fwd[lat_p].append(dev_p)
        inv[dev_p].append(lat_p)
        conversions.append(TranslatorLookupTableElement(ConversionID(lat_p, dev_p), conversion))

    same = PolynomCoefficients([0.0, 1.0], energy_dependent=False)
    for record in records:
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

    per_unit = PolynomCoefficients([0.0, 1.0 / hz_per_unit], energy_dependent=False)
    for cavity in cavities:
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
    lut_fwd, lut_inv, conversions = build_lookup_tables(setup.records, setup.cavities, setup.rf[2])
    fwd = LiaisonManagerForwardLookupTable(lut_fwd)
    inv = LiaisonManagerInverseLookupTable(lut_inv)
    fwd.verify()
    inv.verify()
    lm = LiaisonManager(forward_lut=fwd, inverse_lut=inv)
    ts = TranslatorService(lut=TranslatorLookupTable(lut=conversions), brho=setup.brho)
    return lm, ts


def build_setup(kd: kit_data.KitData) -> KitTwinSetup:
    ring = kd.lattice
    records = magnet_records(kd)
    bpms = bpm_records(kd)
    name_lattice_elements(ring, records, bpms)
    cavities = name_cavities(ring)
    rf_channels = kit_data.channel_names(kd.ao, RF_FAMILY)
    if not rf_channels:
        raise ValueError(f"MML family {RF_FAMILY}: no setpoint channel")
    hz_per_unit = float((kd.ao[RF_FAMILY].get("Setpoint") or {}).get("HW2PhysicsParams", 1.0))
    dcct = kit_data.channel_names(kd.ao, DCCT_FAMILY, "Monitor") if DCCT_FAMILY in kd.ao else []
    harmonic = int(getattr(ring, "harmonic_number", 0) or kd.ad.get("HarmonicNumber", 0))
    return KitTwinSetup(
        lattice=ring, records=records, bpms=[name for name, _ in bpms], cavities=cavities,
        rf=(*_split(rf_channels[0]), hz_per_unit), dcct=_split(dcct[0]) if dcct else None,
        harmonic_number=harmonic, brho=energy_to_brho(ring.energy),
    )


def load_setup(path=None) -> KitTwinSetup:
    """KIT's twin from its data directory (``DT4ACC_KIT_DATA_DIR``)"""
    return build_setup(kit_data.load(path))


__all__ = ["BRHO_PER_GEV", "KitTwinSetup", "MAGNET_FAMILIES", "build_managers", "build_setup", "calibration",
           "load_setup", "magnet_name", "magnet_records"]
