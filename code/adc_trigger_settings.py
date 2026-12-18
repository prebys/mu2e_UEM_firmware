"""Apply the capture profile after the FMC228 chips and links are initialized."""

from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from fmc228_monitor import open_monitor, read_register, read_spi, require_stream_off


# Capture profile. See documentation_texts/trigger_settings.md for trigger modes.
trigger_setting = "FE"  # 7F external trigger, FE one fast detect, FD two fast detects
trigger_delay = 0x11E1A300  # peakfinding gate register
n_subevn = 100
waveform_length = 0  # Requested raw groups minus one, for the legacy register convention.
raw_adc_enabled = False
raw_adc_channel = 0
raw_adc_all_channels = False  # RAW4 requires enabled, selector zero and <=128 groups per ADC.
raw_adc_first_tick = 0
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
GATE_REGISTER = 0xcf000044
MAX_GATE_TICKS = 300_000_000
RAW_CONTROL = 0xcf00009c
RAW_FIRST_TICK = 0xcf0000a0
RAW_GROUPS = 0xcf000048
RAW_CONTROL_SIGNATURE = 0x52410000
RAW_CONTROL_BUSY = 8
RAW4_CONTROL = 0x11
PEAK_HEIGHT_LIMIT = 0xcf000054
PEAK_AREA_LIMIT = 0xcf000058
# The hardware stores each per-channel quota as a last-word index.
PACKET_QUOTA_WORDS = 1976


@dataclass(frozen=True)
class RawCaptureSettings:
    enabled: bool
    channel: int
    start_tick: int
    groups: int
    raw4: bool = False

    def __post_init__(self):
        if type(self.enabled) is not bool or type(self.raw4) is not bool:
            raise ValueError("Raw ADC enable and RAW4 selection must be boolean")
        if (any(type(v) is not int for v in (self.channel, self.start_tick, self.groups))
                or not (0 <= self.channel <= 3 and 0 <= self.start_tick <= 65535
                        and 1 <= self.groups <= (128 if self.raw4 else 512))):
            raise ValueError("Raw ADC channel, first tick or group count is out of range")
        if self.raw4 and (not self.enabled or self.channel != 0):
            raise ValueError("RAW4 requires enabled capture and channel selector zero")

    @property
    def control(self):
        return RAW4_CONTROL if self.raw4 else (self.channel << 1) | int(self.enabled)

    def packet_words(self, height_limit, area_limit):
        """Quota charged to one packet, using the two last-index registers."""
        raw_words = (8 if self.raw4 else 2) * self.groups if self.enabled else 0
        words = 4 * (height_limit + area_limit) + raw_words
        if words > PACKET_QUOTA_WORDS:
            raise ValueError("Raw ADC window and peak limits exceed the packet budget")
        return words

    def metadata(self):
        return {
            "Raw Data Length": self.groups - 1,
            "Raw ADC Enabled": int(self.enabled),
            "Raw ADC Channel": self.channel,
            **({"Raw ADC Channel Mask": 15} if self.raw4 else {}),
            "Raw ADC First Tick": self.start_tick,
            "Raw ADC Groups": self.groups,
        }


def _require_raw4(command):
    # The standalone setup script runs from code/ without the analysis package.
    # Every RAW1 image shares the signature, so it cannot authorize bit 4.
    response = command("ver").replace("\r", "")
    builds = re.findall(r"^UEM identity 55454d31 firmware ([0-9a-f]{8}) build ([0-9a-f]{8}) "
                        r"format 00000002 capabilities ([0-9a-f]{8})$", response, re.M)
    banner = "Purdue debug monitor 1.05 - AMC502+XAUI+FMC228(1) version."
    if (response.count("Purdue debug monitor ") == 1 and banner in response.splitlines()
            and response.count("UEM identity ") == 1 and len(builds) == 1):
        version, build, flags = builds[0]
        if (version, flags) == ("001d000b", "000000ff") and 0 < int(build, 16) <= 0x7fffffff:
            return
        # These builds report v29.14. This standalone helper cannot import the decoder.
        if (version, flags) == ("001d000e", "000003ff") and build in ("6b2472e0", "6b24379d", "6b24779d"):
            return
    raise RuntimeError("RAW4 requires verified v29.11, v30.0.0, v31.0.0 or v31.0.1 firmware and monitor 1.05")


