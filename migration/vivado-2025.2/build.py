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
BASE = "e5362db6a707fbeefb0d4760bc0c664f1f49e427"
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


def gtx_rows(original):
    # The three ADC files are patched only in staging. Pin their resulting bytes
    # alongside the three new VHDL inputs, independently of the patch itself.
    overlay = [line.split("\t") for line in (HERE / "gtx-rx/inputs.tsv").read_text().splitlines()]
    replace = {"hdl/ilas.vhd", "hdl/jesd204_adc.vhd", "hdl/fmc228_interface.vhd", f"ip/{JESD}/{JESD}.xci"}
    return [r for r in original if r[2] not in replace] + overlay


def prepare(out, retain, *, gtx=False):
    if retain and gtx:
        raise ValueError("select a single JESD implementation")
    out.mkdir(parents=True, exist_ok=False)
    print(f"Results in {out}", flush=True)
    originals = out / "reports/original"
    originals.mkdir(parents=True)
    for role, _, rel, sha in rows():
        if gtx and rel == f"ip/{JESD}/{JESD}.xci":
            continue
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
                               "Use_Extra_Logic", "Read_Data_Count", "Write_Data_Count",
                               "Enable_Safety_Circuit"])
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
    if gtx:
        rx = HERE / "gtx-rx"
        hdl = out / "src/hdl"
        subprocess.run(["git", "apply", "--no-index", "--whitespace=error", rx / "training.patch"],
                       cwd=hdl, check=True)
        for name in ("uem_quad_pll.vhd", "jesd204_phy_1.vhd", "uem_cgs.vhd"):
            shutil.copyfile(rx / name, hdl / name)
        for name in ("wizard.tcl", "check_receivers.tcl"):
            shutil.copyfile(rx / name, out / name)
        with (out / "inputs.tsv").open("w") as manifest:
            for row in gtx_rows(rows()):
                if digest(out / "src" / row[2]) != row[3]:
                    raise ValueError(f"GTX staging checksum mismatch: {row[2]}")
                print(*row, sep="\t", file=manifest)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    mode = "gtx" if gtx else "retained" if retain else "native"
    (out / "build-input.txt").write_text(f"checkout {revision}\ninput baseline {BASE}\n"
                                         f"JESD mode {mode}\n")
    n = len((out / "inputs.tsv").read_text().splitlines())
    print(f"Staged {n} direct inputs. JESD mode: {mode}", flush=True)


def stage_timing(out, retarget_pcs_clock):
    xdc = out / "src/constraints/imports/timing_fmc228_pcie.xdc"
    data = xdc.read_bytes()
    # The AMC502 front-panel LEDs have no synchronous receiver. Keep timing
    # on the state machine itself and exempt only paths ending at the pins.
    lines = data.splitlines(keepends=True)
    led = [line for line in lines if b"[get_ports {nuled[" in line]
    if (sum(line.startswith(b"set_output_delay ") for line in led) != 4
            or sum(line.startswith(b"set_false_path -from ") for line in led) != 4
            or len(led) != 8):
        raise ValueError("expected four nuled output delays and four register-specific exceptions")
    data = b"".join(line for line in lines if line not in led)
    data += b"# AMC502 front-panel visual indicators\nset_false_path -to [get_ports {nuled[*]}]\n"
    if retarget_pcs_clock:
        old = b"pcs_pma/U0/core_clocking_i/mmcm_adv_inst/CLKOUT0"
        new = b"pcs_pma/U0/core_clocking_i/txoutclk_wiz_i/inst/mmcm_adv_inst/CLKOUT0"
        if data.count(old) != 4:
            raise ValueError("expected the four original PCS clock-group pin selections")
        data = data.replace(old, new)
    xdc.write_bytes(data)
    with (out / "build-input.txt").open("a") as receipt:
        print(f"staged timing XDC (nuled false path, retarget PCS={retarget_pcs_clock}) {digest(xdc)}", file=receipt)
    manifest = out / "inputs.tsv"
    rel = "constraints/imports/timing_fmc228_pcie.xdc"
    manifest.write_text(manifest.read_text().replace(digest(SRC / rel), digest(xdc)))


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
    ap.add_argument("--retarget-pcs-clock", action="store_true",
                    help="retarget the four legacy PCS clock groups to the v17.0 MMCM")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--retain-jesd", action="store_true", help="use the baseline JESD v3.1 checkpoint")
    mode.add_argument("--gtx", action="store_true", help="use the native GTX receiver and ADC training controller")
    args = ap.parse_args()
    out = args.output.resolve()
    if any((p / ".git").is_file() or (p / ".git/HEAD").exists() for p in (out, *out.parents)):
        ap.error("choose a new output directory outside any checkout")
    prepare(out, args.retain_jesd, gtx=args.gtx)
    stage_timing(out, args.retarget_pcs_clock)
    if args.prepare_only:
        return 0

    from regression import candidate
    return candidate(out, args, run_vivado)


def run_vivado(out, args):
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
                    "gtx" if args.gtx else "retained" if args.retain_jesd else "native"], cwd=out, check=True)
    return verify_products(out)


def verify_products(out):
    reports = out / "reports"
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
