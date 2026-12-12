"""Set the final clock routes and initialize FMC0 on the installed v29.1 image."""

import re
import subprocess
import sys
import time
from pathlib import Path


BOARD = "192.168.40.245"
RECEIVER = "192.168.40.2"
MUX_ROWS = (
    bytes.fromhex("8b 40 00 00 00 00 00 00 40 88 81 40 88 40 40 40"),
    bytes.fromhex("40 00 8c 8d 40 00 00 00 00 00 84 00 40 40 80 00"),
)


def read_hex(command, line, pattern):
    match = re.search(pattern, command(line), re.MULTILINE)
    if not match:
        raise RuntimeError(f"Missing readback for {line}")
    return int(match[1], 16)


def read_register(command, address):
    return read_hex(command, f"peek {address:08x}", rf"^{address:08x} = ([0-9a-f]+)\b")


def read_spi(command, chip, address):
    return read_hex(command, f"rspi {chip} {address:x}", rf"^\w+ 0x0*{address:x} = 0x([0-9a-f]+)\b")


def wait_bridge(command):
    deadline = time.monotonic() + 2
    while True:
        status = read_register(command, 0xc0000004)
        if not status & 0x80000000:
            return status
        if time.monotonic() >= deadline:
            raise RuntimeError("I2C bridge remained busy")


def bridge(command, operation):
    wait_bridge(command)
    command(f"poke c0000004 {operation:x}")
    if wait_bridge(command) & 0x40000000:
        raise RuntimeError(f"I2C bridge NACK for {operation:x}")


def set_mux_rows(command):
    for index, row in enumerate(MUX_ROWS):
        wait_bridge(command)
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


def carrier_ready(command):
    pll1 = read_spi(command, "lmk", 0x182)
    pll2 = read_spi(command, "lmk", 0x183)
    holdover = read_spi(command, "lmk", 0x188) & 0x10
    if not (pll1 & pll2 & 2) or holdover:
        return False
    # The FPGA slave PLL must be locked and measuring the Synth0 sister output on FPCLKA.
    if read_register(command, 0xc0000000) & 0x48000000 != 0x48000000:
        return False
    frequencies = {name: int(mhz) * 1_000_000 + int(hz) for name, mhz, hz in re.findall(
        r"^\s*(\S+)\s*:\s*(\d+)\.(\d+) MHz\s*$", command("freq"), re.MULTILINE)}
    carrier = frequencies.get("bcoclk*", 0)
    # On this station the FPGA-local fallback instead produces about 40,000,001 counts.
    return abs(carrier - 40_001_616) <= 100 and all(
        abs(frequencies.get(name, 0) - 6.25 * carrier) <= 50 for name in ("dclkout0", "dclkout2"))


def configure(command, load_carrier_pll):
    if not re.search(rf"^ip addr {re.escape(BOARD)}\b", command("ip"), re.MULTILINE):
        raise RuntimeError("Serial monitor did not identify the UEM crate")
    if not re.search(r"^\S+\s+\d+-->\d+ off\s*$", command("stream"), re.MULTILINE):
        raise RuntimeError("UDP streaming must be off before clock setup")

    set_mux_rows(command)
    command(f"arp {RECEIVER}")
    # Let the FPGA learn the DAQ host's address before the first UDP PLL write.
    for _ in range(10):
        if re.search(rf"^\d+[ \t]+{re.escape(RECEIVER)}[ \t]+", command("arp"), re.MULTILINE):
            break
        time.sleep(0.2)
    else:
        raise RuntimeError(f"FPGA ARP table did not learn {RECEIVER}")
    load_carrier_pll()
    for device in ("lmk", "hmc", "adc0", "adc1"):
        command(f"setup {device}")

    consecutive = 0
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        time.sleep(1.2)
        consecutive = consecutive + 1 if carrier_ready(command) else 0
        if consecutive == 3:
            break
    else:
        raise RuntimeError("FMC0 did not settle at the carrier rate")

    if not read_spi(command, "hmc", 0x12) & 2:
        raise RuntimeError("HMC835 is unlocked")
    for address in (0xcf000020, 0xcf000024):
        if read_register(command, address) & 0x80000001 != 0x80000000:
            raise RuntimeError(f"JESD link at {address:08x} is not ready")
    command("wspi lmk 150 13")
    if read_spi(command, "lmk", 0x150) != 0x13 or not carrier_ready(command):
        raise RuntimeError("Carrier lock or automatic holdover configuration did not verify")
    print("FMC0 carrier reference and loss-of-lock holdover verified", flush=True)


def load_carrier_pll():
    code = Path(__file__).resolve().parent
    with (code / "pll_config.txt").open() as table:
        result = subprocess.run([str(code / "amc502_pll"), BOARD], stdin=table,
                                stderr=subprocess.PIPE, text=True, check=True, timeout=60)
    if result.stderr.strip():
        raise RuntimeError(result.stderr.strip())


def main():
    import serial

    with serial.Serial("/dev/ttyUSB_FMC228", 115200, timeout=0.2, write_timeout=1, exclusive=True) as port:
        def command(line):
            port.reset_input_buffer()
            port.write((line + "\r").encode("ascii"))
            deadline = time.monotonic() + (15 if line.startswith("setup ") else 4)
            response = bytearray()
            while time.monotonic() < deadline:
                response.extend(port.read(port.in_waiting or 1))
                if response.endswith(b"$ "):
                    reply = response.decode("ascii", errors="replace").replace("\r", "")
                    print(f"$ {line}\n{reply}", flush=True)
                    if "???" not in reply:
                        return reply
                    break
            raise RuntimeError(f"Monitor command did not complete: {line}")

        configure(command, load_carrier_pll)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Carrier setup failed: {exc}. Inspect the log and restore with ./setup.sh original.")
