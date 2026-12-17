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
RAW4_MARKER = b"4WAR"  # 0x52415734
RAW4_MASK = 0x000f
RAW4_MAX_GROUPS = 128
RAW_WINDOW_HEADER_LEN = 12
RAW_WINDOW_TRAILER = b"\xfe\xfe\xfe\xfe"
RAW_WINDOW_MAX_GROUPS = 512
RAW_WINDOW_GROUP_BYTES = 8
PEAK_SECTION_START = b"\xef" * 4
_PEAK_CHANNEL_HEADERS = tuple(bytes((0xee, 0xee, adc, 0xee)) + b"\xaa" * 4 + b"\xcc" * 4
                              for adc in (3, 2, 1, 0))
_HEIGHT_TO_AREA = b"\xce" * 4 + b"\xdd" * 4
_AREA_TO_CHANNEL_END = b"\xde" * 4 + b"\xbb" * 4 + b"\xec" * 4
_MAX_UDP_PAYLOAD = 8160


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
    """Skip all channel blocks by length. Any byte sequence is legal sample data."""
    raw4 = data[start:start + 4] == RAW4_MARKER
    name = "RAW4" if raw4 else "RAW1"
    header_end = start + RAW_WINDOW_HEADER_LEN
    if header_end > len(data):
        raise ValueError(f"Incomplete {name} header")
    descriptor = _decode_le_u32(data[start + 4:start + 8])
    groups = descriptor >> 16
    limit = RAW4_MAX_GROUPS if raw4 else RAW_WINDOW_MAX_GROUPS
    if groups > limit:
        raise ValueError(f"{name} declares {groups} sample groups, maximum is {limit}")
    if raw4 and (descriptor & 0xffff != RAW4_MASK or _decode_le_u32(data[start + 8:header_end]) > 65535):
        raise ValueError("Invalid RAW4 channel mask or first tick")
    trailer = header_end + groups * RAW_WINDOW_GROUP_BYTES * (4 if raw4 else 1)
    end = trailer + len(RAW_WINDOW_TRAILER)
    if raw4 and data[trailer:end] != RAW_WINDOW_TRAILER:
        raise ValueError("RAW4 length or trailer differs from descriptor")
    return end


def _subevent_content_start(data, start: int) -> int:
    raw_start = start + SUBEVENT_HEADER_LEN
    marker = data[raw_start:raw_start + 4]
    if marker == RAW4_MARKER:
        return raw_window_end(data, raw_start)
    if marker == RAW_WINDOW_MARKER:
        try:
            return raw_window_end(data, raw_start)
        except ValueError:
            pass  # The subevent decoder will report the malformed header.
    return raw_start


def _record_boundary(data, start, stop, marker, record_bytes):
    """A marker can end this section only in place of the next complete record."""
    pos = start
    while pos + len(marker) <= stop:
        valid = (data[pos + 3] >> 6 == 1 if record_bytes == 8
                 else data[pos + 2:pos + 4] == b"\x11\x11")
        if not valid:
            return pos if data[pos:pos + len(marker)] == marker else -1
        pos += record_bytes
    return -1


def peak_layout(data, start: int) -> tuple[int, list[tuple[slice, slice]]] | None:
    """Locate the end and four height/area payloads of a UEM peak section.

    Both wire versions use 8-byte heights and 24-byte areas. Their interior
    words can look like any trailer, including a complete event trailer. At a
    record boundary, a valid height starts with 01 in bits 31:30 and an area
    starts with 0x1111 in bits 31:16, so a trailer there is unambiguous.
    """
    if data[start:start + 4] != PEAK_SECTION_START:
        return None
    cursor = start + 4
    stop = min(len(data), start + _MAX_UDP_PAYLOAD)
    channels = []
    for header in _PEAK_CHANNEL_HEADERS:
        if data[cursor:cursor + len(header)] != header:
            return None
        heights = cursor + len(header)
        split = _record_boundary(data, heights, stop, _HEIGHT_TO_AREA, 8)
        if split == -1:
            return None
        areas = split + len(_HEIGHT_TO_AREA)
        close = _record_boundary(data, areas, stop, _AREA_TO_CHANNEL_END, 24)
        if close == -1:
            return None
        channels.append((slice(heights, split), slice(areas, close)))
        cursor = close + len(_AREA_TO_CHANNEL_END)
    end = cursor + len(SUBEVENT_END)
    if data[cursor:end] != SUBEVENT_END:
        return None
    return end, channels


def has_raw4(data, start: int = 0) -> bool:
    """Recognize a first RAW4 section even if its event header was lost."""
    if data[start:start + 4] == TIMESTAMP_MARKER:
        start += TIMESTAMP_PACKET_LEN
    if data[start:start + len(SUBEVENT_START)] != SUBEVENT_START:
        start += len(EVENT_HEADER)
    raw = start + SUBEVENT_HEADER_LEN
    return data[raw:raw + 4] == RAW4_MARKER


