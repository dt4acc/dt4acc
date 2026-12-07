"""SOLEIL twin: --mode / --modes / --list-modes (#81)"""
from pathlib import Path

import pytest

from dt4acc.custom_facility.soleil.utils import command_line_interface as cli


@pytest.fixture
def modes_file(tmp_path) -> Path:
    path = tmp_path / "modes.yaml"
    path.write_text("default: nominal\nmodes:\n  nominal: nominal.m\n  studies: studies.m\n")
    return path


def test_a_mode_loads_its_lattice(modes_file):
    args = cli.parse_args(["--modes", str(modes_file), "--mode", "studies"])
    assert args.lattice == modes_file.parent / "studies.m"
    assert args.operation_mode.name == "studies"


def test_without_a_mode_the_lattice_is_found_as_before(monkeypatch, tmp_path):
    monkeypatch.delenv("DT4ACC_LATTICE_FILE", raising=False)
    args = cli.parse_args([])
    assert args.lattice == cli.DEFAULT_LATTICE_FILE
    assert args.operation_mode is None

    monkeypatch.setenv("DT4ACC_LATTICE_FILE", str(tmp_path / "env.m"))
    assert cli.parse_args([]).lattice == tmp_path / "env.m"
    assert cli.parse_args(["--lattice", "given.m"]).lattice == Path("given.m")


def test_mode_and_lattice_together_are_refused(modes_file):
    with pytest.raises(SystemExit):
        cli.parse_args(["--modes", str(modes_file), "--mode", "nominal", "--lattice", "x.m"])


def test_an_unknown_mode_is_refused(modes_file, capsys):
    with pytest.raises(SystemExit):
        cli.parse_args(["--modes", str(modes_file), "--mode", "other"])
    assert "known: ['nominal', 'studies']" in capsys.readouterr().err


def test_device_registration_finds_the_lattice_as_the_twin(monkeypatch, modes_file):
    from dt4acc.custom_facility.soleil import register_devices

    monkeypatch.delenv("DT4ACC_LATTICE_FILE", raising=False)
    args = register_devices.parse_args(["--register-devices"])
    assert args.lattice == cli.DEFAULT_LATTICE_FILE
    assert args.register_devices

    args = register_devices.parse_args(["--modes", str(modes_file), "--mode", "studies"])
    assert args.lattice == modes_file.parent / "studies.m"
    assert args.operation_mode.name == "studies"

    with pytest.raises(SystemExit):
        register_devices.parse_args(["--modes", str(modes_file), "--mode", "other"])


def test_list_modes_prints_them_and_exits(modes_file, capsys):
    with pytest.raises(SystemExit) as exit_:
        cli.parse_args(["--modes", str(modes_file), "--list-modes"])
    assert exit_.value.code == 0
    out = capsys.readouterr().out
    assert "nominal (default)" in out and "studies" in out
