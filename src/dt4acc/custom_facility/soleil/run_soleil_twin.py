#!/usr/bin/env python3
"""
run_soleil_twin.py
==================

Launch script for the SOLEIL digital twin TANGO server.

Usage
-----
    dt4acc_soleil (--lattice PATH | --mode NAME [--modes FILE])
        --accelerator-setup-file CATALOGUE [--tango-host HOST:PORT] [--port PORT]
    dt4acc_soleil --list-modes

An operation mode (#81, :mod:`dt4acc.core.bl.operation_modes`) names a
lattice of a known set; to change the mode, start the twin again.

There is no default lattice and no default catalogue. The device catalogue
(--accelerator-setup-file) is always given, with or without a mode, and must
match the lattice, e.g. from the soleil-ii-lattice conda package:
lattices["<STEM>.m"] and configurations["dt4acc/<STEM>_dt4acc_tango_pc-family.json"].

All SOLEIL-specific configuration is set here before handing off to the
generic server_manager. The server_manager itself has no hardcoded paths.

Environment variables (CLI args take precedence)
------------------------------------------------
    DT4ACC_LATTICE_FILE            Path to the SOLEIL AT lattice (.m or .json), without --mode
    DT4ACC_ACCELERATOR_SETUP_FILE  Path to the dt4acc device catalogue (JSON)
    DT4ACC_OPERATION_MODES         The operation modes file (default of --modes)
    DT4ACC_TANGO_HOST              Tango database host:port  (default: localhost:10000)
    DT4ACC_VIEW                    Design or Device view (default: design)
    DT4ACC_PINHOLE_CAMERAS         the ring's pinhole cameras (default: custom_facility/soleil/cameras)
    DT4ACC_INTEGRATED_STRENGTH     "1" (default): the magnets publish integrated
                                   strengths (see custom_facility.model.at_integrated_strength),
                                   "0": the lattice coefficients

In the design view the command execution engine runs in the device view
(DT4ACC_ENGINE_VIEW=device): the magnet devices write and read by their
names, translated by SOLEIL's liaison manager and translation service.
"""

import os
import sys
from pathlib import Path



from dt4acc.custom_facility.soleil.utils.command_line_interface import (
    apply_input_files,
    apply_tango_host,
    check_input_files,
    display_setup_from_args,
    parse_args,
)
from dt4acc.core.bl import operation_modes

# The launcher's other modules (lattice, MexecService, server manager) are
# imported in main(): on Windows every device-server process is spawned and
# re-imports this module as __mp_main__, and must not load pyAT for it.

# ---------------------------------------------------------------------------
# Resolve paths — script lives at scripts/soleil/, src is two levels up
# ---------------------------------------------------------------------------

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT_DIR    = SCRIPTS_DIR.parent.parent
SRC_DIR     = ROOT_DIR / "src"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


# ---------------------------------------------------------------------------
# SOLEIL-specific load_managers
# ---------------------------------------------------------------------------

def _soleil_load_managers():
    """Load the SOLEIL liaison manager and translator service."""
    from dt4acc.custom_facility.soleil.liasion_translator_setup import load_managers
    return load_managers()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    # one Tango server per cell (ANxx-AR + ANxx-SD), unless DT4ACC_TANGO_SERVER_GROUPING is set
    from dt4acc.custom_tango.ioc.devices.server_grouping import default_grouping

    default_grouping("cell")
    from dt4acc.core.bl import handle_lattice
    from dt4acc.custom_facility.model import at_integrated_strength
    from dt4acc.custom_tango.ioc import mexec_client, mexec_config, mexec_server_for_physics_engine
    from dt4acc.custom_tango.ioc import server_manager

    args = parse_args()
    check_input_files(args)

    print("Starting SOLEIL Digital Twin (all servers)")
    display_setup_from_args(args)
    apply_tango_host(args)
    # before anything reads the catalogue (dt4acc.config.data.querries); the
    # lattice as a full path: the ring simulator device shows it
    apply_input_files(args)
    # the operation mode (#81), shown by the ring simulator device
    os.environ[operation_modes.MODE_ENV] = args.operation_mode.name if args.operation_mode else ""
    os.environ["DT4ACC_LOAD_MANAGERS"] = (
        "dt4acc.custom_facility.soleil.liasion_translator_setup:load_managers"
    )
    os.environ["DT4ACC_MEXEC_PORT"] = str(args.port)
    # the ring's pinhole cameras (custom_facility/soleil/cameras)
    from dt4acc.custom_facility.soleil.cameras import use_cameras

    use_cameras()
    os.environ["DT4ACC_VIEW"] = args.view
    if args.view == "design":
        # design-view devices, their commands translated by the engine
        # (see mexec_server_for_physics_engine.translated_design_view)
        os.environ["DT4ACC_ENGINE_VIEW"] = "device"
    # SOLEIL's magnets publish integrated strengths (coefficient * L, kick
    # angles in rad): see dt4acc.custom_facility.model.at_integrated_strength
    os.environ.setdefault(at_integrated_strength.ENABLE_ENV, "1")


    handle_lattice.lattice_loader.set_lattice_file(args.lattice)
    mexec_server_for_physics_engine.LOAD_MANAGERS_FN = _soleil_load_managers
    server_manager.HEARTBEAT_PERIOD  = args.heartbeat_period
    mexec_config._MANAGER_PORT = args.port
    mexec_client.set_expected_view(args.view)

    server_manager.main()


if __name__ == "__main__":
    main()
