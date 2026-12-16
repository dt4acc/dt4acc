"""Operation modes: a known set of lattices, one chosen when the twin starts (#81)

A mode stands for a way the machine is run: a working point, corrections,
chromaticity, an error set for a study. Changing it on the machine means
killing the beam and cycling the magnets, so here the twin is started again
with the other mode. The settings are then the new lattice's values.

The modes are listed in a YAML (or JSON) file, kept with the facility's data::

    default: nominal
    modes:
      nominal:
        lattice: ring_nominal.m
        description: the nominal working point
      low_chroma:
        lattice: ring_low_chroma.m
        description: chromaticity lowered for the studies
        accelerator_setup: devices_low_chroma.json

``accelerator_setup`` (optional): the device catalogue that goes with the mode's
lattice, for lattices whose elements or devices differ. Relative paths are found
next to the modes file.

Environment variables:

* ``DT4ACC_OPERATION_MODES``: the modes file, the default of the launcher's ``--modes``
* ``DT4ACC_OPERATION_MODE``: the mode the twin runs, set by the launcher for its processes
"""
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

import yaml

MODES_FILE_ENV = "DT4ACC_OPERATION_MODES"
MODE_ENV = "DT4ACC_OPERATION_MODE"


@dataclass(frozen=True)
class OperationMode:
    name: str
    lattice: Path
    description: str = ""
    #: the device catalogue matching the lattice; None: the twin's, as without a mode
    accelerator_setup: Optional[Path] = None


@dataclass(frozen=True)
class OperationModes:
    """the modes of a modes file; ``default``: the mode taken when none is asked for"""
    modes: Dict[str, OperationMode]
    default: Optional[str] = None

    def select(self, name: Optional[str] = None) -> OperationMode:
        """the mode ``name``, else the default one; a name not in the file is refused,
        the message lists the known ones; an empty name is refused, not taken as the default"""
        if name is None:
            name = self.default
        if name is None:
            raise ValueError(f"no operation mode asked for and no default; known: {self.names()}")
        try:
            return self.modes[name]
        except KeyError:
            raise ValueError(f"unknown operation mode {name!r}; known: {self.names()}") from None

    def names(self) -> list:
        return list(self.modes)

    def describe(self) -> str:
        """one line per mode, the default marked"""
        lines = []
        for mode in self.modes.values():
            mark = " (default)" if mode.name == self.default else ""
            text = f": {mode.description}" if mode.description else ""
            files = ", ".join(str(f) for f in (mode.lattice, mode.accelerator_setup) if f is not None)
            lines.append(f"{mode.name}{mark}{text} [{files}]")
        return "\n".join(lines)


def _name(value, path: Path, what: str) -> str:
    """a mode's name as written in the file: a string; YAML reads ``on``, ``off``,
    ``yes``, ``no``, ``true``, numbers and an empty key as something else"""
    if not isinstance(value, str) or not value:
        raise ValueError(
            f"{path}: {what} {value!r} is not a name: quote it in the file (e.g. \"on\": or \"1\":)"
        )
    return value


def _file(value, path: Path, what: str) -> Path:
    """a file named in the modes file; a relative one is found next to it"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path}: {what} {value!r} is not a file name")
    # an absolute path stays as it is
    return path.parent / Path(value).expanduser()


def load_operation_modes(path: Path) -> OperationModes:
    """the modes listed in ``path`` (YAML or JSON); anything malformed is refused
    with a ValueError that names the file and the mode"""
    path = Path(path)
    text = path.read_text()
    try:
        data = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"{path}: not a valid {'JSON' if path.suffix == '.json' else 'YAML'} file: {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("modes"), dict) or not data["modes"]:
        raise ValueError(f"{path}: expected a 'modes' mapping with at least one mode")

    modes = {}
    for key, entry in data["modes"].items():
        name = _name(key, path, "mode")
        if isinstance(entry, str):
            entry = {"lattice": entry}
        if not isinstance(entry, dict) or "lattice" not in entry:
            raise ValueError(f"{path}: mode {name!r} has no lattice")
        lattice = _file(entry["lattice"], path, f"mode {name!r}: lattice")
        accelerator_setup = None
        if "accelerator_setup" in entry:
            accelerator_setup = _file(entry["accelerator_setup"], path, f"mode {name!r}: accelerator_setup")
        description = entry.get("description")
        if description is None:
            description = ""
        elif not isinstance(description, str):
            raise ValueError(f"{path}: mode {name!r}: description {description!r} is not a text")
        modes[name] = OperationMode(name, lattice, description, accelerator_setup)

    default = data.get("default")
    if default is not None:
        default = _name(default, path, "default mode")
        if default not in modes:
            raise ValueError(f"{path}: default mode {default!r} is not one of {list(modes)}")
    return OperationModes(modes, default)


def current_operation_mode() -> str:
    """the mode the twin runs ('' when started from a lattice file alone)"""
    return os.environ.get(MODE_ENV, "")
