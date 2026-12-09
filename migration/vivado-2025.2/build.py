#!/usr/bin/env python3
"""Build the selected UEM design in a new directory outside a Git checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SRC = ROOT / "vivado_project/src"
BASE = "9daea7137366003c9f9bd4136867401667621ca6"
JESD = "jesd204_phy_1"
TOP = "top_fmc228_pcie"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def rows():
    for line in (HERE / "inputs.tsv").read_text().splitlines():
        yield line.split("\t")


def prepare(out, retain):
    out.mkdir(parents=True, exist_ok=False)
    print(f"Results in {out}", flush=True)
    originals = out / "reports/original"
    originals.mkdir(parents=True)
    for role, _, rel, sha in rows():
        dest = out / "src" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SRC / rel, dest)
        if digest(dest) != sha:
            raise ValueError(f"input checksum differs from frozen selection: {rel}")
        if role == "ip":
            shutil.copyfile(dest, originals / dest.name)
    oracle = runpy.run_path(str(ROOT / "tests/baseline/contracts/check.py"))
    required = {name: sorted(fields) for name, (_, fields) in oracle["IPS"].items()}
    required["gig_ethernet_pcs_pma_0"].extend(["RxGmiiClkSrc", "SupportLevel", "MaxDataRate"])
    required[JESD].extend(["Rx_use_64b", "Tx_use_64b", "Rx_MasterChan", "Tx_MasterChan",
                           "Axi_Lite", "SupportLevel", "TransceiverControl"])
    required["microblaze_mcs_0"].extend(["FIT1_No_CLOCKS", "INTC_INTR_SIZE", "INTC_NUM_SYNC_FF",
                                        "INTC_ASYNC_INTR", "INTC_LEVEL_EDGE", "INTC_POSITIVE"])
    for name in ("fifo_generator_0", "peakhigh_fifo", "sumarea_fifo"):
        required[name].extend(["synchronization_stages", "Valid_Sense", "Use_Dout_Reset",
                               "Dout_Reset_Value", "Full_Flags_Reset_Value", "Use_Embedded_Registers",
                               "Use_Extra_Logic", "Read_Data_Count", "Write_Data_Count"])
    (originals / "required.json").write_text(json.dumps(required, indent=2) + "\n")
    if retain:
        # Only this named core may use prior output products. Read the tracked tree
        # from the baseline commit so untracked files and newer DCPs cannot enter.
        prefix = f"vivado_project/src/ip/{JESD}/"
        files = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", BASE, "--", prefix],
                                        cwd=ROOT, text=True).splitlines()
        if not files:
            raise ValueError(f"missing baseline Git tree {BASE}:{prefix}")
        receipt = []
        for name in files:
            dest = out / "src/ip" / JESD / name.removeprefix(prefix)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{name}"], cwd=ROOT))
            receipt.append(f"{digest(dest)}  {name}")
        (out / "reports/retained-jesd.sha256").write_text("\n".join(receipt) + "\n")
    for filename in ("inputs.tsv", "build.tcl", "audit_ip.py"):
        shutil.copyfile(HERE / filename, out / filename)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    (out / "build-input.txt").write_text(f"checkout {revision}\ninput baseline {BASE}\n"
                                         f"JESD mode {'retained' if retain else 'native'}\n")
    print(f"Staged {sum(1 for _ in rows())} direct inputs. JESD mode:",
          "retained" if retain else "native", flush=True)


def check_mmi(path):
    tree = ET.parse(path)
    procs = tree.findall(".//Processor")
    if len(procs) != 1 or procs[0].get("InstPath", "").lower() != "mcs_imp/u0/microblaze_i":
        raise ValueError("routed memory map does not identify the scoped monitor processor")
    if procs[0].get("Endianness", "").lower() != "little" or not any(
        int(s.get("Begin"), 0) == 0 and int(s.get("End"), 0) == 131071
        and s.findall(".//BitLane[@Placement]") for s in procs[0].findall("AddressSpace")
    ):
        raise ValueError("missing little-endian 128 KiB placed BRAM map")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("output", type=Path, help="new build directory")
    ap.add_argument("--prepare-only", action="store_true", help="stage and hash the build inputs")
    ap.add_argument("--omit-unused-counters", action="store_true",
                    help="remove two unused readout counters from the staged VHDL")
    ap.add_argument("--retarget-pcs-clock", action="store_true",
                    help="retarget the four legacy PCS clock groups to the v17.0 MMCM")
    ap.add_argument("--trim-unused-amc-tx", action="store_true",
                    help="trim verified always-disabled AMC TX outputs on the routed design")
    ap.add_argument("--retain-jesd", action="store_true",
                    help="explicitly use UEM's baseline JESD v3.1 products for this build")
    args = ap.parse_args()
    out = args.output.resolve()
    if any((p / ".git").exists() for p in (out, *out.parents)):
        ap.error("choose a new output directory outside any checkout")
    prepare(out, args.retain_jesd)
    if args.trim_unused_amc_tx:
        hook = out / "prune-unused-amc-tx.tcl"
        shutil.copyfile(HERE / hook.name, hook)
        with (out / "build-input.txt").open("a") as receipt:
            print(f"post-route disabled TX trimming script {digest(hook)}", file=receipt)
    if args.omit_unused_counters:
        patch = out / "reports/unused-readout-counters.patch"
        shutil.copyfile(HERE / patch.name, patch)
        subprocess.run(["git", "apply", str(patch)], cwd=out, check=True)
        with (out / "build-input.txt").open("a") as receipt:
            print(f"staged readout patch {digest(patch)}", file=receipt)
    if args.retarget_pcs_clock:
        xdc = out / "src/constraints/imports/timing_fmc228_pcie.xdc"
        old = b"pcs_pma/U0/core_clocking_i/mmcm_adv_inst/CLKOUT0"
        new = b"pcs_pma/U0/core_clocking_i/txoutclk_wiz_i/inst/mmcm_adv_inst/CLKOUT0"
        data = xdc.read_bytes()
        if data.count(old) != 4:
            raise ValueError("expected the four original PCS clock-group pin selections")
        xdc.write_bytes(data.replace(old, new))
        with (out / "build-input.txt").open("a") as receipt:
            print(f"staged PCS v17 clock-group XDC {digest(xdc)}", file=receipt)
    if args.omit_unused_counters or args.retarget_pcs_clock:
        with (out / "inputs.tsv").open("w") as manifest:
            for role, library, rel, _ in rows():
                print(role, library, rel, digest(out / "src" / rel), sep="\t", file=manifest)
    if args.prepare_only:
        return 0

    exe = shutil.which(os.environ.get("VIVADO", "vivado"))
    if not exe:
        print("GAP: Vivado 2025.2 unavailable. Prepared inputs only.")
        return 77
    exe = str(Path(exe).absolute())
    info = subprocess.check_output([exe, "-version"], cwd=out, text=True)
    (out / "reports/vivado-version.txt").write_text(info)
    if not re.search(r"\bVivado v2025\.2(?=\s|$)", info, re.IGNORECASE):
        print("GAP: expected Vivado 2025.2, found", info.splitlines()[0])
        return 77
    subprocess.run([exe, "-mode", "batch", "-source", "build.tcl", "-tclargs", sys.executable,
                    "retained" if args.retain_jesd else "native"], cwd=out, check=True)
    return verify_products(out)


def verify_products(out):
    reports = out / "reports"
    result = out / "project/uem.runs/impl_1" / f"{TOP}.bit"
    if (out / "prune-unused-amc-tx.tcl").is_file():
        result = out / f"{TOP}.bit"
    if not (reports / "bitstream-complete").is_file() or not result.is_file() or not result.stat().st_size:
        raise ValueError("no fresh bitstream completion receipt")
    products = sorted(p for p in out.rglob("*") if p.suffix.lower() in (".xci", ".dcp", ".bit", ".mmi")
                      and not p.is_relative_to(reports / "original") and p.is_file())
    (reports / "products.sha256").write_text("".join(f"{digest(p)}  {p.relative_to(out)}\n" for p in products))
    check_mmi(reports / "monitor.mmi")
    os.environ.setdefault("UEM_ROOT", str(ROOT))
    timing_metrics = runpy.run_path(str(ROOT / "tests/baseline/archive.py"))["timing_metrics"]
    metrics = timing_metrics((reports / "timing.rpt").read_text())
    summary = f"{digest(result)}  {result.relative_to(out)}\n{metrics}\n"
    (reports / "bitstream-result.txt").write_text(summary)
    print(summary)
    if min(metrics.values()) < 0:
        raise ValueError("routed design violates timing; inspect reports/timing.rpt")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Build failed: {exc}")
