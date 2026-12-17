"""Compare the synthesized EDIF inside the v28.4 and rebuilt IP checkpoints."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile
from io import BytesIO

REPO = Path(__file__).resolve().parents[2]
REFERENCE = "0fe02fdc758ec66b00b3a6155c1e992ea5357748"

metadata = re.compile(r'^\s*\((timeStamp |comment "Built on|metax (?:FILE[0-9]+|W[0-9]+NM) |property XLNX_PROJ_DIR )', re.I)
sample = re.compile(r'\(instance \(rename rd_pntr_bin_8__i_2 "rd_pntr_bin\[8\]_i_2"\).*?\(cellref (\w+) \(libraryref hdi_primitives\)\)\)\s+\(property INIT \(string "([^"]+)"\)\)')


def inspect(data, name):
    with ZipFile(BytesIO(data)) as z:
        text = z.read(name+'.edf').decode('ascii').splitlines()
    normalized = '\n'.join(row for row in text if not metadata.match(row))
    match = sample.search(normalized)
    return dict(dcp_sha256=hashlib.sha256(data).hexdigest(),
                edif_sha256_after_metadata_removal=hashlib.sha256(normalized.encode()).hexdigest(),
                read_pointer_example=list(match.groups()) if match else None)

def compare(folder):
    rows = []
    for line in (folder / "active-dcps.txt").read_text().splitlines():
        name = Path(line).stem
        old = subprocess.check_output(
            ["git", "-C", REPO, "show", f"{REFERENCE}:vivado_project/src/ip/{line}"]
        )
        new = (folder / "rebuilt" / line).read_bytes()
        a, b = inspect(old, name), inspect(new, name)
        rows.append(dict(ip=name, archived=a, rebuilt=b,
                         equal_edif=a["edif_sha256_after_metadata_removal"] == b["edif_sha256_after_metadata_removal"]))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Directory containing active-dcps.txt and rebuilt/")
    print(json.dumps(compare(parser.parse_args().folder), indent=2))
