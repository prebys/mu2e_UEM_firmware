#!/usr/bin/env python3
"""Simulate stream start, stop, drain and rejection with the real GBE path."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HDL = HERE.parents[1] / "vivado_project/src/hdl"
sys.path.insert(0, str(HERE.parent))
from sim_udp.verify import check_frames, expected

UNITS = ("iobus gbe uem_readout_control uem_stream_adc adc_trigger uem_raw_readout event_module "
         "add8 crc32 cksum ethernet arp arptab ip icmp udp udpbuffer txether ipheader "
         "arprep arpreq ipbuf icmprep txbuffer sendpkt lfsr_n gbe_stream_buffer "
         "streampkt gbe_interface").split()
CASES = {
    "legacy": dict(managed=False, groups=64),
    "race-zero": dict(groups=0, races=True, race_delay=0, bus_half_ps=8000),
    "race-one": dict(groups=3, races=True, race_delay=1, bus_half_ps=8000),
    "race-long": dict(groups=64, races=True, race_delay=25000, bus_half_ps=8000),
    "raw64": dict(groups=64),
    "raw-off": dict(groups=0, streams=1, phase_ps=2500, adc_half_ps=1999, bus_half_ps=6701),
    "raw512": dict(groups=512, phase_ps=6000, adc_half_ps=2001, bus_half_ps=4997),
    "arp-missing": dict(unresolved=True),
    "descriptors": dict(groups=0, subevents=100, burst=8, phase_ps=7500),
    "payload": dict(groups=512, subevents=1, burst=118, phase_ps=1500),
}


def command(args, log):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            check=False, timeout=180)
    Path(log).write_text(result.stdout)
    if result.returncode:
        print(result.stdout[-1800:], file=sys.stderr)
        result.check_returncode()
    return result.stdout


def compile_design(simulator, out):
    exe = os.environ.get(simulator.upper(), simulator)
    version = command([exe, "--version"], "version.log").splitlines()[0]
    print(version, flush=True)
    rtl = [HDL / (unit + ".vhd") for unit in UNITS]
    benches = [HERE / "adc_stream_tb.vhd", HERE / "stream_tb.vhd"]
    if simulator == "ghdl":
        flags = ["--std=08", "-frelaxed-rules"]
        command([exe, "-a", *flags, "--work=hep337dev", *rtl], "rtl.log")
        command([exe, "-a", *flags, *benches], "tb.log")

        def simulate(unit, params):
            return [exe, "-r", *flags, f"--workdir={out}", f"-P{out}", unit,
                    *params, "--assert-level=error", "--ieee-asserts=disable-at-0"]
    else:
        flags = ["--std=2008", "-L", str(out)]
        command([exe, *flags, "--work=hep337dev", "-a", *rtl], "rtl.log")
        command([exe, *flags, "-a", *benches], "tb.log")

        def simulate(unit, params):
            return [exe, *flags, f"--work=work:{out / 'work'}", "--ieee-warnings=off-at-0",
                    "-e", *params, unit, "-r", "--exit-severity=error", unit]

    result = command(simulate("adc_stream_tb", []), "adc.log")
    check_warnings(result)
    assert "PASS ADC disable" in result
    print("PASS ADC decision and recovery checks", flush=True)
    return lambda params: simulate("stream_tb", params)


def check_warnings(output):
    for line in output.splitlines():
        if "warning" not in line.lower():
            continue
        # Legacy CRC, TX RAM and ARP index power-up before reset is written.
        match = re.search(r"([0-9]+)(ps|ns)(?:\+\d+|:)", line)
        if match and "NUMERIC_STD.TO_INTEGER: metavalue" in line:
            time_ps = int(match[1]) * (1000 if match[2] == "ns" else 1)
            if time_ps < 40000:
                continue
        raise AssertionError(line)


def run(out, simulate, name, params):
    work = out / name
    work.mkdir()
    os.chdir(work)
    print(name, flush=True)
    output = command(simulate([f"-g{k}={str(v).lower()}" for k, v in params.items()]), "sim.log")
    check_warnings(output)
    wire = Path("wire.hex").read_text()
    if params.get("unresolved"):
        assert "PASS unresolved ARP" in output and not wire
    else:
        n = params.get("subevents", 5)
        sweep = "burst" not in params and params.get("managed", True)
        gates = params.get("burst", 8 if sweep else 1)
        if not params.get("managed", True):
            assert "PASS legacy CSR" in output
        elif params.get("races"):
            assert "PASS 16 stop races" in output
        elif "burst" in params:
            assert "PASS stop during queue backpressure" in output
        else:
            assert "PASS cancellation" in output and output.count("PASS stop phase") == 8
        packets = list(expected([((0, 0),) * 4] * gates, n, 1, 1, params["groups"]))
        check_frames(packets, 0, output)
        for index, row in enumerate(wire.splitlines()):
            frame = bytes.fromhex(row)
            if sweep and not params.get("races") and index >= 7 * n:
                assert frame[8:20].hex() == "00133a081c67020000000001"
                assert frame[34:46].hex() == "c0a828fdc0a8287a3322beef"
            else:
                assert frame[8:20].hex() == "00133a07f441020000000001"
                assert frame[34:46].hex() == "c0a828fdc0a828fa27112712"
    return dict(name=name, generics=params, frames=len(wire.splitlines()),
                wire_sha256=hashlib.sha256(wire.encode()).hexdigest())


def main():
    if not __debug__:
        raise RuntimeError("Run without Python assertion optimization")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulator", choices=["ghdl", "nvc"], default="ghdl")
    parser.add_argument("out", nargs="?", type=Path, help="new output directory (defaults to a temporary directory)")
    args = parser.parse_args()
    out = args.out.resolve() if args.out else Path(tempfile.mkdtemp(prefix="uem-stream-"))
    if args.out:
        out.mkdir()
    print(f"Stream simulation output in {out}", flush=True)
    os.chdir(out)
    simulate = compile_design(args.simulator, out)
    results = [run(out, simulate, name, params) for name, params in CASES.items()]
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    print("PASS start and stop handshakes, endpoint freeze, queue backpressure, CRC drain and missing ARP")


if __name__ == "__main__":
    main()
