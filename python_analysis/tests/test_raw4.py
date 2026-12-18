"""Synthetic v29.11 capture fixtures. No station, files or hardware are required."""

import io
import json
import struct
import unittest
from contextlib import redirect_stdout
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from python_analysis.capture_file import CaptureError, CaptureSettings
from python_analysis.dat_io import read_data_file
from python_analysis.event_utils import (
    EVENT_HEADER,
    FULL_EVENT_TRAILER,
    SUBEVENT_START,
    TIMESTAMP_MARKER,
    CaptureFraming,
    iter_event_bytes,
    iter_subevent_matches,
    split_logical_events_on_subevent_reset,
)
from python_analysis.export_hex_check_data import export_hex_check_data, parse_args
from python_analysis.firmware_identity import Firmware
from python_analysis.hex_check import build_hex_check
from python_analysis.hex_check_classes import Event, RawWindow
from python_analysis.hex_check_config import config
from python_analysis.large_file_operations import (
    split_dat_file_by_datetime,
    split_dat_file_by_event,
)
from python_analysis.profile_event_init import load_logical_events
from python_analysis.tests.test_capture_contract import STAMP, capture, gate
from python_analysis.tests.test_raw_window import (
    acquisition,
    raw_section,
    subevent,
    words,
)

TAG = ["# UEM Firmware: v29.11", "# UEM Build ID: 29b00001", "# UEM Data Format: 2",
       "# UEM Capabilities: 000000ff", "# Bitfile SHA-256: " + "c" * 64]
MASK = "# Raw ADC Channel Mask: 15"
MONITOR = ("Purdue debug monitor 1.05 - AMC502+XAUI+FMC228(1) version.\r\n"
           "UEM identity 55454d31 firmware 001d000b build 29b00001 format 00000002 capabilities 000000ff\r\n")


def headers(groups=2, tick=17, count=1, delay=25_000):
    return TAG + [f"# Number of subevents: {count}", "# Raw ADC Enabled: 1", "# Raw ADC Channel: 0", MASK,
                  f"# Raw ADC First Tick: {tick}", f"# Raw ADC Groups: {groups}", f"# Raw Data Length: {groups - 1}",
                  f"# Peakfinding Length: {delay}", "# Peak height event count: 50", "# Peak area event count: 150"]


def samples(groups=2):
    # Every channel, tick, lane and low transport nibble contributes to the expected sequence.
    return [tuple(((adc * 16384 + i * 29) & 0xffff) - 32768 for i in range(4 * groups)) for adc in range(4)]


def section(groups=2, tick=17):
    blocks = [struct.pack(f"<{4 * groups}h", *channel) for channel in samples(groups)]
    return words(0x52415734, groups << 16 | 15, tick) + b"".join(blocks) + words(0xfefefefe)


def frame(serial=8, raw=None):
    return acquisition(subevent(0, serial, section() if raw is None else raw))


def decoded(data, fields=None, **kwargs):
    settings = CaptureSettings.from_headers(headers() if fields is None else fields)
    return list(settings.decoded_events(data, 0, CaptureFraming(), **kwargs))


