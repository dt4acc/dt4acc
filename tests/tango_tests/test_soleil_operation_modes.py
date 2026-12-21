"""SOLEIL twin: --mode / --modes / --list-modes (#81) and the mandatory inputs

The lattice comes from --mode, --lattice or $DT4ACC_LATTICE_FILE (no default);
the device catalogue from --accelerator-setup-file, the mode's own catalogue
(not both) or $DT4ACC_ACCELERATOR_SETUP_FILE (no default).
"""
import os
from pathlib import Path

import pytest

from dt4acc.config.data import querries
from dt4acc.custom_facility.soleil.utils import command_line_interface as cli

ENV_VARS = ("DT4ACC_LATTICE_FILE", "DT4ACC_ACCELERATOR_SETUP_FILE")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ENV_VARS:
        # setenv first: monkeypatch then restores the variable (or its
        # absence) even when apply_input_files() sets it behind its back
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    previous = querries.get_data_file()
    yield monkeypatch
    querries.configure_data_file(previous)


@pytest.fixture
def modes_file(tmp_path) -> Path:
    path = tmp_path / "modes.yaml"
    path.write_text("modes:\n  nominal: nominal.m\n  studies: studies.m\n")
    return path


@pytest.fixture
def inputs(tmp_path):
    lattice = tmp_path / "lattice.m"
    catalogue = tmp_path / "catalogue.json"
    lattice.write_text("% lattice\n")
    catalogue.write_text("[]\n")
    return lattice, catalogue


CATALOGUE = ["--accelerator-setup-file", "catalogue.json"]


def test_a_mode_loads_its_lattice(modes_file):
    args = cli.parse_args(["--modes", str(modes_file), "--mode", "studies", *CATALOGUE])
    assert args.lattice == modes_file.parent / "studies.m"
    assert args.operation_mode.name == "studies"
    assert args.accelerator_setup_file == Path("catalogue.json")


def test_a_mode_needs_the_catalogue(modes_file, capsys, clean_env):
    with pytest.raises(SystemExit):
        cli.parse_args(["--modes", str(modes_file), "--mode", "studies"])
    assert "--accelerator-setup-file" in capsys.readouterr().err

    clean_env.setenv("DT4ACC_ACCELERATOR_SETUP_FILE", "env.json")
    args = cli.parse_args(["--modes", str(modes_file), "--mode", "studies"])
    assert args.accelerator_setup_file == Path("env.json")


