"""Validate closed UEM data files and read acquisition provenance."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from python_analysis.firmware_identity import SUPPORTED


class CaptureError(RuntimeError):
    """The given file cannot be used as a closed capture."""


_IDENTITY = {"UEM Firmware": "uem_firmware", "UEM Build ID": "uem_build_id",
             "UEM Data Format": "uem_data_format", "UEM Capabilities": "uem_capabilities"}
_RAW = ("Raw ADC Enabled", "Raw ADC Channel", "Raw ADC First Tick", "Raw ADC Groups")


@dataclass(frozen=True)
class CaptureSettings:
    """Select the wire decoder and reconcile a closed capture with its saved profile."""

    identity: dict
    n_subevents: int | None
    raw: dict | None

    @classmethod
    def from_headers(cls, headers, provenance=None):
        provenance = provenance or {}
        fields = {}
        for line in headers:
            name, sep, value = line.removeprefix("#").strip().partition(":")
            if name not in (*_IDENTITY, *_RAW, "Bitfile SHA-256", "Number of subevents"):
                continue
            if not sep or not value.strip() or name in fields:
                raise CaptureError(f"Missing or duplicate capture header value for {name}")
            fields[name] = value.strip()

        # Historical files carry no version tag. Never infer identity from a
        # filename or the RAW1 signature shared by several firmware versions.
        tagged = any(name in fields for name in _IDENTITY)
        identity = {"legacy": not tagged, "uem_data_format": None}
        if tagged:
            if not all(name in fields for name in _IDENTITY):
                raise CaptureError("Incomplete UEM firmware identity in capture header")
            if fields["UEM Data Format"] not in ("1", "2"):
                raise CaptureError(f"Unsupported UEM data format {fields['UEM Data Format']!r}")
            if not re.fullmatch(r"v[0-9]+\.[0-9]+[a-zA-Z0-9._-]*", fields["UEM Firmware"]):
                raise CaptureError("Invalid UEM firmware version")
            for name in ("UEM Build ID", "UEM Capabilities"):
                if not re.fullmatch(r"[0-9a-f]{8}", fields[name]):
                    raise CaptureError(f"Invalid {name}")
            if not 0 < int(fields["UEM Build ID"], 16) <= 0x7fffffff:
                raise CaptureError("Unassigned UEM build ID")
            expected = SUPPORTED.get(fields["UEM Firmware"])
            if not expected or expected[1:] != (int(fields["UEM Data Format"]), int(fields["UEM Capabilities"], 16)):
                raise CaptureError("Incompatible UEM firmware, data format or capabilities")
            identity.update((key, fields[name]) for name, key in _IDENTITY.items())
            identity["uem_data_format"] = int(fields["UEM Data Format"])
        digest = fields.get("Bitfile SHA-256")
        if tagged or digest is not None:
            if not digest or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise CaptureError("Invalid or missing Bitfile SHA-256")
            identity["bitfile_sha256"] = digest
        for key in (*_IDENTITY.values(), "bitfile_sha256"):
            if key in provenance and (tagged or key != "bitfile_sha256" or digest is not None):
                if provenance[key] != identity.get(key):
                    raise CaptureError(f"Capture header differs from run metadata for {key}")

        def integer(name, low, high):
            value = fields.get(name, "")
            if not value.isascii() or not value.isdecimal() or not low <= int(value) <= high:
                raise CaptureError(f"Invalid or missing {name}")
            return int(value)

        count = integer("Number of subevents", 1, 100) if "Number of subevents" in fields else None
        raw = None
        if any(name in fields for name in _RAW):
            raw = {name: integer(name, low, high) for name, (low, high) in
                   zip(_RAW, ((0, 1), (0, 3), (0, 65535), (1, 512)))}
        recorded = provenance.get("raw_adc")
        if recorded and (not raw or any(raw[name] != recorded.get(name) for name in _RAW)):
            raise CaptureError("RAW1 header differs from run metadata")
        return cls(identity, count, raw)

    def check_event(self, event) -> list[str]:
        """Distinguish a missing window, an empty one and a clipped one."""
        warnings = []
        if self.n_subevents is not None and (
                len(event.sub_events) != self.n_subevents
                or any(sub.sub_event_number != i for i, sub in enumerate(event.sub_events))):
            warnings.append("Subevent count or numbering differs from capture settings")
        if self.raw is None:
            return warnings
        windows = [sub.raw_window for sub in event.sub_events if sub.raw_window is not None]
        if not self.raw["Raw ADC Enabled"]:
            if windows or any(event.total_raw_data_counts):
                warnings.append("Received waveform data while RAW1 was disabled")
        elif len(windows) != 1:
            warnings.append("Expected one RAW1 window in subevent zero")
        else:
            window = windows[0]
            if window.adc_channel != self.raw["Raw ADC Channel"] or window.first_tick != self.raw["Raw ADC First Tick"]:
                warnings.append("RAW1 channel or first tick differs from capture settings")
            actual = len(window.transport_samples) // 4
            if actual == 0:
                warnings.append("Empty RAW1 window")
            elif actual < self.raw["Raw ADC Groups"]:
                warnings.append("Clipped RAW1 window")
            elif actual > self.raw["Raw ADC Groups"]:
                warnings.append("RAW1 window longer than requested")
            expected = [0] * 4
            expected[window.adc_channel] = actual * 4
            if event.total_raw_data_counts != expected:
                warnings.append("Decoded raw counts differ from RAW1 transport samples")
        return warnings


def process_identity(pid):
    """Return Linux process start time and boot ID, or None after exit."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except (FileNotFoundError, ProcessLookupError):
        # A process can exit after stat opens but before the kernel supplies its contents.
        return None
    if fields[0] == "Z":
        return None
    return {"pid": pid, "start_ticks": int(fields[19]),
            "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}


def closed_capture(path):
    source = Path(path)
    if not source.is_absolute() or source.suffix.lower() != ".dat" or not source.is_file():
        raise CaptureError("Supply the exact absolute path of a .dat file")
    source = source.resolve()
    if source.parent.name != "data":
        return source, None
    record_path = source.parent.parent / "run.json"
    provenance = None
    if record_path.is_file():
        record = json.loads(record_path.read_text())
        recorded_path = Path(record.get("output_path") or "")
        # The manifest and its data/ directory can move together to archive storage.
        matches = recorded_path.parent.name == "data" and recorded_path.name == source.name
        if record.get("phase") != "closed" and (matches or not record.get("output_path")):
            raise CaptureError("Stop the managed run before verifying or exporting its capture")
        if matches and record.get("mode") == "live":
            fields = ("capture", "ac_dipole", "notes", "trigger_mask", "bitfile_label", "bitfile_sha256", "raw_adc",
                      *_IDENTITY.values(), "created_utc", "stream_enable_requested_utc", "started_utc",
                      "stream_off_verified_utc", "stopped_utc", "close_warning")
            provenance = {field: record[field] for field in fields if record.get(field) is not None}
            provenance["manifest"] = str(record_path)
            if "ac_dipole" in provenance:
                provenance["ac_dipole_source"] = "operator_reported"
            if "trigger_mask" in provenance:
                provenance["trigger_mask_source"] = "FPGA_readback"
    receipt = record_path.with_name("receiver.json")
    if receipt.is_file():
        identity = json.loads(receipt.read_text())
        if identity and process_identity(identity["pid"]) == identity:
            raise CaptureError("Close the UDP receiver before verifying or exporting its capture")
    return source, provenance
