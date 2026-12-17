"""Exercise the actual event formatter, packet FIFO and GMII transmitter, offline."""
from pathlib import Path
import re
import struct
import subprocess
import sys
import zlib


def expected(gates, n, heights, areas, groups):
    for gate, inputs in enumerate(gates, 1):
        for subevent in range(n):
            words = [] if subevent else [0xFFFFFFFF]
            words.extend([0xFFFFFF00, 0xF1F2F3F4, 0xFCCCCC00, subevent, (gate - 1) * n + subevent + 1])
            if groups and not subevent:
                words.extend([0x52415731, groups << 16 | 3, 0])
                for i in range(groups):
                    lo = gate << 16 | i
                    words.extend([lo, lo ^ 0xFFFFFFFF])
                words.append(0xFEFEFEFE)
            words.append(0xEFEFEFEF)
            for channel in reversed(range(4)):
                h, a = inputs[channel]
                prefix = channel << 24 | gate << 20
                words.extend([0xEE00EEEE | channel << 16, 0xAAAAAAAA, 0xCCCCCCCC])
                words.extend(0x10000000 | prefix | i for i in
                             range(2 * subevent * heights, 2 * min(h, (subevent + 1) * heights)))
                words.extend([0xCECECECE, 0xDDDDDDDD])
                words.extend(0x20000000 | prefix | i for i in
                             range(6 * subevent * areas, 6 * min(a, (subevent + 1) * areas)))
                words.extend([0xDEDEDEDE, 0xBBBBBBBB, 0xECECECEC])
            words.extend([0xEDEDEDED, 0xFCFCFC00])
            if subevent == n - 1:
                words.append(0xFCFCFCFC)
            yield struct.pack(f"<{len(words)}I", *words)


def checksum(data):
    total = sum(word for (word,) in struct.iter_unpack("!H", data))
    while total > 0xFFFF:
        total = (total & 0xFFFF) + (total >> 16)
    return total


def check(gates, n, heights, areas, groups, stall, output):
    packets = list(expected(gates, n, heights, areas, groups))
    check_frames(packets, stall, output)


def check_frames(packets, stall, output):
    built = Path("builder.hex").read_text().splitlines()
    for i, (row, want) in enumerate(zip(built, packets, strict=True)):
        payload = b"".join(bytes.fromhex(row[j:j+8])[::-1] for j in range(0, len(row), 8))
        assert payload == want, ("formatter", i, len(payload), len(want))
    if stall:
        available = 65535 - sum(map(len, packets[:stall])) // 4
        assert f"STALL packets {stall} free {available}" in output, output
    frames = Path("wire.hex").read_text().splitlines()
    legal = [p for p in packets if len(p) <= 8160]
    for i, (row, want) in enumerate(zip(frames, legal, strict=True)):
        frame = bytes.fromhex(row)
        assert frame[:8] == b"\x55" * 7 + b"\xd5" and frame[20:22] == b"\x08\x00", i
        assert frame[50:-4] == want, ("GMII", i, len(frame) - 54, len(want))
        ip, udp = frame[22:42], frame[42:50]
        assert int.from_bytes(ip[2:4], "big") == len(want) + 28, (i, ip.hex())
        assert int.from_bytes(udp[4:6], "big") == len(want) + 8, (i, udp.hex())
        assert checksum(ip) == 0xFFFF, (i, ip.hex())
        assert checksum(ip[12:] + b"\x00\x11" + udp[4:6] + udp + want) == 0xFFFF, (i, udp.hex())
        assert zlib.crc32(frame[8:-4]) == int.from_bytes(frame[-4:], "little"), i
    assert "FIFO_FLUSH" not in output, output
    result = re.search(r"FRAMES (\d+) LOST (\d+) MIN_FREE (\d+) WAIT_CLOCKS (\d+)", output)
    assert result and int(result[1]) == len(legal) and int(result[2]) == len(packets) - len(legal), output
    print(f"{result[0]}, max built {max(map(len, packets))} B, all legal payloads byte exact")


def run(name, gates, n, heights, areas, groups=0, stall=0, losses=0):
    print(name, flush=True)
    Path("gates.txt").write_text("".join(" ".join(str(v) for pair in gate for v in pair) + "\n" for gate in gates))
    result = subprocess.run(
        [sys.argv[1], "-r", "--std=08", "-frelaxed-rules", "gmii_tb", f"-gsubevents={n}",
         f"-gheights={heights}", f"-gareas={areas}", f"-graw_groups={groups}",
         f"-gstall_at={stall}", f"-gexpected_losses={losses}", "--assert-level=error",
         "--ieee-asserts=disable-at-0", "--backtrace-severity=warning"],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False,
    )
    assert result.returncode == 0, result.stdout
    # The legacy CRC block sees an unknown input on the first reset edge.
    for line in result.stdout.splitlines():
        if "warning" in line.lower() and not ("@4ns:" in line and "NUMERIC_STD.TO_INTEGER" in line):
            raise AssertionError(result.stdout)
    check(gates, n, heights, areas, groups, stall, result.stdout)


def main():
    if not __debug__:
        raise RuntimeError("Run without Python assertion optimization")
    empty = ((0, 0),) * 4
    full = ((5000, 5000),) * 4
    run("RAW1 maximum 512 groups at 25/25", [((25, 25),) * 4], 1, 25, 25, 512)
    run("RAW1 192 groups at 50/50", [((50, 50),) * 4], 1, 50, 50, 192)
    run("IPv4 total length 8188", [((80, 80),) * 3 + ((24, 5),)], 1, 80, 80)
    run("8164-byte rejection then valid subevent", [((80, 80),) * 3 + ((31, 3),)], 2, 80, 80, losses=1)
    run("510 descriptors blocked in gate six, then two descriptor wraps", [empty] * 12, 100, 1, 1, stall=510)
    run("RAW1 next gate held at first header", [((1850, 1850),) * 4, empty], 37, 50, 50, 192, stall=37)
    run("Two full peak-only gates", [full] * 2, 100, 50, 50, stall=37)
    run("Two full RAW1 gates", [full] * 2, 100, 50, 50, 192, stall=37)
    print("PASS formatter, subevents, GMII data, IP/UDP lengths and checksums, Ethernet CRC and drain")


if __name__ == "__main__":
    main()
