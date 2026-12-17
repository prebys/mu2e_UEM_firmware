#!/usr/bin python3
import logging
import struct
from collections import Counter
from contextlib import contextmanager
from threading import get_ident
from dataclasses import dataclass
from enum import Enum, auto
from typing import Optional, Union

from python_analysis.hex_check_config import config
from python_analysis.hex_check_helpers import (endian_conversion, signed, chunk,
                                               ParentHasEventNumber, ParentHasSubEventNumber,
                                               DoubleADCTupleWithCount, DoubleADCTuple, SingleADC,
                                               PeakHeaderTuple, PeakHeightTuple, convert_voltage)
from python_analysis.event_utils import parse_timestamp_and_strip

if __name__ == "__main__":
    raise ImportError("This module is not meant to be run directly. Please use it as a library.")


DECODE_PEAK_AREA_LOGGER = logging.getLogger("_decode_peak_area")
PARSE_PEAK_AREA_LOGGER = logging.getLogger("_parse_peak_area_channel")
EVENT_LOGGER = logging.getLogger("Event")
SUBEVENT_LOGGER = logging.getLogger("SubEvent")
CHANNELDATA_LOGGER = logging.getLogger("ChannelData")

DECODE_PEAK_AREA_LOGGER.setLevel(logging.INFO)
PARSE_PEAK_AREA_LOGGER.setLevel(logging.INFO)
EVENT_LOGGER.setLevel(logging.INFO)
SUBEVENT_LOGGER.setLevel(logging.INFO)
CHANNELDATA_LOGGER.setLevel(logging.INFO)


@contextmanager
def record_decoder_warnings(log=None):
    """Count warnings from the UEM decoder on this thread and optionally copy them to a run log."""
    counts = Counter()
    owner = get_ident()
    loggers = (DECODE_PEAK_AREA_LOGGER, PARSE_PEAK_AREA_LOGGER, EVENT_LOGGER, SUBEVENT_LOGGER, CHANNELDATA_LOGGER)
    handler = logging.StreamHandler(log)
    handler.setLevel(logging.WARNING)

    def record_warning(record):
        if record.thread != owner:
            return False
        counts[record.name] += 1
        return log is not None

    handler.addFilter(record_warning)
    try:
        for logger in loggers:
            logger.addHandler(handler)
        yield counts
    finally:
        for logger in loggers:
            logger.removeHandler(handler)


class AbortPeak(Exception):
    """Abort parsing of one malformed peak record without failing the parent event."""


SUB_EVENT_START = b"\x00\xff\xff\xff\xf4\xf3\xf2\xf1"
SUB_EVENT_END = b"\xed\xed\xed\xed\x00\xfc\xfc\xfc"
RAW_SECTION_START = b"\xfd\xfd\xfd\xfd\xf4\xf3\xf2\xf1"
RAW_SECTION_END = b"\xfe\xfe\xfe\xfe"
RAW_CHANNEL_START = b"\xfa\xfa"
RAW_CHANNEL_END = b"\xfb\xfb\xfb\xfb"
PEAK_SECTION_START = b"\xef\xef\xef\xef"
PEAK_SECTION_END = b"\xed\xed\xed\xed"
PEAK_CHANNEL_START = b"\xee\xee"
PEAK_CHANNEL_END = b"\xbb\xbb\xbb\xbb\xec\xec\xec\xec"
PEAK_HEIGHT_START = b"\xaa\xaa\xcc\xcc\xcc\xcc"
PEAK_HEIGHT_END = b"\xce\xce\xce\xce\xdd\xdd"
PEAK_AREA_START = b"\xce\xce\xdd\xdd\xdd\xdd"
PEAK_AREA_END = b"\xde\xde\xde\xde\xbb\xbb"
EVENT_NUMBER_OFFSET = slice(20, 24)
SUB_EVENT_NUMBER_OFFSET = slice(12, 16)


class PeakAreaWord(Enum):
    DATA_1 = auto()
    DATA_2 = auto()
    DATA_3 = auto()
    DATA_4 = auto()
    DATA_5 = auto()
    DATA_6 = auto()


