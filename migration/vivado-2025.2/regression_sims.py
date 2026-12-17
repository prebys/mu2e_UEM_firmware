"""Run the existing self-checking UEM suites, keeping artifacts in the run directory."""
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TESTS = ROOT / "tests"


def _run(output, name, argv, markers, timeout=3600):
    """Require both exit zero and the expected number of completion messages."""
    env = dict(os.environ, TMPDIR=str(output), PYTHONDONTWRITEBYTECODE="1", UEM_ROOT=str(ROOT))
    for key in ("PYTHONOPTIMIZE", "PYTHONPATH", "UEM_XPR"):
        env.pop(key, None)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    ghdl = shutil.which(env.get("GHDL") or "ghdl")
    if ghdl:
        env["GHDL"] = str(Path(ghdl).absolute())
    log = output / f"{name}.log"
    start = time.monotonic()
    print(f"Running {name} ({log})", flush=True)
    with log.open("x") as stream:
        print(shlex.join(map(str, argv)), file=stream, flush=True)
        try:
            with subprocess.Popen(argv, cwd=output, env=env, stdout=stream,
                                  stderr=subprocess.STDOUT, start_new_session=True) as proc:
                try:
                    code = proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    # Bash and Python both launch simulators as child processes.
                    os.killpg(proc.pid, signal.SIGKILL)
                    return "FAIL", f"timeout after {timeout}s, see {log.name}"
        except FileNotFoundError as exc:
            return "UNAVAILABLE", str(exc)
        except OSError as exc:
            return "FAIL", str(exc)
    # Exclude the command line from completion marker counts.
    text = log.read_text(errors="replace").partition("\n")[2]
    if code:
        last = (text.rstrip().splitlines() or ["no output"])[-1]
        return "FAIL", f"exit {code}, see {log.name} ({last[-240:]})"
    for marker, count in markers.items():
        if text.count(marker) != count:
            return "FAIL", f"expected {count} occurrences of {marker!r}, see {log.name}"
    return "PASS", f"{time.monotonic() - start:.1f}s, see {log.name}"


def run_offline(output: Path, full=True, overlap_ns=24):
    output = output.resolve()
    phases = [] if full else ["--phase-ps", "500", "--phase-ps", "4500"]
    py = sys.executable
    jobs = {
        "gtx": (["bash", HERE / "gtx-rx/tests/run.sh", "ghdl"],
                {"PASS tb_phy clocks": 1, "PASS tb_adc CGS settling": 1}),
        "overlap": ([py, TESTS / "sim_recycled/overlap.py", output / "overlap",
                     "--minimum-ns", str(overlap_ns)],
                    {"PASS overlap ": 128, "PASS 39 reset spacing": 1,
                     "PASS capacity 16383 heights 10922 areas": 1}),
        "link": ([py, TESTS / "sim_link/run.py", "--pipelined-v2", "--sample-replay", "--observe-fifo",
                  *phases, output / "link"],
                 {"PASS IO bus, external and FE triggers": 1, "GMII phase ": 24 if full else 6,
                  "PASS seven replay and bypass frames per GMII phase": 1}),
        "replay": (["bash", TESTS / "sim_replay/run.sh", "--rtl-only"],
                   {"PASS 2048 fixture samples": 1, "areas including write clocks": 4}),
        "replay_depth": ([py, TESTS / "sim_replay/depth.py"],
                         {"PASS all 8192 addresses, 64 commits, 63 joins": 1, "35975 comparisons": 1}),
        "replay_upload": ([py, TESTS / "test_sample_replay.py"],
                          {"Ran 8 tests": 1, "\nOK\n": 1}),
        "udp": (["bash", TESTS / "sim_udp/run.sh"],
                {"PASS loss saturation": 1, "PASS formatter, subevents": 1}),
        "candidate": ([py, HERE / "test_candidate.py"],
                      {"\nOK\n": 1, "test_staged_manifest_against_selected_filesets (": 1,
                       "test_retained_products (": 1, "test_upgrade_audit (": 1}),
        "recycled": ([py, TESTS / "sim_recycled/run.py", "--pipelined-v2"],
                     {"PASS pipelined 28 gates, 89 heights, 84 areas": 1}),
        "trigger": (["bash", TESTS / "sim_trigger/run.sh"],
                    {"trigger/readout and snapshot checks passed": 10,
                     "PASS trigger decisions": 3, "PASS legacy handoff": 1,
                     "PASS read-only identity": 5}),
        "raw": (["bash", TESTS / "sim_raw_readout/run.sh"],
                {"PASS RAW1 timer": 8, "PASS RAW4 timer": 8, "PASS RAW4 frozen window": 8}),
        "recovery": (["bash", TESTS / "sim_recovery/run.sh", "ghdl", "pipelined", output / "recovery"],
                     {"PASS partial packets 1 committed words 42 discarded 1": 16}),
        "settings": (["bash", TESTS / "sim_settings/run.sh", "ghdl"],
                     {" ADC phase=": 118}),
        "recycled_netlist": ([py, TESTS / "sim_recycled/run.py", "--pipelined-v2", "--netlist"],
                              {"PASS pipelined 28 gates, 89 heights, 84 areas": 1, "PASS 39 reset spacing": 1}),
    }
    ghdl = os.environ.get("GHDL") or "ghdl"

    def execute(name):
        if name in ("udp", "recycled_netlist") and not full:
            return "SKIP", "quick run omits UDP stress and GHDL synthesis"
        if name not in ("candidate", "replay_upload") and not shutil.which(ghdl):
            return "UNAVAILABLE", f"missing GHDL executable {ghdl}"
        return _run(output, name, *jobs[name])

    # The two long sweeps each run in their own scratch directory.
    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(zip(jobs, pool.map(execute, jobs)))


