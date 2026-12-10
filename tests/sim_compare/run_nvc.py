#!/usr/bin/env python3
"""Run the candidate RTL scenarios in NVC and retain traces for comparison."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import struct
import subprocess
import sys

from run_xsim import BENCHES, ENTITIES, FRAMING, MODULES, ROOT, TRIGGER, digest, scenarios


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path, help="staged 2025.2 inputs with src/ and inputs.tsv")
    parser.add_argument("output", type=Path, help="fresh simulation directory")
    parser.add_argument("--nvc", default=os.environ.get("NVC", "nvc"))
    args = parser.parse_args()
    candidate, out = args.candidate.resolve(), args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    hdl = candidate / "src/hdl"
    portable = ROOT / "tests/sim_compare/portable"
    results = {"candidate": str(candidate), "manifest_sha256": digest(candidate / "inputs.tsv"),
               "inputs": {}, "cases": {}}
    manifest = {row[2]: row[3] for row in csv.reader(
        (candidate / "inputs.tsv").read_text().splitlines(), delimiter="\t")}
    for name in (*MODULES, "TextUtil", "top_fmc228_pcie", "fmc228_interface"):
        key = f"hdl/{name}.vhd"
        actual = digest(hdl / f"{name}.vhd")
        if manifest[key] != actual:
            raise ValueError(f"input manifest mismatch: {key}")
        results["inputs"][key] = actual
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONOPTIMIZE", None)

    def execute(work, log, argv):
        path = work / log
        with path.open("w") as stream:
            print("$", shlex.join(str(x) for x in argv), file=stream, flush=True)
            subprocess.run(argv, cwd=work, env=env, stdout=stream, stderr=subprocess.STDOUT,
                           check=True, timeout=180)
        return path.read_text(errors="replace")

    results["version"] = execute(out, "version.log", [args.nvc, "--version"]).splitlines()[1]
    record = {"status": "FAIL"}
    results["cases"]["portable_area_trace"] = record
    peak = out / "portable"
    peak.mkdir()
    nvc = [args.nvc, "--std=1993", "-L", "."]
    try:
        execute(peak, "common.log", [*nvc, "--work=common", "-a", hdl / "TextUtil.vhd"])
        execute(peak, "compile.log", [*nvc, "-a", hdl / "sumarea_module.vhd", portable / "area_trace_tb.vhd"])
        log = execute(peak, "sim.log", [*nvc, "-e", "area_trace_tb", "-r", "--exit-severity=error", "area_trace_tb"])
        if "UEM_PORTABLE_AREA_COMPLETE" not in log:
            raise ValueError("missing portable trace completion")
        execute(peak, "check.log", [sys.executable, portable / "check_trace.py", peak / "trace.csv"])
        record.update(status="PASS", sha256=digest(peak / "trace.csv"),
                      records=len((peak / "trace.csv").read_text().splitlines()) - 1)
    except (ValueError, subprocess.SubprocessError) as exc:
        record["error"] = str(exc)

    work = out / "rtl"
    work.mkdir()
    stage = work / "stage.vhd"
    with stage.open("w") as stream:
        subprocess.run([sys.executable, TRIGGER / "sample_stage.py", hdl], stdout=stream, check=True)
    benches = [next(p / f"{b}.vhd" for p in (TRIGGER, FRAMING) if (p / f"{b}.vhd").is_file()) for b in BENCHES]
    for src in [*benches, TRIGGER / "handoff.csv", portable / "area_trace_tb.vhd", FRAMING / "v28_4_subevent.bin"]:
        results["inputs"][str(src.relative_to(ROOT))] = digest(src)
    nvc = [args.nvc, "--std=2008", "-L", "."]
    execute(work, "common.log", [*nvc, "--work=common", "-a", hdl / "TextUtil.vhd"])
    execute(work, "compile.log", [*nvc, "-a", *(hdl / f"{m}.vhd" for m in MODULES), stage, *benches])
    execute(work, "payload.log", [sys.executable, FRAMING / "check.py", "input"])
    for name, bench, generics in scenarios():
        record = {"bench": bench, "generics": generics, "status": "FAIL"}
        results["cases"][name] = record
        entity = ENTITIES.get(bench, bench)
        generics_argv = []
        for k, v in generics.items():
            generics_argv += ["-g", f"{k}={v}"]
        try:
            if bench == "event_tb":
                (work / "event.hex").unlink(missing_ok=True)
            log = execute(work, name + ".log", [*nvc, "-e", *generics_argv, entity,
                                                "-r", "--exit-severity=error", entity])
            if not re.search(r"\b(?:STOP|FINISH) called\b", log):
                raise ValueError("scoreboard did not reach its termination statement")
            record["observations"] = re.findall(r"(?:\d+): (RESULT [^\n]*|PASS [^\n]*)", log)
            if bench == "event_tb":
                mode = "single" if generics["submax"] == 0 else "output"
                execute(work, name + "-check.log", [sys.executable, FRAMING / "check.py", mode])
                words = (work / "event.hex").read_text().splitlines()
                data = b"".join(struct.pack("<I", int(word, 16)) for word in words)
                (work / (name + ".bin")).write_bytes(data)
                record.update(words=len(words), sha256=hashlib.sha256(data).hexdigest())
            record["status"] = "PASS"
        except (ValueError, subprocess.SubprocessError) as exc:
            record["error"] = str(exc)
        print(name, record["status"], flush=True)
        (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    return int(any(r["status"] != "PASS" for r in results["cases"].values()))


if __name__ == "__main__":
    sys.exit(main())
