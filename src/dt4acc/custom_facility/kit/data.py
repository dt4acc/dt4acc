"""KIT's MATLAB Middle Layer (MML) data, read by the generator of the twin's
files (:mod:`.make_accelerator_setup`): nothing of it is in this repository,
and MATLAB is not needed

KIT's MML directory (``DT4ACC_KIT_MML_DIR``) holds:

* a ``savemml`` file (``*savemml*.mat``): MML's accelerator object ``AO``
  (families, devices, channel names, ranges, lattice indices), ``AD`` and the
  AT lattice ``THEMODEL``
* MML's magnet calibration ``anka_magnetconfig.m`` (anywhere below the
  directory, e.g. ``Archiv/private/``): per family the polynomial of
  ``anka_amp2k.m``, ``K = polyval(PolyCoeffs, I) / E`` (E in GeV), and its
  sign

``anka_magnetconfig.m`` is MATLAB code; only what it says per family is read:
the coefficients (``ones(size(deviceList, 1), 1) * [...]``), ``physicsSign``
and single devices scaled by a factor (``findrowindex(deviceList, [s d])``
... ``* f``). Anything else in it is not understood: a family whose
coefficients are not found is an error, not a guess.
"""
import os
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Tuple

import at
import numpy as np
import scipy.io as sio

#: environment variable: KIT's MML directory
MML_DIR_ENV = "DT4ACC_KIT_MML_DIR"
#: MML's savemml file
MAT_PATTERN = "*savemml*.mat"
#: MML's magnet calibration
MAGNETCONFIG = "anka_magnetconfig.m"
#: the AT lattice in the savemml file (``THERING`` in a plain AT export)
LATTICE_KEYS = ("THEMODEL", "THERING")


def mml_dir(path: "str | Path | None" = None) -> Path:
    """KIT's MML directory: ``path``, else ``DT4ACC_KIT_MML_DIR``"""
    path = path or os.environ.get(MML_DIR_ENV)
    if not path:
        raise FileNotFoundError(f"KIT's MML directory: give it or set {MML_DIR_ENV} (KIT's data are not in the "
                                "repository)")
    path = Path(path).expanduser()
    if not path.is_dir():
        raise FileNotFoundError(f"KIT's MML directory {path}: no such directory")
    return path


def find_file(root: Path, pattern: str) -> Path:
    """the file matching ``pattern`` below ``root``, the one nearest to it if several do"""
    found = sorted(root.rglob(pattern), key=lambda p: (len(p.relative_to(root).parts), str(p)))
    if not found:
        raise FileNotFoundError(f"no {pattern} below {root}")
    return found[0]


@dataclass(frozen=True)
class FamilyCalibration:
    """``anka_amp2k.m`` for one family: ``K * E[GeV] = polyval(coeffs, I)``
    (a corrector: its kick [rad] instead of K)"""

    #: highest order first, as MATLAB's polyval
    coeffs: Tuple[float, ...]
    #: K >= 0 (1), <= 0 (-1) or either (0)
    physics_sign: int = 0
    #: (sector, device) -> factor on the coefficients of that device
    scaled: Dict[Tuple[int, int], float] = field(default_factory=dict)

    def for_device(self, device: Tuple[int, int]) -> Tuple[float, ...]:
        factor = self.scaled.get(tuple(int(v) for v in device), 1.0)
        return tuple(c * factor for c in self.coeffs)


_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_FAMILY = re.compile(r"\b(?:if|elseif)\s+strcmp\(\s*family\s*,\s*'(\w+)'\s*\)")
_COEFFS = re.compile(r"ones\(\s*size\(\s*deviceList\s*,\s*1\s*\)\s*,\s*1\s*\)\s*\*\s*\[([^\]]*)\]")
_SIGN = re.compile(r"physicsSign\s*=\s*(" + _NUMBER + r")\s*;")
_SCALED = re.compile(
    r"findrowindex\(\s*deviceList\s*,\s*\[\s*(\d+)[\s,]+(\d+)\s*\]\s*\)\s*;"
    r"\s*polycoeffs\(\s*rowIndices\s*,\s*:\s*\)\s*=\s*polycoeffs\(\s*rowIndices\s*,\s*:\s*\)\s*\*\s*(" + _NUMBER + r")"
)


