#!/usr/bin/env python3
"""Upload one 512-sample signed i16le waveform or select a slot on the replay candidate.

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
STREAM = 0xC1000070
BANNER = "Purdue debug monitor 1.05 - AMC502+XAUI+FMC228(1) version."


def image_words(blob):
    """Return 256 alternating low/high writes in time order, preserving every bit."""
    if len(blob) != 1024:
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
        f"UEM identity 55454d31 firmware 001d000d build {build:08x} format 00000002 capabilities 000001ff"
    )
    if (
        reply.count("Purdue debug monitor ") != 1
        or BANNER not in reply.splitlines()
        or reply.count("UEM identity ") != 1
        or identity not in reply.splitlines()
    ):
        raise RuntimeError("Expected the specified v29.13 replay build and monitor 1.05")
    if read(command, STATUS) >> 24 != 0x52:
        raise RuntimeError("Missing replay register signature")


def check_stopped(command):
    require_stream_off(command)
    if read(command, STREAM) & 0x00C10000 or wait_idle(command, CONFIG, 8) & 16:
        raise RuntimeError("Gate, reset or stream still active")


def select(command, slot):
    if slot is not None and (type(slot) is not int or slot not in range(4)):
        raise ValueError("Slot must be 0..3")
    check_stopped(command)
    mode = 0 if slot is None else 4 + slot
    if slot is not None:
        status = read(command, STATUS)
        if status & 7 or not status & (0x100 << slot):
            raise RuntimeError("Busy, failed or incomplete upload")
        if not 1 <= read(command, GATE) <= 126:
            raise RuntimeError("Replay requires 1..126 gate ticks, 126 for the entire image")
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


def upload(command, slot, blob):
    if type(slot) is not int or slot not in range(4):
        raise ValueError("Slot must be 0..3")
    words = image_words(blob)
    require_disarmed(command)
    if read(command, STATUS) & 1:
        raise RuntimeError("Incomplete transfer, abort explicitly before retry")
    crc = zlib.crc32(blob)
    write(command, STATUS, slot)
    for index, (address, value) in enumerate(words):
        # A monitor round trip is normally much longer than 32 bus cycles.
        status = wait_idle(command, STATUS, 2)
        if (status & 0xFFFFF0FF) != (0x52000001 | slot << 6 | index << 12) or status & (0x100 << slot):
            raise RuntimeError(f"Upload rejected before half {index}, check slot and status")
        write(command, address, value)
    status = wait_idle(command, STATUS, 2)
    if status & 0xFFFFF0FF != (0x52100001 | slot << 6) or read(command, CRC) != crc:
        raise RuntimeError("Upload length or CRC mismatch, slot left invalid")
    write(command, CRC, crc)
    final = read(command, STATUS)
    if (
        final & 0xFFFFF0FF != (0x52100000 | slot << 6)
        or not final & (0x100 << slot)
        or read(command, MODE) != 0
    ):
        raise RuntimeError("Commit or disarmed state not confirmed")
    return {"slot": slot, "crc32": f"{crc:08x}", "sha256": hashlib.sha256(blob).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=lambda value: int(value, 16), required=True)
    actions = parser.add_subparsers(required=True, dest="action")
    for action in ("status", "disarm", "abort"):
        actions.add_parser(action)
    actions.add_parser("arm").add_argument("slot", type=int, choices=range(4))
    load = actions.add_parser("upload")
    load.add_argument("slot", type=int, choices=range(4))
    load.add_argument("file", type=Path)
    args = parser.parse_args()
    if args.action == "upload":
        blob = args.file.read_bytes()
        image_words(blob)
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
            source=f"slot-{mode & 3}" if mode & 4 else "live",
            gate_ticks=read(command, GATE),
            status=f"{read(command, STATUS):08x}",
        )
        print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
