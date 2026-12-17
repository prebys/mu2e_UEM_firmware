"""Regression tests for versioned raw readout and legacy peak-only framing."""

import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from python_analysis.dat_io import read_data_file
from python_analysis.event_utils import (EVENT_END, EVENT_HEADER, FULL_EVENT_TRAILER, SUBEVENT_START,
                                         TIMESTAMP_MARKER, iter_event_bytes, split_logical_events_on_subevent_reset)
from python_analysis.hex_check_classes import Event, RawWindow


def words(*data):
    return struct.pack(f"<{len(data)}I", *data)


def subevent(index, serial, raw=b""):
    """An unchanged peak block with one height and one six-word area on ADC 0."""
    peaks = [0xefefefef]
    for channel in (3, 2, 1, 0):
        peaks += [0xee00eeee | (channel << 16), 0xaaaaaaaa, 0xcccccccc]
        if channel == 0:
            peaks += [0x6000000b, 0x0000ff90]
        peaks += [0xcececece, 0xdddddddd]
        if channel == 0:
            peaks += [0x1111ff90, 0xfffffce0, 0xfffffc00, 11, 10, 12]
        peaks += [0xdededede, 0xbbbbbbbb, 0xecececec]
    peaks += [0xedededed, 0xfcfcfc00]
    return SUBEVENT_START + words(0xfccccc00, index, serial) + raw + words(*peaks)


def raw_section(channel, first_tick, payload):
    return words(0x52415731, (len(payload) // 8) << 16 | channel, first_tick) + payload + words(0xfefefefe)


def acquisition(*subevents):
    return EVENT_HEADER + b"".join(subevents) + EVENT_END


class RawWindowTest(unittest.TestCase):
    def test_payload_markers_cannot_hide_peak_records_or_end_the_event(self):
        payload = b"".join((struct.pack("<4h", -32768, -17, 0, 32767),
                            FULL_EVENT_TRAILER, b"\xef" * 4, SUBEVENT_START,
                            words(0xfdfdfdfd, 0xf1f2f3f4, 0xfafafafa, 0xfefefefe)))
        expected = struct.unpack(f"<{len(payload) // 2}h", payload)
        off = acquisition(subevent(0, 8), subevent(1, 8))
        off_first = Event(1, off).sub_events[0]
        self.assertIsNone(off_first.raw_window)
        self.assertEqual([c.raw_data_length for c in off_first.channels], [0, 0, 0, 0])
        self.assertEqual((off_first.channels[0].height_counts, off_first.channels[0].area_counts), (1, 1))

        for channel in range(4):
            with self.subTest(channel=channel):
                on = acquisition(subevent(0, 7, raw_section(channel, 37, payload)), subevent(1, 7))
                prefix = TIMESTAMP_MARKER + (1_700_000_000_000_000).to_bytes(8, "big")
                self.assertEqual(list(iter_event_bytes(prefix + on + off)), [prefix + on, off])
                self.assertEqual(split_logical_events_on_subevent_reset(prefix + on), [prefix + on])
                parsed = Event(1, prefix + on)
                first, second = parsed.sub_events
                self.assertEqual(parsed.event_number, 7)
                self.assertEqual(second.sub_event_number, 1)
                self.assertEqual(first.raw_window, RawWindow(channel, 37, expected))
                self.assertIsNone(second.raw_window)
                self.assertEqual(first.channels[channel].channel_number, channel + 1)
                self.assertEqual([sample.value for sample in first.channels[channel].raw_data_list],
                                 [sample >> 4 for sample in expected])
                self.assertEqual([c.raw_data_length for c in first.channels],
                                 [len(expected) if i == channel else 0 for i in range(4)])
                self.assertEqual((first.channels[0].height_counts, first.channels[0].area_counts), (1, 1))
                self.assertEqual(first.channels[0].peak_height_list[0].height,
                                 off_first.channels[0].peak_height_list[0].height)
                self.assertEqual(first.channels[0].peak_area_list[0].time_trig_to_max,
                                 off_first.channels[0].peak_area_list[0].time_trig_to_max)

    def test_boundaries_and_legacy_raw_capture(self):
        for count in (0, 512):
            payload = struct.pack("<4h", -1, 1, -17, 17) * count
            packet = acquisition(subevent(0, 7, raw_section(0, 65535, payload)))
            self.assertEqual(Event(1, packet).sub_events[0].raw_window,
                             RawWindow(0, 65535, (-1, 1, -17, 17) * count))
            self.assertEqual(list(iter_event_bytes(packet)), [packet])

        legacy = words(0xfdfdfdfd, 0xf1f2f3f4, 7, 0xfa03fafa, 0, 0, 0, 0, 0, 0, 0xffb10021,
                       0xfbfbfbfb, 0xfefefefe)
        legacy_subevent = Event(1, acquisition(subevent(0, 7, legacy))).sub_events[0]
        self.assertIsNone(legacy_subevent.raw_window)
        self.assertEqual([sample.value for sample in legacy_subevent.channels[3].raw_data_list], [2, -5])

    def test_rejects_malformed_raw_headers_and_trailers(self):
        for bad in (raw_section(4, 0, bytes(8)), raw_section(0, 0, bytes(513 * 8)),
                    raw_section(0, 0, bytes(8))[:-4] + bytes(4)):
            with self.subTest(header=bad[:12].hex()):
                with self.assertRaisesRegex(ValueError, "RAW1"):
                    Event(1, acquisition(subevent(0, 7, bad)))

    def test_truncated_file_does_not_trim_to_an_in_band_event_header(self):
        payload = EVENT_HEADER + SUBEVENT_START + bytes(4)
        good = acquisition(subevent(0, 7, raw_section(3, 0, payload)))
        truncated = good[:-1]
        with TemporaryDirectory() as scratch:
            home = Path(scratch)
            capture = home / "socketudp/data/capture.dat"
            capture.parent.mkdir(parents=True)
            analysis = home / "python_analysis"
            analysis.mkdir()
            capture.write_bytes(b"# some metadata\n" + good + truncated)
            data, _, headers = read_data_file(analysis, capture.name)
            self.assertEqual(data, good)
            self.assertEqual(headers, ["# some metadata"])


if __name__ == "__main__":
    unittest.main()