def _read_raw_control(command):
    deadline = time.monotonic() + 1
    while True:
        value = read_register(command, RAW_CONTROL)
        if value & 0xffff0000 != RAW_CONTROL_SIGNATURE:
            return None
        if not value & RAW_CONTROL_BUSY:
            control = value & 0xffff
            if control > 7 and control != RAW4_CONTROL:
                raise RuntimeError(f"Invalid Raw ADC control {value:08x}")
            return control
        if time.monotonic() >= deadline:
            raise RuntimeError("Raw ADC settings did not settle")


def read_raw_settings(command) -> RawCaptureSettings | None:
    """Read the settled raw profile, or return None for a legacy image."""
    control = _read_raw_control(command)
    if control is None:
        return None
    if control == RAW4_CONTROL:
        _require_raw4(command)
    return RawCaptureSettings(bool(control & 1), (control >> 1) & 3,
                              read_register(command, RAW_FIRST_TICK), read_register(command, RAW_GROUPS),
                              raw4=control == RAW4_CONTROL)


def check_gate(command, ticks):
    """Protect legacy monitors without probing registers they do not have."""
    if type(ticks) is not int or not 0 <= ticks <= MAX_GATE_TICKS:
        raise ValueError(f"Gate must be an integer from 0 to {MAX_GATE_TICKS} ticks")
    if 0 < ticks < 1023:
        # Legacy Counting1 can underflow on a nonzero short gate. Only use
        # that range with a short-gate-capable image and an assigned build.
        identity = re.findall(r"^UEM identity 55454d31 firmware ([0-9a-f]{8}) build ([0-9a-f]{8}) "
                              r"format 00000002 capabilities ([0-9a-f]{8})$", command("ver").replace("\r", ""), re.M)
        if len(identity) != 1:
            raise ValueError("Short nonzero gate needs verified short-gate firmware")
        version, build, caps = (int(v, 16) for v in identity[0])
        if not (0x001d0008 <= version < 0x001e0000 and 0 < build <= 0x7fffffff and caps & 0x10):
            raise ValueError("Short nonzero gate unsupported by this firmware")


def write_gate(command, ticks):
    check_gate(command, ticks)
    _write_verified(command, GATE_REGISTER, ticks)


def _write_verified(command, address, value):
    response = command(f"poke {address:08x} {value:x}")
    if isinstance(response, str) and ("Setting rejected." in response or "acknowledgement timeout" in response):
        raise RuntimeError(f"FPGA capture setting was not acknowledged at {address:08x}")
    observed = _read_raw_control(command) if address == RAW_CONTROL else read_register(command, address)
    if observed != value:
        raise RuntimeError(f"FPGA capture setting did not verify at {address:08x}")


def _disarm_raw(command, control):
    if control & 1:
        # RAW4 has no disabled encoding with bit 4 set.
        control = 0 if control == RAW4_CONTROL else control & ~1
        _write_verified(command, RAW_CONTROL, control)
    return control


def configure_raw(command, *, enabled: bool, channel: int, start_tick: int,
                  groups: int, raw4: bool = False) -> RawCaptureSettings:
    """Select RAW4 with enabled=True, channel=0, raw4=True. Disarm with enabled=False, channel=0."""
    requested = RawCaptureSettings(enabled, channel, start_tick, groups, raw4)
    require_stream_off(command)
    control = _read_raw_control(command)
    if control is None:
        mode = "RAW4" if raw4 else "RAW1"
        raise RuntimeError(f"The loaded image does not support {mode}")
    if raw4 or control == RAW4_CONTROL:
        _require_raw4(command)
    if enabled:
        requested.packet_words(read_register(command, PEAK_HEIGHT_LIMIT), read_register(command, PEAK_AREA_LIMIT))

    control = _disarm_raw(command, control)
    _write_verified(command, RAW_FIRST_TICK, start_tick)
    _write_verified(command, RAW_GROUPS, groups)
    if requested.control != control:
        _write_verified(command, RAW_CONTROL, requested.control)
    observed = read_raw_settings(command)
    if observed != requested:
        raise RuntimeError("Raw ADC profile readback did not verify")
    return observed


def write_settings(text):
    # Replace the receiver's header as a unit, including when marking it unverified.
    temporary = SETTINGS_FILE.with_name(f".{SETTINGS_FILE.name}.{os.getpid()}")
    try:
        temporary.write_text(text)
        temporary.replace(SETTINGS_FILE)
    finally:
        temporary.unlink(missing_ok=True)


