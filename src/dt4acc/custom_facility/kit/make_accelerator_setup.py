"""Makes the KIT twin's files from KIT's MATLAB Middle Layer (MML) data

    python -m dt4acc.custom_facility.kit.make_accelerator_setup <KIT's MML directory> [<data directory>]

Reads (Python only, no MATLAB) the ``*savemml*.mat`` file and
``anka_magnetconfig.m`` below KIT's MML directory and writes, into the twin's
data directory (default: the MML directory itself):

* ``accelerator_setup.json``: the device database
* ``kit_lattice.json``: the lattice, its devices named as the database

Run it once per new MML data; the twin then needs only these two files.
"""
import argparse
import sys
from collections import Counter

from dt4acc.custom_facility.kit import data as kit_data
from dt4acc.custom_facility.kit.twin_setup import MAGNET_TYPES, write_files


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("mml_dir", nargs="?", default=None,
                        help=f"KIT's MML directory (default: {kit_data.MML_DIR_ENV})")
    parser.add_argument("out_dir", nargs="?", default=None,
                        help="where to write the twin's files (default: the MML directory)")
    args = parser.parse_args(argv)
    kd = kit_data.load(args.mml_dir)
    out_dir = args.out_dir or kit_data.mml_dir(args.mml_dir)
    setup_file, lattice_file = write_files(kd, out_dir)
    import json

    with open(setup_file) as fp:
        records = json.load(fp)
    kinds = Counter(r["type"] for r in records)
    magnets = [r for r in records if r["type"] in MAGNET_TYPES]
    print(f"read {kd.files['mat']} and {kd.files['magnetconfig']}")
    print(f"wrote {setup_file}: {sum(kinds[t] for t in MAGNET_TYPES)} magnets on "
          f"{len({r['pc'] for r in magnets})} supplies, {kinds['BPM']} BPMs, {kinds['RFCavity']} cavities")
    print(f"wrote {lattice_file}: {len(kd.lattice)} elements, {kd.lattice.energy / 1e9:.6g} GeV")
    return 0


if __name__ == "__main__":
    sys.exit(main())
