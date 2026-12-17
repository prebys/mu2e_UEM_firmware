"""Run full-size uploads and uninterrupted playback in the RAM and trigger RTL."""

import argparse
import os
import random
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HDL = HERE.parents[1] / "vivado_project/src/hdl"
sys.path.insert(0, str(HERE.parent))
from test_sample_replay import Monitor, ram


def main():
    if not __debug__:
        raise RuntimeError("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulator", choices=("ghdl", "nvc"), default="ghdl")
    parser.add_argument("--netlist", action="store_true", help="NVC with GHDL-synthesized RAM")
    args = parser.parse_args()
    if args.netlist and args.simulator != "nvc":
        parser.error("Use --simulator nvc for the dual-clock RAM netlist")
    out = Path(tempfile.mkdtemp(prefix="depth."))
    print(out, flush=True)
    # Every sample is distinct, including both rails. A folded upper address
    # bit, half-word swap, lane permutation or off-by-one cannot hide.
    middle = random.Random(2914).sample([i for i in range(65536) if i not in (0x8000, 0x7FFF)], 32766)
    words = [0x8000, *middle, 0x7FFF]
    blob = struct.pack("<32768H", *words)
    assert len(set(words)) == 32768
    (out / "image.i16le").write_bytes(blob)
    monitor = Monitor()
    result = ram.upload(monitor, 0, blob)
    assert result["full_gate_ticks"] == 8190 and len(monitor.writes) == 64 * 258
    with (out / "writes.hex").open("w") as f:
        for addr, value in monitor.writes:
            print(f"{addr:08x} {value:08x}", file=f)
    with (out / "image.hex").open("w") as f:
        for (word,) in struct.iter_unpack("<Q", blob):
            print(f"{word:016x}", file=f)
    print("Image SHA256", result["sha256"], flush=True)
    ghdl = os.environ.get("GHDL", "ghdl")
    nvc = os.environ.get("NVC", "nvc")
    source = HDL / "uem_replay_ram.vhd"
    if args.netlist:
        subprocess.run([ghdl, "-a", "--std=93", HDL / "replay_presets.vhd", source], cwd=out, check=True)
        source = out / "mapped.vhd"
        with source.open("w") as f:
            subprocess.run(
                [ghdl, "synth", "--std=93", "--no-formal", "uem_replay_ram"], cwd=out, stdout=f, check=True
            )
    files = [
        HDL / "replay_presets.vhd",
        source,
        HDL / "uem_acquisition_settings.vhd",
        HDL / "adc_trigger.vhd",
        HERE / "depth_tb.vhd",
    ]
    if args.simulator == "ghdl":
        analyze = [ghdl, "-a", "--std=08"]
        run = [ghdl, "-r", "--std=08", "depth_tb", "--assert-level=error", "--stop-time=10ms"]
    else:
        base = [nvc, "-M", "128m", "--std=2008", "--ieee-warnings=off-at-0"]
        analyze = [*base, "-a"]
        run = [
            *base,
            "-e",
            "-gphase_ps=999",
            "depth_tb",
            "-r",
            "depth_tb",
            "--exit-severity=error",
            "--stop-time=10ms",
        ]
    subprocess.run([*analyze, *files], cwd=out, check=True)
    with (out / "sim.log").open("w") as f:
        subprocess.run(run, cwd=out, stdout=f, stderr=subprocess.STDOUT, check=True, timeout=240)
    print(next(line for line in (out / "sim.log").read_text().splitlines() if "PASS all 8192" in line))


if __name__ == "__main__":
    main()
