"""Versioned two-word heights and six-word areas, including marker-shaped payloads."""

import io
import json
from contextlib import redirect_stdout
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from python_analysis.capture_file import CaptureError, CaptureSettings
from python_analysis.event_utils import (CaptureFraming, EVENT_END, FULL_EVENT_TRAILER,
                                         SUBEVENT_START, iter_event_bytes, split_logical_events_on_subevent_reset)
from python_analysis.export_hex_check_data import export_hex_check_data, parse_args
from python_analysis.hex_check import build_hex_check
from python_analysis.hex_check_classes import Event
from python_analysis.large_file_operations import split_dat_file_by_event
from python_analysis.profile_event_init import load_logical_events
from python_analysis.tests.test_capture_contract import HEADER, TAG, capture, gate
from python_analysis.tests.test_raw_window import raw_section, subevent, words

TAG2 = ["# UEM Firmware: v29.8", "# UEM Build ID: 29a80001", "# UEM Data Format: 2",
        "# UEM Capabilities: 0000001f", "# Bitfile SHA-256: " + "d" * 64]
TICKS = (0, 1, 0x0ffffffe, 0x0fffffff, 0x10000000, 0x10000001, 0x11110000, 0x1111ffff,
         299_999_999, 300_000_000, 300_000_001, 0x7fffffff, 0x80000000, 0xffffffff)


def records(ticks, version=2):
    """Synthetic wire records covering all lanes and signed sample extremes."""
    limit = 0xffffffff if version == 2 else 0x0fffffff
    heights, areas = bytearray(), bytearray()
    for t in ticks:
        for lane, sample in enumerate((-32768, -17, 0, 32767)):
            heights += words((4 + lane) << 28 | (t & 0x0fffffff), (t >> 28) << 16 | (sample & 0xffff))
            areas += words(0x11110000 | (sample & 0xffff), 0x80000000, 0x7fffffff,
                           t, max(0, t - 1), min(limit, t + 1))
    return bytes(heights), bytes(areas)


