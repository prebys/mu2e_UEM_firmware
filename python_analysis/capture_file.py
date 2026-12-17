"""Validate closed UEM data files and read acquisition provenance."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from python_analysis.event_utils import RAW4_MASK, RAW4_MAX_GROUPS, has_raw4
from python_analysis.firmware_identity import SUPPORTED


class CaptureError(RuntimeError):
    """The given file cannot be used as a closed capture."""


_IDENTITY = {"UEM Firmware": "uem_firmware", "UEM Build ID": "uem_build_id",
             "UEM Data Format": "uem_data_format", "UEM Capabilities": "uem_capabilities"}
_RAW = ("Raw ADC Enabled", "Raw ADC Channel", "Raw ADC First Tick", "Raw ADC Groups")
_MASK = "Raw ADC Channel Mask"
_QUOTAS = ("Peak height event count", "Peak area event count")


@dataclass(frozen=True)
class CaptureSettings:
    """Select the wire decoder and reconcile a closed capture with its saved profile."""

    identity: dict
    n_subevents: int | None
    raw: dict | None
    gate_ticks: int | None = None
    peak_words: tuple[int, int] | None = None

    @property
    def raw4(self):
        return self.raw is not None and _MASK in self.raw

    @classmethod
    def from_headers(cls, headers, provenance=None):
        provenance = provenance or {}
        fields = {}
        entries = [line.removeprefix("#").strip().partition(":") for line in headers]
        names = {*_IDENTITY, *_RAW, _MASK, "Bitfile SHA-256", "Number of subevents"}
        raw4 = any(name == _MASK for name, _, _ in entries)
        if raw4:
            names.update(("Raw Data Length", "Peakfinding Length", *_QUOTAS))
        for name, sep, value in entries:
            if name not in names:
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
            if provenance.get("uem_monitor", expected[0]) != expected[0]:
                raise CaptureError("Capture firmware differs from run metadata for uem_monitor")
            identity.update((key, fields[name]) for name, key in _IDENTITY.items())
            identity["uem_data_format"] = int(fields["UEM Data Format"])
        digest = fields.get("Bitfile SHA-256")
        if tagged or digest is not None:
            if not digest or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise CaptureError("Invalid or missing Bitfile SHA-256")
            identity["bitfile_sha256"] = digest
        for key in (*_IDENTITY.values(), "bitfile_sha256"):
            if key in provenance and (tagged or key != "bitfile_sha256" or digest is not None):
                if type(provenance[key]) is not type(identity.get(key)) or provenance[key] != identity.get(key):
                    raise CaptureError(f"Capture header differs from run metadata for {key}")

        def integer(name, low, high):
            value = fields.get(name, "")
            if not value.isascii() or not value.isdecimal() or not low <= int(value) <= high:
                raise CaptureError(f"Invalid or missing {name}")
            return int(value)

        count = integer("Number of subevents", 1, 100) if "Number of subevents" in fields else None
        raw = None
        gate_ticks = peak_words = None
        if raw4 or any(name in fields for name in _RAW):
            limits = ((0, 1), (0, 3), (0, 65535), (1, RAW4_MAX_GROUPS if raw4 else 512))
            raw = {name: integer(name, low, high) for name, (low, high) in zip(_RAW, limits, strict=True)}
        if raw4:
            # The exact version, format and flags were checked against SUPPORTED above.
            if not tagged or not (int(identity["uem_capabilities"], 16) & 0x80):
                raise CaptureError("RAW4 requires a verified four-channel firmware identity")
            raw[_MASK] = integer(_MASK, RAW4_MASK, RAW4_MASK)
            if raw["Raw ADC Enabled"] != 1 or raw["Raw ADC Channel"] != 0:
                raise CaptureError("RAW4 requires enabled capture and selector zero")
            groups = raw["Raw ADC Groups"]
            if integer("Raw Data Length", 0, RAW4_MAX_GROUPS - 1) != groups - 1:
                raise CaptureError("Raw Data Length differs from RAW4 groups minus one")
            if "Peakfinding Length" in fields:
                gate_ticks = integer("Peakfinding Length", 0, 300_000_000)
            if any(name in fields for name in _QUOTAS):
                heights, areas = integer(_QUOTAS[0], 2, 512), integer(_QUOTAS[1], 6, 512)
                # Header lengths count words. The register limits are last-word indices.
                if heights % 2 or areas % 6 or 4 * (heights - 1 + areas - 1) + 8 * groups > 1976:
                    raise CaptureError("Invalid RAW4 peak lengths or packet budget")
                peak_words = heights, areas
        recorded = provenance.get("raw_adc")
        if recorded is not None:
            if not isinstance(recorded, dict) or not raw or (_MASK in recorded) != raw4:
                raise CaptureError("Raw ADC header differs from run metadata")
            observed = raw.copy()
            if raw4 and "Raw Data Length" in recorded:
                observed["Raw Data Length"] = raw["Raw ADC Groups"] - 1
            if any(type(recorded.get(name)) is not int or recorded[name] != value
                   for name, value in observed.items()):
                raise CaptureError("Raw ADC header differs from run metadata")
        elif raw4 and "manifest" in provenance:
            raise CaptureError("Missing RAW4 readback in run metadata")
        return cls(identity, count, raw, gate_ticks, peak_words)

    def decoded_events(self, data, offset, framing, *, first=1, stop=None):
        """Check a closed capture before publishing a selection, including skipped RAW4 frames."""
        from python_analysis.hex_check_classes import Event

        framing.raw4 = self.raw4
        for index, frame in enumerate(framing.acquisitions(data, offset), 1):
            selected = index >= first and (stop is None or index < stop)
            if not selected and not self.raw4 and not has_raw4(frame):
                continue
            event = Event(index, frame, data_format=self.identity["uem_data_format"])
            warnings = self.check_event(event)
            if selected:
                yield frame, event, warnings
        problems = framing.warnings()
        if framing.raw4 and problems:
            raise ValueError(". ".join(problems))

    def check_event(self, event) -> list[str]:
        """Distinguish a missing window, an empty one and a clipped one."""
        warnings = []
        if self.n_subevents is not None and (
                len(event.sub_events) != self.n_subevents
                or any(sub.sub_event_number != i for i, sub in enumerate(event.sub_events))):
            warnings.append("Subevent count or numbering differs from capture settings")
        if event.raw4 != self.raw4:
            raise ValueError("RAW4 section and capture identity or channel mask disagree")
        if self.raw4:
            if warnings:
                raise ValueError(warnings[0])
            windows = event.sub_events[0].raw_windows
            if [w.adc_channel for w in windows] != [0, 1, 2, 3]:
                raise ValueError("Expected ordered RAW4 channels in subevent zero")
            tick = self.raw["Raw ADC First Tick"]
            requested = self.raw["Raw ADC Groups"]
            actual = len(windows[0].transport_samples) // 4
            if (any(w.first_tick != tick or len(w.transport_samples) != 4 * actual for w in windows)
                    or event.total_raw_data_counts != [4 * actual] * 4 or actual > requested):
                raise ValueError("RAW4 first tick or per-channel counts differ from capture settings")
            if self.gate_ticks is not None:
                # For a nonzero delay, wrdata stays high on transition and completion.
                available = max(0, self.gate_ticks + 2 - tick) if self.gate_ticks else 0
                if actual != min(requested, available):
                    raise ValueError("RAW4 group count differs from the configured gate")
            if self.peak_words is not None:
                heights, areas = self.peak_words
                if any(ch.height_counts * 2 > heights or ch.area_counts * 6 > areas
                       for sub in event.sub_events for ch in sub.channels):
                    raise ValueError("Peak records exceed RAW4 capture quotas")
            if actual < requested:
                warnings.append("Clipped RAW4 window" if actual else "Empty RAW4 window")
            return warnings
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
                      *_IDENTITY.values(), "uem_monitor", "created_utc", "stream_enable_requested_utc", "started_utc",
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