class Raw4Test(unittest.TestCase):
    def test_replay_capture_uses_the_reported_v29_14_identity(self):
        for build in ("6b2472e0", "6b24379d", "6b24779d"):
            with self.subTest(build=build):
                fields = [line.replace("v29.11", "v29.14").replace("29b00001", build)
                          .replace("000000ff", "000003ff") for line in headers()]
                _, event, warnings = decoded(frame(), fields)[0]
                self.assertEqual(warnings, [])
                self.assertEqual(len(event.sub_events[0].raw_windows), 4)
                with self.assertRaises(CaptureError):
                    decoded(frame(), [line.replace("000003ff", "000000ff") for line in fields])

    def test_firmware_and_required_metadata(self):
        identity = Firmware.from_monitor(MONITOR)
        self.assertEqual((identity.version, identity.monitor, identity.data_format, identity.capabilities),
                         ("v29.11", "1.05", 2, "000000ff"))
        for bad in ("1.05", "001d000b", "29b00001", "00000002", "000000ff"):
            with self.subTest(field=bad), self.assertRaises(ValueError):
                Firmware.from_monitor(MONITOR.replace(bad, "1.04" if bad == "1.05" else "00000000"))

        good = headers()
        settings = CaptureSettings.from_headers(good, identity.run_fields())
        self.assertEqual(settings.raw["Raw ADC Channel Mask"], 15)
        for missing in TAG + good[6:12]:
            with self.subTest(missing=missing), self.assertRaises((CaptureError, ValueError)):
                decoded(frame(), [line for line in good if line != missing])
        for old, new in (("v29.11", "v29.10"), ("000000ff", "0000007f"), ("Format: 2", "Format: 1"),
                         ("Mask: 15", "Mask: 7"), ("Enabled: 1", "Enabled: 0"), ("Channel: 0", "Channel: 1"),
                         ("Data Length: 1", "Data Length: 2"), ("Tick: 17", "Tick: 65536"),
                         ("Groups: 2", "Groups: 0"), ("count: 50", "count: 51"), ("count: 150", "count: 151")):
            with self.subTest(old=old), self.assertRaises(CaptureError):
                CaptureSettings.from_headers([line.replace(old, new) for line in good])
        old = [line.replace("v29.11", "v29.10").replace("000000ff", "0000007f") for line in good]
        for bad in (old, good[len(TAG):], good + [MASK], headers(129), good + ["# Raw Data Length: 1"],
                    [line.replace("count: 150", "count: 192") for line in headers(128)]):
            with self.assertRaises(CaptureError):
                CaptureSettings.from_headers(bad)
        for raw in ({}, {**settings.raw, "Raw ADC Channel Mask": 3}, {**settings.raw, "Raw Data Length": 99},
                    {k: v for k, v in settings.raw.items() if k != "Raw ADC Channel Mask"}):
            with self.assertRaises(CaptureError):
                CaptureSettings.from_headers(good, {"raw_adc": raw})
        with self.assertRaises(CaptureError):
            CaptureSettings.from_headers(good, {"uem_monitor": "1.04"})
        # Version 29.11 also accepts RAW1 on ADC 0. No mask can be inferred from selector zero.
        raw1 = raw_section(0, 17, bytes(16))
        fields = [line for line in good if line != MASK]
        _, single, warnings = decoded(frame(raw=raw1), fields)[0]
        self.assertEqual(warnings, [])
        self.assertEqual(single.sub_events[0].raw_windows, (single.sub_events[0].raw_window,))
        with self.assertRaises(CaptureError):
            CaptureSettings.from_headers(fields, {"raw_adc": settings.raw})
        for mode in (None, 1):
            with self.assertRaisesRegex(ValueError, "RAW4"):
                Event(1, frame(), data_format=mode)

    def test_channel_order_signed_lanes_and_packet_rollover(self):
        for groups, tick in ((1, 65535), (128, 0)):
            with self.subTest(groups=groups):
                first = acquisition(subevent(0, 0xfffffffe, section(groups, tick)), subevent(1, 0xffffffff))
                second = acquisition(subevent(0, 0, section(groups, tick)), subevent(1, 1))
                result = decoded(first + second, headers(groups, tick, 2, delay=100_000))
                self.assertEqual([f for f, _, _ in result], [first, second])
                for _, event, warnings in result:
                    self.assertEqual(warnings, [])
                    self.assertEqual(event.total_raw_data_counts, [4 * groups] * 4)
                    self.assertEqual(event.total_peak_height_counts, [2, 0, 0, 0])
                    self.assertEqual(event.total_peak_area_counts, [2, 0, 0, 0])
                    sub, later = event.sub_events
                    self.assertIsNone(sub.raw_window)
                    self.assertEqual(later.raw_windows, ())
                    self.assertEqual(len(sub.raw_windows), 4)
                    for adc, expected in enumerate(samples(groups)):
                        self.assertEqual(sub.raw_windows[adc], RawWindow(adc, tick, expected))
                        ch = sub.channels[adc]
                        self.assertIs(ch.raw_window, sub.raw_windows[adc])
                        self.assertEqual(ch.channel_number, adc + 1)
                        self.assertEqual([s.value for s in ch.raw_data_list], [v >> 4 for v in expected])
        with patch.object(config, "integer_mode", "s16"):
            sub = decoded(frame())[0][1].sub_events[0]
            self.assertEqual([tuple(s.value for s in ch.raw_data_list) for ch in sub.channels], samples())
        with patch.object(config, "integer_mode", "s32"), self.assertRaisesRegex(ValueError, "RAW4"):
            decoded(frame())

    def test_raw1_retains_packed_word_mode_and_512_group_limit(self):
        payload = words(0xffff8000, 0x7fffffff) * 512
        with patch.object(config, "integer_mode", "s32"):
            sub = Event(1, frame(raw=raw_section(3, 17, payload)), data_format=2).sub_events[0]
            self.assertEqual(sub.raw_windows, (sub.raw_window,))
            self.assertEqual(sub.raw_window.transport_samples, struct.unpack("<2048h", payload))
            self.assertEqual([sample.value for sample in sub.channels[3].raw_data_list], [-32768, 0x7fffffff] * 512)

    def test_peak_word_budget_and_per_channel_quotas(self):
        # At 128 groups per ADC, 60 height words and 180 area words use exactly 1976 quota words.
        fields = [line.replace("count: 50", "count: 60").replace("count: 150", "count: 180")
                  for line in headers(128)]
        self.assertEqual(CaptureSettings.from_headers(fields).peak_words, (60, 180))
        with self.assertRaisesRegex(CaptureError, "budget"):
            CaptureSettings.from_headers([line.replace("count: 60", "count: 62") for line in fields])
        with self.assertRaisesRegex(ValueError, "quotas"):
            decoded(gate(raw=section(128), heights=words(0x40000000, 0xffff) * 31, areas=b""), fields)

    def test_empty_and_clipped_gates_keep_four_windows(self):
        for delay, tick, actual, warning in ((0, 0, 0, "Empty"), (4, 6, 0, "Empty"), (4, 5, 1, "Clipped")):
            data = gate(raw=section(actual, tick), heights=b"", areas=b"")
            _, event, warnings = decoded(data, headers(2, tick, delay=delay))[0]
            self.assertEqual(warnings, [f"{warning} RAW4 window"])
            self.assertEqual(event.empty_event, actual == 0)
            self.assertEqual(event.sub_events[0].raw_windows,
                             tuple(RawWindow(adc, tick, values) for adc, values in enumerate(samples(actual))))
            self.assertIsNone(event.sub_events[0].raw_window)
        for raw in (section(3), section(1), section(2, 18), b"", raw_section(0, 17, bytes(16))):
            with self.assertRaises(ValueError):
                decoded(frame(raw=raw))

    def test_embedded_frames_and_markers_across_channel_boundaries(self):
        raw = bytearray(section(128))
        markers = FULL_EVENT_TRAILER + EVENT_HEADER + SUBEVENT_START + words(0x52415734, 0x52415731,
                                                                         0xfefefefe, 0xefefefef)
        raw[12:12 + len(markers)] = markers
        for boundary in (1024, 2048, 3072):
            collision = TIMESTAMP_MARKER + STAMP.to_bytes(8, "big") + frame()
            raw[boundary:boundary + len(collision)] = collision
        first = gate(raw=bytes(raw), areas=words(0x11118000, 0x52415734, 0xedededed, 0xfcfcfc00, 0xfcfcfcfc, 0))
        second = frame(16, bytes(raw))
        self.assertEqual(list(iter_event_bytes(first + second)), [first, second])
        self.assertEqual(len(list(iter_subevent_matches(first))), 1)
        self.assertEqual(split_logical_events_on_subevent_reset(first), [first])
        for _, event, warnings in decoded(first + second, headers(128)):
            self.assertEqual(warnings, [])
            self.assertEqual(b"".join(struct.pack("<512h", *w.transport_samples)
                                      for w in event.sub_events[0].raw_windows), raw[12:-4])
        # Losing the outer frame must not promote the complete frames inside each ADC block.
        stripped = second[4:-4]
        self.assertEqual(list(CaptureFraming().acquisitions(stripped, 0)), [])
        with self.assertRaises(ValueError):
            list(iter_event_bytes(stripped))

    def test_reject_forged_lengths_and_misplaced_sections(self):
        raw = section()
        for malformed in (section(129), section(tick=65536), raw[:4] + words(0x20007) + raw[8:],
                          raw[:4] + words(0x2800f) + raw[8:], raw[:4] + words(0x1000f) + raw[8:],
                          raw[:-8] + raw[-4:], raw[:-4] + bytes(4), raw + bytes(4), raw + raw):
            with self.subTest(marker=malformed[:12].hex()), self.assertRaises(ValueError):
                Event(1, frame(raw=malformed), data_format=2)
        first = subevent(0, 8, raw)
        second = subevent(1, 9)
        for data in (acquisition(subevent(1, 8, raw)), acquisition(subevent(0, 7), subevent(1, 8, raw)),
                     acquisition(first, subevent(1, 9, raw)), acquisition(first, subevent(2, 9)),
                     acquisition(first, subevent(1, 10)), acquisition(first, first),
                     acquisition(first, bytes(4), second), acquisition(first, second) + bytes(4),
                     frame().replace(words(0xee03eeee), words(0xee02eeee)), frame()[:-4], first):
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                Event(1, data, data_format=2)
        with self.assertRaises(ValueError):
            decoded(frame(), headers(count=2))

    def test_no_recovery_or_silent_selection_of_a_valid_prefix(self):
        first, second = frame(), frame(9)
        for length in range(len(first)):
            with self.subTest(length=length), self.assertRaises(ValueError):
                decoded(first[:length])
        for broken in (first[4:-4], first[:-4] + second, first[:-4] + second[4:],
                       first + second[:-1], first + first, first + frame(10), first + bytes(4) + second,
                       first + frame(9, section(tick=18)), b"garbage" + first, first + b"x",
                       first + frame(9, raw=b""), first.replace(words(0xfccccc00), words(0xfccccc01)),
                       first.replace(b"4WAR", b"bad!") + second):
            with self.subTest(length=len(broken)), self.assertRaises(ValueError):
                decoded(broken, stop=2)
        stats = CaptureFraming()
        self.assertEqual(list(stats.acquisitions(first[4:-4], 0)), [])
        self.assertEqual((stats.frames, stats.recovered, stats.splits), (0, 0, 0))
        self.assertTrue(stats.warnings())

    def test_binary_splits_are_lossless_and_reject_truncation(self):
        start = TIMESTAMP_MARKER + STAMP.to_bytes(8, "big")
        end = TIMESTAMP_MARKER + (STAMP + 1_000_000).to_bytes(8, "big")
        for raw, fields in ((section(), headers()), (section(0, 0), headers(tick=0, delay=0))):
            with TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
                home = Path(temp)
                first = gate(raw=raw, heights=b"", areas=b"")
                second = first.replace(start, end).replace(words(15), words(16), 1)
                path = home / "gate.dat"
                prefix = ("\r\n".join(fields) + "   \r\n").encode()
                path.write_bytes(prefix + first + second)
                self.assertEqual(load_logical_events(path, 1), (2, [first]))
                when = Event(2, second, data_format=2).timestamp
                for parts in (split_dat_file_by_event(path, 1, out_dir=home / "by_number"),
                              split_dat_file_by_datetime(path, when, out_dir=home / "by_date")):
                    for part, original in zip(parts, (first, second), strict=True):
                        payload, _, saved = read_data_file(home, part)
                        self.assertEqual((saved, payload), (fields, original))
                        self.assertEqual(Path(part).read_bytes(), prefix + original)
                path = capture(home, fields, first + second + frame(17, raw)[:-1])
                self.assertEqual(read_data_file(home, path)[0], first + second + frame(17, raw)[:-1])
                with self.assertRaises(ValueError):
                    load_logical_events(path, 1)
                with self.assertRaises(ValueError):
                    split_dat_file_by_event(path, 1, out_dir=home / "bad")
                self.assertFalse((home / "bad").exists())

    @unittest.skipUnless(find_spec("pandas"), "Notebook path requires pandas")
    def test_notebook_all_channels_and_managed_readback(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            (home / "data").mkdir()
            path = capture(home / "data", headers(), frame())
            settings = CaptureSettings.from_headers(headers())
            record = dict(output_path=str(path), mode="live", phase="closed", raw_adc=settings.raw,
                          **Firmware.from_monitor(MONITOR).run_fields())
            manifest = home / "run.json"
            manifest.write_text(json.dumps(record))
            result = build_hex_check(path)
            self.assertEqual(result.warnings, [])
            rows = result.raw_data_dataframe
            self.assertEqual(list(zip(rows.channel_number, rows.sample_index, rows.first_tick, rows.transport,
                                      rows.raw_lane, rows.sample_time_ns, strict=True)),
                             [(adc + 1, i, 17, value, i % 4, 68 + i)
                              for adc, values in enumerate(samples()) for i, value in enumerate(values)])
            del record["raw_adc"]["Raw ADC Channel Mask"]
            manifest.write_text(json.dumps(record))
            with self.assertRaises(CaptureError):
                build_hex_check(path)
            with self.assertRaises(CaptureError):
                load_logical_events(path, 1)

    @unittest.skipUnless(find_spec("ROOT"), "ROOT path requires PyROOT")
    def test_root_raw4_reopen_all_lanes_and_empty_descriptor(self):
        import ROOT
        for groups in (128, 0):
            with self.subTest(groups=groups), TemporaryDirectory() as temp:
                home = Path(temp)
                fields = headers(128, tick=0 if not groups else 17, delay=25_000 if groups else 0)
                tick = 17 if groups else 0
                data = gate(raw=section(groups, tick), heights=words(0x70000001, 0x0001ffff) if groups else b"",
                            areas=b"")
                path = capture(home, fields, data)
                args = parse_args(["--input", str(path), "--output-dir", temp, "--verify-output",
                                   "--raw-sample-period-ns", "0.5"])
                output, counts = export_hex_check_data(args)
                self.assertEqual(counts["raw_sample"], groups * 16)
                with ROOT.TFile.Open(str(output)) as root:
                    metadata = json.loads(str(root.Get("metadata_json").GetString()))
                    self.assertEqual(metadata["schema_version"], 4)
                    summary = metadata["capture_summary"]
                    self.assertEqual(summary["firmware_identity"]["uem_firmware"], "v29.11")
                    self.assertEqual(summary["warnings"], [] if groups else ["Empty RAW4 window"])
                    self.assertEqual([(row.raw_adc_channel, row.raw_adc_channel_mask, row.raw_groups,
                                       row.raw_first_tick, row.timestamp_epoch_us,
                                       [getattr(row, f"total_raw_ch{n}") for n in range(1, 5)])
                                      for row in root.Get("events")], [(0, 15, groups, tick, STAMP, [4 * groups] * 4)])
                    self.assertEqual([(row.channel_number, row.packet_serial, row.sample_index, row.raw_lane,
                                       row.raw_first_tick, row.sample_time_ns, row.raw_transport, row.raw_value)
                                      for row in root.Get("raw_samples")],
                                     [(adc + 1, 15, i, i % 4, tick, (tick * 4 + i) * 0.5, value, value >> 4)
                                      for adc, values in enumerate(samples(groups)) for i, value in enumerate(values)])
                    self.assertEqual([(r.channel_number, r.peak_tick, r.peak_height_transport)
                                      for r in root.Get("peak_heights")], [(4, 0x10000001, -1)] if groups else [])

    @unittest.skipUnless(find_spec("ROOT"), "ROOT path requires PyROOT")
    def test_failed_root_export_never_publishes_partial_output(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            path = home / "gate.dat"
            args = parse_args(["--input", str(path), "--output-dir", temp, "--event-stop", "2",
                               "--raw-sample-period-ns", "1", "--station-report", str(home / "summary.json")])
            for fields, data in ((headers(), frame() + frame(9)[:-1]), (headers(), frame()[4:-4]),
                                 ([line for line in headers() if line != MASK], frame()),
                                 (headers(), frame() + frame(9, section(tick=18)))):
                capture(home, fields, data)
                with self.assertRaises(ValueError):
                    export_hex_check_data(args)
                self.assertEqual(list(home.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