def _unpack_u32_le(word_bytes: bytes) -> int:
    """Decode one 4-byte little-endian unsigned word.

    `struct.unpack("<I", ...)` means:
    - `<` = little-endian byte order
    - `I` = 4-byte unsigned integer
    """
    return struct.unpack("<I", word_bytes)[0]


def _extract_delimited_blocks(section: bytes,
                              block_start: bytes,
                              block_end: bytes,
                              max_blocks: int = 4) -> list[str]:
    """Extract up to `max_blocks` blocks delimited by fixed start/end markers."""
    out: list[bytes] = []
    cursor = 0
    end_len = len(block_end)
    while len(out) < max_blocks:
        start_idx = section.find(block_start, cursor)
        if start_idx == -1:
            break
        end_idx = section.find(block_end, start_idx)
        if end_idx == -1:
            break
        out.append(section[start_idx:end_idx + end_len])
        cursor = end_idx + end_len
    return out


def _extract_raw_data_channels(data_str: bytes) -> list[bytes]:
    """Extract raw-data channel blocks from one subevent with a single marker walk."""
    raw_start = data_str.find(RAW_SECTION_START)
    if raw_start == -1:
        return [""] * 4

    raw_payload_start = raw_start + len(RAW_SECTION_START) + 4  # skip repeated event number word
    raw_end = data_str.find(RAW_SECTION_END, raw_payload_start)
    if raw_end == -1:
        return [""] * 4

    channels = _extract_delimited_blocks(
        data_str[raw_payload_start:raw_end],
        block_start=RAW_CHANNEL_START,
        block_end=RAW_CHANNEL_END,
        max_blocks=4,
    )
    return channels + [""] * (4 - len(channels))


def _extract_peak_channels(data_str: bytes) -> list[bytes]:
    """Extract peak-data channel blocks from one subevent with a single marker walk."""
    peak_start = data_str.find(PEAK_SECTION_START)
    if peak_start == -1:
        return [""] * 4

    peak_payload_start = peak_start + len(PEAK_SECTION_START)
    peak_end = data_str.find(PEAK_SECTION_END, peak_payload_start)
    if peak_end == -1:
        return [""] * 4

    channels = _extract_delimited_blocks(
        data_str[peak_payload_start:peak_end],
        block_start=PEAK_CHANNEL_START,
        block_end=PEAK_CHANNEL_END,
        max_blocks=4,
    )
    return channels + [""] * (4 - len(channels))


def _extract_payload_between_markers(block: bytes, start_marker: bytes, end_marker: bytes) -> bytes:
    """Return substring between fixed markers, or an empty string if markers are missing."""
    start_idx = block.find(start_marker)
    if start_idx == -1:
        return ""
    payload_start = start_idx + len(start_marker)
    end_idx = block.find(end_marker, payload_start)
    if end_idx == -1:
        return ""
    return block[payload_start:end_idx]


