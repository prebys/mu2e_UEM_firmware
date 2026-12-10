#!/usr/bin/env python3
"""Run candidate RTL in GHDL and compare observations with a saved baseline run."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
SUITE = ROOT / "tests/baseline"
RECIPE = ROOT / "migration/vivado-2025.2/build.py"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def observations(log, pattern):
    return re.findall(pattern, log.read_text(), re.MULTILINE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="fresh directory outside any Git checkout")
    parser.add_argument("--reference", type=Path, required=True, help="saved baseline results.json")
    parser.add_argument("--candidate-manifest", type=Path, required=True, help="inputs.tsv from the accepted build")
    parser.add_argument("--ghdl", default=os.environ.get("GHDL", "ghdl"))
    args = parser.parse_args()
    ghdl = shutil.which(args.ghdl)
    if not ghdl:
        parser.error(f"GHDL executable unavailable: {args.ghdl}")
    out = args.output.resolve()
    ref = args.reference.resolve()
    baseline = json.loads(ref.read_text())
    out.mkdir(parents=True, exist_ok=False)
    stage = out / "candidate"
    project = stage / "vivado_project"
    frame = SUITE / "framing"
    env = {**os.environ, "UEM_ROOT": str(stage), "GHDL": ghdl,
           "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
           "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONOPTIMIZE", None)
    calls = []

    def run(command, log, cwd=out):
        calls.append({"cwd": str(cwd), "argv": [str(x) for x in command], "log": log})
        with (out / log).open("a") as stream:
            subprocess.run(command, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)

    summary = {"candidate_git_head": subprocess.check_output(
                  ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
               "simulator": subprocess.check_output([ghdl, "--version"], text=True).splitlines()[0],
               "reference_revision": baseline["revision"], "reference_release": baseline["release"],
               "reference_results_sha256": sha256(ref), "commands": calls}
    try:
        saved = out / "saved-reference"
        saved.mkdir()
        saved_logs = {}
        for label in ("trigger", "framing"):
            if baseline["checks"][label]["exit"] != 0:
                raise ValueError(f"reference {label} harness did not complete")
            ref_log = Path(baseline["checks"][label]["log"])
            dest = saved / label / "check.log"
            dest.parent.mkdir()
            shutil.copy2(ref.parent / ref_log, dest)
            saved_logs[label] = dest
            baseline["checks"][label]["log"] = str(dest.relative_to(saved))
        (saved / "results.json").write_text(json.dumps(baseline, indent=2) + "\n")
        run([sys.executable, RECIPE, "--prepare-only", "--omit-unused-counters",
             "--retarget-pcs-clock", project], "prepare.log")
        if (project / "inputs.tsv").read_bytes() != args.candidate_manifest.read_bytes():
            raise ValueError("staged input digests differ from supplied candidate build manifest")
        summary["manifest_sha256"] = sha256(project / "inputs.tsv")
        # The original framing runner imports the decoder from UEM_ROOT.
        (stage / "python_analysis").symlink_to(ROOT / "python_analysis", target_is_directory=True)
        run([SUITE / "trigger/run.sh", "--mutation"], "trigger.log")
        run([frame / "run.sh"], "framing.log")
        trigger_pattern = r"(?:^|\(report note\): )(PASS[^\n]*|RESULT [^\n]*)$"
        trigger = observations(out / "trigger.log", trigger_pattern)
        old_trigger = observations(saved_logs["trigger"], trigger_pattern)
        summary["trigger"] = {"candidate": trigger, "saved_reference": old_trigger, "match": trigger == old_trigger}

        frame_pattern = r"^(PASS[^\n]*|XFAIL[^\n]*)$"
        new_rows = observations(out / "framing.log", frame_pattern)
        old_rows = observations(saved_logs["framing"], frame_pattern)
        summary["framing"] = {"candidate": new_rows, "saved_reference": old_rows,
                              "common": sorted(set(new_rows) & set(old_rows)),
                              "candidate_only": sorted(set(new_rows) - set(old_rows)),
                              "reference_only": sorted(set(old_rows) - set(new_rows))}

        # The frozen harness cleans its temporary files. Replay its checked event
        # case once more to retain the actual stream for byte-level comparisons.
        single = any("XFAIL event_tb:" in row for row in new_rows)
        mode = ["-frelaxed"] if single else []
        hdl = project / "src/hdl"
        replay = out / "event-replay"
        replay.mkdir()
        run([sys.executable, frame / "check.py", "input"], "event-replay.log", replay)
        run([ghdl, "-a", "--std=08", "--work=common", hdl / "TextUtil.vhd"], "event-replay.log", replay)
        run([ghdl, "-a", "--std=08", *mode, hdl / "event_module.vhd", frame / "event_tb.vhd"],
            "event-replay.log", replay)
        run([ghdl, "-r", "--std=08", *mode, "event_tb", *(["-gsubmax=0"] if single else [])],
            "event-replay.log", replay)
        run([sys.executable, frame / "check.py", "single" if single else "output"], "event-replay.log", replay)
        words = b"".join(struct.pack("<I", int(line, 16)) for line in (replay / "event.hex").read_text().splitlines())
        stream = replay / "event.bin"
        stream.write_bytes(words)
        summary["event"] = {"words": len(words) // 4, "wire_sha256": sha256(stream),
                            "golden_capture_sha256": sha256(frame / "v28_4_subevent.bin"),
                            "compared_with": "frozen decoder and capture-derived expected word stream"}
        if not trigger or trigger != old_trigger:
            raise ValueError("trigger observations differ from saved baseline")
        # The migration removes two dead counters. All other outcomes should agree.
        def normalize(row):
            for tb in ("mux_tb", "readout_tb"):
                if row.startswith(f"XFAIL {tb}: pre-existing counter underflow"):
                    return f"PASS full payload {tb}"
            return row

        if not old_rows or [normalize(row) for row in old_rows] != new_rows:
            raise ValueError("framing outcomes differ beyond the two expected readout fixes")
        summary["comparison"] = "PASS"
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        summary["comparison"] = "FAIL"
        summary["error"] = str(exc)
    (out / "results.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"{summary['comparison']} {out / 'results.json'}")
    return int(summary["comparison"] != "PASS")


if __name__ == "__main__":
    sys.exit(main())
