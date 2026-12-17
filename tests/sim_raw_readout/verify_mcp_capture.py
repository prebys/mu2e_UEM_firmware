"""Replay RAW1 through the private vault's real MCP capture verifier.

Usage: python3 tests/sim_raw_readout/verify_mcp_capture.py /path/to/UEM-vault
"""

import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def verify(vault):
    candidate = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(candidate))
    # The vault imports its workspace by default. Load the candidate package first.
    from python_analysis.event_utils import FULL_EVENT_TRAILER, SUBEVENT_START, TIMESTAMP_MARKER
    from python_analysis.tests.test_raw_window import acquisition, raw_section, subevent

    sys.path.insert(1, str(vault))
    from uem_ops.capture import verify_capture
    from uem_ops.station import StationError

    payload = FULL_EVENT_TRAILER + SUBEVENT_START + b"\xef" * 4
    raw = raw_section(3, 37, payload)
    framed = acquisition(subevent(0, 10, raw), subevent(1, 11))
    off = acquisition(subevent(0, 12))
    timestamp = TIMESTAMP_MARKER + (1_700_000_000_000_000).to_bytes(8, "big")

    with TemporaryDirectory() as scratch:
        directory = Path(scratch) / "raw-bench" / "data"
        directory.mkdir(parents=True)
        capture = directory / "capture.dat"
        manifest = directory.parent / "run.json"
        receipt = {"mode": "live", "phase": "closed", "capture": "raw-bench", "output_path": str(capture)}
        manifest.write_text(json.dumps(receipt))
        header = (b"# Raw ADC Enabled: 1\n# Raw ADC Channel: 3\n# Raw ADC First Tick: 37\n"
                  + f"# Raw ADC Groups: {len(payload) // 8}\n".encode())
        capture.write_bytes(header + timestamp + framed + acquisition(subevent(0, 12, raw)))
        report = verify_capture(None, None, io.StringIO(), path=str(capture))
        assert report["quality"] == "clean", report
        assert report["run_metadata"]["capture"] == "raw-bench", report
        assert report["headers"] == header.decode().splitlines(), report
        assert report["frames"] == report["decoded_acquisitions"] == 2 and report["subevents"] == 3, report
        assert report["channel_counts"]["4"]["raw_samples"] == 2 * (len(payload) // 2), report
        assert report["channel_counts"]["1"] == {"raw_samples": 0, "peak_heights": 3, "peak_areas": 3}, report

        capture.write_bytes(header + timestamp + framed + off)
        missing = verify_capture(None, None, io.StringIO(), path=str(capture))
        assert missing["quality"] == "warning" and missing["decoded_acquisitions"] == 2, missing
        assert "Expected one RAW1 window in subevent zero" in missing["warnings"], missing

        broken = acquisition(subevent(0, 13, raw[:-4] + bytes(4)))
        capture.write_bytes(header + broken + off)
        bad = verify_capture(None, None, io.StringIO(), path=str(capture))
        assert bad["quality"] == "warning" and bad["frames"] == 2, bad
        assert bad["malformed_records"] == 1 and bad["decoded_acquisitions"] == 1, bad

        manifest.write_text(json.dumps(dict(receipt, phase="running")))
        try:
            verify_capture(None, None, io.StringIO(), path=str(capture))
        except StationError as exc:
            assert "Stop the managed run" in str(exc)
        else:
            raise AssertionError("Accepted a capture before its run closed")

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    verify(Path(sys.argv[1]).resolve())
