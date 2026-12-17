"""SOLEIL twin: --mode / --modes / --list-modes (#81)"""
import os
from pathlib import Path

import pytest

from dt4acc.custom_facility.soleil.utils import command_line_interface as cli


@pytest.fixture
def modes_file(tmp_path) -> Path:
    path = tmp_path / "modes.yaml"
    path.write_text("modes:\n  nominal: nominal.m\n  studies: studies.m\n")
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
    assert "nominal" in out and "studies" in out


@pytest.fixture
def catalogue_setting(monkeypatch):
    """the catalogue given by the environment; everything put back after the test"""
    from dt4acc.config.data import querries

    monkeypatch.setattr(querries, "_DATA_FILE", Path("/data/environment.json"))
    monkeypatch.setattr(querries, "_DATA", None)
    monkeypatch.setenv("DT4ACC_ACCELERATOR_SETUP_FILE", "/data/environment.json")
    return querries


def test_a_modes_catalogue_comes_before_the_environments(catalogue_setting, tmp_path):
    modes = tmp_path / "modes.yaml"
    modes.write_text("modes:\n  own: {lattice: a.m, accelerator_setup: own.json}\n  without: b.m\n"
                     "  missing: {lattice: c.m, accelerator_setup: no_such.json}\n")
    (tmp_path / "own.json").write_text("[]")

    def configure(mode):
        return cli.configure_accelerator_setup(cli.parse_args(["--modes", str(modes), "--mode", mode]))

    assert configure("without") == Path("/data/environment.json")
    with pytest.raises(SystemExit, match="missing: device catalogue not found"):
        configure("missing")
    assert os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"] == "/data/environment.json", "nothing changed"

    assert configure("own") == tmp_path / "own.json" == catalogue_setting.get_data_file()
    assert os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"] == str(tmp_path / "own.json"), "for the server processes"


def test_the_transfer_line_has_no_operation_modes():
    from dt4acc.custom_facility.soleil_tl2.utils.command_line_interface import build_args_parser

    with pytest.raises(SystemExit):
        build_args_parser().parse_args(["--mode", "nominal"])


def test_the_transfer_lines_help_names_its_own_lattice():
    from dt4acc.custom_facility.soleil_tl2.utils import command_line_interface as tl2_cli

    text = tl2_cli.build_args_parser().format_help()
    assert str(tl2_cli.DEFAULT_LATTICE_FILE.name) in text
    assert cli.DEFAULT_LATTICE_FILE.name not in text and "--mode" not in text
