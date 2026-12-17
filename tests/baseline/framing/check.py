"""Compare the production decoder and event RTL against captured little-endian words."""
import hashlib
import json
import struct
import sys
from pathlib import Path

from python_analysis.event_utils import iter_event_bytes, split_logical_events_on_subevent_reset
from python_analysis.hex_check_classes import Event


def pack(*words):
    return struct.pack(f"<{len(words)}I", *words)


def decode(data):
    frames = list(iter_event_bytes(data))
    assert frames == [data], "event boundaries disagree"
    assert split_logical_events_on_subevent_reset(data) == frames, "unexpected subevent number reset"
    return Event(1, data)


def area_wire_fields(area):
    if hasattr(area, "full_integral_raw"):
        full, partial = area.full_integral_raw, area.partial_integral_raw
        # Older exports used unsigned aliases. Compare the same 32 wire bits
        # when the decoder exposes signed integrals instead.
        aliases = (area.area_total & 0xffffffff, area.area_begin_to_max & 0xffffffff)
        assert aliases == (full, partial), "peak-area aliases disagree with wire semantics"
    else:
        # The original decoder assigned word 2 to area_begin_to_max and word 3 to area_total.
        full, partial = area.area_begin_to_max, area.area_total
    return (area.max_peak, full, partial, area.time_trig_to_max, area.time_trig_to_begin, area.time_trig_to_end)


def verify_peaks(subevent):
    rows = []
    for ch in subevent.channels:
        assert ch.channel_number == len(rows)+1 and ch.raw_data_length == 0
        heights = [(p.position, p.time_ns, p.height) for p in ch.peak_height_list]
        areas = [area_wire_fields(a) for a in ch.peak_area_list]
        expected_count = 0 if ch.channel_number == 4 else 80
        assert len(heights) == len(areas) == expected_count
        rows.append((heights, areas))
    assert rows[0][0][0] == (3, 77816, -120)
    assert rows[0][1][0] == (63630, 4294904440, 4294960716, 77820, 77808, 77872)
    digest = hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
    assert digest == '753722ca16d00ab247e12d66b212cb56bee55bbb2c5e5aabdee83bf4c59645d1', f"height/area field, value, or channel ordering changed: {digest}"


def main(mode):
    sub = Path(__file__).with_name("v28_4_subevent.bin").read_bytes()
    assert hashlib.sha256(sub).hexdigest() == "e7eaf2f0c4f71e878041db9baf657e645d0809c38bc26a577ac47cbf71b94004"
    header = pack(0xffffffff)
    end = pack(0xfcfcfcfc)
    # Captured event words 0..4 are subevent marker, endian, card, sub-ID and event number.
    payload = sub[20:-4]
    empty = pack(0xefefefef)
    for channel in range(3, -1, -1):
        empty += pack(0xee00eeee | channel << 16, 0xaaaaaaaa, 0xcccccccc, 0xcececece,
                      0xdddddddd, 0xdededede, 0xbbbbbbbb, 0xecececec)
    empty += pack(0xedededed)
    if mode == "capture":
        event = decode(header + sub + end)
        assert event.event_number == 137103 and len(event.sub_events) == 1
        assert event.sub_events[0].sub_event_number == 0
        verify_peaks(event.sub_events[0])
        # A .dat may stop in the middle of a subevent or lack an event delimiter
        # between acquisition groups. Use the same boundary/recovery API as HexCheck.
        second = sub[:12] + pack(1,137104) + empty + sub[-4:]
        joined = header + sub + second + end
        assert [s.sub_event_number for s in decode(joined).sub_events] == [0,1]
        assert list(iter_event_bytes(joined[:-4])) == []
        split = split_logical_events_on_subevent_reset(header + sub + second + sub + end)
        assert split == [joined, header + sub + end]
        print("PASS captured v28.4 subevent 0: all fields of 240 heights and 240 areas, three active channels")
        print("PASS decoder multi-subevent numbering, truncated tail and missing header recovery")
        return
    if mode == "input":
        with open("payload.hex", "w") as words:
            for word, in struct.iter_unpack("<I", payload + empty):
                print(f"{word:08x}", file=words)
        return
    if mode not in ("output", "single"):
        raise ValueError(mode)
    actual = b"".join(pack(int(line, 16)) for line in Path("event.hex").read_text().splitlines())
    expected = header + sub[:12] + pack(0,1) + payload + sub[-4:]
    if mode == "single":
        expected += end + header
    expected += sub[:12] + pack(int(mode == "output"),2) + empty + sub[-4:] + end
    assert actual == expected, "RTL event differs from captured/specified 32-bit wire words"
    if mode == "single":
        frames = list(iter_event_bytes(actual))
        assert len(frames) == 2 and b"".join(frames) == actual
        first, second = [decode(frame) for frame in frames]
        assert [first.event_number, second.event_number] == [1,2]
        assert [len(e.sub_events) for e in (first, second)] == [1,1]
        assert [e.sub_events[0].sub_event_number for e in (first, second)] == [0,0]
        verify_peaks(first.sub_events[0])
        assert second.total_peak_height_counts == second.total_peak_area_counts == [0,0,0,0]
        print(f"PASS event RTL to decoder: {len(actual)//4} words across two triggers, populated and empty payloads")
        return
    event = decode(actual)
    assert event.event_number == 1 and [s.sub_event_number for s in event.sub_events] == [0,1]
    verify_peaks(event.sub_events[0])
    assert sum(c.height_counts + c.area_counts + c.raw_data_length for c in event.sub_events[1].channels) == 0
    print(f"PASS event RTL to decoder: {len(actual)//4} words, two subevents, reference payload then empty channels")


if __name__ == "__main__":
    main(sys.argv[1])
