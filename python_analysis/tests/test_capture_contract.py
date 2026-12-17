"""Shared RAW1 and peak fixture for the Python verifier, notebook and ROOT exporter."""

import io
import json
import struct
import sys
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from python_analysis.capture_file import CaptureError, CaptureSettings, process_identity
from python_analysis.event_utils import SUBEVENT_START, TIMESTAMP_MARKER
from python_analysis.export_hex_check_data import export_hex_check_data, parse_args
from python_analysis.hex_check import build_hex_check
from python_analysis.hex_check_classes import Event, record_decoder_warnings
from python_analysis.hex_check_config import config
from python_analysis.tests.test_raw_window import acquisition, raw_section, words


# Gate 15 of the v29.5 ADC 3 wide triangle control, SHA-256 of the source capture
# c25bda9740d44d4c8f3025040061b7a5228904ce877abda1ac2307eed35f05fa.
# Keep the 100 samples of its first full integral and both heights. The reduced
# fixture below frames those exact wire bytes as a 25-group window at tick 406.
SAMPLES = bytes.fromhex("""
    fee9dee9dee9dee9 d3e9b3e9c3e9b3e9 aee9aee98ee97ee9 60e950e950e940e9 4de93de93de91de9
    11e901e901e9f1e8 eee8eee8eee8cee8 b2e8a2e8d2e892e8 70e870e870e870e8 54e844e854e844e8
    49e839e829e819e8 15e8f5e705e8e5e7 c3e7e3e7c3e7c3e7 9be7abe79be79be7 9ee78ee78ee79ee7
    65e775e775e775e7 94e7b4e7d4e7d4e7 fce70ce82ce84ce8 46e856e866e8a6e8 72e8b2e8a2e8d2e8
    d4e8e4e804e914e9 1de94de95de95de9 7de98de9ade9cde9 dfe9efe9dfe90fea 0dea4dea3dea4dea
""")
HEIGHTS = bytes.fromhex("9c010050 3de90000 a5010070 9be70000")
AREA = bytes.fromhex("9be71111 a8eaf6ff c4eafaff a5010000 98010000 b1010000")
STAMP = 1_741_000_000_123_456
HEADER = ["# Number of subevents: 1", "# Raw ADC Enabled: 1", "# Raw ADC Channel: 3",
          "# Raw ADC First Tick: 406", "# Raw ADC Groups: 25", "# Raw Sample Period ns: 1"]
TAG = ["# UEM Firmware: v29.6", "# UEM Build ID: 29a60001", "# UEM Data Format: 1",
       "# UEM Capabilities: 00000007", "# Bitfile SHA-256: " + "b" * 64]


def gate(raw=raw_section(3, 406, SAMPLES), heights=HEIGHTS, areas=AREA):
    packet = SUBEVENT_START + words(0xfccccc00, 0, 15) + raw + words(0xefefefef)
    for channel in (3, 2, 1, 0):
        packet += words(0xee00eeee | (channel << 16), 0xaaaaaaaa, 0xcccccccc)
        packet += heights if channel == 3 else b""
        packet += words(0xcececece, 0xdddddddd)
        packet += areas if channel == 3 else b""
        packet += words(0xdededede, 0xbbbbbbbb, 0xecececec)
    timestamp = TIMESTAMP_MARKER + STAMP.to_bytes(8, "big")
    return timestamp + acquisition(packet + words(0xedededed, 0xfcfcfc00))


def capture(home, headers=HEADER, frame=None):
    path = home / "gate.dat"
    path.write_bytes(("\n".join(headers) + "\n").encode() + (gate() if frame is None else frame))
    return path