def _decode_raw_data_word(hex_in: Union[str, bytes] = b"", mode: str = 's12') -> Union[
    DoubleADCTupleWithCount, DoubleADCTuple, SingleADC]:
    # FOR HELP UNDERSTANDING ABOUT SIGNED VS UNSIGNED INTEGERS IN PYTHON:
    # See /documentation_texts/signed_vs_unsigned_tests.ipynb
    # Short summary:
    # - Python does not distinguish between signed and unsigned integers.
    # - In memory, all numbers are stored as binary, and the sign is determined by the leftmost bit.
    # - Example: 13 = 0b1101, -13 = 0b1011 (two's complement)
    # - But, looking past the fourth bit, 13 = 0b0_1101, -13 = 0b1_1011 (sign bit is 1)
    # - Below, it does not matter whether you use 'I' or 'i' in the struct.unpack() function.
    # - They will produce the same binary in memory, only the interpretation of that binary number will differ
    # - In the last step is where we choose to interpret it as a signed integer.

    # Input: Hexadecimal string
    # Step 1: Convert hex string to bytes
    # Step 2: Reconstruct the 32-bit word in little-endian order
    word: int = endian_conversion(hex_in)

    # MODES:
    # s12: 12-bit signed integer (normal ADC operation, split 32-bits into two 16-bit values, take top 12-bits)
    # s16: 16-bit signed integer (split 32-bits into two 16-bit values, take all 16-bits)
    # s32: 32-bit signed integer (take all 32-bits as one data point)
    if mode not in ["s12", "s16", "s32"]:
        raise ValueError("Invalid mode. Please choose 's12', 's16', or 's32'.")

    if mode == 's12':
        # start with word =0xf1f2f3f4, LSB is f4, MSB is f1
        # LSB is the oldest, MSB is the newest
        # the "2" byte and "4" byte contain the remaining count of ADC points to be sent

        # Step 3: Extract the newer ADC value (upper 16 bits of `word`, f1f2)
        # word >> 16: 0xf1f2 = 61,938
        # adcvalue1: 0xf1f0 --> 0x0f1f = -225
        newer_adc_value: int = (((word >> 16) & 0xFFF0) >> 4)  # Shift right 16 bits, mask, then shift right 4 again
        upper_count = word >> 16 & 0xF  # Get upper 4 bits
        newer_adc_value = signed(newer_adc_value, 12)

        # Step 4: Extract the older ADC value (lower 16 bits of `word`)
        # word & 0xFFFF: 0xf3f4 = 62,452
        # adcvalue2: 0xf3f0 --> 0x0f3f = -193
        older_adc_value: int = ((word & 0xFFF0) >> 4)  # Get upper 12 bits, shift right by 4 to be lowest 12 bits
        lower_count = word & 0xF  # Get lower 4 bits
        older_adc_value = signed(older_adc_value, 12)

        # Step 5: Extract the final extra bits, the "2" and "4" in "f1f2f3f4"
        count = upper_count << 4 | lower_count

        return DoubleADCTupleWithCount(older_adc_value, newer_adc_value, count)
    elif mode == 's16':
        # Step 3: Extract the first ADC value (upper 16 bits of `word`)
        newer_adc_value: int = word >> 16  # Shift right 16 bits
        newer_adc_value = signed(newer_adc_value, 16)

        # Step 4: Extract the second ADC value (lower 16 bits of `word`)
        older_adc_value: int = word & 0xFFFF  # Get upper 12 bits, shift right by 4 to be lowest 12 bits
        older_adc_value = signed(older_adc_value, 16)

        return DoubleADCTuple(older_adc_value, newer_adc_value)
    elif mode == 's32':
        # this is already ordered in the right way, with the MSB being the newest data and the LSB being oldest
        # this was proven by doing a 32 bit ramp test and seeing the data increase in the expected way
        return SingleADC(signed(word, 32))
    else:
        raise ValueError("Invalid mode. Please choose 's12', 's16', or 's32'.")


def _decode_peak_height_header_word(hex_word: Union[str, bytes]) -> PeakHeaderTuple:
    """
    Parse and return peak height header events.

    Each peak height is encoded as two consecutive 32-bit words (8 bytes total). The header structure is:

    -------------------------------
    Word 1 (32 bits) - Peak Header (examples before endian order swap: 10080040, 27000050, 40000060, 9f220070)
    -------------------------------
    Bits 31–30: Constant binary "01" (identifies this as peak height data)
    Bits 29–28: Peak position code `xx` (binary):
                - 00: latch_datain_org0 (first sample)
                - 01: latch_datain_org1 (second sample)
                - 10: latch_datain_org2 (third sample)
                - 11: latch_datain_org3 (fourth sample)
    Bits 27–0 : 28-bit counter value (time from trigger, each clock cycle is 4ns)
    Time = (# of clock cycles) * 4ns

    Notes:
        - Data is received little-endian (f4f3f2f1) and must be reversed
        - MSB nibble is always one of: 0x7, 0x6, 0x5, 0x4
    """
    word = endian_conversion(hex_word)

    # first word
    # 0x70, 0x60, 0x50, or 0x40
    first_word = (word & 0xF0000000) >> 28
    if first_word not in [0x7, 0x6, 0x5, 0x4]:
        raise ValueError(f"Invalid first word: {hex(first_word)} in {hex_word}. "
                         f"Expected one of [0x70, 0x60, 0x50, 0x40].")
    peak_location = first_word & 0b0011  # get the last two bits of the first word
    counter = (word & 0x0FFFFFFF)  # 28-bit counter value
    time = counter * 4  # time in ns
    return PeakHeaderTuple(peak_location, time)


