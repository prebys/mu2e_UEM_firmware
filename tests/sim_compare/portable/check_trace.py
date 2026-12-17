"""Scale and shift the frozen one-pulse oracle; compare every strobe and word."""
import csv
import hashlib
import sys
from pathlib import Path


def expected_rows():
    # area_tb locks these values for a unit triangle starting at tick 40
    # with its gate opening at tick 15. All arithmetic stays in signed range.
    area_sum = int.from_bytes(bytes.fromhex("fffbed08"), "big", signed=True)
    area_partial = int.from_bytes(bytes.fromhex("fffdaa58"), "big", signed=True)
    for start, gate, scale in ((40, 15, 1), (96, 15, 2), (200, 175, 2)):
        delta = (start - gate) - 25
        height = -12500 * scale & 0xffff
        first = ((0x7000001f + delta) << 32) | height
        yield start + 7, "height", f"{first:016X}"
        values = [0x11110000 | height, area_sum * scale, area_partial * scale,
                  32 + delta, 27 + delta, 34 + delta]
        for i, value in enumerate(values):
            yield start + 12 + i, "area", f"{value & 0xffffffff:08X}"


def main(path):
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != ["cycle", "kind", "word"]:
            raise ValueError("unexpected trace header")
        rows = [(int(r["cycle"]), r["kind"], r["word"]) for r in reader]
    expected = list(expected_rows())
    if rows != expected:
        for i, (observed, want) in enumerate(zip(rows, expected)):
            if observed != want:
                raise ValueError(f"trace row {i + 1}: expected {want}, observed {observed}")
        raise ValueError(f"expected {len(expected)} records, observed {len(rows)}")
    print(f"PASS {len(rows)} ordered write records; SHA-256 {hashlib.sha256(path.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