class PeakTiming(unittest.TestCase):
    def test_rollover_vectors(self):
        # Four GHDL serializer outputs with the coarse timer seeded near rollover.
        for lane in range(4):
            frame = gate(raw=b"", heights=words(0x40000000 | lane << 28, 0x0001ff60),
                         areas=words(0x1111ff60, 0xffffe120, 0xffffe120, 0x10000000, 0x0fffffff, 0x10000000))
            ch = Event(1, frame, data_format=2).sub_events[0].channels[3]
            height, = ch.peak_height_list
            area, = ch.peak_area_list
            self.assertEqual((height.tick, height.position, height.height_transport), (1 << 28, lane, -160))
            self.assertEqual(height.sample_time_ns, (1 << 30) + lane)
            self.assertEqual((area.time_trig_to_begin, area.time_trig_to_max, area.time_trig_to_end),
                             ((1 << 30) - 4, 1 << 30, 1 << 30))
            self.assertEqual((area.full_integral, area.partial_integral, area.status_code), (-7904, -7904, 0))

    def test_all_32_tick_bits_and_lane(self):
        for version, ticks in ((None, TICKS[:4]), (1, TICKS[:4]), (2, TICKS)):
            heights, areas = records(ticks, version)
            frame = gate(heights=heights, areas=areas)
            ch = Event(1, frame, data_format=version).sub_events[0].channels[3]
            self.assertEqual(len(ch.peak_height_list), 4 * len(ticks))
            self.assertEqual(len(ch.peak_area_list), 4 * len(ticks))
            for i, (h, a) in enumerate(zip(ch.peak_height_list, ch.peak_area_list)):
                t = ticks[i // 4]
                sample = (-32768, -17, 0, 32767)[i % 4]
                self.assertEqual((h.tick, h.position, h.height_transport, h.height), (t, i % 4, sample, sample >> 4))
                self.assertEqual((h.time_ns, h.sample_time_ns), (4*t, 4*t + i % 4))
                self.assertEqual((a.time_trig_to_max, a.time_trig_to_begin, a.time_trig_to_end),
                                 (4*t, 4*max(0, t-1), 4*min(0xffffffff if version == 2 else 0x0fffffff, t+1)))
                self.assertEqual((a.max_peak_transport, a.full_integral, a.partial_integral), (sample, -2**31, 2**31-1))

    def test_in_band_markers_do_not_end_or_split_an_acquisition(self):
        # Synthetic stress words. Some full uint32 values exceed practical gate settings.
        area_words = [
            (0xedededed, 0xfcfcfc00, 0xfcfcfcfc, 0xffffffff, 0x11110000),
            (0xdededede, 0xbbbbbbbb, 0xecececec, 0xedededed, 0xfcfcfc00),
            (0xffffff00, 0xf1f2f3f4, 0x11110000, 0x11110000, 0x11110001),
            (0xfdfdfdfd, 0xf1f2f3f4, 0x52415731, 0xfefefefe, 0xefefefef),
            (0xcccccccc, 0xcccccccc, 0xcececece, 0xdddddddd, 0xaaaaaaaa),
        ]
        areas = b"".join(words(0x1111ff60, *row) for row in area_words)
        raw = raw_section(3, 0, FULL_EVENT_TRAILER + SUBEVENT_START + bytes(4))
        frame = gate(raw=raw, areas=areas)[:-4] + subevent(1, 16) + EVENT_END
        framing = CaptureFraming()
        self.assertEqual(list(framing.acquisitions(frame * 2, 0)), [frame, frame])
        self.assertEqual(framing.warnings(), [])
        self.assertEqual(list(iter_event_bytes(frame * 2)), [frame, frame])
        self.assertEqual(split_logical_events_on_subevent_reset(frame), [frame])
        event = Event(1, frame, data_format=2)
        self.assertEqual([s.packet_serial for s in event.sub_events], [15, 16])
        records_out = event.sub_events[0].channels[3].peak_area_list
        self.assertEqual([(a.full_integral_raw, a.partial_integral_raw, a.time_trig_to_max // 4,
                           a.time_trig_to_begin // 4, a.time_trig_to_end // 4) for a in records_out], area_words)
        for version in (None, 1, 2):
            for full, partial, *_ in area_words:
                old = gate(raw=b"", areas=words(0x1111ff60, full, partial, 12, 11, 13))
                decoded = Event(1, old, data_format=version)
                a, = decoded.sub_events[0].channels[3].peak_area_list
                self.assertEqual((a.full_integral_raw, a.partial_integral_raw), (full, partial))
                self.assertEqual(decoded.total_raw_data_counts, [0, 0, 0, 0])

    def test_bad_length_cannot_consume_the_next_peak_block(self):
        good = gate(raw=b"")
        for offset in range(good.index(words(0x5000019c)), good.index(words(0xdededede)), 4):
            damaged = good[:offset] + good[offset+4:]
            self.assertEqual(list(iter_event_bytes(damaged + good)), [damaged, good])
            with self.assertRaisesRegex(ValueError, "framing"):
                Event(1, damaged, data_format=2)

    def test_split_preserves_format_and_two_same_second_events(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            heights, areas = records([0x1111ff60])
            first, second = gate(heights=heights, areas=areas), gate()
            source = capture(Path(tmp), HEADER + TAG2, first + second)
            out = Path(tmp) / "split"
            parts = split_dat_file_by_event(source, split_event=1, out_dir=out)
            self.assertEqual(len(set(parts)), 2)
            for part, frame in zip(parts, (first, second)):
                self.assertEqual(Path(part).parent, out)
                self.assertEqual(load_logical_events(part, 1), (2, [frame]))

    def test_reject_wrong_layout_or_reserved_bits(self):
        heights, areas = records([0x10000000])
        for version in (None, 1):
            with self.assertRaisesRegex(ValueError, "reserved peak height"):
                Event(1, gate(heights=heights, areas=b""), data_format=version)
            with self.assertRaisesRegex(ValueError, "reserved peak area"):
                Event(1, gate(heights=b"", areas=areas), data_format=version)
        for h, v in ((0x80000000, 0), (0x40000000, 0x00100000), (0x40000000, 0x8001ff60)):
            with self.assertRaises(ValueError):
                Event(1, gate(heights=words(h, v)), data_format=2)
        for bad in (gate(areas=areas[:-4]), gate(heights=heights[:-4]),
                    gate().replace(words(0xee03eeee), words(0xee02eeee))):
            with self.assertRaisesRegex(ValueError, "framing"):
                Event(1, bad, data_format=2)
        with self.assertRaises(CaptureError):
            CaptureSettings.from_headers([s.replace("Format: 2", "Format: 1") for s in TAG2])

    @unittest.skipUnless(find_spec("pandas") and find_spec("ROOT"), "Requires PyROOT and pandas")
    def test_full_file_paths_and_root_64bit_times(self):
        import ROOT
        for tag, version, ticks in ((TAG, 1, TICKS[:4]), (TAG2, 2, TICKS)):
            with self.subTest(version=version), TemporaryDirectory() as tmp:
                heights, areas = records(ticks, version)
                frame = gate(heights=heights, areas=areas)
                path = capture(Path(tmp), HEADER + tag, frame * 2)
                self.assertEqual(load_logical_events(str(path), 2), (version, [frame, frame]))
                notebook = build_hex_check(path)
                self.assertEqual(notebook.warnings, [])
                expected = [(t, lane, 4*t, 4*t + lane) for t in ticks for lane in range(4)] * 2
                self.assertEqual(list(notebook.peak_height_dataframe.sample_time_ns), [r[3] for r in expected])
                args = parse_args(["--input", str(path), "--output-dir", tmp,
                                   "--raw-sample-period-ns", "1", "--verify-output"])
                output, counts = export_hex_check_data(args)
                self.assertEqual(counts["raw_sample"], 200)
                with ROOT.TFile.Open(str(output)) as root:
                    metadata = json.loads(str(root.Get("metadata_json").GetString()))["capture_summary"]
                    self.assertEqual(metadata["firmware_identity"]["uem_data_format"], version)
                    self.assertEqual(metadata["warnings"], [])
                    for name in ("peak_heights", "peak_subpeaks"):
                        tree = root.Get(name)
                        self.assertEqual(tree.GetLeaf("peak_time_ns").GetTypeName(), "Long64_t")
                        self.assertEqual([(r.peak_tick, r.peak_position, r.peak_time_ns, r.peak_sample_time_ns)
                                          for r in tree], expected)
                    for name in ("peak_areas", "peak_objects"):
                        tree = root.Get(name)
                        self.assertEqual(tree.GetLeaf("area_time_trig_to_max_ns").GetTypeName(), "Long64_t")
                        self.assertEqual([(r.area_time_trig_to_max_ns, r.area_full_integral, r.area_partial_integral)
                                          for r in tree], [(r[2], -2**31, 2**31-1) for r in expected])


if __name__ == "__main__":
    unittest.main()