def _decode_peak_height_value_word(hex_word: Union[str, bytes]) -> PeakHeightTuple:
    """
    Parse and return peak height events.

    Each peak height is encoded as two consecutive 32-bit words (8 bytes total). The height structure is:

    -------------------------------
    Word 2 (32 bits) - Peak Value (examples before endian order swap: 06ca0000, 14ca0000, 4dca0000, 4bca0000)
    -------------------------------
    Bits 31–16: Constant 0x0000 (reserved)
    Bits 15–0 : 16-bit signed peak height (ADC value at peak)

    Notes:
        - Final byte is always 0x00 (lower 16 bits = 0x0000)
    """
    word = endian_conversion(hex_word)

    # top 16 bits are always 0x0000
    if (word & 0xFFFF0000) != 0:
        raise ValueError(
            f"Invalid second word: {hex(word)}. Expected top 16 bits to be 0x0000.")
    # bottom 16 bits are the signed peak height
    peak_height = signed(word & 0x0000FFFF, 16)

    # convert to hex string and pad with zeros
    word_bytes = peak_height.to_bytes(2, byteorder='little', signed=True) + b"\x00\x00"
    proper_height = _decode_raw_data_word(mode='s12', hex_in=word_bytes)[0]  # convert to signed 12-bit
    return PeakHeightTuple(proper_height)


def _decode_peak_area(hex_word: Union[str, bytes],
                      peak_type: PeakAreaWord) -> int:
    """
    Peak area data structure with one FMC228 card. Total six 32-bit words.
    +------------------+----------+--------------------------------------------------------------+
    | Bits field       | Bits     | Meaning                                                      |
    +------------------+----------+--------------------------------------------------------------+
    | 16-bit x"1111"   | 16 bits  | 16-bit word shows the maximum peak in the pulse.             |
    |           32 bits           | 32-bit signed word shows the full-window pulse integral      |
    |                  |          | (`sum_pulse` in the HDL).                                    |
    |           32 bits           | 32-bit signed word shows the partial begin-to-peak integral  |
    |                  |          | (`sum0` in the HDL).                                         |
    | 4-bit x"0"       | 28 bits  | 28-bit word shows the time from the trigger to the maximum   |
    |                  |          | peak in the pulse.                                           |
    | 4-bit x"0"       | 28 bits  | 28-bit word shows the time from the trigger to the beginning |
    |                  |          | of the pulse.                                                |
    | 4-bit x"0"       | 28 bits  | 28-bit word shows the time from the trigger to the end of    |
    |                  |          | the pulse.                                                   |
    +------------------+----------+--------------------------------------------------------------+
    """
    logger = DECODE_PEAK_AREA_LOGGER
    word = endian_conversion(hex_word)
    if peak_type is PeakAreaWord.DATA_1:
        # examples before conversions: c7e51111, bee51111, cbe51111
        # example, "c7ef1111" becomes "0x11_11_e5_c7" after endian conversion
        # top bits are always 0x1111, bottom bits are the actual data
        top = (word >> 16) & 0xFFFF
        bottom = word & 0xFFFF
        # logger.debug(f"Decoding peak area data 1 from {hex_word.hex() if isinstance(hex_word, bytes) else hex_word}, endian converted to {hex(word)}. ")
        if top != 0x1111:
            raise AbortPeak(
                f"Invalid peak_area_data_1 marker in {hex_word}: got 0x{top:04x}, expected 0x1111."
            )

        return bottom
    elif peak_type is PeakAreaWord.DATA_2:
        # examples before conversions: 2c8bf9ff, c089f9ff, b48ef9ff
        # logger.debug(f"Decoding peak area data 2 from {hex_word.hex() if isinstance(hex_word, bytes) else hex_word}, endian converted to {hex(word)}.")
        return word
    elif peak_type is PeakAreaWord.DATA_3:
        # examples before conversions: b089fdff, b821fdff
        # logger.debug(f"Decoding peak area data 3 from {hex_word.hex() if isinstance(hex_word, bytes) else hex_word}, endian converted to {hex(word)}.")
        return word
    elif peak_type in (PeakAreaWord.DATA_4, PeakAreaWord.DATA_5, PeakAreaWord.DATA_6):
        # examples of different peak types before conversions: 
        # 4: 45170000, 78170000, db170000
        # 5: 89180000, b5110000, d2110000
        # 6: d4c0a000, e2c0a000, f0c0a000
        time_to_peak = (word & 0x0FFFFFFF) * 4  # multiply to convert clock counter to ns
        # logger.debug(f"Decoding {peak_type} from {hex_word.hex() if isinstance(hex_word, bytes) else hex_word}, endian converted to {hex(word)}. ")
        return time_to_peak
    else:
        raise ValueError(f"Invalid peak area data type: {hex_word}")


