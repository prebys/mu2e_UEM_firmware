"""Identify historical evidence in a full clone, independent of a new build."""
import hashlib
import json
import os
import re
import subprocess
import sys

ROOT = os.environ["UEM_ROOT"]
IMAGE = "0fe02fdc758ec66b00b3a6155c1e992ea5357748"
OLD = "e81006871eeadc1223772bdfb964dc9723169412"
TOP = "top_fmc228_pcie"
RUN = "mu2e_UEM_firmware.runs/impl_1/" + TOP


def artifact(ref, path):
    result = subprocess.run(["git", "-C", ROOT, "show", f"{ref}:{path}"], capture_output=True)
    if result.returncode:
        print(f"Historical artifact unavailable: {ref}:{path}")
        sys.exit(77)
    return result.stdout


def timing_metrics(report):
    rows = re.search(r"WNS\(ns\)[^\n]*\n[^\n]*\n([^\n]+)", report)
    if not rows:
        raise ValueError("No design timing summary")
    data = rows[1].split()
    return {name: float(data[i]) for i, name in
            [(0, "WNS_ns"), (1, "TNS_ns"), (4, "WHS_ns"), (5, "THS_ns"), (8, "WPWS_ns")]}


if __name__ == "__main__":
    image = artifact(IMAGE, "vivado_project/project_dir/" + RUN + ".bit")
    digest = hashlib.sha256(image).hexdigest()
    if digest != "29bba9d9f68d04996d6f99e5e1507075d7c67434c9a6517ca149e89ad60cacc7":
        sys.exit("Historical v28.x image digest changed")
    print(f"v28.x {IMAGE} bitstream {len(image)} bytes SHA-256 {digest}")
    print("Historical reports only, from an earlier source revision", OLD)
    timing = artifact(OLD, RUN + "_timing_summary_routed.rpt").decode()
    print(json.dumps(timing_metrics(timing), sort_keys=True))
    utilization = artifact(OLD, RUN + "_utilization_placed.rpt").decode()
    for row in ("Slice LUTs", "Slice Registers", "Block RAM Tile", "DSPs"):
        print(re.search(r"(?m)^\| " + row + r"\s+\|[^\n]+", utilization)[0])
    drc = artifact(OLD, RUN + "_drc_routed.rpt").decode()
    print(re.search(r"Violations found:\s*\d+", drc)[0])
