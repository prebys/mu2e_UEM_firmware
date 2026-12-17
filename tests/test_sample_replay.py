"""Replay monitor protocol tests, with no serial connection."""

import struct
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
import sample_replay as ram


class Monitor:
    def __init__(self):
        self.reg = {
            ram.STATUS: 0x52000000,
            ram.READY_LOW: 15,
            ram.READY_HIGH: 0,
            ram.MODE: 0,
            ram.CONFIG: 0,
            ram.STREAM: 0,
            ram.GATE: 126,
            ram.CRC: 0,
        }
        self.banner = (
            ram.BANNER + "\nUEM identity 55454d31 firmware 001d000e build 12345678 "
            "format 00000002 capabilities 000003ff\n"
        )
        self.images = {}
        self.writes = []
        self.blob = bytearray()
        self.corrupt = False
        self.drop = False
        self.reject = False

    def __call__(self, line, *, trace=True):
        if line == "ver":
            return self.banner
        if line == "stream":
            return "192.168.40.250 10001-->10002 off\n"
        op, addr, *args = line.split()
        reg = int(addr, 16)
        before = self.reg.get(reg, 0xF8F8F8F8)
        reply = f"{addr} = {before:08x}"
        if op == "peek":
            return reply + "\n"
        assert op == "poke"
        value = int(args[0], 16)
        self.writes.append((reg, value))
        if reg == ram.STATUS:
            if value == 0xFFFFFFFF:
                self.reg[reg] &= ~7
            else:
                self.blob.clear()
                self.slot = value
                self.mask = ram.READY_LOW if value < 32 else ram.READY_HIGH
                self.reg[self.mask] &= ~(1 << (value % 32))
                self.reg[reg] = 0x52000001 | value << 4
        elif reg in (ram.LOW, ram.HIGH):
            assert reg == (ram.HIGH if len(self.blob) % 8 == 4 else ram.LOW)
            if not self.drop:
                self.blob.extend(struct.pack("<I", value))
                self.reg[ram.CRC] = zlib.crc32(self.blob) ^ self.corrupt
                self.reg[ram.STATUS] += 4096
        elif reg == ram.CRC:
            assert len(self.blob) == 1024 and self.reg[ram.CRC] == value
            self.reg[ram.STATUS] &= ~1
            self.reg[self.mask] |= 1 << (self.slot % 32)
            self.images[self.slot] = bytes(self.blob)
        elif reg == ram.MODE:
            if self.reject:
                self.reg[ram.CONFIG] = 0x22
            else:
                self.reg[reg] = value
        else:
            raise AssertionError(f"Unexpected write to {addr}")
        return reply + f" <-- {value:08x}\n"


class ReplayTest(unittest.TestCase):
    blob = struct.pack("<512h", *([-32768, -1120, -1, 32767] * 128))

    def test_slots(self):
        for slot in range(64):
            monitor = Monitor()
            ram.verify_board(monitor, 0x12345678)
            result = ram.upload(monitor, slot, self.blob)
            self.assertEqual(monitor.blob, self.blob)
            self.assertEqual(result["crc32"], f"{zlib.crc32(self.blob):08x}")
            self.assertEqual(monitor.reg[ram.MODE], 0)
            ram.select(monitor, slot)
            self.assertEqual(monitor.reg[ram.MODE], slot + 64)
            with self.assertRaises(RuntimeError):
                ram.upload(monitor, slot, self.blob)
            ram.select(monitor, None)
            self.assertEqual(monitor.reg[ram.MODE], 0)

    def test_full_image(self):
        monitor = Monitor()
        data = b"".join(struct.pack("<256I", *range(i * 256, (i + 1) * 256)) for i in range(64))
        result = ram.upload(monitor, 0, data)
        self.assertEqual(result["full_gate_ticks"], 8190)
        self.assertEqual(result["samples"], 32768)
        self.assertEqual(b"".join(monitor.images.values()), data)
        self.assertEqual(result["slot_crc32"], [f"{zlib.crc32(x):08x}" for x in monitor.images.values()])
        monitor.reg[ram.GATE] = 8190
        ram.select(monitor, 0)
        ram.select(monitor, None)
        with self.assertRaises(ValueError):
            ram.select(monitor, 1)
        monitor.reg[ram.READY_HIGH] &= ~1
        with self.assertRaises(RuntimeError):
            ram.select(monitor, 0)
        monitor.reg[ram.GATE] = 126
        ram.select(monitor, 31)
        ram.select(monitor, None)
        monitor.reg[ram.GATE] = 127
        with self.assertRaises(RuntimeError):
            ram.select(monitor, 31)

    def test_no_partial_overwrite(self):
        monitor = Monitor()
        for slot, image in [(63, self.blob * 2), (0, self.blob * 65), (1, self.blob + b"x")]:
            with self.assertRaises(ValueError):
                ram.upload(monitor, slot, image)
        self.assertFalse(monitor.writes)

    def test_identity(self):
        monitor = Monitor()
        for build in (0, 0x80000000, 12345):
            with self.assertRaises((ValueError, RuntimeError)):
                ram.verify_board(monitor, build)
        monitor.banner *= 2
        with self.assertRaises(RuntimeError):
            ram.verify_board(monitor, 0x12345678)
        self.assertFalse(monitor.writes)

    def test_reject_older_slot_protocol(self):
        monitor = Monitor()
        monitor.banner = monitor.banner.replace("001d000e", "001d000d").replace("000003ff", "000001ff")
        with self.assertRaises(RuntimeError):
            ram.verify_board(monitor, 0x12345678)
        self.assertFalse(monitor.writes)

    def test_prechecks(self):
        for reg, value in [
            (ram.MODE, 4),
            (ram.CONFIG, 16),
            (ram.STATUS, 0x52000F08),
            (ram.STREAM, 0x10000),
            (ram.STREAM, 0x400000),
            (ram.STREAM, 0x800000),
        ]:
            monitor = Monitor()
            monitor.reg[reg] = value
            with self.assertRaises(RuntimeError):
                ram.upload(monitor, 0, self.blob)
            self.assertFalse(monitor.writes)
        for slot, blob in [(64, self.blob), (-1, self.blob), (0, b""), (0, self.blob + b"x")]:
            with self.assertRaises(ValueError):
                ram.upload(Monitor(), slot, blob)

    def test_faults_leave_slot_invalid(self):
        for fault in ("corrupt", "drop"):
            monitor = Monitor()
            setattr(monitor, fault, True)
            with self.assertRaises(RuntimeError):
                ram.upload(monitor, 2, self.blob)
            self.assertNotIn(ram.CRC, [reg for reg, _ in monitor.writes])
            with self.assertRaises(RuntimeError):
                ram.select(monitor, 0)
            ram.abort(monitor)
            with self.assertRaises(RuntimeError):
                ram.select(monitor, 2)
            ram.select(monitor, 1)

    def test_mode_verification(self):
        monitor = Monitor()
        for gate in (0, 8191, 25000):
            monitor.reg[ram.GATE] = gate
            with self.assertRaises(RuntimeError):
                ram.select(monitor, 0)
        self.assertFalse(monitor.writes)
        monitor.reg[ram.GATE] = 126
        monitor.reject = True
        with self.assertRaises(RuntimeError):
            ram.select(monitor, 1)


if __name__ == "__main__":
    unittest.main()