def _parse_raw_data_channel(channel: "ChannelData", block: bytes) -> list["RawData"]:
    """Strip headers/trailer, convert packets to Events, flatten 2-word raw_data."""
    # inside each raw_data_channel, it starts with seven packets of headers
    # then raw data for unspecified length starting at the eight packet (i[8*7:])
    # then one packet (fbfbfbfb) of end_of_channel (skipped by i[:-8*1])
    # remove 7 header packets at start and 1 trailer packet at end
    PACKET_LENGTH = 4
    HEADER_LENGTH = 7
    FOOTER_LENGTH = 1
    payload = block[PACKET_LENGTH * HEADER_LENGTH: -PACKET_LENGTH * FOOTER_LENGTH]
    assert len(payload) % 4 == 0, f"Payload length {len(payload)} is not a multiple of 4."

    out: list[RawData] = []
    for hex_word in chunk(payload, size=PACKET_LENGTH):
        raw_data_result = _decode_raw_data_word(hex_in=hex_word, mode=config.integer_mode)

        if isinstance(raw_data_result, DoubleADCTupleWithCount):
            raw_data_result: DoubleADCTupleWithCount
            r1 = RawData(channel=channel, value=raw_data_result.adc1)
            r2 = RawData(channel=channel, value=raw_data_result.adc2)
            out.extend([r1, r2])
        elif isinstance(raw_data_result, DoubleADCTuple):
            raw_data_result: DoubleADCTuple
            r1 = RawData(channel=channel, value=raw_data_result.adc1)
            r2 = RawData(channel=channel, value=raw_data_result.adc2)
            out.extend([r1, r2])
        elif isinstance(raw_data_result, SingleADC):
            # not that I'll ever use this, but if in s16 / s32 mode, it'll be just one data point
            raw_data_result: SingleADC
            out.append(RawData(channel=channel, value=raw_data_result.adc))
        else:
            raise ValueError("Unexpected raw data result type.")
    return out


def _parse_peak_height_channel(channel: "ChannelData", block: bytes) -> list["PeakHeight"]:
    """Strip headers/trailer, convert packets to Events, flatten 2-word peak_height_data."""
    # aaaa is second half of overall peak_finding_header
    # cccc_cccc is peak height header
    # cece_cece = peak height end
    # dddd = first half of peak area header
    payload = _extract_payload_between_markers(block, PEAK_HEIGHT_START, PEAK_HEIGHT_END)
    if not payload:
        return []
    assert len(payload) % 8 == 0, f"{channel}: height payload length {len(payload)} is not a multiple of 8."
    out = []

    # make placeholder to take advantage of Event's regex matching on peak format
    # Event checks format if the "previous" arg is filled and "current" is not
    chunks = list(chunk(payload, size=8))
    # print(chunks)
    for pair in chunks:
        w1 = pair[:4]
        w2 = pair[4:]

        header = _decode_peak_height_header_word(w1)
        value = _decode_peak_height_value_word(w2)

        out.append(
            PeakHeight.from_header_and_value(channel, header, value)
        )
    return out


