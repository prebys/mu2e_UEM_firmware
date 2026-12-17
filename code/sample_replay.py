#!/usr/bin/env python3
"""Upload 1 to 64 consecutive 512-sample i16le slots or select the start of a replay gate.

No command starts a stream, changes the trigger, or changes the gate. Slot
contents are volatile. Upload and arming are separate, verified operations.
"""

import argparse
import hashlib
import json
import re
import struct
import time
import zlib
from pathlib import Path

from fmc228_monitor import open_monitor, read_register, require_stream_off

GATE = 0xCF000044
CONFIG = 0xCF0000BC
MODE = 0xCF0000C0
STATUS = 0xCF0000C4
LOW = 0xCF0000C8
HIGH = 0xCF0000CC
CRC = 0xCF0000D0
READY_LOW = 0xCF0000D4
READY_HIGH = 0xCF0000D8
SLOTS = 64
SLOT_BYTES = 1024
ENABLE = 0x40
STREAM = 0xC1000070
BANNER = "Purdue debug monitor 1.05 - AMC502+XAUI+FMC228(1) version."


def image_words(blob):
    """Return 256 alternating low/high writes in time order, preserving every bit."""
    if len(blob) != SLOT_BYTES:
        raise ValueError("Expected 512 signed little-endian 16-bit transport samples")
    return [(HIGH if i % 2 else LOW, value) for i, (value,) in enumerate(struct.iter_unpack("<I", blob))]


def read(command, address):
    return read_register(command, address, trace=False)


def write(command, address, value):
    response = command(f"poke {address:08x} {value:08x}", trace=False)
    found = re.findall(rf"^{address:08x} = [0-9a-f]+ <-- ([0-9a-f]+)$", response, re.MULTILINE)
    if len(found) != 1 or int(found[0], 16) != value:
        raise RuntimeError(f"Missing write acknowledgement at {address:08x}")


def wait_idle(command, address, mask):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        value = read(command, address)
        if not value & mask:
            return value
    raise RuntimeError(f"Timeout at {address:08x}, check clocks and readback")


def verify_board(command, build):
    if not 0 < build <= 0x7FFFFFFF:
        raise ValueError("An assigned 31-bit build ID is required")
    reply = command("ver", trace=False).replace("\r", "")
    identity = (
        f"UEM identity 55454d31 firmware 001d000e build {build:08x} format 00000002 capabilities 000003ff"
    )
    if (
        reply.count("Purdue debug monitor ") != 1
        or BANNER not in reply.splitlines()
        or reply.count("UEM identity ") != 1
        or identity not in reply.splitlines()
    ):
        raise RuntimeError("Expected the specified v29.14 replay build and monitor 1.05")
    if read(command, STATUS) >> 24 != 0x52:
        raise RuntimeError("Missing replay register signature")


def check_stopped(command):
    require_stream_off(command)
    if read(command, STREAM) & 0x00C10000 or wait_idle(command, CONFIG, 8) & 16:
        raise RuntimeError("Gate, reset or stream still active")


def ready_mask(command):
    return read(command, READY_LOW) | (read(command, READY_HIGH) << 32)


def validate_range(slot, count):
    if type(slot) is not int or slot < 0 or count < 1 or slot + count > SLOTS:
        raise ValueError("Replay must fit within slots 0..63 without wrapping")


def select(command, slot):
    if slot is not None:
        validate_range(slot, 1)
    check_stopped(command)
    mode = 0 if slot is None else ENABLE | slot
    if slot is not None:
        ticks = read(command, GATE)
        if not 1 <= ticks <= 8190:
            raise RuntimeError("Replay requires 1..8190 gate ticks")
        count = 1 + (ticks + 1) // 128  # last valid quartet is ticks + 1
        validate_range(slot, count)
        needed = ((1 << count) - 1) << slot
        if read(command, STATUS) & 7 or ready_mask(command) & needed != needed:
            raise RuntimeError("Busy, failed or incomplete upload in the requested range")
    write(command, MODE, mode)
    if wait_idle(command, CONFIG, 8) & 0x30 or read(command, MODE) != mode:
        raise RuntimeError("Mode change rejected or readback mismatch")


