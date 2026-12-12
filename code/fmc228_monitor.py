"""Command and register readback for the FMC228 serial monitor."""

import re
import time
from contextlib import contextmanager


@contextmanager
def open_monitor():
    import serial

    with serial.Serial("/dev/ttyUSB_FMC228", 115200, timeout=0.2, write_timeout=1,
                       exclusive=True) as port:
        def command(line, *, trace=True):
            port.reset_input_buffer()
            port.write((line + "\r").encode("ascii"))
            deadline = time.monotonic() + (15 if line.startswith("setup ") else 4)
            response = bytearray()
            while time.monotonic() < deadline:
                response.extend(port.read(port.in_waiting or 1))
                if not response.endswith(b"$ "):
                    continue
                reply = response.decode("ascii", errors="replace").replace("\r", "")
                # Ignore a prompt from before this command's echo.
                if f"{line}\n" not in reply:
                    continue
                if trace or "???" in reply:
                    print(f"$ {line}\n{reply}", flush=True)
                if "???" not in reply:
                    return reply
                break
            raise RuntimeError(f"Monitor command did not complete: {line}")

        yield command


def read_hex(reply, line, pattern):
    match = re.search(pattern, reply, re.MULTILINE)
    if not match:
        raise RuntimeError(f"Missing readback for {line}")
    return int(match[1], 16)


def read_register(command, address, *, trace=True):
    line = f"peek {address:08x}"
    return read_hex(command(line, trace=trace), line, rf"^{address:08x} = ([0-9a-f]+)\b")


def read_spi(command, chip, address):
    line = f"rspi {chip} {address:x}"
    # The monitor labels both ADCs' readbacks ADC0.
    return read_hex(command(line), line, rf"^\w+ 0x0*{address:x} = 0x([0-9a-f]+)\b")


def require_stream_off(command, receiver=None, port=None):
    address = re.escape(receiver) if receiver else r"\S+"
    destination_port = str(port) if port else r"\d+"
    if not re.search(rf"^{address} +\d+-->{destination_port} off\s*$", command("stream"), re.MULTILINE):
        raise RuntimeError("UDP stream must be off with the expected destination")