def _parse_peak_area_channel(channel: "ChannelData", block: bytes) -> list["PeakArea"]:
    """Strip headers/trailer and decode six-word peak-area records."""
    # cece = peak height end
    # dddd_dddd = peak area header
    # dede_dede = peak area end
    # bbbb = first half of end peak data
    logger = PARSE_PEAK_AREA_LOGGER

    out = []
    payload = _extract_payload_between_markers(block, PEAK_AREA_START, PEAK_AREA_END)
    if not payload:
        return []
    if len(payload) % 24:
        logger.warning("%s: area payload length %d is not a multiple of 24; skipping this channel's area payload",
                       channel, len(payload))
        return out

    chunks = list(chunk(payload, size=24))
    logger.debug(chunks)
    for h in chunks:
        try:
            data1 = _decode_peak_area(h[0:4], PeakAreaWord.DATA_1)
            data2 = _decode_peak_area(h[4:8], PeakAreaWord.DATA_2)
            data3 = _decode_peak_area(h[8:12], PeakAreaWord.DATA_3)
            data4 = _decode_peak_area(h[12:16], PeakAreaWord.DATA_4)
            data5 = _decode_peak_area(h[16:20], PeakAreaWord.DATA_5)
            data6 = _decode_peak_area(h[20:24], PeakAreaWord.DATA_6)
        except AbortPeak as e:
            # print the data of the exception but continue parsing the rest of the peaks in the channel
            logger.warning(f"Aborting peak area parsing for one peak in {channel} due to error: {e}. "
                            f"Continuing with next peak.")
            continue
        else:
            peak_area = PeakArea.from_ints(channel, data1, data2, data3, data4, data5, data6)
            out.append(peak_area)

    return out


class Event:
    """Recreation of the Event class with a new method of storing previous event to save memory.

    This "Event" will be one Event in a data file, starting with 0xffffffff and ending with either
    0x00fcfcfc (end_sub_event) or 0xfcfcfcfc (end_event)

    Some new event types will also start with 0xff_ff_ff_f1 followed by an 8-byte unix timestamp"""

    def __init__(self, internal_event_number, data_str: bytes, verbosity=logging.INFO):
        logger = EVENT_LOGGER
        # check for timestamp in beginning of event, first four bytes of data_str will be ffffff11
        logger.debug("")
        logger.debug(f"Parsing Event #{internal_event_number}, data length {len(data_str)}.")
        logger.debug(f"data_str starts with {data_str[:20].hex()}")
        ts, stripped = parse_timestamp_and_strip(data_str)
        self.timestamp = ts
        if ts is not None:
            logger.debug(f"Found timestamp: {self.timestamp}, skipping {data_str[:12].hex()}")
            data_str = stripped
        else:
            logger.debug(f"No timestamp found in event start.")

        self.event_number = _unpack_u32_le(data_str[EVENT_NUMBER_OFFSET])
        self.internal_event_number: int = internal_event_number

        # print timestamp if available
        if self.timestamp:
            logger.info(f"Event {self.event_number}-{self.internal_event_number} has timestamp {self.timestamp}")
        else:
            logger.info(f"Event {self.event_number}-{self.internal_event_number} has no timestamp.")

        # get sub events
        sub_events = _extract_delimited_blocks(
            data_str,
            block_start=SUB_EVENT_START,
            block_end=SUB_EVENT_END,
            max_blocks=10_000,
        )
        logger.debug(f"Event {self.event_number}-{self.internal_event_number} has {len(sub_events)} "
                     f"sub-events.")
        self.sub_events = [SubEvent(self, sub_event_hex_str) for sub_event_hex_str in sub_events]

        # total counts per channel
        self.total_raw_data_counts = [0, 0, 0, 0]
        self.total_peak_height_counts = [0, 0, 0, 0]
        self.total_peak_area_counts = [0, 0, 0, 0]
        for se in self.sub_events:
            for i, c in enumerate(se.channels):
                self.total_raw_data_counts[i] += c.raw_data_length
                self.total_peak_height_counts[i] += c.height_counts
                self.total_peak_area_counts[i] += c.area_counts
        logger.debug(f"{self}: Total raw per c: {self.total_raw_data_counts}, "
                    f"Peak h. per: {self.total_peak_height_counts}, "
                    f"Peak a. per: {self.total_peak_area_counts}.")

        # if event has no events of any kind, skip it
        if sum([sum(self.total_raw_data_counts),
                sum(self.total_peak_height_counts),
                sum(self.total_peak_area_counts)]) == 0:
            logger.debug(f"Event {self.event_number}-{self.internal_event_number} has no data, skipping.")
            self.empty_event = True
        else:
            self.empty_event = False

    def __repr__(self):
        return f"<Event #{self.event_number}-{self.internal_event_number}, {len(self.sub_events)} sub-events>"


