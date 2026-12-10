#!/usr/bin/env python3
"""
run_soleil_twin.py
==================

Launch script for the SOLEIL digital twin TANGO server.

Usage
-----
    dt4acc_soleil --lattice LATTICE --accelerator-setup-file CATALOGUE
        [--tango-host HOST:PORT] [--port PORT] [--heartbeat-period S] [--view VIEW]
    python -m dt4acc.custom_facility.soleil.run_soleil_twin ...   # same

The lattice and the device catalogue are mandatory and must be a consistent
pair, e.g. from the soleil-ii-lattice conda package:
lattices["<STEM>.m"] and configurations["dt4acc/<STEM>_dt4acc_tango_pc-family.json"].
The devices must already be registered in the Tango database
(dt4acc_soleil_register --register-devices, same arguments).

All SOLEIL-specific configuration is set here before handing off to the
generic server_manager. The server_manager itself has no hardcoded paths.

Environment variables (CLI args take precedence)
------------------------------------------------
    DT4ACC_LATTICE_FILE            Path to the SOLEIL AT lattice (.m or .json)
    DT4ACC_ACCELERATOR_SETUP_FILE  Path to the dt4acc device catalogue (JSON)
    DT4ACC_TANGO_HOST, TANGO_HOST  Tango database host:port  (default: localhost:10000)
    DT4ACC_VIEW                    Design or Device view (default: design)
    DT4ACC_TANGO_START_BATCH_SIZE  Servers started together, 0 = all at once
                                   (default); 1 for the full SOLEIL II lattice
    DT4ACC_INTEGRATED_STRENGTH     "1" (default): the magnets publish integrated
                                   strengths (see custom_facility.model.at_integrated_strength),
                                   "0": the lattice coefficients

In the design view the command execution engine runs in the device view
(DT4ACC_ENGINE_VIEW=device): the magnet devices write and read by their
names, translated by SOLEIL's liaison manager and translation service.
"""

import os

from dt4acc.custom_facility.soleil.utils.command_line_interface import (
    apply_input_files,
    apply_tango_host,
    check_input_files,
    display_setup_from_args,
    parse_args,
)
from dt4acc.core.bl import handle_lattice
from dt4acc.custom_facility.model import at_integrated_strength
from dt4acc.custom_tango.ioc import mexec_config, mexec_server_for_physics_engine
from dt4acc.custom_tango.ioc import server_manager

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
    args = parse_args()
    check_input_files(args)

    print("Starting SOLEIL Digital Twin (all servers)")
    display_setup_from_args(args)
    # before anything reads the catalogue (dt4acc.config.data.querries)
    apply_input_files(args)
    apply_tango_host(args)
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
    mexec_server_for_physics_engine.EXPECTED_VIEW = args.view

    server_manager.main()


if __name__ == "__main__":
    main()