def test_without_a_mode_the_lattice_is_mandatory(clean_env, tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.parse_args(CATALOGUE)
    assert "no lattice" in capsys.readouterr().err

    clean_env.setenv("DT4ACC_LATTICE_FILE", str(tmp_path / "env.m"))
    args = cli.parse_args(CATALOGUE)
    assert args.lattice == tmp_path / "env.m"
    assert args.operation_mode is None
    assert cli.parse_args(["--lattice", "given.m", *CATALOGUE]).lattice == Path("given.m")


def test_without_a_mode_the_catalogue_is_mandatory():
    with pytest.raises(SystemExit):
        cli.parse_args(["--lattice", "given.m"])


def test_inputs_from_the_environment(clean_env, inputs):
    lattice, catalogue = inputs
    clean_env.setenv("DT4ACC_LATTICE_FILE", str(lattice))
    clean_env.setenv("DT4ACC_ACCELERATOR_SETUP_FILE", str(catalogue))

    args = cli.parse_args([])

    assert args.lattice == lattice
    assert args.accelerator_setup_file == catalogue


def test_mode_and_lattice_together_are_refused(modes_file):
    with pytest.raises(SystemExit):
        cli.parse_args(["--modes", str(modes_file), "--mode", "nominal", "--lattice", "x.m", *CATALOGUE])


def test_an_unknown_mode_is_refused(modes_file, capsys):
    with pytest.raises(SystemExit):
        cli.parse_args(["--modes", str(modes_file), "--mode", "other", *CATALOGUE])
    assert "known: ['nominal', 'studies']" in capsys.readouterr().err


def test_missing_input_file_exits(inputs, capsys):
    lattice, _ = inputs
    args = cli.parse_args(["--lattice", str(lattice), "--accelerator-setup-file", str(lattice.parent / "nope.json")])

    with pytest.raises(SystemExit) as excinfo:
        cli.check_input_files(args)

    assert excinfo.value.code == 1
    assert "Accelerator setup file not found" in capsys.readouterr().err


def test_apply_input_files_configures_this_process_and_children(inputs):
    lattice, catalogue = inputs
    args = cli.parse_args(["--lattice", str(lattice), "--accelerator-setup-file", str(catalogue)])

    cli.check_input_files(args)
    cli.apply_input_files(args)

    assert querries.get_data_file() == catalogue
    assert os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"] == str(catalogue.resolve())
    assert os.environ["DT4ACC_LATTICE_FILE"] == str(lattice.resolve())


def test_device_registration_finds_the_inputs_as_the_twin(modes_file):
    from dt4acc.custom_facility.soleil import register_devices

    with pytest.raises(SystemExit):
        register_devices.parse_args(["--register-devices", *CATALOGUE])

    args = register_devices.parse_args(["--register-devices", "--lattice", "given.m", *CATALOGUE])
    assert args.lattice == Path("given.m")
    assert args.accelerator_setup_file == Path("catalogue.json")
    assert args.register_devices

    args = register_devices.parse_args(["--modes", str(modes_file), "--mode", "studies", *CATALOGUE])
    assert args.lattice == modes_file.parent / "studies.m"
    assert args.operation_mode.name == "studies"

    with pytest.raises(SystemExit):
        register_devices.parse_args(["--modes", str(modes_file), "--mode", "studies"])
    with pytest.raises(SystemExit):
        register_devices.parse_args(["--modes", str(modes_file), "--mode", "other", *CATALOGUE])


def test_list_modes_prints_them_and_exits(modes_file, capsys):
    with pytest.raises(SystemExit) as exit_:
        cli.parse_args(["--modes", str(modes_file), "--list-modes"])
    assert exit_.value.code == 0
    out = capsys.readouterr().out
    assert "nominal" in out and "studies" in out


def test_no_default_catalogue():
    querries.configure_data_file(None)

    assert querries.get_data_file() is None
    with pytest.raises(RuntimeError, match="DT4ACC_ACCELERATOR_SETUP_FILE"):
        querries.require_data_file()


def test_facility_default_catalogue_only_when_none_given(tmp_path):
    default = tmp_path / "default.json"
    given = tmp_path / "given.json"

    querries.configure_data_file(None)
    assert querries.configure_default_data_file(default) == default
    assert os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"] == str(default)

    querries.configure_data_file(given)
    assert querries.configure_default_data_file(default) == given
    assert os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"] == str(given)


@pytest.fixture
def modes_with_catalogues(tmp_path) -> Path:
    modes = tmp_path / "modes.yaml"
    modes.write_text("modes:\n  own: {lattice: a.m, accelerator_setup: own.json}\n  without: b.m\n"
                     "  missing: {lattice: c.m, accelerator_setup: no_such.json}\n")
    for name in ("a.m", "b.m", "c.m"):
        (tmp_path / name).write_text("% lattice\n")
    (tmp_path / "own.json").write_text("[]")
    return modes


def test_a_modes_catalogue_comes_before_the_environments(modes_with_catalogues, clean_env, tmp_path):
    clean_env.setenv("DT4ACC_ACCELERATOR_SETUP_FILE", "environment.json")

    def catalogue(mode):
        return cli.parse_args(["--modes", str(modes_with_catalogues), "--mode", mode]).accelerator_setup_file

    assert catalogue("own") == tmp_path / "own.json"
    assert catalogue("without") == Path("environment.json")


def test_a_modes_catalogue_is_used_by_this_process_and_children(modes_with_catalogues, tmp_path):
    args = cli.parse_args(["--modes", str(modes_with_catalogues), "--mode", "own"])

    cli.check_input_files(args)
    cli.apply_input_files(args)

    assert querries.get_data_file() == tmp_path / "own.json"
    assert os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"] == str((tmp_path / "own.json").resolve())


def test_a_mode_with_its_catalogue_and_the_option_are_refused(modes_with_catalogues, capsys):
    with pytest.raises(SystemExit):
        cli.parse_args(["--modes", str(modes_with_catalogues), "--mode", "own", *CATALOGUE])
    assert "not both" in capsys.readouterr().err

    # a mode without a catalogue of its own takes the option
    args = cli.parse_args(["--modes", str(modes_with_catalogues), "--mode", "without", *CATALOGUE])
    assert args.accelerator_setup_file == Path("catalogue.json")


def test_a_modes_missing_catalogue_exits(modes_with_catalogues, capsys):
    args = cli.parse_args(["--modes", str(modes_with_catalogues), "--mode", "missing"])

    with pytest.raises(SystemExit) as excinfo:
        cli.check_input_files(args)

    assert excinfo.value.code == 1
    assert "no_such.json" in capsys.readouterr().err


def test_the_transfer_line_has_no_operation_modes():
    from dt4acc.custom_facility.soleil_tl2.utils.command_line_interface import build_args_parser

    with pytest.raises(SystemExit):
        build_args_parser().parse_args(["--mode", "nominal"])


def test_the_transfer_lines_help_names_its_own_lattice():
    from dt4acc.custom_facility.soleil_tl2.utils import command_line_interface as tl2_cli

    text = tl2_cli.build_args_parser().format_help()
    assert str(tl2_cli.DEFAULT_LATTICE_FILE.name) in text
    assert str(tl2_cli.DEFAULT_SETUP_FILE.name) in text
    assert "--mode" not in text  # the ring's: TL2 has none, and the ring has no default lattice