def raw4_subevents(data, start: int) -> list[tuple[int, int]]:
    """Walk one RAW4 acquisition from its event header without resynchronizing."""
    if data[start:start + 4] != EVENT_HEADER:
        raise ValueError("Missing RAW4 event header")
    cursor = start + len(EVENT_HEADER)
    spans = []
    first_serial = _decode_le_u32(data[cursor + 16:cursor + 20])
    while True:
        packet = cursor
        if data[packet:packet + 12] != SUBEVENT_START + b"\x00\xcc\xcc\xfc":
            raise ValueError("Missing or noncontiguous RAW4 subevent header")
        number = _decode_le_u32(data[packet + 12:packet + 16])
        serial = _decode_le_u32(data[packet + 16:packet + 20])
        if number != len(spans) or number >= 100:
            raise ValueError("Noncontiguous RAW4 subevent numbers")
        if serial != ((first_serial + number) & 0xffffffff):
            raise ValueError("Noncontiguous RAW4 packet serials")
        cursor += SUBEVENT_HEADER_LEN
        if number == 0:
            if data[cursor:cursor + 4] != RAW4_MARKER:
                raise ValueError("Expected RAW4 in subevent zero")
            cursor = raw_window_end(data, cursor)
        layout = peak_layout(data, cursor)
        if layout is None:
            raise ValueError("Malformed RAW4 peak framing or subevent trailer")
        cursor = layout[0]
        last = data[cursor:cursor + 4] == EVENT_END
        packet_start = start if number == 0 else packet
        packet_end = cursor + len(EVENT_END) if last else cursor
        if packet_end - packet_start > _MAX_UDP_PAYLOAD:
            raise ValueError("RAW4 subevent exceeds UDP payload limit")
        spans.append((packet, cursor))
        if last:
            return spans


def _subevent_spans(data, cursor):
    """Use record widths for current packets. Retain archived layouts for recovery."""
    while True:
        start = data.find(SUBEVENT_START, cursor)
        if start == -1:
            return
        content = _subevent_content_start(data, start)
        layout = peak_layout(data, content)
        if layout is None:
            raw = start + SUBEVENT_HEADER_LEN
            if data[raw:raw + 4] == RAW4_MARKER:
                raise ValueError("Malformed RAW4 peak framing or subevent trailer")
            trailer = data.find(SUBEVENT_END, content)
            if trailer == -1:
                return
            cursor = trailer + len(SUBEVENT_END)
        else:
            cursor = layout[0]
        yield start, cursor, layout is not None


def find_event_trailer(data, start: int) -> int:
    """Require an event trailer immediately after a complete subevent."""
    if has_raw4(data, start):
        return raw4_subevents(data, start)[-1][1] - len(SUBEVENT_END)
    cursor = start + len(EVENT_HEADER)
    for packet, end, _ in _subevent_spans(data, cursor):
        if packet != cursor:
            # A missing subevent header must not swallow the next intact frame.
            gap_trailer = data.find(FULL_EVENT_TRAILER, cursor, packet)
            if gap_trailer != -1:
                return gap_trailer
        if data[end:end + len(EVENT_END)] == EVENT_END:
            return end - len(SUBEVENT_END)
        cursor = end
    return -1


def iter_subevent_matches(data, cursor: int = 0) -> Iterator[tuple[int, int]]:
    """Yield subevent offsets, skipping in-band RAW1, RAW4 and peak markers."""
    for start, end, _ in _subevent_spans(data, cursor):
        yield start, end


def iter_event_matches(data, start_offset: int = 0) -> Iterator[tuple[int, int]]:
    """Yield `(start, end)` offsets for events in a byte string or memory map."""
    cursor = start_offset
    data_len = len(data)
    while cursor < data_len:
        if has_raw4(data, cursor):
            # Never promote a sample-shaped event header from a damaged RAW4 frame.
            start = cursor + TIMESTAMP_PACKET_LEN if data[cursor:cursor + 4] == TIMESTAMP_MARKER else cursor
            end = raw4_subevents(data, start)[-1][1] + len(EVENT_END)
            yield cursor, end
            cursor = end
            continue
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
        if subevent.startswith(RAW4_MARKER, SUBEVENT_HEADER_LEN):
            raise ValueError("Cannot synthesize framing for a RAW4 acquisition")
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

    if has_raw4(payload):
        if raw4_subevents(payload, 0)[-1][1] + len(EVENT_END) != len(payload):
            raise ValueError("Unexpected bytes after RAW4 event trailer")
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
    for subevent_start, end, structured in _subevent_spans(frame, cursor):
        if subevent_start != cursor:
            return False
        if not structured and frame.find(SUBEVENT_START, _subevent_content_start(frame, subevent_start), end) != -1:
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
    raw4: bool = False
    error: str | None = None

    def _raw4_acquisitions(self, data, offset):
        """Require full byte coverage and continuous serials, including wraparound."""
        cursor = offset
        next_serial = None
        while cursor < len(data):
            start = cursor
            if data[start:start + 4] == TIMESTAMP_MARKER:
                start += TIMESTAMP_PACKET_LEN
            try:
                spans = raw4_subevents(data, start)
                serial = _decode_le_u32(data[start + 20:start + 24])
                if next_serial is not None and serial != next_serial:
                    raise ValueError("Noncontiguous RAW4 acquisition serials")
            except ValueError as exc:
                self.error = f"{exc} at byte {cursor}"
                self.malformed_frames += 1
                break
            next_serial = (serial + len(spans)) & 0xffffffff
            end = spans[-1][1] + len(EVENT_END)
            self.frames += 1
            yield data[cursor:end]
            cursor = end
        self.tail_bytes = len(data) - cursor

    def acquisitions(self, data, offset: int) -> Iterator[bytes]:
        """Yield logical acquisitions and retain framing statistics for the consumed stream."""
        if self.raw4 or has_raw4(data, offset):
            self.raw4 = True
            yield from self._raw4_acquisitions(data, offset)
            return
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
        if self.error:
            warnings.append(self.error)
        if not self.frames:
            warnings.append("No complete framed acquisitions")
        if self.recovered:
            warnings.append("Recovered acquisitions using subevent counter resets")
        if self.splits:
            warnings.append("Split framed acquisitions at subevent counter resets")
        if self.unframed_bytes or self.tail_bytes or self.malformed_frames:
            warnings.append("Framing gaps, malformed frames, or a truncated final acquisition")
        return warnings