def run_vendor(output: Path, build: Path, vivado: Path | None):
    """Use only IP generated in this candidate and XSim from the selected release."""
    output = output.resolve()
    ip = build.resolve() / "src/ip"
    cores = ("fifo_generator_0", "peakhigh_fifo", "sumarea_fifo")

    def execute(model):
        if not vivado:
            return "UNAVAILABLE", "Vivado 2025.2 unavailable"
        bindir = Path(vivado).absolute().parent
        for exe in ("vivado", "xsim", "xvlog", "xelab"):
            if not shutil.which(str(bindir / exe)):
                return "UNAVAILABLE", f"missing {bindir / exe}"
        for core in cores:
            stem = ip / core / ("sim/" + core if model == "behavioral" else core + "_sim_netlist")
            if not (ip / core / f"{core}.xci").is_file():
                return "UNAVAILABLE", f"missing generated XCI for {core}"
            if not stem.with_suffix(".v").is_file():
                ext = ".vhd" if model == "behavioral" else ".vhdl"
                if not stem.with_suffix(ext).is_file():
                    return "UNAVAILABLE", f"missing {model} model for {core}"
                if not shutil.which(str(bindir / "xvhdl")):
                    return "UNAVAILABLE", f"missing {bindir / 'xvhdl'}"
        name = "fifo-" + model
        result = _run(output, name, [sys.executable, TESTS / "sim_compare/fifo/run.py",
                                     ip, bindir.parent, output / name, "--model", model],
                      {'"trace_sha256"': len(cores)})
        if result[0] != "PASS":
            return result
        # The runner checks every word and the end marker. Bind its recorded
        # XCI digests to the IP audit that ran before candidate synthesis.
        try:
            data = json.loads((output / name / "results.json").read_text())
            audit = json.loads((build / "reports/ip-comparison.json").read_text())
            for core in cores:
                if data["inputs"][core]["xci_sha256"] != audit["ips"][core]["sha256"]:
                    return "FAIL", f"{core} XCI differs from synthesis audit"
        except (OSError, KeyError, ValueError, TypeError) as exc:
            return "FAIL", f"cannot verify {name} inputs ({exc})"
        return result

    return {"fifo-" + model: execute(model) for model in ("behavioral", "synthesized")}
