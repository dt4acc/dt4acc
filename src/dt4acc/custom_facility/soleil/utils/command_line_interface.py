import argparse
import os
import sys
from pathlib import Path
from typing import Optional, Tuple

from dt4acc.config.data.querries import get_data_file
from dt4acc.core.bl.operation_modes import MODES_FILE_ENV, OperationMode, load_operation_modes

# ---------------------------------------------------------------------------
# SOLEIL inputs: no default lattice, no default catalogue. The lattice and the
# device catalogue must be a consistent pair (e.g. the soleil-ii-lattice conda
# package's lattices["<STEM>.m"] and
# configurations["dt4acc/<STEM>_dt4acc_tango_pc-family.json"]), so both are
# given explicitly: the lattice by --mode, --lattice or $DT4ACC_LATTICE_FILE,
# the catalogue by --accelerator-setup-file, the operation mode (when it names
# one) or $DT4ACC_ACCELERATOR_SETUP_FILE.
# ---------------------------------------------------------------------------
LATTICE_ENV = "DT4ACC_LATTICE_FILE"
ACCELERATOR_SETUP_ENV = "DT4ACC_ACCELERATOR_SETUP_FILE"
CONFIG_DATA_DIR = Path.home() / "Documents" / "dt4acc_config_data"
#: the operation modes (#81): read only with --mode or --list-modes
DEFAULT_MODES_FILE = CONFIG_DATA_DIR / "operation_modes.yaml"

# Calculation heartbeat: recalculates twiss+orbit+tune every N seconds
# WITHOUT changing the lattice — zero noise, reflects current state

DEFAULT_HEARTBEAT_PERIOD_S = 1.0

# ---------------------------------------------------------------------------
# CLI: standared arguments
# ---------------------------------------------------------------------------
def build_args_parser(operation_modes: bool = True, default_lattice: Optional[Path] = None,
                      default_accelerator_setup: Optional[Path] = None):
    """``operation_modes``: with the ring's operation modes (--mode, --modes, --list-modes);
    ``default_lattice``, ``default_accelerator_setup``: a twin with default files (TL2: the
    line's), named in the help; the ring has none"""
    parser = argparse.ArgumentParser(
        description="Launch the SOLEIL digital twin TANGO server"
    )
    parser.add_argument(
        "--lattice",
        type=Path,
        default=None,
        help="Path to the AT lattice (.m or .json). "
             + (f"Default: ${LATTICE_ENV}, else {default_lattice}" if default_lattice is not None
                else f"Mandatory without --mode, unless {LATTICE_ENV} is set")
             + ("; not with --mode" if operation_modes else ""),
    )
    parser.add_argument(
        "--accelerator-setup-file",
        type=Path,
        default=None,
        help="Path to the dt4acc device catalogue (accelerator_setup JSON) matching the lattice."
             + (f" Default: ${ACCELERATOR_SETUP_ENV}, else {default_accelerator_setup}"
                if default_accelerator_setup is not None
                else " Mandatory, unless the operation mode names its own (then not with --mode)"
                f" or {ACCELERATOR_SETUP_ENV} is set" if operation_modes
                else f" Mandatory, unless {ACCELERATOR_SETUP_ENV} is set"),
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


def parse_args(argv=None):
    """the arguments; ``args.lattice`` is the lattice to load, ``args.operation_mode``
    its mode (None: a lattice file alone) and ``args.accelerator_setup_file`` the
    catalogue, see :func:`resolve_inputs`. ``--list-modes`` prints the modes and exits"""
    parser = build_args_parser()
    args = parser.parse_args(argv)
    if args.list_modes:
        try:
            print(load_operation_modes(args.modes).describe())
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        parser.exit()
    resolve_inputs(parser, args)
    return args


def resolve_inputs(parser, args) -> None:
    """``args.lattice``, ``args.operation_mode`` (:func:`resolve_lattice`) and
    ``args.accelerator_setup_file`` (:func:`resolve_accelerator_setup`); a missing
    or inconsistent input is a ``parser.error``"""
    try:
        args.lattice, args.operation_mode = resolve_lattice(args)
        args.accelerator_setup_file = resolve_accelerator_setup(args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


def resolve_lattice(args) -> Tuple[Path, Optional[OperationMode]]:
    """the lattice to load and the operation mode it belongs to (None: a lattice file alone)

    With ``--mode`` the mode's lattice, else ``--lattice`` or ``$DT4ACC_LATTICE_FILE``;
    no default.
    """
    if getattr(args, "mode", None) is not None:
        if args.lattice is not None:
            raise ValueError("give either --mode or --lattice, not both")
        mode = load_operation_modes(args.modes).select(args.mode)
        return mode.lattice, mode
    if args.lattice is not None:
        return args.lattice, None
    if os.environ.get(LATTICE_ENV):
        return Path(os.environ[LATTICE_ENV]), None
    raise ValueError(f"no lattice: give --mode, --lattice or set {LATTICE_ENV}")


def resolve_accelerator_setup(args) -> Path:
    """the device catalogue, no default: ``--accelerator-setup-file``, else the operation
    mode's own (``accelerator_setup`` in the modes file), else
    ``$DT4ACC_ACCELERATOR_SETUP_FILE``.

    A mode that names its catalogue together with ``--accelerator-setup-file`` is
    refused, as ``--mode`` with ``--lattice``: the catalogue must match the mode's
    lattice. Call it after :func:`resolve_lattice` (``args.operation_mode``)."""
    mode = getattr(args, "operation_mode", None)
    mode_setup = mode.accelerator_setup if mode is not None else None
    if args.accelerator_setup_file is not None:
        if mode_setup is not None:
            raise ValueError(
                f"operation mode {mode.name} has its own device catalogue ({mode_setup}):"
                " give either --mode or --accelerator-setup-file, not both"
            )
        return args.accelerator_setup_file
    if mode_setup is not None:
        return mode_setup
    if os.environ.get(ACCELERATOR_SETUP_ENV):
        return Path(os.environ[ACCELERATOR_SETUP_ENV])
    raise ValueError(
        f"no device catalogue: use --accelerator-setup-file, an operation mode that names one,"
        f" or set {ACCELERATOR_SETUP_ENV} (the dt4acc accelerator_setup JSON matching the lattice)"
    )


def check_input_files(args):
    """Exit with a clear message when the lattice or the catalogue file is missing."""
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
    The lattice is exported as a full path: the ring simulator device shows it
    to remote clients.
    """
    from dt4acc.config.data.querries import configure_data_file

    os.environ[LATTICE_ENV] = str(Path(args.lattice).resolve())
    os.environ[ACCELERATOR_SETUP_ENV] = str(Path(args.accelerator_setup_file).resolve())
    configure_data_file(args.accelerator_setup_file)


def apply_tango_host(args):
    """--tango-host wins over an inherited TANGO_HOST, for this process and its children.

    Call it before the first tango.Database() / DeviceProxy: cpptango reads
    TANGO_HOST when it first connects to the database.
    """
    os.environ["TANGO_HOST"] = args.tango_host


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
    # the TL2 twin shares this display: its catalogue is configured, not an argument
    print(f"  Device catalogue : {getattr(args, 'accelerator_setup_file', None) or get_data_file()}")
    print(f"  TANGO            : {args.tango_host}")
    print(f"  Recalc period    : {args.heartbeat_period}s (no lattice changes)")
    print(f"  MexecPort        : {args.port}")
    print(f"  View             : {args.view}")

