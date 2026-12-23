"""Register (or check) the SOLEIL twin's devices in the Tango database.

Usage
-----
    dt4acc_soleil_register --register-devices --tango-host HOST:PORT
        (--lattice LATTICE | --mode NAME [--modes FILE]) --accelerator-setup-file CATALOGUE
    python -m dt4acc.custom_facility.soleil.register_devices ...   # same

Same inputs as dt4acc_soleil (run_soleil_twin). Without --register-devices,
only reports the present / missing devices. --tango-host wins over TANGO_HOST.
"""

import json
import os
import pprint
from typing import Sequence

from dt4acc.custom_facility.soleil.utils.command_line_interface import (
    apply_input_files,
    apply_tango_host,
    build_args_parser,
    check_input_files,
    display_setup_from_args,
    resolve_inputs,
)
from dt4acc.core.bl import handle_lattice


def display_server_report(server_report):
    if len(server_report.errors):
        print("ERRORS :")
        pprint.pprint(server_report.errors, compact=True)

    if len(server_report.missing):
        print("missing:")
        pprint.pprint(server_report.missing, compact=True)

    txt = f"""Server summary report

    numbers: errors {len(server_report.errors)} missing {len(server_report.missing)} found {len(server_report.present)}
    """
    print(txt)


def export_present_devices(trls: Sequence[str], filename: str) -> None:
    from dt4acc.custom_tango.ioc.devices.tango_device_setup import family_trl_to_single_server_arguments

    data = [family_trl_to_single_server_arguments(t) for t in trls]
    with open(filename, "wt") as fp:
        json.dump(data, fp, indent=4)


def parse_args(argv=None):
    """the twin's arguments plus this script's; the lattice and the catalogue are
    found as the twin finds them: --mode, --lattice or $DT4ACC_LATTICE_FILE, and
    --accelerator-setup-file, the mode's own catalogue or $DT4ACC_ACCELERATOR_SETUP_FILE.
    Register with the mode the twin runs in: a mode can have a device catalogue of its own"""
    arg_parser = build_args_parser()
    arg_parser.add_argument("--register-devices", action="store_true")
    arg_parser.add_argument("--export-present-devices", default="")
    args = arg_parser.parse_args(argv)
    resolve_inputs(arg_parser, args)
    return args


def main():
    # one Tango server per cell (ANxx-AR + ANxx-SD), unless DT4ACC_TANGO_SERVER_GROUPING is set
    from dt4acc.custom_tango.ioc.devices.server_grouping import default_grouping

    default_grouping("cell")
    args = parse_args()
    check_input_files(args)
    display_setup_from_args(args)
    # before the first catalogue read (dt4acc.config.data.querries)
    apply_input_files(args)
    # before the first tango.Database(): tango_device_setup is imported below
    apply_tango_host(args)
    handle_lattice.lattice_loader.set_lattice_file(args.lattice)

    # build_device_plan()/register_all_devices() resolve each magnet's Tango
    # class and lattice property via lattice_properties_for_device(), which
    # needs the active facility's load_managers() -- normally set by
    # run_soleil_twin.py, but this script can run standalone (e.g. the
    # launcher's separate device-registration step), so set it here too.
    os.environ.setdefault(
        "DT4ACC_LOAD_MANAGERS",
        "dt4acc.custom_facility.soleil.liasion_translator_setup:load_managers",
    )

    # the ring's pinhole cameras (custom_facility/soleil/cameras)
    from dt4acc.custom_facility.soleil.cameras import use_cameras

    use_cameras()
    from dt4acc.custom_tango.ioc.devices.tango_device_setup import check_devices, register_all_devices

    if args.register_devices:
        servers = register_all_devices()
        print(f"Registered {len(servers)} servers")
        pprint.pprint(servers, compact=True)
    else:
        server_report = check_devices()
        display_server_report(server_report)
        if args.export_present_devices:
            export_present_devices(server_report.present, args.export_present_devices)


if __name__ == "__main__":
    main()
