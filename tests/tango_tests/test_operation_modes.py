"""Operation modes (#81): a known set of lattices, one chosen at start"""
import json
from pathlib import Path

import pytest

from dt4acc.core.bl.operation_modes import (
    MODE_ENV,
    current_operation_mode,
    load_operation_modes,
)

MODES_YAML = """\
modes:
  nominal:
    lattice: ring_nominal.m
    description: the nominal working point
  low_chroma:
    lattice: {elsewhere}/ring_low_chroma.m
  errors_seed_1: errors/seed_1.m
"""


def elsewhere(tmp_path) -> Path:
    """an absolute folder other than the modes file's (on Windows with its drive)"""
    return tmp_path / "data"


@pytest.fixture
def modes_file(tmp_path) -> Path:
    path = tmp_path / "modes" / "modes.yaml"
    path.parent.mkdir()
    path.write_text(MODES_YAML.format(elsewhere=elsewhere(tmp_path).as_posix()), encoding="utf-8")
    return path


def test_modes_are_read_and_relative_lattices_found_next_to_the_file(modes_file, tmp_path):
    modes = load_operation_modes(modes_file)
    assert modes.names() == ["nominal", "low_chroma", "errors_seed_1"]
    assert modes.select("nominal").lattice == modes_file.parent / "ring_nominal.m"
    assert modes.select("nominal").description == "the nominal working point"
    assert modes.select("low_chroma").lattice == elsewhere(tmp_path) / "ring_low_chroma.m", "an absolute one as it is"
    # a mode given as the lattice alone
    assert modes.select("errors_seed_1").lattice == modes_file.parent / "errors" / "seed_1.m"


def test_a_mode_can_have_its_own_device_catalogue(tmp_path):
    path = tmp_path / "modes.yaml"
    path.write_text("modes:\n  a: a.m\n  b: {lattice: b.m, accelerator_setup: b.json}\n"
                    f"  c: {{lattice: c.m, accelerator_setup: {elsewhere(tmp_path).as_posix()}/c.json}}\n")
    modes = load_operation_modes(path)
    assert modes.select("a").accelerator_setup is None
    assert modes.select("b").accelerator_setup == tmp_path / "b.json"
    assert modes.select("c").accelerator_setup == elsewhere(tmp_path) / "c.json"
    assert "b.json" in modes.describe().splitlines()[1]


def test_an_unknown_mode_is_refused_with_the_known_ones(modes_file):
    with pytest.raises(ValueError, match="unknown operation mode 'other'.*nominal"):
        load_operation_modes(modes_file).select("other")


def test_an_empty_name_is_refused(modes_file):
    with pytest.raises(ValueError, match="unknown operation mode ''"):
        load_operation_modes(modes_file).select("")


def test_there_is_no_default_mode(tmp_path):
    """the twin runs a mode only when one is named (--mode); a file that sets one is refused,
    not silently taken as something else"""
    path = tmp_path / "modes.yaml"
    path.write_text("default: a\nmodes:\n  a: a.m\n")
    with pytest.raises(ValueError, match="there is no default mode: remove 'default'"):
        load_operation_modes(path)


def test_the_file_is_read_as_utf8(tmp_path):
    """not in the platform's encoding (Windows: cp1252)"""
    path = tmp_path / "modes.yaml"
    path.write_bytes("modes:\n  a: {lattice: a.m, description: Développements}\n".encode("utf-8"))
    assert load_operation_modes(path).select("a").description == "Développements"


@pytest.mark.parametrize("text, match", [
    ("modes: {}\n", "at least one mode"),
    ("modes:\n  a: [a.m\n", "not a valid YAML file"),
    ("other: 1\n", "'modes' mapping"),
    ("modes:\n  a: {description: x}\n", "has no lattice"),
    # a lattice that is not a file name
    ("modes:\n  a: {lattice: null}\n", "mode 'a': lattice None"),
    ("modes:\n  a: {lattice: ''}\n", "mode 'a': lattice ''"),
    ("modes:\n  a: {lattice: 3}\n", "mode 'a': lattice 3"),
    ("modes:\n  a: {lattice: a.m, description: 3}\n", "description 3"),
    ("modes:\n  a: {lattice: a.m, accelerator_setup: null}\n", "mode 'a': accelerator_setup None"),
    # names YAML reads as something else than a text: quote them
    ("modes:\n  on: a.m\n", "mode True is not a name: quote it"),
    ("modes:\n  1: a.m\n", "mode 1 is not a name"),
    ("modes:\n  null: a.m\n", "mode None is not a name"),
])
def test_malformed_files_are_refused(tmp_path, text, match):
    path = tmp_path / "modes.yaml"
    path.write_text(text)
    with pytest.raises(ValueError, match=match):
        load_operation_modes(path)


def test_json_files_are_read(tmp_path):
    path = tmp_path / "modes.json"
    path.write_text(json.dumps({"modes": {"a": {"lattice": "a.m"}}}))
    assert load_operation_modes(path).select("a").lattice == tmp_path / "a.m"


def test_describe_lists_the_modes(modes_file):
    lines = load_operation_modes(modes_file).describe().splitlines()
    assert lines[0].startswith("nominal: the nominal working point")
    assert len(lines) == 3


def test_current_mode_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv(MODE_ENV, raising=False)
    assert current_operation_mode() == ""
    monkeypatch.setenv(MODE_ENV, "low_chroma")
    assert current_operation_mode() == "low_chroma"


def test_quoted_yaml_words_are_names(tmp_path):
    path = tmp_path / "modes.yaml"
    path.write_text("modes:\n  'on': on.m\n  'off': {lattice: off.m, description: null}\n")
    modes = load_operation_modes(path)
    assert modes.names() == ["on", "off"] and modes.select("off").lattice == tmp_path / "off.m"
    assert modes.select("off").description == ""


def test_a_broken_json_file_is_refused(tmp_path):
    path = tmp_path / "modes.json"
    path.write_text('{"modes": ')
    with pytest.raises(ValueError, match="not a valid JSON file"):
        load_operation_modes(path)
