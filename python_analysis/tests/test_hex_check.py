import unittest

from python_analysis.event_utils import EVENT_END, EVENT_HEADER, SUBEVENT_END, SUBEVENT_START
from python_analysis.hex_check_classes import Event, _decode_raw_data_word
from python_analysis.hex_check_helpers import DoubleADCTuple, DoubleADCTupleWithCount, SingleADC, signed


class TestHexCheck(unittest.TestCase):
    def test_signed_12bit(self):
        self.assertEqual(signed(0x7FF, 12), 0x7FF)
        self.assertEqual(signed(0x800, 12), -0x800)

    def test_signed_16bit(self):
        self.assertEqual(signed(0x7FFF, 16), 0x7FFF)
        self.assertEqual(signed(0x8000, 16), -0x8000)

    def test_signed_32bit(self):
        self.assertEqual(signed(0x7FFFFFFF, 32), 0x7FFFFFFF)
        self.assertEqual(signed(0x80000000, 32), -0x80000000)

    def test_signed_invalid_width(self):
        with self.assertRaises(ValueError):
            signed(0b11111111111111111111111, 12)

    def test_process_s12(self):
        self.assertEqual(_decode_raw_data_word(bytes.fromhex("f4f3f2f1"), "s12"), DoubleADCTupleWithCount(-193, -225, 36))
        self.assertEqual(_decode_raw_data_word(bytes.fromhex("78563412"), "s12"), DoubleADCTupleWithCount(1383, 291, 72))

    def test_process_s16(self):
        self.assertEqual(_decode_raw_data_word(bytes.fromhex("f4f3f2f1"), "s16"), DoubleADCTuple(-3084, -3598))
        self.assertEqual(_decode_raw_data_word(bytes.fromhex("78563412"), "s16"), DoubleADCTuple(22136, 4660))

    def test_process_s32(self):
        self.assertEqual(_decode_raw_data_word(bytes.fromhex("f4f3f2f1"), "s32"), SingleADC(-235736076))
        self.assertEqual(_decode_raw_data_word(bytes.fromhex("78563412"), "s32"), SingleADC(305419896))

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
