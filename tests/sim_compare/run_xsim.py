#!/usr/bin/env python3
"""Run the frozen UEM RTL scoreboards in XSim against a staged candidate."""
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

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "tests/baseline"
TRIGGER = BASE / "trigger"
FRAMING = BASE / "framing"
ENTITIES = {
    "adc_trigger_tb": "adc_trigger_baseline_tb",
    "cdc_tb": "trigger_cdc_tb",
}
MODULES = ("adc_trigger", "event_module", "peakdata_stream", "sumarea_module", "peakfinding")
BENCHES = ("adc_trigger_tb", "cdc_tb", "handoff_tb", "area_tb", "mux_tb", "readout_tb", "event_tb")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scenarios():
    yield "trigger", "adc_trigger_tb", {}
    for phase in (300, 1300, 2300, 3300):
        yield f"cdc_{phase}", "cdc_tb", {"phase_ps": phase}
    with (TRIGGER / "handoff.csv").open() as stream:
        for i, row in enumerate(csv.DictReader(stream), 1):
            yield f"handoff_{i:02}", "handoff_tb", {
                "phase_ps": row["first_rising_ps"], "gmii_period_ps": row["period_ps"],
                "spacing_ps": row["spacing_ps"], "expected_readouts": row["expected_readouts"],
            }
    yield "height_area", "area_tb", {}
    yield "mux_short", "mux_tb", {}
    yield "mux_six", "mux_tb", {"payload_words": 6}
    yield "peak_readout", "readout_tb", {}
    yield "event_single", "event_tb", {"submax": 0}
    yield "event_multi", "event_tb", {"submax": 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path, help="staged build with src/ and inputs.tsv")
    parser.add_argument("output", type=Path, help="fresh simulation directory")
    args = parser.parse_args()
    candidate, out = args.candidate.resolve(), args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    hdl = candidate / "src/hdl"
    results = {"candidate": str(candidate), "manifest_sha256": digest(candidate / "inputs.tsv"),
               "inputs": {}, "cases": {}}
    manifest = {row[2]: row[3] for row in csv.reader(
        (candidate / "inputs.tsv").read_text().splitlines(), delimiter="\t")}
    for name in (*MODULES, "TextUtil", "top_fmc228_pcie", "fmc228_interface"):
        key = f"hdl/{name}.vhd"
        actual = digest(hdl / f"{name}.vhd")
        if manifest[key] != actual:
            sys.exit(f"manifest mismatch: {key}")
        results["inputs"][key] = actual
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONOPTIMIZE", None)

    def execute(log, argv):
        with (out / log).open("w") as f:
            print("$", shlex.join(str(s) for s in argv), file=f, flush=True)
            subprocess.run(argv, cwd=out, env=env, stdout=f, stderr=subprocess.STDOUT,
                           timeout=180, check=True)
        return (out / log).read_text(errors="replace")

    execute("version.log", ["xsim", "--version"])
    stage = out / "stage.vhd"
    with stage.open("w") as source, (out / "stage.log").open("w") as log:
        subprocess.run([sys.executable, TRIGGER / "sample_stage.py", hdl],
                       stdout=source, stderr=log, cwd=out, env=env, check=True)
    benches = []
    for name in BENCHES:
        src = next(p / f"{name}.vhd" for p in (TRIGGER, FRAMING) if (p / f"{name}.vhd").is_file())
        results["inputs"][str(src.relative_to(ROOT))] = digest(src)
        code = src.read_text()
        # An explicit end-of-scoreboard message distinguishes completion from
        # simulator shutdown after an assertion or delta-cycle limit.
        text, n = re.subn(r"(?:std\.env\.finish|\bstop);",
                          f'report "UEM_CASE_PASS {name}"; \\g<0>', code)
        if n != 1:
            raise ValueError(f"expected one termination statement in {src}, got {n}")
        dest = out / src.name
        dest.write_text(text)
        benches.append(dest)
    execute("compile_common.log", ["xvhdl", "--2008", "--work", "common", hdl / "TextUtil.vhd"])
    execute("compile.log", ["xvhdl", "--2008", "--work", "work",
                            *(hdl / f"{n}.vhd" for n in MODULES), stage, *benches])
    check = FRAMING / "check.py"
    execute("payload.log", [sys.executable, check, "input"])
    for name, bench, generics in scenarios():
        record = {"bench": bench, "generics": generics, "status": "FAIL"}
        results["cases"][name] = record
        # The 8.005 ns handoff clock has a 4.0025 ns half-period.
        argv = ["xelab", "--timeprecision_vhdl", "1fs", "work." + ENTITIES.get(bench, bench), "-s", name]
        for key, value in generics.items():
            argv += ["-generic_top", f"{key}={value}"]
        try:
            execute(name + "-elab.log", argv)
            if bench == "event_tb":
                (out / "event.hex").unlink(missing_ok=True)
            log = execute(name + "-sim.log", ["xsim", name, "-runall"])
            if bench == "event_tb" and (out / "event.hex").exists():
                stream = (out / "event.hex").read_text().splitlines()
                data = b"".join(struct.pack("<I", int(word, 16)) for word in stream)
                (out / (name + ".bin")).write_bytes(data)
                record.update(words=len(stream), sha256=hashlib.sha256(data).hexdigest())
            diagnostic = re.search(r"^(?:Fatal|Error|Failure):.*", log, re.M)
            if diagnostic:
                raise ValueError(diagnostic[0])
            if "UEM_CASE_PASS " + bench not in log:
                raise ValueError("missing end-of-scoreboard marker")
            if bench == "event_tb":
                mode = "single" if generics["submax"] == 0 else "output"
                execute(name + "-check.log", [sys.executable, check, mode])
            record["observations"] = [line.split("Note:", 1)[-1].strip() for line in log.splitlines()
                                      if "RESULT period_ps=" in line or "PASS 8192" in line]
            record["status"] = "PASS"
        except (ValueError, subprocess.SubprocessError) as exc:
            record["error"] = str(exc)
        print(name, record["status"], flush=True)
        (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    return int(any(r["status"] != "PASS" for r in results["cases"].values()))


if __name__ == "__main__":
    sys.exit(main())
