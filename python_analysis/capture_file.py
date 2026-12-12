"""Validate closed UEM data files and read acquisition provenance."""

import json
from pathlib import Path


class CaptureError(RuntimeError):
    """The given file cannot be used as a closed capture."""


def process_identity(pid):
    """Return Linux process start time and boot ID, or None after exit."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except FileNotFoundError:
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
                      "created_utc", "stream_enable_requested_utc", "started_utc",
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