def require_disarmed(command):
    check_stopped(command)
    if read(command, MODE) or wait_idle(command, STATUS, 2) & 8:
        raise RuntimeError("Disarm before changing RAM")


def abort(command):
    require_disarmed(command)
    write(command, STATUS, 0xFFFFFFFF)
    if read(command, STATUS) & 7:
        raise RuntimeError("Upload abort not confirmed")


def upload_slot(command, slot, blob):
    """Commit a single slot only after its 256 half-words and CRC have verified."""
    words = image_words(blob)
    validate_range(slot, 1)
    require_disarmed(command)
    if read(command, STATUS) & 1:
        raise RuntimeError("Incomplete transfer, abort explicitly before retry")
    crc = zlib.crc32(blob)
    write(command, STATUS, slot)
    base = 0x52000000 | (slot << 4)
    for index, (address, value) in enumerate(words):
        status = wait_idle(command, STATUS, 2)
        if status != (base | 1 | index << 12):
            raise RuntimeError(f"Upload rejected at slot {slot}, half {index}")
        write(command, address, value)
    full = base | (256 << 12)
    if wait_idle(command, STATUS, 2) != full | 1 or read(command, CRC) != crc:
        raise RuntimeError(f"Length or CRC mismatch on slot {slot}, slot left invalid")
    write(command, CRC, crc)
    if read(command, STATUS) != full or not ready_mask(command) & (1 << slot) or read(command, MODE) != 0:
        raise RuntimeError(f"Commit or disarmed state not confirmed on slot {slot}")
    return f"{crc:08x}"


def slot_count(slot, blob):
    count, remainder = divmod(len(blob), SLOT_BYTES)
    if remainder:
        raise ValueError("Supply complete 512-sample slots. Pad the last slot with the desired pedestal.")
    validate_range(slot, count)
    return count


def upload(command, slot, blob):
    # Validate the complete extent before overwriting any previous waveform.
    count = slot_count(slot, blob)
    checksums = []
    for i in range(count):
        image = blob[i * SLOT_BYTES : (i + 1) * SLOT_BYTES]
        checksums.append(upload_slot(command, slot + i, image))
    return {
        "slot": slot,
        "slots": count,
        "samples": len(blob) // 2,
        "full_gate_ticks": count * 128 - 2,
        "slot_crc32": checksums,
        "crc32": f"{zlib.crc32(blob):08x}",
        "sha256": hashlib.sha256(blob).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=lambda value: int(value, 16), required=True)
    actions = parser.add_subparsers(required=True, dest="action")
    for action in ("status", "disarm", "abort"):
        actions.add_parser(action)
    actions.add_parser("arm").add_argument("slot", type=int, choices=range(SLOTS), metavar="SLOT")
    load = actions.add_parser("upload")
    load.add_argument("slot", type=int, choices=range(SLOTS), metavar="SLOT")
    load.add_argument("file", type=Path)
    args = parser.parse_args()
    if args.action == "upload":
        blob = args.file.read_bytes()
        slot_count(args.slot, blob)
    with open_monitor() as command:
        verify_board(command, args.build)
        result = {"build": f"{args.build:08x}", "action": args.action, "channel": 4}
        if args.action == "upload":
            result.update(upload(command, args.slot, blob))
        elif args.action == "abort":
            abort(command)
        elif args.action in ("disarm", "arm"):
            select(command, getattr(args, "slot", None))
        mode = read(command, MODE)
        result.update(
            source=f"slot-{mode & 63}" if mode & ENABLE else "live",
            ready=f"{ready_mask(command):016x}",
            gate_ticks=read(command, GATE),
            status=f"{read(command, STATUS):08x}",
        )
        print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
