import argparse
import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# SOLEIL inputs: no default. The lattice and the device catalogue must be a
# consistent pair (e.g. the soleil-ii-lattice conda package's
# lattices["<STEM>.m"] and configurations["dt4acc/<STEM>_dt4acc_tango_pc-family.json"]),
# so both are given explicitly, on the command line or through the environment.
# ---------------------------------------------------------------------------
LATTICE_ENV = "DT4ACC_LATTICE_FILE"
ACCELERATOR_SETUP_ENV = "DT4ACC_ACCELERATOR_SETUP_FILE"

# Calculation heartbeat: recalculates twiss+orbit+tune every N seconds
# WITHOUT changing the lattice — zero noise, reflects current state

DEFAULT_HEARTBEAT_PERIOD_S = 1.0

# ---------------------------------------------------------------------------
# CLI: standared arguments
# ---------------------------------------------------------------------------
def build_args_parser():
    parser = argparse.ArgumentParser(
        description="Launch the SOLEIL digital twin TANGO server"
    )
    lattice_default = os.environ.get(LATTICE_ENV)
    parser.add_argument(
        "--lattice",
        type=Path,
        default=Path(lattice_default) if lattice_default else None,
        required=not lattice_default,
        help=f"Path to the SOLEIL AT lattice (.m or .json). Mandatory, unless {LATTICE_ENV} is set",
    )
    setup_default = os.environ.get(ACCELERATOR_SETUP_ENV)
    parser.add_argument(
        "--accelerator-setup-file",
        type=Path,
        default=Path(setup_default) if setup_default else None,
        required=not setup_default,
        help="Path to the dt4acc device catalogue (accelerator_setup JSON) matching the lattice."
             f" Mandatory, unless {ACCELERATOR_SETUP_ENV} is set",
    )
    parser.add_argument(
        "--tango-host",
        default=os.environ.get("DT4ACC_TANGO_HOST") or os.environ.get("TANGO_HOST") or "localhost:10000",
        help="Tango database host:port; overrides TANGO_HOST"
             " (default: DT4ACC_TANGO_HOST, else TANGO_HOST, else localhost:10000)",
    )
    parser.add_argument(
        "--heartbeat-period",
        type=float,
        default=DEFAULT_HEARTBEAT_PERIOD_S,
        help=f"Recalculation period in seconds, 0 to disable (default: {DEFAULT_HEARTBEAT_PERIOD_S})",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=50200,
        help="TCP port for the MexecService manager (default: 50200)",
    )
    parser.add_argument(
        "--view",
        type=str,
        default=os.environ.get("DT4ACC_VIEW", "design"),
        help="Design or Device view (default: design)",
    )
    return parser


def parse_args():
    return build_args_parser().parse_args()


def check_input_files(args):
    """Exit with a clear message when the lattice or the catalogue is missing."""
    missing = [(label, path) for label, path in (
        ("Lattice file", args.lattice),
        ("Accelerator setup file", args.accelerator_setup_file),
    ) if not Path(path).is_file()]
    for label, path in missing:
        print(f"ERROR: {label} not found: {path}", file=sys.stderr)
    if missing:
        sys.exit(1)


def apply_input_files(args):
    """Point this process and its spawned children at the given inputs.

    The paths also go through the environment: the Tango server processes are
    started with multiprocessing's spawn mode and re-import
    dt4acc.config.data.querries, which reads DT4ACC_ACCELERATOR_SETUP_FILE.
    """
    from dt4acc.config.data.querries import configure_data_file

    os.environ[LATTICE_ENV] = str(args.lattice)
    os.environ[ACCELERATOR_SETUP_ENV] = str(args.accelerator_setup_file)
    configure_data_file(args.accelerator_setup_file)


def apply_tango_host(args):
    """--tango-host wins over an inherited TANGO_HOST, for this process and its children."""
    os.environ["TANGO_HOST"] = args.tango_host


def standard_setup_from_environment():
    """
    Should be run at the very beginning of script or process
    """
    os.environ.setdefault("TANGO_HOST", "localhost:10000")


def display_setup_from_args(args):
    print("Arguments used")
    print(f"  Lattice          : {args.lattice}")
    print(f"  Accelerator setup: {args.accelerator_setup_file}")
    print(f"  TANGO            : {args.tango_host}")
    print(f"  Recalc period    : {args.heartbeat_period}s (no lattice changes)")
    print(f"  MexecPort        : {args.port}")
    print(f"  View             : {args.view}")

