"""Configure and verify the FMC0 carrier route and capture profile."""

import re
import subprocess
import sys
import time
from pathlib import Path

import adc_trigger_settings
from fmc228_monitor import open_monitor, read_register, read_spi, require_stream_off


BOARD = "192.168.40.245"
RECEIVER = "192.168.40.2"
UDP_PORT = 48879
BOARD_SECONDS = 0xc0000020
MUX_ROWS = (
    bytes.fromhex("8b 40 00 00 00 00 00 00 40 88 81 40 88 40 40 40"),
    bytes.fromhex("40 00 8c 8d 40 00 00 00 00 00 84 00 40 40 80 00"),
)


def wait_until(check, timeout, error):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
    raise RuntimeError(error)


def wait_bridge(command):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        status = read_register(command, 0xc0000004, trace=False)
        if not status & 0x80000000:
            return status
    raise RuntimeError("I2C bridge remained busy")


def bridge(command, operation):
    command(f"poke c0000004 {operation:x}")
    if wait_bridge(command) & 0x40000000:
        raise RuntimeError(f"I2C bridge NACK for {operation:x}")


def set_mux_rows(command):
    wait_bridge(command)
    for index, row in enumerate(MUX_ROWS):
        for offset in range(0, 16, 4):
            word = int.from_bytes(row[offset:offset + 4], "little")
            command(f"poke {0xc0000100 + offset:08x} {word:08x}")
        bridge(command, 0x10b0 + 2 * index)
        bridge(command, 0x10b1 + 2 * index)
        observed = b"".join(read_register(command, 0xc0000200 + offset).to_bytes(4, "little")
                            for offset in range(0, 16, 4))
        if observed != row:
            raise RuntimeError(f"MUX{index} expected {row.hex(' ')}, read {observed.hex(' ')}")
        print(f"MUX{index} verified: {observed.hex(' ')}", flush=True)


def clocks_locked(command):
    pll1 = read_spi(command, "lmk", 0x182)
    pll2 = read_spi(command, "lmk", 0x183)
    holdover = read_spi(command, "lmk", 0x188) & 0x10
    if not (pll1 & pll2 & 2) or holdover:
        return False
    # The FPGA slave PLL must be locked and measuring the Synth0 sister output on FPCLKA.
    return (read_register(command, 0xc0000000) & 0x48000000 == 0x48000000
            and bool(read_spi(command, "hmc", 0x12) & 2))


def at_carrier_rate(command):
    frequencies = {name: int(mhz) * 1_000_000 + int(hz) for name, mhz, hz in re.findall(
        r"^\s*(\S+)\s*:\s*(\d+)\.(\d+) MHz\s*$", command("freq"), re.MULTILINE)}
    carrier = frequencies.get("bcoclk*", 0)
    # On this station the FPGA-local fallback instead produces about 40,000,001 counts.
    return abs(carrier - 40_001_616) <= 100 and all(
        abs(frequencies.get(name, 0) - 6.25 * carrier) <= 50 for name in ("dclkout0", "dclkout2"))


def wait_for_carrier_rate(command):
    # The FPGA updates freq at the seconds tick. Discard the first window, which
    # can straddle setup. A freq read that itself spans a tick is also ambiguous.
    seconds = read_register(command, BOARD_SECONDS, trace=False)
    first_window = True
    consecutive = 0
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        observed = read_register(command, BOARD_SECONDS, trace=False)
        if observed == seconds:
            continue
        elapsed = (observed - seconds) & 0xffffffff
        seconds = observed
        if first_window or elapsed != 1:
            first_window = False
            consecutive = 0
            continue
        ready = clocks_locked(command) and at_carrier_rate(command)
        if read_register(command, BOARD_SECONDS, trace=False) != seconds:
            ready = False
        consecutive = consecutive + 1 if ready else 0
        if consecutive == 3:
            return
    raise RuntimeError("FMC0 did not settle at the carrier rate")


def configure(command, load_carrier_pll):
    if not re.search(rf"^ip addr {re.escape(BOARD)}\b", command("ip"), re.MULTILINE):
        raise RuntimeError("Serial monitor did not identify the UEM crate")
    require_stream_off(command)
    adc_trigger_settings.write_settings(adc_trigger_settings.SETTINGS_UNVERIFIED)

    set_mux_rows(command)
    command(f"arp {RECEIVER}")
    arp_entry = re.compile(rf"^\d+[ \t]+{re.escape(RECEIVER)}[ \t]+", re.MULTILINE)
    wait_until(lambda: arp_entry.search(command("arp", trace=False)), 3,
               f"FPGA ARP table did not learn {RECEIVER}")
    load_carrier_pll()

    command("setup lmk")
    command("setup hmc")
    wait_until(lambda: clocks_locked(command), 10, "FMC0 clock chips did not lock")
    for chip in ("adc0", "adc1"):
        if "Lane sync:" not in command(f"setup {chip}"):
            raise RuntimeError(f"Monitor did not initialize the {chip} JESD link")

    adc_trigger_settings.apply_settings(command)
    # The old shell enabled fast detect. Retain this write after the thresholds.
    for chip in ("adc0", "adc1"):
        command(f"wspi {chip} 245 1")
        if read_spi(command, chip, 0x245) != 1:
            raise RuntimeError(f"{chip} fast-detect enable did not verify")
    command(f"stream {RECEIVER} {UDP_PORT} off")

    wait_for_carrier_rate(command)
    command("wspi lmk 150 13")
    if read_spi(command, "lmk", 0x150) != 0x13 or not clocks_locked(command):
        raise RuntimeError("Carrier lock or automatic holdover configuration did not verify")
    for address in (0xcf000020, 0xcf000024):
        if read_register(command, address) & 0x80000001 != 0x80000000:
            raise RuntimeError(f"JESD link at {address:08x} is not ready")
    require_stream_off(command, RECEIVER, UDP_PORT)
    adc_trigger_settings.record_settings()
    print("FMC0 carrier reference, holdover and capture settings verified", flush=True)


def load_carrier_pll():
    code = Path(__file__).resolve().parent
    with (code / "pll_config.txt").open() as table:
        result = subprocess.run([str(code / "amc502_pll"), BOARD], stdin=table,
                                stderr=subprocess.PIPE, text=True, check=True, timeout=60)
        if result.stderr.strip():
            raise RuntimeError(result.stderr.strip())


if __name__ == "__main__":
    try:
        with open_monitor() as monitor:
            configure(monitor, load_carrier_pll)
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.exit(f"Carrier setup failed: {exc}. Keep acquisition stopped and inspect the log.")
