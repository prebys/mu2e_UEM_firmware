#!/usr/bin/env python3
"""Run UEM checks offline or recheck archived evidence. build.py runs the full candidate."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import build
import regression_fifo as fifo
import regression_reports as reports
import regression_sims as sims


def now():
    return datetime.now(timezone.utc).isoformat()


def version(command):
    try:
        return subprocess.check_output(command, text=True, stderr=subprocess.STDOUT,
                                       timeout=15).splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def fingerprint():
    # Include local changes to the runner, benches, scoreboards and build recipe.
    return {str(p.relative_to(build.ROOT)): build.digest(p)
            for directory in (build.HERE, build.ROOT / "tests")
            for p in sorted(directory.rglob("*"))
            if p.suffix in (".py", ".sh", ".vhd", ".sv", ".tcl", ".tsv", ".patch", ".txt", ".json")
            and p.is_file()}


def source():
    rows = list(build.rows())
    for _, _, name, sha in rows:
        if build.digest(build.SRC / name) != sha:
            raise ValueError(f"checkout differs from inputs.tsv at {name}")
    return f"{len(rows)} source files match frozen inputs.tsv"


def inputs(out, staged, *, archived=False):
    manifest = (out / "inputs.tsv").read_text()
    if manifest != (staged / "inputs.tsv").read_text():
        raise ValueError("delivered and staged manifests differ")
    rows = [line.split("\t") for line in manifest.splitlines()]
    receipt = (out / "build-input.txt").read_text()
    if receipt != (staged / "build-input.txt").read_text():
        raise ValueError("delivered and staged build settings differ")
    hook = out / "prune-unused-amc-tx.tcl"
    if ((hook.exists() or "post-route disabled TX trimming script" in receipt)
            and f"post-route disabled TX trimming script {build.digest(hook)}\n" not in receipt):
        raise ValueError("TX trim hook differs from build receipt")
    expected = list(build.rows())
    gtx = "JESD mode gtx" in receipt.splitlines()
    if archived:
        # Historical receipts predate e.g. detector comments. Verify against
        # the exact manifest committed for that build, never a digest supplied
        # by the archive itself. Still require the same input roles and paths.
        revisions = re.findall(r"^checkout ([0-9a-f]{40})$", receipt, re.MULTILINE)
        if len(revisions) != 1:
            raise ValueError("expected one archived checkout")
        path = (build.HERE / "inputs.tsv").relative_to(build.ROOT)
        pinned = subprocess.check_output(["git", "show", f"{revisions[0]}:{path.as_posix()}"],
                                         cwd=build.ROOT, text=True)
        previous = [line.split("\t") for line in pinned.splitlines()]
        known = [r for r in expected if r[2] not in ("hdl/replay_presets.vhd", "hdl/uem_replay_ram.vhd")]
        if [r[:3] for r in previous] not in [[r[:3] for r in version] for version in (expected, known)]:
            raise ValueError("different archived source selection")
        expected = previous
    if gtx:
        expected = build.gtx_rows(expected)
        for name in ("wizard.tcl", "check_receivers.tcl"):
            if build.digest(staged / name) != build.digest(build.HERE / "gtx-rx" / name):
                raise ValueError(f"unexpected GTX script {name}")
        if (staged / "src/ip" / build.JESD).exists() or hook.exists():
            raise ValueError("unexpected legacy PHY or TX cleanup script")
    for original, row in zip(expected, rows, strict=True):
        role, _, name, sha = row
        if row[:3] != original[:3]:
            raise ValueError(f"unexpected candidate input {name}")
        # The launcher records each intentional staged timing edit.
        documented = (role == "xdc" and Path(name).name == "timing_fmc228_pcie.xdc"
                      and any("XDC" in line and line.endswith(" " + sha) for line in receipt.splitlines()))
        if sha != original[3] and not documented:
            raise ValueError(f"unrecorded candidate change to {name}")
        path = staged / "src" / name
        if role == "ip" and out == staged:
            path = out / "reports/original" / Path(name).name
        if build.digest(path) != sha:
            raise ValueError(f"staged checksum mismatch for {name}")
    return f"verified {len(rows)} staged inputs including effective XDCs"


def image(out, evidence):
    bit = reports.bitfile(out)
    sha = build.digest(bit)
    name = str(bit.relative_to(out))
    evidence["bitfile"] = {"path": str(bit), "sha256": sha, "bytes": bit.stat().st_size}
    receipt = (out / "reports/bitstream-complete").read_text().strip()
    mode = re.findall(r"^JESD mode (native|retained|gtx)$", evidence["build_input"], re.MULTILINE)
    if len(mode) != 1 or receipt != f"Vivado 2025.2, JESD {mode[0]}" or not bit.stat().st_size:
        raise ValueError("missing or inconsistent bitstream receipt")
    expected = f"{sha}  {name}"
    products = (out / "reports/products.sha256").read_text().splitlines()
    result = (out / "reports/bitstream-result.txt").read_text().splitlines()
    if [line for line in products if line.endswith("  " + name)] != [expected] or result[:1] != [expected]:
        raise ValueError("bitfile SHA-256 differs from build products or result")
    return expected


def record_build(directory, evidence):
    out = directory / "delivered/inputs" if (directory / "delivered/inputs").is_dir() else directory
    staged = directory / "inputs" if out != directory else out
    evidence["build_directory"] = str(directory)
    evidence["build_input"] = (out / "build-input.txt").read_text()
    if not re.search(r"^checkout [0-9a-f]{40}$", evidence["build_input"], re.MULTILINE):
        raise ValueError("missing build revision")
    if f"input baseline {build.BASE}\n" not in evidence["build_input"]:
        raise ValueError("different input baseline")
    files = [out / "inputs.tsv", out / "build-input.txt", staged / "build.tcl", staged / "audit_ip.py",
             out / "prune-unused-amc-tx.tcl", *sorted((out / "reports").glob("*"))]
    evidence["build_sha256"] = {str(p.relative_to(directory)): build.digest(p) for p in files if p.is_file()}
    vendor = (out / "reports/vivado-version.txt").read_text()
    evidence["vivado_version"] = vendor
    if not re.search(r"\bVivado v2025\.2(?=\s|$)", vendor, re.IGNORECASE):
        if evidence["mode"] == "candidate":
            return "UNAVAILABLE", "Vivado 2025.2 required"
        raise ValueError("wrong Vivado version")
    return vendor.splitlines()[0]


def verdict(mode, checks):
    states = {c["status"] for c in checks.values()}
    if not states or states - {"PASS", "UNAVAILABLE", "SKIP"}:
        return 1, "FAIL", "BLOCKED"
    if "UNAVAILABLE" in states or (mode == "candidate" and "SKIP" in states):
        return 77, "INCOMPLETE", "INCOMPLETE"
    return 0, "PASS", "AUTOMATED_PASS" if mode == "candidate" else "NOT_EVALUATED"


def run(mode, output, *, quick=False, directory=None, compile_candidate=None):
    output.mkdir(parents=True, exist_ok=False)
    checks = {}
    evidence = {
        "mode": mode, "quick": quick, "started": now(), "command": sys.argv,
        "evidence": "archived" if mode == "reports" else "new",
        "checkout": version(["git", "-C", str(build.ROOT), "rev-parse", "HEAD"]),
        "baseline": build.BASE, "python": sys.version, "git": version(["git", "--version"]),
        "runner_sha256": fingerprint(), "checks": checks,
    }
    evidence["working_changes"] = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=all", "--", "tests", "migration/vivado-2025.2"],
        cwd=build.ROOT, text=True).splitlines()
    results = output / "results.json"

    def save():
        tmp = output / "results.tmp"
        tmp.write_text(json.dumps(evidence, indent=2) + "\n")
        tmp.replace(results)

    def add(name, status, detail):
        checks[name] = {"status": status, "detail": detail}
        print(f"{status:11} {name}  {detail}", flush=True)
        save()

    def check(name, fn, *args, **kwargs):
        try:
            result = fn(*args, **kwargs)
            if isinstance(result, dict):
                for key, (status, detail) in result.items():
                    add(key, status, detail)
            elif isinstance(result, tuple):
                add(name, *result)
            else:
                add(name, "PASS", result)
        except FileNotFoundError as exc:
            add(name, "UNAVAILABLE", str(exc))
        except Exception as exc:  # noqa: BLE001 - independent checks must still run
            # Retain independent results and diagnostic products even after a failed check.
            add(name, "FAIL", f"{type(exc).__name__}: {exc}")

    print(f"{mode} regression in {output}", flush=True)
    evidence.update(result="IN_PROGRESS", qualification="INCOMPLETE")
    save()
    if mode != "reports":
        ghdl = os.environ.get("GHDL", "ghdl")
        evidence["ghdl"] = {"path": shutil.which(ghdl), "version": version([ghdl, "--version"])}
        check("source", source)
        check("fifo_configuration", fifo.configuration)
        check("fifo_controls", fifo.controls, output)
        check("offline", sims.run_offline, output, full=not quick, overlap_ns=fifo.RECOMMENDED // 1000)
        if checks.get("overlap", {}).get("status") == "PASS":
            check("overlap_timing", fifo.overlap, output)
        else:
            add("overlap_timing", "UNAVAILABLE", "no complete early-peak sweep")
        if checks.get("link", {}).get("status") == "PASS":
            check("fifo_pins", fifo.summarize, output, full=not quick)
        else:
            add("fifo_pins", "UNAVAILABLE", "no complete observed link sweep")
        if checks.get("recovery", {}).get("status") == "PASS":
            check("csr_pins", fifo.recovery, output)
        else:
            add("csr_pins", "UNAVAILABLE", "no complete observed recovery sweep")
    else:
        add("offline", "SKIP", "archived report review only")

    if mode == "candidate":
        check("staged", inputs, directory, directory)
        if any(c["status"] != "PASS" for c in checks.values()) or fingerprint() != evidence["runner_sha256"]:
            add("implementation", "FAIL", "blocked by incomplete tests or changed inputs before synthesis")
            evidence.update(finished=now(), result="FAIL", qualification="BLOCKED", exit_code=1)
            save()
            return 1
        check("implementation", compile_candidate)
        version_file = directory / "reports/vivado-version.txt"
        exe = shutil.which(os.environ.get("VIVADO", "vivado"))
        if not version_file.exists() or not re.search(r"\bVivado v2025\.2(?=\s|$)", version_file.read_text(), re.IGNORECASE):
            exe = None
        check("vendor", sims.run_vendor, output, directory, exe)
    else:
        add("implementation", "SKIP", "no new compilation requested")
        add("vendor", "SKIP", "no new IP simulation requested")

    if directory:
        out = directory / "delivered/inputs" if (directory / "delivered/inputs").is_dir() else directory
        if mode == "reports":
            check("staged", inputs, out, directory / "inputs" if out != directory else out, archived=True)
        check("build_identity", record_build, directory, evidence)
        check("bitstream", image, out, evidence)
        check("reports", reports.check_reports, directory, reapply=mode == "candidate")
    else:
        add("reports", "SKIP", "no routed evidence requested")
    if mode != "reports":
        check("source_after", source)
    if mode == "candidate":
        check("staged_after", inputs, directory, directory)
    if fingerprint() != evidence["runner_sha256"]:
        add("test_identity", "FAIL", "test or recipe files changed during run")
    code, result, qualification = verdict(mode, checks)
    evidence.update(finished=now(), result=result, qualification=qualification, exit_code=code)
    save()
    print(f"{mode} {result}, qualification {qualification}. Results in {results}", flush=True)
    return code


def candidate(out, args, run_vivado):
    def compile_candidate():
        code = run_vivado(out, args)
        if code == 77:
            return "UNAVAILABLE", "Vivado 2025.2 required"
        if code:
            return "FAIL", f"launcher returned {code}"
        return "PASS", "Vivado and launcher product checks completed"

    return run("candidate", out / "regression", directory=out, compile_candidate=compile_candidate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(required=True, dest="mode")
    offline = modes.add_parser("offline", help="new local simulated and source checks")
    offline.add_argument("--quick", action="store_true", help="two link phases, omit UDP stress")
    archived = modes.add_parser("reports", help="read-only review of an existing build or delivered archive")
    archived.add_argument("directory", type=Path)
    for mode in (offline, archived):
        mode.add_argument("output", type=Path, help="new directory for logs and results.json")
    args = parser.parse_args()
    output = args.output.resolve()
    directory = args.directory.resolve() if args.mode == "reports" else None
    if output.exists() or any((p / ".git").is_file() or (p / ".git/HEAD").exists() for p in output.parents):
        parser.error("choose a new output directory outside any checkout")
    if directory and (not directory.is_dir() or output.is_relative_to(directory)):
        parser.error("supply an existing build and a separate output directory")
    return run(args.mode, output, quick=getattr(args, "quick", False), directory=directory)


if __name__ == "__main__":
    sys.exit(main())