class SubEvent(ParentHasEventNumber):
    def __init__(self, event: Event, data_str: bytes, verbosity=logging.INFO):
        # logging
        logger = SUBEVENT_LOGGER

        self.channels: list[ChannelData] = []
        self.parent: Event = event
        self.sub_event_number = _unpack_u32_le(data_str[SUB_EVENT_NUMBER_OFFSET])

        logger.debug(f"Parsing SubEvent for "
                     f"Event #{event.internal_event_number}-{self.sub_event_number}, "
                     f"hex length {len(data_str)}.")

        # RAW DATA
        # list of four hex strings, one for each of the channels
        raw_data_channels = _extract_raw_data_channels(data_str)
        if raw_data_channels == [""] * 4:
            logger.debug(f"SubEvent {self.event_number}-{self.internal_event_number}-{self.sub_event_number} has no raw data channels.")

        # PEAK DATA
        # list of four hex strings, one for each of the channels
        peak_channels = _extract_peak_channels(data_str)

        # logger.debug('\n'.join(peak_channels))

        for i in range(4):
            channel_num = 4 - i  # starts with channel 4 and counts down to channel 1
            channel = ChannelData(self,
                                  channel_num,
                                  raw_data_channels[i],
                                  peak_channels[i],
                                  )
            self.channels.append(channel)
        self.channels = self.channels[::-1]  # reverse order so channel 1 is first

    def __repr__(self):
        return f"<SubEvent #{self.event_number}-{self.internal_event_number}-{self.sub_event_number}, " \
               f"{len(self.channels)} channels>"


class ChannelData(ParentHasSubEventNumber):
    """
    ChannelData contains all data for one channel within a SubEvent.

    Properties:
        - raw_data_list: list of RawData objects
        - peak_height_list: list of PeakHeight objects
        - peak_area_list: list of PeakArea objects
    """

    def __init__(self,
                 sub_event: SubEvent,
                 channel_num: int,
                 raw_data_hex_string: bytes,
                 peaks_hex_string: bytes,
                 verbosity=logging.INFO
                 ):
        logger = CHANNELDATA_LOGGER

        self.parent = sub_event
        self.channel_number = channel_num
        self.event_num_string = f"{self.internal_event_number}-{self.sub_event_number}-{self.channel_number}"

        # RAW DATA
        self.raw_data_list = _parse_raw_data_channel(self, raw_data_hex_string)
        self.raw_data_length = len(self.raw_data_list)

        # PEAK HEIGHT
        self.peak_height_list = _parse_peak_height_channel(self, peaks_hex_string)
        self.height_counts = len(self.peak_height_list)

        # PEAK AREA
        self.peak_area_list = _parse_peak_area_channel(self, peaks_hex_string)  # four lists of PeakArea objects
        self.area_counts = len(self.peak_area_list)

        # Total counts
        if logger.level <= logging.DEBUG:
            logger.debug(
                f"\n"
                f"[{self.event_num_string}] [RAW_DATA] length: {self.raw_data_length}.\n"
                f"{self.raw_data_list}\n"
                f"[{self.event_num_string}] [PEAK_HEIGHT] length: {self.height_counts}.\n"
                f"{self.peak_height_list}\n"
                f"[{self.event_num_string}] [PEAK_AREA] length: {self.area_counts}.\n"
                f"{self.peak_area_list}\n"
            )

    def __repr__(self):
        return f"<ChannelData #{self.event_num_string}>"


@dataclass(slots=True, frozen=True)
class RawData:
    """
    - channel: ChannelData
    - value: int
    """
    channel: "ChannelData"
    value: int

    @property
    def internal_event_number(self) -> int:
        return self.channel.internal_event_number

    @property
    def sub_event_number(self) -> int:
        return self.channel.sub_event_number

    @property
    def channel_number(self) -> int:
        return self.channel.channel_number


