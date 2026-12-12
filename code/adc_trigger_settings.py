"""Apply the capture profile after the FMC228 chips and links are initialized."""

import os
import sys
from pathlib import Path

from fmc228_monitor import open_monitor, read_register, read_spi, require_stream_off


# Capture profile. See documentation_texts/trigger_settings.md for trigger modes.
trigger_setting = "FE"  # 7F external trigger, FE one fast detect, FD two fast detects
trigger_delay = 0x11E1A300  # peakfinding gate register
n_subevn = 100
waveform_length = 0  # waveform packets per subevent
peakfinding_thr = -100
n_peaks = 50

# Zero selects normal operation. ADC and JESD test modes are independent.
adc0_test_mode = 0
adc1_test_mode = 0
jesd0_test_mode = 0
jesd1_test_mode = 0
fpga_test_mode = 0

# ADC fast-detect thresholds and dwell register.
lower_threshold = 200
upper_threshold = 500
dwell_time = 4
adc0_fd_0 = True
adc0_fd_1 = True
adc1_fd_0 = True
adc1_fd_1 = True
adc0_invert = False
adc1_invert = False
adc1_b_disable = 0

peakhigh_count = n_peaks * 2
peakarea_count = n_peaks * 6


SETTINGS_FILE = Path(__file__).resolve().parent.parent / "socketudp/current_adc_settings.txt"
SETTINGS_UNVERIFIED = "FMC228 capture settings need setup and readback before taking data.\n"


def write_settings(text):
    # Replace the receiver's header as a unit, including when marking it unverified.
    temporary = SETTINGS_FILE.with_name(f".{SETTINGS_FILE.name}.{os.getpid()}")
    try:
        temporary.write_text(text)
        temporary.replace(SETTINGS_FILE)
    finally:
        temporary.unlink(missing_ok=True)


def record_settings():
    settings = {
        "Peakfinding Length": trigger_delay,
        "Number of subevents": n_subevn,
        "Raw Data Length": waveform_length,
        "Peakfinding Threshold": peakfinding_thr,
        "Peak height event count": peakhigh_count,
        "Peak area event count": peakarea_count,
        "FPGA Test Mode": fpga_test_mode,
    }
    write_settings("".join(f"{key}: {value}\n" for key, value in settings.items()))


def apply_settings(command):
    if n_subevn < 1:
        raise ValueError("At least one subevent is required")
    fpga_settings = {
        0xcf00003c: int(trigger_setting, 16),
        0xcf000044: trigger_delay,
        0xcf00004c: n_subevn - 1,
        0xcf000048: waveform_length + 1,
        0xcf000038: (fpga_test_mode << 24) | 1,
        0xcf000050: int.from_bytes(peakfinding_thr.to_bytes(2, "big", signed=True), "big"),
        0xcf000054: peakhigh_count - 1,
        0xcf000058: peakarea_count - 1,
    }
    thresholds = {
        0x249: lower_threshold & 0xff, 0x24a: (lower_threshold >> 8) & 0x1f,
        0x247: upper_threshold & 0xff, 0x248: (upper_threshold >> 8) & 0x1f,
        0x24b: dwell_time & 0xff, 0x24c: (dwell_time >> 8) & 0xff,
    }
    adc_settings = {
        "adc0": {0x550: adc0_test_mode, 0x573: jesd0_test_mode, **thresholds,
                 0x40: (0 if adc0_fd_0 else 0x07) | (0 if adc0_fd_1 else 0x38),
                 0x561: 5 if adc0_invert else 1},
        "adc1": {0x550: adc1_test_mode, 0x573: jesd1_test_mode, **thresholds,
                 0x40: (0 if adc1_fd_0 else 0x07) | (0 if adc1_fd_1 else 0x38),
                 0x561: 5 if adc1_invert else 1},
    }

    for address, value in fpga_settings.items():
        command(f"poke {address:08x} {value:x}")
        if read_register(command, address) != value:
            raise RuntimeError(f"FPGA capture setting did not verify at {address:08x}")

    for chip, settings in adc_settings.items():
        for address, value in settings.items():
            command(f"wspi {chip} {address:x} {value:x}")
            if read_spi(command, chip, address) != value:
                raise RuntimeError(f"{chip} capture setting did not verify at {address:x}")

    # Register 0x015 is channel-specific. Restore the broadcast selection after ADC1_B.
    command("wspi adc1 008 2")
    command(f"wspi adc1 015 {adc1_b_disable:x}")
    channel_setting = read_spi(command, "adc1", 0x015)
    command("wspi adc1 008 3")
    if channel_setting != adc1_b_disable or read_spi(command, "adc1", 0x008) != 3:
        raise RuntimeError("ADC1_B setting or ADC1 broadcast selection did not verify")


if __name__ == "__main__":
    try:
        with open_monitor() as monitor:
            require_stream_off(monitor)
            write_settings(SETTINGS_UNVERIFIED)
            apply_settings(monitor)
            record_settings()
    except (RuntimeError, OSError, ValueError) as exc:
        sys.exit(f"ADC settings failed: {exc}. Keep acquisition stopped and inspect the log.")
