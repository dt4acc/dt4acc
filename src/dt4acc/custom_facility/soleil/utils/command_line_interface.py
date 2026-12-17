import argparse
import os
from pathlib import Path
from typing import Optional, Tuple

from dt4acc.config.data.querries import configure_data_file, get_data_file
from dt4acc.core.bl.operation_modes import MODES_FILE_ENV, OperationMode, load_operation_modes

# ---------------------------------------------------------------------------
# SOLEIL defaults
# ---------------------------------------------------------------------------
CONFIG_DATA_DIR = Path.home() / "Documents" / "dt4acc_config_data"
DEFAULT_LATTICE_FILE = CONFIG_DATA_DIR / "SOLEIL_II_V3635_STAB_SYM1_SB3_MULT7_4SX60_V001_Nomenclature.m"
#: the operation modes (#81): read only with --mode or --list-modes
DEFAULT_MODES_FILE = CONFIG_DATA_DIR / "operation_modes.yaml"

# Calculation heartbeat: recalculates twiss+orbit+tune every N seconds
# WITHOUT changing the lattice — zero noise, reflects current state

DEFAULT_HEARTBEAT_PERIOD_S = 1.0

# ---------------------------------------------------------------------------
# CLI: standared arguments
# ---------------------------------------------------------------------------
def build_args_parser(operation_modes: bool = True, default_lattice: Path = DEFAULT_LATTICE_FILE):
    """``operation_modes``: with the ring's operation modes (--mode, --modes, --list-modes);
    ``default_lattice``: the lattice named in --lattice's help (TL2: the line's)"""
    parser = argparse.ArgumentParser(
        description="Launch the SOLEIL digital twin TANGO server"
    )
    parser.add_argument(
        "--lattice",
        type=Path,
        default=None,
        help="Path to the AT lattice file "
             f"(default: $DT4ACC_LATTICE_FILE, else {default_lattice})" + ("; not with --mode" if operation_modes else ""),
    )
    if operation_modes:
        parser.add_argument(
            "--mode",
            default=None,
            help="operation mode of the modes file: its lattice is loaded, and its device catalogue if it "
                 "names one (to change the mode, start the twin again)",
        )
        parser.add_argument(
            "--modes",
            type=Path,
            default=Path(os.environ.get(MODES_FILE_ENV, DEFAULT_MODES_FILE)),
            help=f"the operation modes file (default: ${MODES_FILE_ENV}, else {DEFAULT_MODES_FILE})",
        )
        parser.add_argument(
            "--list-modes",
            action="store_true",
            help="list the operation modes of the modes file and exit",
        )
    parser.add_argument(
        "--tango-host",
        default=os.environ.get("DT4ACC_TANGO_HOST", "localhost:10000"),
        help="Tango database host:port (default: localhost:10000)",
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


def parse_args(argv=None):
    """the arguments; ``args.lattice`` is the lattice to load and ``args.operation_mode``
    its mode (None: a lattice file alone), see :func:`resolve_lattice`.
    ``--list-modes`` prints the modes and exits"""
    parser = build_args_parser()
    args = parser.parse_args(argv)
    if args.list_modes:
        try:
            print(load_operation_modes(args.modes).describe())
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        parser.exit()
    try:
        args.lattice, args.operation_mode = resolve_lattice(args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return args


def resolve_lattice(args) -> Tuple[Path, Optional[OperationMode]]:
    """the lattice to load and the operation mode it belongs to (None: a lattice file alone)

    With ``--mode`` the mode's lattice, else ``--lattice``, ``$DT4ACC_LATTICE_FILE``
    or the default file, as before modes existed.
    """
    if args.mode is not None:
        if args.lattice is not None:
            raise ValueError("give either --mode or --lattice, not both")
        mode = load_operation_modes(args.modes).select(args.mode)
        return mode.lattice, mode
    if args.lattice is not None:
        return args.lattice, None
    return Path(os.environ.get("DT4ACC_LATTICE_FILE", DEFAULT_LATTICE_FILE)), None


def configure_accelerator_setup(args) -> Path:
    """the device catalogue to use, for this process and those it starts: the operation
    mode's, which goes with its lattice and so comes before $DT4ACC_ACCELERATOR_SETUP_FILE;
    a mode without one, or no mode: as before modes existed. Call it before the catalogue
    is read"""
    mode = args.operation_mode
    if mode is not None and mode.accelerator_setup is not None:
        setup_file = mode.accelerator_setup.resolve()
        if not setup_file.exists():
            raise SystemExit(f"ERROR: operation mode {mode.name}: device catalogue not found: {setup_file}")
        os.environ["DT4ACC_ACCELERATOR_SETUP_FILE"] = str(setup_file)
        configure_data_file(setup_file)
    return get_data_file()


def standard_setup_from_environment():
    """
    Should be run at the very beginning of script or process
    """
    os.environ.setdefault("TANGO_HOST", "localhost:10000")


def display_setup_from_args(args):
    print("Arguments used")
    mode = getattr(args, "operation_mode", None)
    if mode is not None:
        print(f"  Operation mode   : {mode.name} ({args.modes})")
    print(f"  Lattice          : {args.lattice}")
    print(f"  Device catalogue : {get_data_file()}")
    print(f"  TANGO            : {args.tango_host}")
    print(f"  Recalc period    : {args.heartbeat_period}s (no lattice changes)")
    print(f"  MexecPort        : {args.port}")
    print(f"  View             : {args.view}")

