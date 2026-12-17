#!/usr/bin/env python3
"""Run the generated UEM FIFO simulation wrappers against one shared scoreboard."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

CORES = ("fifo_generator_0", "peakhigh_fifo", "sumarea_fifo")
RATIOS = (2, 2, 1)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def expected_sha(capacity, ratio):
    digest = hashlib.sha256()
    for first_word, count in [(0, capacity * ratio), (500000, 129 * ratio)]:
        for index in range(first_word, first_word + count):
            word = (0x9e3779b9 * index + 0x1234567d) & 0xffffffff
            digest.update(f"{word:08x}\n".encode("ascii"))
    return digest.hexdigest()


def run(out, log, command):
    with (out / log).open("w") as stream:
        stream.write("argv = " + json.dumps(command) + "\n")
        stream.flush()
        subprocess.run(command, cwd=out, stdout=stream, stderr=subprocess.STDOUT, check=True)


def recovery_cycles(log):
    """Require cold, occupied and rapid-rearm results at every RD phase."""
    rows = {}
    for line in log.splitlines():
        if not line.startswith("FIFO_RECOVERY_PASS"):
            continue
        match = re.fullmatch(r"FIFO_RECOVERY_PASS phase_ps=(\d+) cold=(\d+) occupied=(\d+) rearmed=(\d+)", line)
        if not match:
            raise ValueError(f"malformed FIFO recovery result: {line}")
        phase, *cycles = map(int, match.groups())
        if phase in rows or not all(1 <= value <= 60 for value in cycles):
            raise ValueError(f"invalid or duplicate FIFO recovery result: {line}")
        rows[phase] = dict(zip(("cold", "occupied", "rearmed"), cycles))
    if set(rows) != set(range(500, 8000, 1000)):
        raise ValueError(f"incomplete FIFO recovery phase sweep: {sorted(rows)} ps")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ip_root", type=Path, help="parent of the three generated IP directories")
    parser.add_argument("vivado_root", type=Path, help="release directory containing bin/xsim")
    parser.add_argument("output", type=Path, help="fresh directory for simulation data")
    parser.add_argument("--model", choices=("behavioral", "synthesized"), default="behavioral",
                        help="generated functional model to simulate (default: behavioral)")
    args = parser.parse_args()
    ip_root = args.ip_root.resolve(strict=True)
    vivado = args.vivado_root.resolve(strict=True)
    bindir = vivado / "bin"
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    bench = Path(__file__).resolve().with_name("fifo_tb.sv")
    glbl = vivado / "data/verilog/src/glbl.v"
    run(out, "version.log", [str(bindir / "vivado"), "-version"])
    models = {}
    libraries = set()
    for core in CORES:
        directory = ip_root / core
        if args.model == "synthesized":
            verilog = directory / (core + "_sim_netlist.v")
        else:
            verilog = directory / "sim" / (core + ".v")
        vhdl = verilog.with_suffix(".vhdl" if args.model == "synthesized" else ".vhd")
        wrapper = verilog if verilog.is_file() else vhdl
        models[core] = {"model_file": str(wrapper), "model_sha256": sha256(wrapper),
                        "xci_sha256": sha256(directory / (core + ".xci"))}
        if args.model == "behavioral":
            match = re.search(r"\bfifo_generator_v\d+_\d+(?:_\d+)?\b", wrapper.read_text(), re.IGNORECASE)
            if not match:
                raise ValueError(f"cannot identify FIFO library in {wrapper}")
            models[core]["library"] = match.group().lower()
            libraries.add(match.group().lower())
        # Vivado 2025.2 on AlmaLinux 10.3 emitted a second OS-release line
        # outside the Host comment. Correct that one header line in a scratch
        # copy; preserve both the vendor-file and analyzed-file digests.
        compiled = wrapper
        if args.model == "synthesized":
            marker = b"//" if wrapper == verilog else b"--"
            lines = wrapper.read_bytes().splitlines(keepends=True)
            if (len(lines) > 7 and lines[5].startswith(marker + b" Host ")
                    and lines[6].rstrip() == b"RELEASE_TYPE=stable"
                    and lines[7].startswith(marker + b" Command ")):
                lines[6] = marker + b" " + lines[6]
                compiled = out / wrapper.name
                compiled.write_bytes(b"".join(lines))
        models[core]["compiled_sha256"] = sha256(compiled)
        compiler = "xvlog" if wrapper == verilog else "xvhdl"
        run(out, f"compile-{core}.log", [str(bindir / compiler), "--work", "work", str(compiled)])
    run(out, "compile-bench.log", [str(bindir / "xvlog"), "--work", "work", "--sv", str(bench)])
    run(out, "compile-glbl.log", [str(bindir / "xvlog"), "--work", "work", str(glbl)])
    command = [str(bindir / "xelab"), "work.fifo_tb", "work.glbl", "-s", "uem_fifos"]
    for library in sorted(libraries | {"unisims_ver", "unimacro_ver", "secureip"}):
        command.extend(["-L", library])
    run(out, "elab.log", command)
    run(out, "simulation.log", [str(bindir / "xsim"), "uem_fifos", "-R"])
    log = (out / "simulation.log").read_text()
    results = {}
    for line in log.splitlines():
        if line.startswith("FIFO_RESULT "):
            row = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}
            idx = row.pop("id")
            trace = out / f"fifo-{idx}.hex"
            if (row["capacity"] + 129) * RATIOS[idx] != row["words"]:
                raise ValueError(f"unexpected checked word count for {CORES[idx]}")
            raw = trace.read_bytes()
            words = raw.splitlines()
            if len(words) != row["words"]:
                raise ValueError(f"trace length disagrees with scoreboard for {CORES[idx]}")
            actual = hashlib.sha256(b"\n".join(words).lower() + b"\n").hexdigest()
            expected = expected_sha(row["capacity"], RATIOS[idx])
            if actual != expected:
                raise ValueError(f"trace differs from independent generator for {CORES[idx]}")
            results[CORES[idx]] = dict(**row, trace_sha256=actual, expected_sha256=expected,
                                       trace_file_sha256=hashlib.sha256(raw).hexdigest())
    if set(results) != set(CORES) or "FIFO_SUITE_PASS" not in log.splitlines():
        raise ValueError(f"FIFO scoreboard did not complete; inspect {out / 'simulation.log'}")
    report = {"model": args.model, "version": (out / "version.log").read_text().splitlines()[1], "inputs": models,
              "bench_sha256": sha256(bench), "results": results,
              "recovery_wr_cycles_by_phase_ps": recovery_cycles(log)}
    (out / "results.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
