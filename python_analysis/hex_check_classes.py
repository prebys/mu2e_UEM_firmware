#!/usr/bin python3
import logging
import struct
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum, auto
from threading import get_ident
from typing import Optional, Union

from python_analysis.hex_check_config import config
from python_analysis.hex_check_helpers import (endian_conversion, signed, chunk,
                                               ParentHasEventNumber, ParentHasSubEventNumber,
                                               DoubleADCTupleWithCount, DoubleADCTuple, SingleADC,
                                               PeakHeaderTuple, PeakHeightTuple, convert_voltage)
from python_analysis.event_utils import (RAW_WINDOW_HEADER_LEN, RAW_WINDOW_MARKER, RAW_WINDOW_TRAILER,
                                         SUBEVENT_HEADER_LEN, iter_subevent_matches, parse_timestamp_and_strip,
                                         raw_window_end)
from python_analysis.event_utils import SUBEVENT_END as SUB_EVENT_END, SUBEVENT_START as SUB_EVENT_START

if __name__ == "__main__":
    raise ImportError("This module is not meant to be run directly. Please use it as a library.")


DECODE_PEAK_AREA_LOGGER = logging.getLogger("_decode_peak_area")
PARSE_PEAK_AREA_LOGGER = logging.getLogger("_parse_peak_area_channel")
EVENT_LOGGER = logging.getLogger("Event")
SUBEVENT_LOGGER = logging.getLogger("SubEvent")
CHANNELDATA_LOGGER = logging.getLogger("ChannelData")

@contextmanager
def record_decoder_warnings(log=None):
    """Count decoder warnings on this thread and optionally copy them to a run log."""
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

    # Preserve all 16 bits. The low nibble contributes to the area accumulator.
    return PeakHeightTuple(peak_height >> 4, peak_height)


