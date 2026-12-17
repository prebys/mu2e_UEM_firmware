"""Use the current decoder API with literal words and no acquisition directory."""

import unittest

from python_analysis.event_utils import EVENT_END, EVENT_HEADER, SUBEVENT_END, SUBEVENT_START
from python_analysis.hex_check_classes import Event, _decode_raw_data_word
from python_analysis.hex_check_helpers import DoubleADCTuple, DoubleADCTupleWithCount, SingleADC, signed
from python_analysis.tests.test_raw_window import acquisition, subevent


class TestHexCheck(unittest.TestCase):
    def test_signed_boundaries(self):
        for width in (12, 16, 32):
            with self.subTest(width=width):
                sign = 1 << (width - 1)
                self.assertEqual(signed(sign - 1, width), sign - 1)
                self.assertEqual(signed(sign, width), -sign)
                self.assertEqual(signed(2 * sign - 1, width), -1)
                with self.assertRaises(ValueError):
                    signed(2 * sign, width)

    def test_raw_modes(self):
        for word, s12, s16, s32 in (
                ("f4f3f2f1", DoubleADCTupleWithCount(-193, -225, 36), DoubleADCTuple(-3084, -3598), SingleADC(-235736076)),
                ("78563412", DoubleADCTupleWithCount(1383, 291, 72), DoubleADCTuple(22136, 4660), SingleADC(305419896))):
            for mode, expected in (("s12", s12), ("s16", s16), ("s32", s32)):
                with self.subTest(word=word, mode=mode):
                    self.assertEqual(_decode_raw_data_word(word, mode), expected)
                    self.assertEqual(_decode_raw_data_word(bytes.fromhex(word), mode), expected)

    def test_unsigned_packet_serial(self):
        for serial in (1, 4095, 0xffffffff):
            frame = acquisition(subevent(0, serial), subevent(1, (serial + 1) & 0xffffffff))
            event = Event(1, frame)
            self.assertEqual(event.event_number, serial)
            self.assertEqual(event.sub_events[1].packet_serial, (serial + 1) & 0xffffffff)

    def test_event_data(self):
        empty_channels = b"".join(bytes((0xee, 0xee, index, 0xee)) + bytes.fromhex("bbbbbbbb ecececec")
                                  for index in (3, 2, 1, 0))
        for word, number in (("01000000", 1), ("ff0f0000", 4095), ("ffffffff", 4294967295)):
            with self.subTest(word=word):
                frame = (EVENT_HEADER + SUBEVENT_START + bytes(8) + bytes.fromhex(word) + bytes.fromhex("efefefef")
                         + empty_channels + SUBEVENT_END + EVENT_END)
                self.assertEqual(Event(1, frame).event_number, number)


if __name__ == "__main__":
    unittest.main()
