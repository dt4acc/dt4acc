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
default: nominal
modes:
  nominal:
    lattice: ring_nominal.m
    description: the nominal working point
  low_chroma:
    lattice: /data/ring_low_chroma.m
  errors_seed_1: errors/seed_1.m
"""


@pytest.fixture
def modes_file(tmp_path) -> Path:
    path = tmp_path / "modes.yaml"
    path.write_text(MODES_YAML)
    return path


def test_modes_are_read_and_relative_lattices_found_next_to_the_file(modes_file):
    modes = load_operation_modes(modes_file)
    assert modes.names() == ["nominal", "low_chroma", "errors_seed_1"]
    assert modes.default == "nominal"
    assert modes.select("nominal").lattice == modes_file.parent / "ring_nominal.m"
    assert modes.select("nominal").description == "the nominal working point"
    assert modes.select("low_chroma").lattice == Path("/data/ring_low_chroma.m")
    # a mode given as the lattice alone
    assert modes.select("errors_seed_1").lattice == modes_file.parent / "errors" / "seed_1.m"


def test_no_name_selects_the_default(modes_file):
    assert load_operation_modes(modes_file).select().name == "nominal"


def test_an_unknown_mode_is_refused_with_the_known_ones(modes_file):
    with pytest.raises(ValueError, match="unknown operation mode 'other'.*nominal"):
        load_operation_modes(modes_file).select("other")


def test_an_empty_name_is_refused_not_taken_as_the_default(modes_file):
    with pytest.raises(ValueError, match="unknown operation mode ''"):
        load_operation_modes(modes_file).select("")


def test_no_name_and_no_default_is_refused(tmp_path):
    path = tmp_path / "modes.yaml"
    path.write_text("modes:\n  a: a.m\n")
    with pytest.raises(ValueError, match="no default"):
        load_operation_modes(path).select()


@pytest.mark.parametrize("text, match", [
    ("modes: {}\n", "at least one mode"),
    ("other: 1\n", "'modes' mapping"),
    ("modes:\n  a: {description: x}\n", "has no lattice"),
    ("default: b\nmodes:\n  a: a.m\n", "default mode 'b'"),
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


def test_describe_marks_the_default(modes_file):
    lines = load_operation_modes(modes_file).describe().splitlines()
    assert lines[0].startswith("nominal (default): the nominal working point")
    assert len(lines) == 3


def test_current_mode_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv(MODE_ENV, raising=False)
    assert current_operation_mode() == ""
    monkeypatch.setenv(MODE_ENV, "low_chroma")
    assert current_operation_mode() == "low_chroma"
