#!/usr/bin/env python3
"""
run_maxiv_twin.py
==================

Launch script for the SOLEIL digital twin TANGO server.

Usage
-----
    python scripts/soleil/run_maxiv_twin.py [--lattice PATH] [--port PORT]

All SOLEIL-specific configuration is set here before handing off to the
generic server_manager. The server_manager itself has no hardcoded paths.

Directory layout
----------------
    scripts/
        soleil/
            run_maxiv_twin.py      ← this file
    src/
        dt4acc/
            custom_tango/
                ioc/
                    server_manager.py

Environment variables (all optional, CLI args take precedence)
--------------------------------------------------------------
    DT4ACC_LATTICE_FILE   Path to the SOLEIL AT lattice .m file
    DT4ACC_TANGO_HOST     Tango database host:port  (default: localhost:10000)
    DT4ACC_VIEW           Design or Device view (default: design)
    DT4ACC_INTEGRATED_STRENGTH  "1" (default): the magnets publish integrated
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
    apply_tango_host,
    display_setup_from_args,
    parse_args,
)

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

    if not args.lattice.exists():
        print(f"ERROR: Lattice file not found: {args.lattice}", file=sys.stderr)
        sys.exit(1)

    print("Starting SOLEIL Digital Twin (all servers)")
    display_setup_from_args(args)
    apply_tango_host(args)
    os.environ["DT4ACC_LATTICE_FILE"] = str(args.lattice)
    os.environ["DT4ACC_LOAD_MANAGERS"] = (
        "dt4acc.custom_facility.soleil.liasion_translator_setup:load_managers"
    )
    os.environ["DT4ACC_MEXEC_PORT"] = str(args.port)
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
