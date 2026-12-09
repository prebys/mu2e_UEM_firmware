#!/usr/bin/env python3
"""Run the same offline UEM checks against any project worktree."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], text=True).strip()


def tool_version(program, flag):
    path = shutil.which(program)
    if path is None:
        return None
    p = subprocess.run([path, flag], capture_output=True, text=True)
    return {"executable": path, "version": (p.stdout or p.stderr).splitlines()[:2],
            "exit": p.returncode}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=HERE.parents[1], help="checkout to test")
    parser.add_argument("--output", type=Path, help="new directory for logs, reports and vendor builds")
    parser.add_argument("--release", default="2016.2", choices=["2016.2", "2025.2"])
    parser.add_argument("--mutation", action="store_true", help="verify the external-trigger negative control")
    args = parser.parse_args()
    root = args.source.resolve()
    if not (root / "vivado_project").is_dir():
        parser.error("source must point to the UEM repository root")
    if args.output and args.output.resolve().is_relative_to(root / "vivado_project"):
        parser.error("put result directories outside vivado_project")
    out = args.output.resolve() if args.output else Path(tempfile.mkdtemp(prefix="uem-regression-"))
    if args.output:
        out.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, UEM_ROOT=str(root), PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(root))
    env.pop("PYTHONOPTIMIZE", None)
    py = sys.executable
    # Bash subchecks using python3 should use the interpreter selected for the suite.
    env["PATH"] = str(Path(py).parent) + os.pathsep + env["PATH"]
    ghdl = env.get("GHDL", "ghdl")
    tool_list = [(ghdl, "--version"), (env.get("VIVADO", "vivado"), "-version"),
                 ("mb-gcc", "--version"), ("make", "--version"), ("git", "--version")]
    results = {"utc": datetime.now(timezone.utc).isoformat(), "source": str(root),
               "revision": git(root, "rev-parse", "HEAD"), "source_changes": git(root, "status", "--porcelain"),
               "suite_revision": git(HERE, "rev-parse", "HEAD"), "release": args.release,
               "host": platform.platform(), "python": sys.version, "mutation": args.mutation,
               "tools": {p: tool_version(p, flag) for p, flag in tool_list}, "checks": {}}
    jobs = {
        "contracts": [HERE / "contracts/run.sh"],
        "trigger": [HERE / "trigger/run.sh"] + (["--mutation"] if args.mutation else []),
        "framing": [HERE / "framing/run.sh"],
        "decode-benchmark": [py, HERE / "decode_benchmark.py"],
        "existing-decoder-tests": [py, "-m", "unittest", "python_analysis.tests.test_hex_check"],
        "archive": [py, HERE / "archive.py"],
        "monitor-plan": [py, HERE / "vendor.py", "monitor-plan"],
        "monitor-build": [py, HERE / "vendor.py", "monitor-build"],
        "vivado-build": [py, HERE / "vendor.py", "vivado", args.release],
    }
    print(f"Results in {out}", flush=True)
    for name, cmd in jobs.items():
        cwd = out / name
        cwd.mkdir()
        log = cwd / "check.log"
        start = time.monotonic()
        with log.open("w") as output:
            p = subprocess.run(cmd, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT)
        elapsed = round(time.monotonic() - start, 3)
        content = log.read_text(errors="replace")
        status = {0: "PASS", 77: "GAP"}.get(p.returncode, "FAIL")
        if status == "PASS" and any(line.startswith("XFAIL ") for line in content.splitlines()):
            status = "PARTIAL"
        if name == "existing-decoder-tests" and p.returncode in (1, 5) and "Ran 0 tests" in content:
            if "ImportError: cannot import name 'name_to_event' from 'python_analysis.hex_check'" in content:
                status = "KNOWN_FAILURE"
            elif "ModuleNotFoundError: No module named 'pandas'" in content:
                status = "GAP"
        results["checks"][name] = {"status": status, "seconds": elapsed, "exit": p.returncode,
                                   "log": str(log.relative_to(out))}
        print(f"{name:24} {status:14} {elapsed:8.3f}s", flush=True)
        if status == "FAIL":
            print(content[-1500:], flush=True)
    results["checks"]["bench"] = {"status": "GAP", "reason": "physical qualification requires bench evidence"}
    statuses = [c["status"] for c in results["checks"].values()]
    results["verdict"] = "FAIL" if "FAIL" in statuses else "INCOMPLETE" if any(
        s != "PASS" for s in statuses) else "PASS"
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    print(f"{results['verdict']} — see {out / 'results.json'}")
    return {"FAIL": 1, "INCOMPLETE": 77, "PASS": 0}[results["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