class ReceiverExit(unittest.TestCase):
    def test_proc_race(self):
        for error in (ProcessLookupError, FileNotFoundError):
            with patch.object(Path, "read_text", side_effect=error):
                self.assertIsNone(process_identity(123))
        with patch.object(Path, "read_text", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                process_identity(123)


class CaptureContract(unittest.TestCase):
    def test_export_defaults_follow_config(self):
        args = parse_args([])
        self.assertEqual(args.input, config.desired_file_path)
        self.assertEqual(args.output_dir, Path(__file__).resolve().parents[1] / "exports")
        self.assertFalse(args.overwrite)

    def test_signed_wire_order_and_exact_samples(self):
        for version in (None, 1):
            event = Event(1, gate(), data_format=version)
            self.assertEqual(round(event.timestamp.timestamp() * 1e6), STAMP)
            sub = event.sub_events[0]
            self.assertEqual(sub.raw_window.first_tick, 406)
            self.assertEqual(sub.raw_window.adc_channel, 3)
            samples = sub.raw_window.transport_samples
            self.assertEqual(samples, struct.unpack("<100h", SAMPLES))
            channel = sub.channels[3]
            self.assertEqual([(p.tick, p.position, p.height_transport, p.sample_time_ns)
                              for p in channel.peak_height_list], [(412, 1, -5827, 1649), (421, 3, -6245, 1687)])
            for height in channel.peak_height_list:
                # The v29.5 wire peak timestamp is two quartets ahead of RAW1.
                index = 4 * (height.tick - 2 - sub.raw_window.first_tick) + height.position
                self.assertEqual(samples[index], height.height_transport)
            area, = channel.peak_area_list
            self.assertEqual((area.max_peak_transport, area.max_peak_adc), (-6245, -391))
            self.assertEqual((area.area_total, area.area_begin_to_max), (-595288, -333116))
            self.assertEqual((area.full_integral, area.partial_integral), (sum(samples), sum(samples[:56])))
            self.assertEqual((area.full_integral_raw, area.partial_integral_raw), (4294372008, 4294634180))
            self.assertEqual(area.peak_area, area.full_integral)
            self.assertEqual((area.time_trig_to_begin, area.time_trig_to_max, area.time_trig_to_end),
                             (4 * 408, 4 * 421, 4 * 433))
            self.assertTrue(area.is_charge_parent)

    def test_signed_extremes(self):
        for value in (0x80000000, 0x7fffffff, 0xffffffff, 0, 1):
            payload = words(0x11118000, value, value ^ 0xffffffff, 7, 6, 9)
            area, = Event(1, gate(areas=payload)).sub_events[0].channels[3].peak_area_list
            self.assertEqual((area.area_total, area.area_begin_to_max), struct.unpack_from("<ii", payload, 4))
            self.assertEqual(area.max_peak_transport, -32768)

    def test_historical_incomplete_areas_and_malformed_slots(self):
        # Adjacent March archive records. The second has a valid marker and stale maximum.
        old = words(0x1111fd9e, 0xffffd9b0, 0xffffe6c0, 0x517269, 0x517266, 0x51726a,
                    0x1111fee0, 0, 0, 0x517269, 0x5200c8, 0x5200ca)
        with record_decoder_warnings() as warnings:
            areas = Event(1, gate(areas=old)).sub_events[0].channels[3].peak_area_list
            self.assertEqual([a.status_code for a in areas], [0, 3])
            self.assertEqual(sum(warnings.values()), 0)
        damaged = old[:2] + b"\x10\x11" + old[4:]
        for data, count, reason in ((damaged, 1, "marker"), (old[:-4], 0, "multiple of 24")):
            log = io.StringIO()
            with record_decoder_warnings(log) as warnings:
                records = Event(1, gate(areas=data)).sub_events[0].channels[3].peak_area_list
            self.assertEqual(len(records), count)
            self.assertEqual(sum(warnings.values()), 1)
            self.assertIn(reason, log.getvalue())

    def test_metadata_must_match_wire(self):
        settings = CaptureSettings.from_headers(HEADER)
        self.assertTrue(settings.identity["legacy"])
        self.assertEqual(settings.check_event(Event(1, gate())), [])
        for raw, message in ((b"", "Expected one"), (raw_section(3, 406, b""), "Empty"),
                             (raw_section(3, 406, SAMPLES[:-8]), "Clipped"),
                             (raw_section(3, 406, SAMPLES + bytes(8)), "longer"),
                             (raw_section(2, 406, SAMPLES), "channel"), (raw_section(3, 0, SAMPLES), "first tick")):
            with self.subTest(message=message):
                self.assertIn(message, " ".join(settings.check_event(Event(1, gate(raw=raw)))))
        off = CaptureSettings.from_headers([line.replace("Enabled: 1", "Enabled: 0") for line in HEADER])
        self.assertEqual(off.check_event(Event(1, gate(raw=b""))), [])
        self.assertIn("disabled", " ".join(off.check_event(Event(1, gate()))))

    def test_identity_is_explicit_and_consistent(self):
        tagged = CaptureSettings.from_headers(HEADER + TAG)
        self.assertFalse(tagged.identity["legacy"])
        self.assertEqual(tagged.identity["uem_data_format"], 1)
        self.assertEqual(tagged.identity["uem_build_id"], "29a60001")
        for invalid in (TAG[:1], TAG[:-1], TAG + TAG[:1], HEADER + HEADER[:1],
                        [s.replace("Format: 1", "Format: 9") for s in TAG],
                        [s.replace("29a60001", "00000000") for s in TAG],
                        [s.replace("00000007", "00000003") for s in TAG],
                        [s.replace("v29.6", "v28.2") for s in TAG],
                        [s.replace("29a60001", "z") for s in TAG]):
            with self.assertRaises(CaptureError):
                CaptureSettings.from_headers(invalid)
        for items in (TAG, HEADER):
            with self.assertRaises(CaptureError):
                CaptureSettings.from_headers(items, {"uem_build_id": "12345678"})
        with self.assertRaises(ValueError):
            Event(1, gate(), data_format=999)

    @unittest.skipUnless(find_spec("pandas"), "Notebook path requires pandas")
    def test_exact_path_and_no_argv_or_global_config_override(self):
        with TemporaryDirectory() as temp, patch.object(sys, "argv", ["prog", "--other-file"]):
            source = capture(Path(temp), HEADER + TAG)
            before = (config.desired_file_path, Path.cwd())
            result = build_hex_check(source)
            self.assertEqual((config.desired_file_path, Path.cwd()), before)
            self.assertEqual(result.warnings, [])
            self.assertEqual(list(result.raw_data_dataframe.transport), list(struct.unpack("<100h", SAMPLES)))
            self.assertEqual(list(result.peak_height_dataframe.sample_time_ns), [1649, 1687])
            self.assertEqual(result.events[0].data_format, 1)
            self.assertEqual(round(result.events[0].timestamp.timestamp() * 1e6), STAMP)

    @unittest.skipUnless(find_spec("ROOT"), "ROOT path requires PyROOT")
    def test_headerless_raw1_needs_a_period(self):
        with TemporaryDirectory() as temp:
            source = Path(temp) / "gate.dat"
            source.write_bytes(gate())
            args = parse_args(["--input", str(source), "--output-dir", temp])
            with self.assertRaisesRegex(ValueError, "raw_sample_period_ns"):
                export_hex_check_data(args)
            self.assertEqual(list(source.parent.iterdir()), [source])

    @unittest.skipUnless(find_spec("ROOT"), "ROOT path requires PyROOT")
    def test_root_round_trip(self):
        import ROOT
        with TemporaryDirectory() as temp:
            home = Path(temp)
            source = capture(home)
            args = parse_args(["--input", str(source), "--output-dir", temp, "--raw-sample-period-ns", "1",
                               "--verify-output"])
            path, counts = export_hex_check_data(args)
            self.assertEqual(counts["raw_sample"], 100)
            with ROOT.TFile.Open(str(path)) as root:
                metadata = json.loads(str(root.Get("metadata_json").GetString()))
                self.assertEqual(metadata["capture_summary"]["warnings"], [])
                self.assertEqual([(r.raw_first_tick, r.raw_groups, r.timestamp_epoch_us) for r in root.Get("events")],
                                 [(406, 25, STAMP)])
                self.assertEqual([(r.sample_time_ns, r.raw_transport) for r in root.Get("raw_samples")],
                                 [(1624 + i, value) for i, value in enumerate(struct.unpack("<100h", SAMPLES))])
                self.assertEqual([(r.peak_tick, r.peak_position, r.peak_height_transport)
                                  for r in root.Get("peak_heights")], [(412, 1, -5827), (421, 3, -6245)])
                self.assertEqual([(r.area_total, r.area_begin_to_max, r.area_max_peak_transport)
                                  for r in root.Get("peak_areas")], [(-595288, -333116, -6245)])
                self.assertEqual([(r.area_full_integral, r.area_partial_integral, r.n_subpeaks)
                                  for r in root.Get("peak_objects")], [(-595288, -333116, 2)])
                self.assertEqual([r.parent_peak_object_id for r in root.Get("peak_subpeaks")], [0, 0])
            with self.assertRaises(FileExistsError):
                export_hex_check_data(args)
            args.overwrite = True
            args.station_report = path
            with self.assertRaises(FileExistsError):
                export_hex_check_data(args)
            args.station_report = None
            self.assertEqual(export_hex_check_data(args), (path, counts))


if __name__ == "__main__":
    unittest.main()
