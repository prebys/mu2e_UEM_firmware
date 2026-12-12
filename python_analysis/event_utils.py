"""Shared utilities for parsing events and timestamps from the .dat byte stream."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator, Optional, Tuple
from zoneinfo import ZoneInfo

TIMESTAMP_MARKER = b"\xff\xff\xff\x11"
TIMESTAMP_PACKET_LEN = 12
EVENT_HEADER = b"\xff\xff\xff\xff"
SUBEVENT_START = b"\x00\xff\xff\xff\xf4\xf3\xf2\xf1"
SUBEVENT_END = b"\xed\xed\xed\xed\x00\xfc\xfc\xfc"
EVENT_END = b"\xfc\xfc\xfc\xfc"
FULL_EVENT_TRAILER = SUBEVENT_END + EVENT_END
SUBEVENT_HEADER_LEN = 20
RAW_WINDOW_MARKER = b"1WAR"  # 0x52415731 in little-endian wire order
RAW_WINDOW_HEADER_LEN = 12
RAW_WINDOW_TRAILER = b"\xfe\xfe\xfe\xfe"
RAW_WINDOW_MAX_GROUPS = 512
RAW_WINDOW_GROUP_BYTES = 8


def read_capture_header(data) -> tuple[list[str], int]:
    """Return the leading collector comments and the offset of binary data."""
    headers = []
    cursor = 0
    while data[cursor:cursor + 1] == b"#":
        newline = data.find(b"\n", cursor, cursor + 8192)
        if newline == -1 or len(headers) == 1000:
            raise ValueError("Capture header is incomplete or unexpectedly large")
        headers.append(data[cursor:newline].decode(errors="replace").strip())
        cursor = newline + 1
    return headers, cursor


def raw_window_end(data, start: int) -> int:
    """Calculate the exclusive end of a RAW1 section starting at `start`."""
    header_end = start + RAW_WINDOW_HEADER_LEN
    if header_end > len(data):
        raise ValueError("Incomplete RAW1 header")
    groups = _decode_le_u32(data[start + 4:start + 8]) >> 16
    if groups > RAW_WINDOW_MAX_GROUPS:
        raise ValueError(f"RAW1 declares {groups} sample groups, maximum is {RAW_WINDOW_MAX_GROUPS}")
    return header_end + groups * RAW_WINDOW_GROUP_BYTES + len(RAW_WINDOW_TRAILER)


def _subevent_content_start(data, start: int) -> int:
    raw_start = start + SUBEVENT_HEADER_LEN
    if data[raw_start:raw_start + len(RAW_WINDOW_MARKER)] == RAW_WINDOW_MARKER:
        try:
            return raw_window_end(data, raw_start)
        except ValueError:
            pass  # The subevent decoder will report the malformed header.
    return raw_start


def find_event_trailer(data, start: int) -> int:
    """Find the next event trailer outside any length-framed RAW1 sections."""
    trailer = data.find(FULL_EVENT_TRAILER, start)
    cursor = start
    while trailer != -1:
        raw_start = data.find(RAW_WINDOW_MARKER, cursor, trailer)
        if raw_start == -1:
            break
        cursor = raw_start + len(RAW_WINDOW_MARKER)
        sub_start = raw_start - SUBEVENT_HEADER_LEN
        if (sub_start < start or data[sub_start:sub_start + len(SUBEVENT_START)] != SUBEVENT_START
                or data[sub_start + 12:sub_start + 16] != bytes(4)):
            continue
        cursor = max(cursor, _subevent_content_start(data, sub_start))
        if trailer < cursor:
            trailer = data.find(FULL_EVENT_TRAILER, cursor)
    return trailer


def iter_subevent_matches(data, cursor: int = 0) -> Iterator[tuple[int, int]]:
    """Yield `(start, end)` offsets, skipping RAW1 before scanning for a trailer."""
    while True:
        start = data.find(SUBEVENT_START, cursor)
        if start == -1:
            break
        end = data.find(SUBEVENT_END, _subevent_content_start(data, start))
        if end == -1:
            break
        cursor = end + len(SUBEVENT_END)
        yield start, cursor


def iter_event_matches(data, start_offset: int = 0) -> Iterator[tuple[int, int]]:
    """Yield `(start, end)` offsets for events in a byte string or memory map."""
    cursor = start_offset
    data_len = len(data)
    while cursor < data_len:
        start = data.find(EVENT_HEADER, cursor)
        if start == -1:
            break
        ts_start = data.find(TIMESTAMP_MARKER, cursor, start + len(TIMESTAMP_MARKER))
        if ts_start != -1:
            after_timestamp = ts_start + TIMESTAMP_PACKET_LEN
            if data[after_timestamp:after_timestamp + len(EVENT_HEADER)] == EVENT_HEADER:
                start = ts_start

        has_timestamp = data[start:start + len(TIMESTAMP_MARKER)] == TIMESTAMP_MARKER
        payload_start = start + (TIMESTAMP_PACKET_LEN if has_timestamp else 0)
        trailer = find_event_trailer(data, payload_start)
        if trailer == -1:
            break

        end = trailer + len(FULL_EVENT_TRAILER)
        yield start, end
        cursor = end


def iter_event_bytes(data: bytes) -> Iterator[bytes]:
    """Yield each event as a byte string."""
    for start, end in iter_event_matches(data):
        yield data[start:end]


def iter_event_bytes_by_subevent_reset(data, start_offset: int = 0) -> Iterator[bytes]:
    """Recover acquisitions when a stream has subevent trailers but no event trailers."""
    group = []
    previous = None
    for start, end in iter_subevent_matches(data, cursor=start_offset):
        subevent = data[start:end]
        number = _decode_le_u32(subevent[12:16])
        if previous is not None and number <= previous:
            yield EVENT_HEADER + b"".join(group) + EVENT_END
            group.clear()
        group.append(subevent)
        previous = number
    if group:
        yield EVENT_HEADER + b"".join(group) + EVENT_END


def iter_event_hex_strings(data: bytes) -> Iterator[bytes]:
    """Compatibility wrapper: callers still using the old name now receive event bytes."""
    yield from iter_event_bytes(data)


def _decode_le_u32(word_bytes: bytes) -> int:
    """Decode a 4-byte little-endian word to an unsigned integer."""
    return int.from_bytes(word_bytes, byteorder="little", signed=False)


def _safe_tz(tz_name: str):
    """Resolve an IANA timezone, falling back to UTC if tzdata is unavailable."""
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return timezone.utc


def parse_timestamp_and_strip(event_bytes: bytes,
                              tz_name: str = "America/Chicago") -> Tuple[Optional[datetime], bytes]:
    """Parse and remove the optional timestamp packet at the start of an event."""
    if event_bytes.startswith(TIMESTAMP_MARKER) and len(event_bytes) >= TIMESTAMP_PACKET_LEN:
        try:
            us = int.from_bytes(event_bytes[4:12], byteorder="big", signed=False)
            ts = datetime.fromtimestamp(us / 1e6, tz=_safe_tz(tz_name))
            return ts, event_bytes[12:]
        except Exception:
            return None, event_bytes
    return None, event_bytes


def split_logical_events_on_subevent_reset(event_bytes: bytes) -> list[bytes]:
    """Split one event into multiple logical events if subevent numbering resets."""
    timestamp, payload = parse_timestamp_and_strip(event_bytes)
    timestamp_prefix = event_bytes[:TIMESTAMP_PACKET_LEN] if timestamp is not None and event_bytes.startswith(TIMESTAMP_MARKER) else b""

    if not payload.startswith(EVENT_HEADER):
        return [event_bytes]

    sub_events = [payload[start:end] for start, end in iter_subevent_matches(payload, cursor=4)]

    if len(sub_events) < 2:
        return [event_bytes]

    groups: list[list[bytes]] = []
    current_group: list[bytes] = []
    last_sub_event_number: Optional[int] = None

    for sub_event_bytes in sub_events:
        sub_event_number = _decode_le_u32(sub_event_bytes[12:16])
        if current_group and last_sub_event_number is not None and sub_event_number <= last_sub_event_number:
            groups.append(current_group)
            current_group = []
        current_group.append(sub_event_bytes)
        last_sub_event_number = sub_event_number

    if current_group:
        groups.append(current_group)

    if len(groups) == 1:
        return [event_bytes]

    logical_events: list[bytes] = []
    for i, group in enumerate(groups):
        prefix = EVENT_HEADER
        if i == 0 and timestamp_prefix:
            prefix = timestamp_prefix + prefix
        logical_events.append(prefix + b"".join(group) + EVENT_END)
    return logical_events


def _has_complete_subevents(frame: bytes, start: int) -> bool:
    cursor = start
    found = False
    for subevent_start, end in iter_subevent_matches(frame, cursor):
        if (subevent_start != cursor
                or frame.find(SUBEVENT_START, _subevent_content_start(frame, subevent_start), end) != -1):
            return False
        cursor = end
        found = True
    return found and cursor == len(frame) - len(EVENT_END)


@dataclass
class CaptureFraming:
    frames: int = 0
    recovered: int = 0
    malformed_frames: int = 0
    splits: int = 0
    unframed_bytes: int = 0
    tail_bytes: Optional[int] = 0

    def acquisitions(self, data, offset: int) -> Iterator[bytes]:
        """Yield logical acquisitions and retain framing statistics for the consumed stream."""
        cursor = offset
        for start, end in iter_event_matches(data, offset):
            self.unframed_bytes += start - cursor
            cursor = end
            self.frames += 1
            frame = data[start:end]
            header_offset = TIMESTAMP_PACKET_LEN if frame.startswith(TIMESTAMP_MARKER) else 0
            subevent_offset = header_offset + len(EVENT_HEADER)
            if (len(frame) % 4 or not frame.startswith(EVENT_HEADER, header_offset)
                    or not _has_complete_subevents(frame, subevent_offset)):
                self.malformed_frames += 1
            groups = split_logical_events_on_subevent_reset(frame)
            self.splits += len(groups) - 1
            yield from groups
        self.tail_bytes = len(data) - cursor
        if not self.frames:
            for event in iter_event_bytes_by_subevent_reset(data, offset):
                self.recovered += 1
                self.tail_bytes = None  # Recovery synthesizes boundaries and cannot certify byte coverage.
                yield event

    def warnings(self) -> list[str]:
        warnings = []
        if not self.frames:
            warnings.append("No complete framed acquisitions")
        if self.recovered:
            warnings.append("Recovered acquisitions using subevent counter resets")
        if self.splits:
            warnings.append("Split framed acquisitions at subevent counter resets")
        if self.unframed_bytes or self.tail_bytes or self.malformed_frames:
            warnings.append("Framing gaps, malformed frames, or a truncated final acquisition")
        return warnings