def _decode_peak_area(hex_word: Union[str, bytes],
                      peak_type: PeakAreaWord) -> int:
    """
    Peak area data structure with one FMC228 card. Total six 32-bit words.
    +------------------+----------+--------------------------------------------------------------+
    | Bits field       | Bits     | Meaning                                                      |
    +------------------+----------+--------------------------------------------------------------+
    | 16-bit x"1111"   | 16 bits  | 16-bit word shows the maximum peak in the pulse.             |
    |           32 bits           | Signed full sum in transport-word units.                    |
    |           32 bits           | Signed partial sum through the selected height's quartet.   |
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
    elif peak_type in (PeakAreaWord.DATA_2, PeakAreaWord.DATA_3):
        # Retain the bits for round trips. PeakArea exposes both signed sums.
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
    return _decode_raw_data_payload(channel, payload)


def _decode_raw_data_payload(channel: "ChannelData", payload: bytes) -> list["RawData"]:
    assert len(payload) % 4 == 0, f"Payload length {len(payload)} is not a multiple of 4."

    out: list[RawData] = []
    for hex_word in chunk(payload, size=4):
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
    """Decode the six-word area records, skipping malformed slots with a warning."""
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
        logger.warning("%s: area payload length %d is not a multiple of 24", channel, len(payload))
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

    def __init__(self, internal_event_number, data_str: bytes, verbosity=logging.INFO, *, data_format=None):
        # Untagged historical captures and format 1 have the same peak layout.
        if data_format not in (None, 1):
            raise ValueError(f"Unsupported UEM data format {data_format!r}")
        self.data_format = data_format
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
        sub_events = [data_str[start:end] for start, end in iter_subevent_matches(data_str)]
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


@dataclass(slots=True, frozen=True)
class RawWindow:
    """Replay data in oldest-first lane order, with four signed transport words per gate tick."""

    adc_channel: int
    first_tick: int
    transport_samples: tuple[int, ...]


class SubEvent(ParentHasEventNumber):
    def __init__(self, event: Event, data_str: bytes, verbosity=logging.INFO):
        # logging
        logger = SUBEVENT_LOGGER

        self.channels: list[ChannelData] = []
        self.parent: Event = event
        self.sub_event_number = _unpack_u32_le(data_str[SUB_EVENT_NUMBER_OFFSET])
        # The current firmware increments this serial once per UDP subevent.
        self.packet_serial = _unpack_u32_le(data_str[16:20])

        logger.debug(f"Parsing SubEvent for "
                     f"Event #{event.internal_event_number}-{self.sub_event_number}, "
                     f"hex length {len(data_str)}.")

        self.raw_window: Optional[RawWindow] = None
        payload = None
        raw_start = SUBEVENT_HEADER_LEN
        if data_str.startswith(RAW_WINDOW_MARKER, raw_start):
            raw_end = raw_window_end(data_str, raw_start)
            descriptor, first_tick = struct.unpack_from("<II", data_str, raw_start + 4)
            sample_end = raw_end - len(RAW_WINDOW_TRAILER)
            if self.sub_event_number != 0 or descriptor & 0xfffc:
                raise ValueError("Invalid RAW1 subevent or channel descriptor")
            if (data_str[sample_end:raw_end] != RAW_WINDOW_TRAILER
                    or not data_str.startswith(PEAK_SECTION_START, raw_end)):
                raise ValueError("RAW1 length or trailer does not match the peak block boundary")

            payload = data_str[raw_start + RAW_WINDOW_HEADER_LEN:sample_end]
            adc_channel = descriptor & 3
            self.raw_window = RawWindow(adc_channel, first_tick, struct.unpack(f"<{len(payload) // 2}h", payload))
            raw_data_channels = [b""] * 4
            peak_channels = _extract_peak_channels(data_str[raw_end:])
        else:
            raw_data_channels = _extract_raw_data_channels(data_str)
            peak_channels = _extract_peak_channels(data_str)

        for i in range(4):
            channel_num = 4 - i  # starts with channel 4 and counts down to channel 1
            raw_payload = payload if self.raw_window and channel_num == self.raw_window.adc_channel + 1 else None
            channel = ChannelData(self,
                                  channel_num,
                                  raw_data_channels[i],
                                  peak_channels[i],
                                  raw_payload=raw_payload)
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
                 verbosity=logging.INFO,
                 *,
                 raw_payload: Optional[bytes] = None,
                 ):
        logger = CHANNELDATA_LOGGER

        self.parent = sub_event
        self.channel_number = channel_num
        self.event_num_string = f"{self.internal_event_number}-{self.sub_event_number}-{self.channel_number}"

        # RAW DATA
        if raw_payload is None:
            self.raw_data_list = _parse_raw_data_channel(self, raw_data_hex_string)
        else:
            self.raw_data_list = _decode_raw_data_payload(self, raw_payload)
        self.raw_data_length = len(self.raw_data_list)

        # PEAK HEIGHT
        self.peak_height_list = _parse_peak_height_channel(self, peaks_hex_string)
        self.height_counts = len(self.peak_height_list)

        # PEAK AREA
        self.peak_area_list = _parse_peak_area_channel(self, peaks_hex_string)  # four lists of PeakArea objects
        self.area_counts = len(self.peak_area_list)

        # Total counts
        if logger.isEnabledFor(logging.DEBUG):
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
    """Unscaled wire words and signed integrals in 16-bit transport-sample units."""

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
        """The original packed 16-bit word, retained for legacy consumers."""
        return self.max_peak_raw

    @property
    def max_peak_transport(self) -> int:
        return signed(self.max_peak_raw, 16)

    @property
    def max_peak_adc(self) -> int:
        return self.max_peak_transport >> 4

    @property
    def full_integral(self) -> int:
        return signed(self.full_integral_raw, 32)

    @property
    def partial_integral(self) -> int:
        return signed(self.partial_integral_raw, 32)

    @property
    def area_total(self) -> int:
        """Signed full integral from the second wire word."""
        return self.full_integral

    @property
    def area_begin_to_max(self) -> int:
        """Signed partial integral from the third wire word."""
        return self.partial_integral

    @property
    def timing_valid(self) -> bool:
        return self.time_trig_to_begin <= self.time_trig_to_max <= self.time_trig_to_end

    @property
    def has_integral(self) -> bool:
        return self.full_integral != 0

    @property
    def status_code(self) -> int:
        # Preserve historical zero/stale records even when unusable as charge parents.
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
    def peak_area(self) -> int:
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
        return cls(
            channel=channel,
            max_peak_raw=data1,
            full_integral_raw=data2,
            partial_integral_raw=data3,
            time_trig_to_max=data4,
            time_trig_to_begin=data5,
            time_trig_to_end=data6,
        )

    def __repr__(self):
        return (f"<PeakArea max_peak={self.max_peak}, "
                f"area_begin_to_max={self.area_begin_to_max}, "
                f"area_total={self.area_total}, "
                f"time_trig_to_max={self.time_trig_to_max}, "
                f"time_trig_to_begin={self.time_trig_to_begin}, "
                f"time_trig_to_end={self.time_trig_to_end}>")


@dataclass(slots=True)
class PeakHeight:
    channel: "ChannelData"
    position: int
    time_ns: int
    height: int
    height_transport: Optional[int] = None

    @property
    def tick(self) -> int:
        """Coarse wire tick, before any sample/lane offset."""
        return self.time_ns // 4

    @property
    def sample_time_ns(self) -> int:
        """Nominal lane-resolved wire time at four 1 ns samples per tick."""
        return self.time_ns + self.position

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
                   height=value_event.height,
                   height_transport=value_event.transport)

    def __repr__(self):
        voltage = convert_voltage(self.height, 3, config.integer_mode) if self.height is not None else "N/A"
        return (f"<Peak #{self.channel.event_num_string} pos={self.position}, "
                f"time={self.time_ns} ns, "
                f"height={self.height} "
                f"({voltage} V)>")


hex_check_state = {}  # hex_check.py will put hex_check in here as hex_check_state["hex_check"]
# it will eventually be used in the Event class

# config = set_config()