def record_settings(raw_settings=None):
    settings = {
        "Peakfinding Length": trigger_delay,
        "Number of subevents": n_subevn,
        "Raw Data Length": waveform_length,
        "Peakfinding Threshold": peakfinding_thr,
        "Peak height event count": peakhigh_count,
        "Peak area event count": peakarea_count,
        "FPGA Test Mode": fpga_test_mode,
    }
    if raw_settings is not None:
        settings.update(raw_settings.metadata())
    write_settings("".join(f"{key}: {value}\n" for key, value in settings.items()))


def validate_profile():
    """Check the entire requested profile before changing the first register."""
    if not isinstance(trigger_setting, str) or not re.fullmatch(r"[0-9a-fA-F]{1,2}", trigger_setting):
        raise ValueError("Trigger mask must be a hexadecimal byte")
    for name, value, low, high in (
        ("subevents", n_subevn, 1, 100),
        ("threshold", peakfinding_thr, -32768, 32767),
        ("height words", peakhigh_count, 2, 512),
        ("area words", peakarea_count, 6, 512),
        ("Raw ADC groups minus one", waveform_length, 0, 511),
        ("test mode", fpga_test_mode, 0, 15),
        ("fast detect low", lower_threshold, 0, 8191),
        ("fast detect high", upper_threshold, 0, 8191),
        ("fast detect dwell", dwell_time, 0, 65535),
    ):
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{name} must be an integer from {low} to {high}")
    if lower_threshold > upper_threshold:
        raise ValueError("Fast detect low threshold exceeds the high threshold")
    if peakhigh_count % 2 or peakarea_count % 6:
        raise ValueError("Peak quotas must contain complete height and area records")
    raw = RawCaptureSettings(raw_adc_enabled, raw_adc_channel, raw_adc_first_tick,
                             waveform_length + 1, raw_adc_all_channels)
    raw.packet_words(peakhigh_count - 1, peakarea_count - 1)


def apply_settings(command):
    validate_profile()
    check_gate(command, trigger_delay)
    raw_control = _read_raw_control(command)
    if raw_control is None and raw_adc_enabled:
        mode = "RAW4" if raw_adc_all_channels else "RAW1"
        raise RuntimeError(f"The loaded image does not support {mode}")
    if raw_adc_all_channels or raw_control == RAW4_CONTROL:
        require_stream_off(command)
        _require_raw4(command)
    quotas = [(PEAK_HEIGHT_LIMIT, peakhigh_count - 1), (PEAK_AREA_LIMIT, peakarea_count - 1)]
    if raw_control is not None:
        # v29.9+ checks each write, even with RAW1 disarmed. Keep the
        # usual height-first order unless the previous area quota would
        # overflow. In that case the new area limit must be smaller, so
        # applying it first can only reduce the previous packet size.
        old_area = read_register(command, PEAK_AREA_LIMIT)
        if 4 * (peakhigh_count - 1 + old_area) > PACKET_QUOTA_WORDS:
            quotas.reverse()
    if raw_control is not None:
        _disarm_raw(command, raw_control)
    fpga_settings = {
        0xcf00003c: int(trigger_setting, 16),
        GATE_REGISTER: trigger_delay,
        0xcf00004c: n_subevn - 1,
        **({RAW_GROUPS: waveform_length + 1} if raw_control is None else {}),
        0xcf000038: (fpga_test_mode << 24) | 1,
        0xcf000050: int.from_bytes(peakfinding_thr.to_bytes(2, "big", signed=True), "big"),
    }
    fpga_settings.update(quotas)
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
        _write_verified(command, address, value)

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

    if raw_control is not None:
        return configure_raw(command, enabled=raw_adc_enabled, channel=raw_adc_channel,
                             start_tick=raw_adc_first_tick, groups=waveform_length + 1,
                             raw4=raw_adc_all_channels)


if __name__ == "__main__":
    try:
        with open_monitor() as monitor:
            require_stream_off(monitor)
            write_settings(SETTINGS_UNVERIFIED)
            record_settings(apply_settings(monitor))
    except (RuntimeError, OSError, ValueError) as exc:
        sys.exit(f"ADC settings failed: {exc}. Keep acquisition stopped and inspect the log.")
