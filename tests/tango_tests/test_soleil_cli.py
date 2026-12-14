"""SOLEIL command line: --tango-host precedence.

Shared by dt4acc_soleil (run_soleil_twin), dt4acc_soleil_register
(register_devices) and the physics engine. No Tango server needed.
"""

import os

import pytest

from dt4acc.custom_facility.soleil.utils import command_line_interface as cli

ENV_VARS = ("DT4ACC_TANGO_HOST", "TANGO_HOST")


@pytest.fixture
def clean_env(monkeypatch):
    for name in ENV_VARS:
        # setenv first: monkeypatch then restores the variable (or its
        # absence) even when apply_tango_host() sets it behind its back
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    return monkeypatch


@pytest.mark.parametrize(
    "env, argv, expected",
    [
        ({}, [], "localhost:10000"),
        ({"TANGO_HOST": "h1:1"}, [], "h1:1"),
        ({"TANGO_HOST": "h1:1", "DT4ACC_TANGO_HOST": "h2:2"}, [], "h2:2"),
        ({"TANGO_HOST": "h1:1", "DT4ACC_TANGO_HOST": "h2:2"}, ["--tango-host", "h3:3"], "h3:3"),
    ],
)
def test_tango_host_option_wins_over_the_environment(clean_env, env, argv, expected):
    for name, value in env.items():
        clean_env.setenv(name, value)

    args = cli.build_args_parser().parse_args(argv)
    cli.apply_tango_host(args)

    assert args.tango_host == expected
    assert os.environ["TANGO_HOST"] == expected
