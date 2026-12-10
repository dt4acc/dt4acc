"""SOLEIL command line: mandatory inputs and --tango-host precedence.

Shared by dt4acc_soleil (run_soleil_twin) and dt4acc_soleil_register
(register_devices). No Tango server needed.
"""

import os
from pathlib import Path

import pytest

from dt4acc.config.data import querries
from dt4acc.custom_facility.soleil.utils import command_line_interface as cli

ENV_VARS = ("DT4ACC_LATTICE_FILE", "DT4ACC_ACCELERATOR_SETUP_FILE", "DT4ACC_TANGO_HOST", "TANGO_HOST")


@pytest.fixture
def clean_env(monkeypatch):
    for name in ENV_VARS:
        # setenv first: monkeypatch then restores the variable (or its
        # absence) even when apply_*() sets it behind its back
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    previous = querries.get_data_file()
    yield monkeypatch
    querries.configure_data_file(previous)


@pytest.fixture
def inputs(tmp_path):
    lattice = tmp_path / "lattice.m"
    catalogue = tmp_path / "catalogue.json"
    lattice.write_text("% lattice\n")
    catalogue.write_text("[]\n")
    return lattice, catalogue


def _parse(argv):
    return cli.build_args_parser().parse_args(argv)


def test_lattice_and_catalogue_are_mandatory(clean_env):
    with pytest.raises(SystemExit):
        _parse([])
    with pytest.raises(SystemExit):
        _parse(["--lattice", "a.m"])


def test_inputs_from_the_environment(clean_env, inputs):
    lattice, catalogue = inputs
    clean_env.setenv("DT4ACC_LATTICE_FILE", str(lattice))
    clean_env.setenv("DT4ACC_ACCELERATOR_SETUP_FILE", str(catalogue))

    args = _parse([])

    assert args.lattice == lattice
    assert args.accelerator_setup_file == catalogue


def test_missing_input_file_exits(clean_env, inputs, capsys):
    lattice, _ = inputs
    args = _parse(["--lattice", str(lattice), "--accelerator-setup-file", str(lattice.parent / "nope.json")])

    with pytest.raises(SystemExit) as excinfo:
        cli.check_input_files(args)

    assert excinfo.value.code == 1
    assert "Accelerator setup file not found" in capsys.readouterr().err


def test_apply_input_files_configures_this_process_and_children(clean_env, inputs):
    lattice, catalogue = inputs
    args = _parse(["--lattice", str(lattice), "--accelerator-setup-file", str(catalogue)])

    cli.check_input_files(args)
    cli.apply_input_files(args)

    assert querries.get_data_file() == catalogue
    assert os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"] == str(catalogue)
    assert os.environ["DT4ACC_LATTICE_FILE"] == str(lattice)


@pytest.mark.parametrize(
    "env, argv, expected",
    [
        ({}, [], "localhost:10000"),
        ({"TANGO_HOST": "h1:1"}, [], "h1:1"),
        ({"TANGO_HOST": "h1:1", "DT4ACC_TANGO_HOST": "h2:2"}, [], "h2:2"),
        ({"TANGO_HOST": "h1:1", "DT4ACC_TANGO_HOST": "h2:2"}, ["--tango-host", "h3:3"], "h3:3"),
    ],
)
def test_tango_host_option_wins_over_the_environment(clean_env, inputs, env, argv, expected):
    lattice, catalogue = inputs
    for name, value in env.items():
        clean_env.setenv(name, value)

    args = _parse(["--lattice", str(lattice), "--accelerator-setup-file", str(catalogue), *argv])
    cli.apply_tango_host(args)

    assert args.tango_host == expected
    assert os.environ["TANGO_HOST"] == expected


def test_no_default_catalogue(clean_env):
    querries.configure_data_file(None)

    assert querries.get_data_file() is None
    with pytest.raises(RuntimeError, match="DT4ACC_ACCELERATOR_SETUP_FILE"):
        querries.require_data_file()


def test_facility_default_catalogue_only_when_none_given(clean_env, tmp_path):
    default = tmp_path / "default.json"
    given = tmp_path / "given.json"

    querries.configure_data_file(None)
    assert querries.configure_default_data_file(default) == default
    assert os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"] == str(default)

    querries.configure_data_file(given)
    assert querries.configure_default_data_file(default) == given
    assert os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"] == str(given)
    assert Path(os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"]) == given
