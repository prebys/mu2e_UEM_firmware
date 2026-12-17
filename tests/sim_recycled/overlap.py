"""Drive the earliest v29.12 peak through the reader with native and extended reset."""
import argparse
import os
import subprocess
from pathlib import Path

from run import HERE, compile_design, records, verify, write_cases


def boundary_cases():
    # Baseline warm-up permits the first eight-sample opening ending at
    # sample 56 (zero based). Its first eligible trough is sample 49.
    # Shift one pulse from just outside through all four ADC lanes.
    for p in range(48, 53):
        x = [0] * 60
        x[p:p+8] = [-2048] + [-768] * 7
        windows = [] if p == 48 else [(40 if p < 52 else 44, 60, [p])]
        yield f"early-{p}", x, records(x, windows), -100, False

    # A second distinct area must reach bank 1. Rearm with a quiet gate
    # so stale words from either bank cannot masquerade as a new record.
    x = [0] * 96
    x[49:57] = [-2048] + [-768] * 7
    x[89:93] = [-896] * 3 + [-2176]
    yield "both-banks", x, records(x, [(40, 80, [49]), (84, 96, [92])]), -100, False
    yield "quiet-rearm", [0] * 96, ([], []), -100, False


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--minimum-ns", type=int, required=True)
    # Five write clocks approximate FULL recovery (PG057 p. 131).
    # Inject a longer stall to test that the scoreboard catches a lost hit.
    parser.add_argument("--recovery-ns", type=int, default=20)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir()
    ghdl = os.environ.get("GHDL", "ghdl")
    flags = ["--std=08", "-frelaxed-rules"]
    cases = list(boundary_cases())
    expected = write_cases(out, cases)
    compile_design(ghdl, out, flags, False)
    subprocess.run([ghdl, "-a", *flags, HERE / "reset_spacing_tb.vhd"], cwd=out, check=True)
    subprocess.run([ghdl, "-r", *flags, "reset_spacing_tb", "--assert-level=error"], cwd=out, check=True)
    subprocess.run([ghdl, "-a", *flags, HERE.parent / "sim_link/fifo_observer.vhd",
                    HERE / "overlap.vhd"], cwd=out, check=True)
    for phase in range(500, 8000, 1000):
        for width in (0, args.minimum_ns):
            name = f"{phase}-{width}"
            recovery = args.recovery_ns if width else 0
            with (out / f"{name}.log").open("w") as log:
                subprocess.run([ghdl, "-r", *flags, "overlap_tb", f"-gminimum_ns={width}",
                                f"-grecovery_ns={recovery}", f"-gphase_ps={phase}",
                                "--assert-level=error", "--ieee-asserts=disable-at-0"],
                               stdout=log, cwd=out, check=True)
            verify(out, cases, expected)
            (out / "readout.hex").rename(out / f"{name}.hex")
            print(f"PASS overlap {name} exact readout for {len(cases)} gates")


if __name__ == "__main__":
    main()