@dataclass(slots=True)
class PeakArea:
    channel: ChannelData
    max_peak_raw: int
    full_integral_raw: int
    partial_integral_raw: int
    time_trig_to_max: int
    time_trig_to_begin: int
    time_trig_to_end: int

    STATUS_VALID = 0
    STATUS_ZERO_INTEGRAL = 1
    STATUS_INVALID_TIMING = 2

    @property
    def max_peak(self) -> int:
        """Compatibility alias for the packed 16-bit peak word."""
        return self.max_peak_raw

    @property
    def area_begin_to_max(self) -> int:
        """Compatibility alias for the raw partial-integral word."""
        return self.partial_integral_raw

    @property
    def area_total(self) -> int:
        """Compatibility alias for the raw full-integral word."""
        return self.full_integral_raw

    @property
    def max_peak_adc(self) -> int:
        """Decode the signed 12-bit ADC value packed in bits 15:4."""
        return signed((self.max_peak_raw & 0xFFF0) >> 4, 12)

    @property
    def full_integral(self) -> int:
        """Full-window signed ADC-sample integral emitted as area word 2."""
        return signed(self.full_integral_raw, 32)

    @property
    def partial_integral(self) -> int:
        """Signed begin-to-peak integral emitted as area word 3."""
        return signed(self.partial_integral_raw, 32)

    @property
    def timing_valid(self) -> bool:
        return self.time_trig_to_begin <= self.time_trig_to_max <= self.time_trig_to_end

    @property
    def has_integral(self) -> bool:
        return self.full_integral != 0

    @property
    def status_code(self) -> int:
        status = self.STATUS_VALID
        if not self.has_integral:
            status |= self.STATUS_ZERO_INTEGRAL
        if not self.timing_valid:
            status |= self.STATUS_INVALID_TIMING
        return status

    @property
    def is_charge_parent(self) -> bool:
        return self.status_code == self.STATUS_VALID

    @property
    def peak_width(self) -> Optional[int]:
        """Calculate peak width as time from begin to end, in ns."""
        if self.time_trig_to_end is not None and self.time_trig_to_begin is not None:
            return self.time_trig_to_end - self.time_trig_to_begin
        else:
            return None

    @property
    def peak_area(self) -> Optional[int]:
        """Return the corrected signed full-window integral."""
        return self.full_integral

    @classmethod
    def from_ints(cls,
                  channel: "ChannelData",
                  data1: int,
                  data2: int,
                  data3: int,
                  data4: int,
                  data5: int,
                  data6: int) -> "PeakArea":
        p = cls(
            channel=channel,
            max_peak_raw=data1,
            full_integral_raw=data2,
            partial_integral_raw=data3,
            time_trig_to_max=data4,
            time_trig_to_begin=data5,
            time_trig_to_end=data6,
        )
        return p

    def __repr__(self):
        return (f"<PeakArea max_peak_adc={self.max_peak_adc}, "
                f"partial_integral={self.partial_integral}, "
                f"full_integral={self.full_integral}, "
                f"time_trig_to_max={self.time_trig_to_max}, "
                f"time_trig_to_begin={self.time_trig_to_begin}, "
                f"time_trig_to_end={self.time_trig_to_end}, "
                f"status_code={self.status_code}>")


@dataclass(slots=True)
class PeakHeight:
    channel: "ChannelData"
    position: int
    time_ns: int
    height: int

    @property
    def internal_event_number(self) -> int:
        return self.channel.internal_event_number

    @property
    def sub_event_number(self) -> int:
        return self.channel.sub_event_number

    @property
    def channel_number(self) -> int:
        return self.channel.channel_number

    @classmethod
    def from_header_and_value(
            cls,
            channel: ChannelData,
            header_event: PeakHeaderTuple,
            value_event: PeakHeightTuple
    ) -> "PeakHeight":
        """Create a Peak object from a PeakHeader and PeakHeight event."""
        return cls(channel=channel,
                   position=header_event.position,
                   time_ns=header_event.time_ns,
                   height=value_event.height)

    def __repr__(self):
        voltage = convert_voltage(self.height, 3, config.integer_mode) if self.height is not None else "N/A"
        return (f"<Peak #{self.channel.event_num_string} pos={self.position}, "
                f"time={self.time_ns} ns, "
                f"height={self.height} "
                f"({voltage} V)>")


hex_check_state = {}  # hex_check.py will put hex_check in here as hex_check_state["hex_check"]
# it will eventually be used in the Event class

# config = set_config()
