"""The command line of the SOLEIL injection twin, and the environment of its two twins:
each runs as it does on its own, with its own physics engine, on one Tango database"""
import argparse
import os
from pathlib import Path
from typing import Dict

from dt4acc.custom_facility.soleil.utils import command_line_interface as ring_cli
from dt4acc.custom_facility.soleil_tl2.utils import command_line_interface as tl_cli

TL_SIM_DEV = "simulator/tlsimulator/tlsimulator"
#: what one twin's environment must not pass on to the other
TWIN_VARIABLES = ("DT4ACC_SIM_DEVICE", "DT4ACC_TWISS_IN_FILE", "DT4ACC_LATTICE_FILE", "DT4ACC_VIEW",
                  "DT4ACC_ACCELERATOR_SETUP_FILE", "DT4ACC_LOAD_MANAGERS", "DT4ACC_MEXEC_PORT",
                  "DT4ACC_TBT_ON_DEMAND", "DT4ACC_SINGLE_PASS")


def build_args_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="SOLEIL injection twin: storage ring and TL2 together")
    parser.add_argument("--tango-host", default=os.environ.get("DT4ACC_TANGO_HOST", "localhost:10000"))
    # the ring's inputs, no default as for the ring twin: a consistent lattice / catalogue pair
    ring_lattice = os.environ.get(ring_cli.LATTICE_ENV)
    ring_setup = os.environ.get(ring_cli.ACCELERATOR_SETUP_ENV)
    parser.add_argument("--ring-lattice", type=Path, default=ring_lattice, required=not ring_lattice,
                        help=f"the ring's lattice (default: ${ring_cli.LATTICE_ENV})")
    parser.add_argument("--ring-setup", type=Path, default=ring_setup, required=not ring_setup,
                        help=f"the ring's device catalogue (default: ${ring_cli.ACCELERATOR_SETUP_ENV})")
    parser.add_argument("--ring-port", type=int, default=50200, help="physics engine of the ring")
    parser.add_argument("--tl-lattice", type=Path, default=tl_cli.DEFAULT_LATTICE_FILE)
    parser.add_argument("--tl-setup", type=Path, default=tl_cli.DEFAULT_SETUP_FILE)
    parser.add_argument("--tl-twiss-in", type=Path, default=tl_cli.DEFAULT_TWISS_IN_FILE)
    parser.add_argument("--tl-port", type=int, default=50210, help="physics engine of TL2")
    return parser


def _base_env(args) -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in TWIN_VARIABLES}
    env["TANGO_HOST"] = args.tango_host
    return env


def ring_env(args) -> Dict[str, str]:
    """the ring: its turn by turn data only for a shot (the injection's ``Inject``)"""
    return {**_base_env(args), "DT4ACC_ACCELERATOR_SETUP_FILE": str(args.ring_setup), "DT4ACC_TBT_ON_DEMAND": "1"}


def tl_env(args) -> Dict[str, str]:
    """TL2: its BPMs single pass, they show the beam only at a shot (``Fire``)"""
    return {**_base_env(args), "DT4ACC_ACCELERATOR_SETUP_FILE": str(args.tl_setup), "DT4ACC_SIM_DEVICE": TL_SIM_DEV,
            "DT4ACC_SINGLE_PASS": "1"}