def _without_comments(text: str) -> str:
    return "\n".join(line.split("%", 1)[0] for line in text.splitlines())


def parse_magnetconfig(text: str) -> Dict[str, FamilyCalibration]:
    """per family name its calibration, from the text of ``anka_magnetconfig.m``"""
    text = _without_comments(text)
    starts = list(_FAMILY.finditer(text))
    result = {}
    for match, nxt in zip(starts, starts[1:] + [None]):
        family = match.group(1)
        block = text[match.end(): nxt.start() if nxt is not None else len(text)]
        coeffs = _COEFFS.search(block)
        if coeffs is None:
            raise ValueError(f"{MAGNETCONFIG}: family {family}: no coefficients found")
        values = tuple(float(v) for v in re.findall(_NUMBER, coeffs.group(1)))
        if not values:
            raise ValueError(f"{MAGNETCONFIG}: family {family}: empty coefficients")
        sign = _SIGN.search(block)
        scaled = {(int(s), int(d)): float(f) for s, d, f in _SCALED.findall(block)}
        result[family] = FamilyCalibration(
            coeffs=values, physics_sign=int(float(sign.group(1))) if sign else 0, scaled=scaled
        )
    if not result:
        raise ValueError(f"{MAGNETCONFIG}: no family found")
    return result


def load_mat(path: Path) -> dict:
    return sio.loadmat(str(path), simplify_cells=True)


def load_lattice(path: Path, key: Optional[str] = None) -> at.Lattice:
    """the AT lattice of the savemml file (its energy as saved)"""
    names = [name for name, _, _ in sio.whosmat(str(path))]
    key = key or next((k for k in LATTICE_KEYS if k in names), None)
    if key is None:
        raise ValueError(f"{path}: no lattice ({' or '.join(LATTICE_KEYS)}) in it")
    with warnings.catch_warnings():
        # MML's quadrupoles carry K besides PolynomB: pyAT warns, PolynomB is used
        warnings.simplefilter("ignore", at.AtWarning)
        return at.load_mat(str(path), key=key)


@dataclass
class KitData:
    """what the twin is built from"""

    #: MML's accelerator object (``AO``), as scipy reads it
    ao: dict
    #: MML's accelerator data (``AD``)
    ad: dict
    lattice: at.Lattice
    calibrations: Dict[str, FamilyCalibration]
    files: Dict[str, Path]


def load(path: "str | Path | None" = None) -> KitData:
    root = mml_dir(path)
    mat = Path(os.environ["DT4ACC_KIT_MAT"]) if os.environ.get("DT4ACC_KIT_MAT") else find_file(root, MAT_PATTERN)
    config = find_file(root, MAGNETCONFIG)
    content = load_mat(mat)
    for key in ("AO", "AD"):
        if key not in content:
            raise ValueError(f"{mat}: no {key} in it: not an MML savemml file")
    return KitData(
        ao=content["AO"],
        ad=content["AD"],
        lattice=load_lattice(mat),
        calibrations=parse_magnetconfig(config.read_text()),
        files={"mat": mat, "magnetconfig": config},
    )


def channel_names(ao: dict, family: str, field_name: str = "Setpoint") -> list:
    entry = ao[family].get(field_name) or {}
    return [str(v) for v in np.atleast_1d(entry.get("ChannelNames", []))]


def device_list(ao: dict, family: str) -> np.ndarray:
    return np.atleast_2d(np.asarray(ao[family]["DeviceList"], dtype=int))


def at_indices(ao: dict, family: str) -> Optional[np.ndarray]:
    """0 based lattice indices of a family's devices (MML's ``AT.ATIndex`` is 1 based)"""
    index = (ao[family].get("AT") or {}).get("ATIndex")
    if index is None:
        return None
    return np.atleast_1d(np.asarray(index, dtype=int)).ravel() - 1


def setpoint_range(ao: dict, family: str) -> Optional[Tuple[float, float]]:
    rng = (ao[family].get("Setpoint") or {}).get("Range")
    if rng is None:
        return None
    lo, hi = (float(v) for v in np.asarray(rng, dtype=float).ravel()[:2])
    return lo, hi


__all__ = ["MML_DIR_ENV", "FamilyCalibration", "KitData", "at_indices", "channel_names", "mml_dir",
           "device_list", "load", "load_lattice", "parse_magnetconfig", "setpoint_range"]
