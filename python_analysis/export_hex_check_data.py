#!/usr/bin/env python3
"""Export parsed HexCheck data to a ROOT file."""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import logging
import math
import mmap
import os
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    import ROOT
except ImportError as exc:
    raise SystemExit(
        "PyROOT is not available in this Python environment. "
        "Install ROOT/PyROOT before running this exporter."
    ) from exc

from python_analysis.capture_file import closed_capture
from python_analysis.dat_io import find_data_file
from python_analysis.event_utils import CaptureFraming, read_capture_header
from python_analysis.hex_check_classes import Event, record_decoder_warnings
from python_analysis.hex_check_config import config


class RootTree:
    """Small wrapper around TTree with scalar numeric branches."""

    def __init__(self, name: str, branches: list[tuple[str, str, str]]):
        self.tree = ROOT.TTree(name, name)
        self.buffers: dict[str, array.array] = {}
        for branch_name, array_code, root_leaf_type in branches:
            buffer = array.array(array_code, [0])
            self.buffers[branch_name] = buffer
            self.tree.Branch(branch_name, buffer, f"{branch_name}/{root_leaf_type}")

    def fill(self, values: dict[str, Any]) -> None:
        for branch_name, buffer in self.buffers.items():
            buffer[0] = values[branch_name]
        self.tree.Fill()

    def write(self) -> None:
        self.tree.Write()


def _timestamp_epoch_us(timestamp) -> int:
    if timestamp is None:
        return -1
    return int(timestamp.timestamp() * 1_000_000)


def _event_totals(event) -> dict[str, int]:
    return {
        f"{prefix}_ch{channel}": sum(getattr(subevent.channels[channel - 1], field) for subevent in event.sub_events)
        for prefix, field in (("total_raw", "raw_data_length"), ("total_peak_height", "height_counts"),
                              ("total_peak_area", "area_counts"))
        for channel in range(1, 5)
    }


TREE_BRANCHES = {
    "events": [
        ("internal_event_number", "q", "L"),
        ("event_number", "q", "L"),
        ("timestamp_epoch_us", "q", "L"),
        ("n_subevents", "i", "I"),
        ("total_raw_ch1", "q", "L"),
        ("total_raw_ch2", "q", "L"),
        ("total_raw_ch3", "q", "L"),
        ("total_raw_ch4", "q", "L"),
        ("total_peak_height_ch1", "q", "L"),
        ("total_peak_height_ch2", "q", "L"),
        ("total_peak_height_ch3", "q", "L"),
        ("total_peak_height_ch4", "q", "L"),
        ("total_peak_area_ch1", "q", "L"),
        ("total_peak_area_ch2", "q", "L"),
        ("total_peak_area_ch3", "q", "L"),
        ("total_peak_area_ch4", "q", "L"),
    ],
    "raw_samples": [
        ("internal_event_number", "q", "L"),
        ("event_number", "q", "L"),
        ("sub_event_number", "q", "L"),
        ("channel_number", "i", "I"),
        ("sample_index", "q", "L"),
        ("sample_time_ns", "d", "D"),
        ("raw_value", "i", "I"),
    ],
    "peak_heights": [
        ("internal_event_number", "q", "L"),
        ("event_number", "q", "L"),
        ("sub_event_number", "q", "L"),
        ("channel_number", "i", "I"),
        ("peak_index", "q", "L"),
        ("peak_position", "i", "I"),
        ("peak_time_ns", "d", "D"),
        ("peak_height", "i", "I"),
        ("subpeak_id", "q", "L"),
        ("linked_peak_object_id", "q", "L"),
        ("link_status_code", "i", "I"),
        ("containing_parent_count", "i", "I"),
    ],
    "peak_areas": [
        ("internal_event_number", "q", "L"),
        ("event_number", "q", "L"),
        ("sub_event_number", "q", "L"),
        ("channel_number", "i", "I"),
        ("peak_index", "q", "L"),
        ("peak_object_id", "q", "L"),
        ("area_max_peak", "q", "L"),
        ("area_begin_to_max", "q", "L"),
        ("area_total", "q", "L"),
        ("area_max_peak_raw", "q", "L"),
        ("area_max_peak_adc", "i", "I"),
        ("area_full_integral_raw", "q", "L"),
        ("area_partial_integral_raw", "q", "L"),
        ("area_full_integral", "q", "L"),
        ("area_partial_integral", "q", "L"),
        ("area_time_trig_to_max_ns", "d", "D"),
        ("area_time_trig_to_begin_ns", "d", "D"),
        ("area_time_trig_to_end_ns", "d", "D"),
        ("area_peak_width_ns", "d", "D"),
        ("area_has_integral", "i", "I"),
        ("area_timing_valid", "i", "I"),
        ("area_is_charge_parent", "i", "I"),
        ("area_status_code", "i", "I"),
    ],
    "peak_objects": [
        ("peak_object_id", "q", "L"),
        ("internal_event_number", "q", "L"),
        ("event_number", "q", "L"),
        ("source_sub_event_number", "q", "L"),
        ("channel_number", "i", "I"),
        ("source_peak_area_index", "q", "L"),
        ("area_max_peak_adc", "i", "I"),
        ("area_full_integral", "q", "L"),
        ("area_partial_integral", "q", "L"),
        ("area_time_trig_to_max_ns", "d", "D"),
        ("area_time_trig_to_begin_ns", "d", "D"),
        ("area_time_trig_to_end_ns", "d", "D"),
        ("area_peak_width_ns", "d", "D"),
        ("is_charge_parent", "i", "I"),
        ("status_code", "i", "I"),
        ("n_subpeaks", "q", "L"),
    ],
    "peak_subpeaks": [
        ("subpeak_id", "q", "L"),
        ("parent_peak_object_id", "q", "L"),
        ("internal_event_number", "q", "L"),
        ("event_number", "q", "L"),
        ("source_sub_event_number", "q", "L"),
        ("channel_number", "i", "I"),
        ("source_peak_height_index", "q", "L"),
        ("peak_position", "i", "I"),
        ("peak_time_ns", "d", "D"),
        ("peak_height", "i", "I"),
        ("link_status_code", "i", "I"),
        ("containing_parent_count", "i", "I"),
    ],
}


def _channel_common(channel) -> dict[str, int]:
    return {
        "internal_event_number": int(channel.internal_event_number),
        "event_number": int(channel.event_number),
        "sub_event_number": int(channel.sub_event_number),
        "channel_number": int(channel.channel_number),
    }


def _collect_and_link_event_records(
    event,
    object_id_start: int,
    subpeak_id_start: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int]:
    """Collect one logical event and link heights to valid area parents across subevents."""
    area_records: list[dict[str, Any]] = []
    height_records: list[dict[str, Any]] = []
    areas_by_key: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    heights_by_key: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    next_object_id = object_id_start
    next_subpeak_id = subpeak_id_start

    for sub_event in event.sub_events:
        for channel in sub_event.channels:
            common = _channel_common(channel)
            key = (common["event_number"], common["channel_number"])
            for peak_index, area in enumerate(channel.peak_area_list):
                record = {
                    "common": common,
                    "peak_index": int(peak_index),
                    "area": area,
                    "peak_object_id": next_object_id,
                    "n_subpeaks": 0,
                }
                next_object_id += 1
                area_records.append(record)
                if area.is_charge_parent:
                    areas_by_key[key].append(record)

            for peak_index, peak in enumerate(channel.peak_height_list):
                record = {
                    "common": common,
                    "peak_index": int(peak_index),
                    "peak": peak,
                    "subpeak_id": next_subpeak_id,
                    "parent_peak_object_id": -1,
                    "link_status_code": 1,
                    "containing_parent_count": 0,
                }
                next_subpeak_id += 1
                height_records.append(record)
                heights_by_key[key].append(record)

    for key, records in heights_by_key.items():
        areas = sorted(
            areas_by_key.get(key, []),
            key=lambda record: (
                record["area"].time_trig_to_begin,
                record["area"].time_trig_to_end,
                record["peak_object_id"],
            ),
        )
        ordered_heights = sorted(records, key=lambda record: record["peak"].time_ns)
        active: list[dict[str, Any]] = []
        area_index = 0

        for height_record in ordered_heights:
            peak_time = height_record["peak"].time_ns
            while area_index < len(areas) and areas[area_index]["area"].time_trig_to_begin <= peak_time:
                active.append(areas[area_index])
                area_index += 1
            active = [record for record in active if record["area"].time_trig_to_end >= peak_time]
            candidates = [
                record for record in active
                if record["area"].time_trig_to_begin <= peak_time <= record["area"].time_trig_to_end
            ]
            height_record["containing_parent_count"] = len(candidates)
            if not candidates:
                continue

            parent = min(
                candidates,
                key=lambda record: (
                    record["area"].peak_width,
                    abs(record["area"].time_trig_to_max - peak_time),
                    record["peak_object_id"],
                ),
            )
            height_record["parent_peak_object_id"] = parent["peak_object_id"]
            height_record["link_status_code"] = 0 if len(candidates) == 1 else 2
            parent["n_subpeaks"] += 1

    return area_records, height_records, next_object_id, next_subpeak_id


def _ensure_output_path(output_dir: Path, output_prefix: str, overwrite: bool) -> Path:
    if not output_dir.is_absolute():
        output_dir = REPO_ROOT / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    root_path = output_dir / f"{output_prefix}.root"
    if root_path.exists() and not overwrite:
        raise SystemExit(f"Output file already exists: {root_path}. Pass --overwrite to replace it.")
    return root_path


def _area_tree_values(record: dict[str, Any]) -> dict[str, Any]:
    area = record["area"]
    peak_width = area.peak_width if area.peak_width is not None else -1
    return {
        **record["common"],
        "peak_index": record["peak_index"],
        "peak_object_id": record["peak_object_id"],
        "area_max_peak": int(area.max_peak_raw),
        "area_begin_to_max": int(area.partial_integral_raw),
        "area_total": int(area.full_integral_raw),
        "area_max_peak_raw": int(area.max_peak_raw),
        "area_max_peak_adc": int(area.max_peak_adc),
        "area_full_integral_raw": int(area.full_integral_raw),
        "area_partial_integral_raw": int(area.partial_integral_raw),
        "area_full_integral": int(area.full_integral),
        "area_partial_integral": int(area.partial_integral),
        "area_time_trig_to_max_ns": float(area.time_trig_to_max),
        "area_time_trig_to_begin_ns": float(area.time_trig_to_begin),
        "area_time_trig_to_end_ns": float(area.time_trig_to_end),
        "area_peak_width_ns": float(peak_width),
        "area_has_integral": int(area.has_integral),
        "area_timing_valid": int(area.timing_valid),
        "area_is_charge_parent": int(area.is_charge_parent),
        "area_status_code": int(area.status_code),
    }


def _peak_object_values(record: dict[str, Any]) -> dict[str, Any]:
    area = record["area"]
    common = record["common"]
    peak_width = area.peak_width if area.peak_width is not None else -1
    return {
        "peak_object_id": record["peak_object_id"],
        "internal_event_number": common["internal_event_number"],
        "event_number": common["event_number"],
        "source_sub_event_number": common["sub_event_number"],
        "channel_number": common["channel_number"],
        "source_peak_area_index": record["peak_index"],
        "area_max_peak_adc": int(area.max_peak_adc),
        "area_full_integral": int(area.full_integral),
        "area_partial_integral": int(area.partial_integral),
        "area_time_trig_to_max_ns": float(area.time_trig_to_max),
        "area_time_trig_to_begin_ns": float(area.time_trig_to_begin),
        "area_time_trig_to_end_ns": float(area.time_trig_to_end),
        "area_peak_width_ns": float(peak_width),
        "is_charge_parent": int(area.is_charge_parent),
        "status_code": int(area.status_code),
        "n_subpeaks": int(record["n_subpeaks"]),
    }


def _peak_height_values(record: dict[str, Any]) -> dict[str, Any]:
    peak = record["peak"]
    return {
        **record["common"],
        "peak_index": record["peak_index"],
        "peak_position": int(peak.position),
        "peak_time_ns": float(peak.time_ns),
        "peak_height": int(peak.height),
        "subpeak_id": record["subpeak_id"],
        "linked_peak_object_id": record["parent_peak_object_id"],
        "link_status_code": record["link_status_code"],
        "containing_parent_count": record["containing_parent_count"],
    }


def _peak_subpeak_values(record: dict[str, Any]) -> dict[str, Any]:
    peak = record["peak"]
    common = record["common"]
    return {
        "subpeak_id": record["subpeak_id"],
        "parent_peak_object_id": record["parent_peak_object_id"],
        "internal_event_number": common["internal_event_number"],
        "event_number": common["event_number"],
        "source_sub_event_number": common["sub_event_number"],
        "channel_number": common["channel_number"],
        "source_peak_height_index": record["peak_index"],
        "peak_position": int(peak.position),
        "peak_time_ns": float(peak.time_ns),
        "peak_height": int(peak.height),
        "link_status_code": record["link_status_code"],
        "containing_parent_count": record["containing_parent_count"],
    }


def export_hex_check_data(args: argparse.Namespace) -> tuple[Path, Counter]:
    file_name = find_data_file(args.input or config.desired_file_path, use_cli_args=False)
    source = REPO_ROOT / "socketudp" / "data" / file_name
    provenance = None
    if getattr(args, "station_report", None):
        source, provenance = closed_capture(source)
    if not source.stat().st_size:
        raise ValueError(f"Capture is empty: {source}")
    with source.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        headers, cursor = read_capture_header(data)
        framing = CaptureFraming()
        events = framing.acquisitions(data, cursor)
        with record_decoder_warnings() as warnings:
            capture_identity = {"sha256": hashlib.sha256(data).hexdigest(), "run_metadata": provenance}
            return _write_export(args, file_name, source, headers, events, framing, warnings, capture_identity)


def _write_export(args, file_name, source, headers, events, framing, decoder_warnings, capture_identity):
    station = bool(getattr(args, "station_report", None))
    period = args.raw_sample_period_ns
    if period is None and not station:
        period = 4.0  # Historical CLI convention.
    if period is not None and (not math.isfinite(period) or period <= 0):
        raise ValueError("Raw sample period must be positive and finite")
    output_prefix = args.output_prefix or f"{Path(file_name).stem}_hex_check_export"
    root_path = _ensure_output_path(args.output_dir, output_prefix, args.overwrite)
    quick_look = root_path.with_name(f"{root_path.stem}_quicklook.png") if getattr(args, "quick_look", False) else None
    if station and (os.path.lexists(args.station_report) or
                    args.station_report.resolve() in (root_path.resolve(), quick_look and quick_look.resolve())):
        raise ValueError("Select a new path for the station report")
    if quick_look is not None and quick_look.exists() and not args.overwrite:
        raise SystemExit(f"Quick-look file already exists: {quick_look}")

    with tempfile.NamedTemporaryFile(dir=root_path.parent, prefix=f".{root_path.stem}-", suffix=".root", delete=False) as temp:
        temp_root_path = Path(temp.name)
    root_file = ROOT.TFile(str(temp_root_path), "RECREATE")
    if not root_file or root_file.IsZombie():
        temp_root_path.unlink(missing_ok=True)
        raise RuntimeError(f"Could not create ROOT file at {temp_root_path}")
    trees = {name: RootTree(name, branches) for name, branches in TREE_BRANCHES.items()}

    metadata = {
        "schema_version": 2,
        "input_file": file_name,
        "preserves_empty_acquisitions": station,
        "file_creation_iso": datetime.fromtimestamp(source.stat().st_ctime).isoformat(),
        "file_creation_iso_semantics": "local filesystem ctime, not acquisition time",
        "headers": headers,
        "integer_mode": config.integer_mode,
        "event_range": [args.event_start, args.event_stop],
        "n_subevents": args.n_subevents,
        "raw_sample_period_ns": period,
        "area_word_order": {
            "word_1": "packed max ADC",
            "word_2": "full-window integral (sum_pulse)",
            "word_3": "partial begin-to-peak integral (sum0)",
        },
        "area_status_codes": {
            "0": "valid charge parent",
            "1": "zero full integral",
            "2": "invalid max/begin/end timing",
            "3": "zero full integral and invalid timing",
        },
        "subpeak_link_status_codes": {
            "0": "uniquely linked to one valid charge parent",
            "1": "orphan: no valid charge parent contains the height time",
            "2": "ambiguous containment: linked to the narrowest nearest-max parent",
        },
        "link_grouping": "internal logical event + event_number + channel; subevents merged",
    }

    counts: Counter = Counter()
    counts["header"] = len(headers)
    next_object_id = 0
    next_subpeak_id = 0
    try:
        event_index = 0
        for event_bytes in events:
            event = Event(event_index + 1, event_bytes)
            if event.empty_event and not station:
                continue
            event_index += 1
            if event_index >= args.event_stop:
                break
            if event_index < args.event_start:
                continue
            event.sub_events = event.sub_events[:args.n_subevents]
            event_totals = _event_totals(event)
            trees["events"].fill({
                "internal_event_number": int(event.internal_event_number),
                "event_number": int(event.event_number),
                "timestamp_epoch_us": _timestamp_epoch_us(event.timestamp),
                "n_subevents": int(len(event.sub_events)),
                **event_totals,
            })
            counts["event"] += 1

            area_records, height_records, next_object_id, next_subpeak_id = _collect_and_link_event_records(
                event,
                object_id_start=next_object_id,
                subpeak_id_start=next_subpeak_id,
            )

            for area_record in area_records:
                area = area_record["area"]
                trees["peak_areas"].fill(_area_tree_values(area_record))
                trees["peak_objects"].fill(_peak_object_values(area_record))
                counts["peak_area"] += 1
                counts["peak_object"] += 1
                counts[f"peak_area_status_{area.status_code}"] += 1
                if area.is_charge_parent:
                    counts["charge_parent"] += 1

            for height_record in height_records:
                trees["peak_heights"].fill(_peak_height_values(height_record))
                trees["peak_subpeaks"].fill(_peak_subpeak_values(height_record))
                counts["peak_height"] += 1
                counts["peak_subpeak"] += 1
                counts[f"subpeak_link_status_{height_record['link_status_code']}"] += 1

            for sub_event in event.sub_events:
                for channel in sub_event.channels:
                    common = _channel_common(channel)
                    if channel.raw_data_list and period is None:
                        raise ValueError("Supply calibrated raw_sample_period_ns for a capture with waveform samples")
                    for sample_index, raw_sample in enumerate(channel.raw_data_list):
                        sample_time_ns = sample_index * period
                        trees["raw_samples"].fill({
                            **common,
                            "sample_index": int(sample_index),
                            "sample_time_ns": float(sample_time_ns),
                            "raw_value": int(raw_sample.value),
                        })
                        counts["raw_sample"] += 1

        root_file.cd()
        if station and counts["event"] == 0:
            raise ValueError("No decodable acquisitions in the requested capture range")
        warnings = framing.warnings()
        if decoder_warnings:
            warnings.append("The decoder logged warnings")
        counts["decoder_warnings"] = sum(decoder_warnings.values())
        row_types = ("event", "raw_sample", "peak_height", "peak_area", "peak_object", "peak_subpeak")
        summary = {
            **capture_identity,
            "row_counts": {name: counts[name] for name in row_types},
            "warnings": warnings, "frames": framing.frames, "tail_bytes": framing.tail_bytes,
            "unframed_bytes": framing.unframed_bytes, "recovered_acquisitions": framing.recovered,
            "split_acquisitions": framing.splits, "raw_sample_period_ns": period,
            "decoder_warnings": counts["decoder_warnings"],
        }
        metadata["capture_summary"] = summary
        ROOT.TObjString(json.dumps(metadata, indent=2)).Write("metadata_json")
        for tree in trees.values():
            tree.write()
        root_file.Close()
        if getattr(args, "verify_output", False) or quick_look is not None:
            _verify_export(temp_root_path, counts)
        if args.overwrite:
            os.replace(temp_root_path, root_path)
        else:
            os.link(temp_root_path, root_path)
            temp_root_path.unlink()
    except Exception:
        if root_file.IsOpen():
            root_file.Close()
        temp_root_path.unlink(missing_ok=True)
        raise
    if station:
        with args.station_report.open("x") as report:
            json.dump(summary, report)
    return root_path, counts


def _verify_export(path, counts, quick_look=None):
    expected = {
        "events": "event", "raw_samples": "raw_sample", "peak_heights": "peak_height",
        "peak_areas": "peak_area", "peak_objects": "peak_object", "peak_subpeaks": "peak_subpeak",
    }
    root_file = ROOT.TFile.Open(str(path), "READ")
    if not root_file or root_file.IsZombie():
        raise RuntimeError(f"Could not reopen ROOT file {path}")
    try:
        metadata = root_file.Get("metadata_json")
        if not metadata or json.loads(str(metadata.GetString())).get("schema_version") != 2:
            raise RuntimeError("ROOT schema version 2 metadata is missing")
        type_names = {"L": "Long64_t", "I": "Int_t", "D": "Double_t"}
        for name, key in expected.items():
            tree = root_file.Get(name)
            if not tree or tree.GetEntries() != counts[key]:
                raise RuntimeError(f"ROOT tree {name} is missing or has the wrong number of entries")
            for branch, _, leaf_type in TREE_BRANCHES[name]:
                leaf = tree.GetLeaf(branch)
                if not leaf or leaf.GetTypeName() != type_names[leaf_type]:
                    raise RuntimeError(f"ROOT tree {name} is missing the expected {branch} branch type")
        if quick_look is not None:
            hist = ROOT.TH1D("uem_peak_height_counts", "Recorded peak heights;ADC channel;Records", 4, 0.5, 4.5)
            root_file.Get("peak_heights").Project(hist.GetName(), "channel_number")
            canvas = ROOT.TCanvas("uem_quicklook", "UEM capture", 820, 480)
            hist.SetStats(False)
            hist.Draw("HIST")
            canvas.SaveAs(str(quick_look))
            if not quick_look.is_file() or not quick_look.stat().st_size:
                raise RuntimeError("ROOT did not write the quick-look plot")
    finally:
        root_file.Close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Parse a HexCheck .dat file and export all decoded records to ROOT."
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Exact absolute .dat path, or a legacy filename search in socketudp/data. Defaults to hex_check_config.py.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPO_ROOT / "python_analysis" / "exports",
        help="Directory for the ROOT output.",
    )
    parser.add_argument("--output-prefix", default=None, help="Output filename prefix without extension.")
    parser.add_argument("--station-report", type=Path, help="Write a station export summary, keep zero-hit acquisitions, "
                        "and require an explicit sample period if the capture contains waveforms.")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite an existing output file.")
    parser.add_argument("--verify-output", action="store_true", help="Reopen the export and verify the tree counts.")
    parser.add_argument("--quick-look", action="store_true", help="Save a PNG with recorded peak-height counts by channel.")
    parser.add_argument("--event-start", type=int, default=0, help="First logical event index to parse.")
    parser.add_argument(
        "--event-stop",
        type=int,
        default=sys.maxsize,
        help="Stop before this logical event index. Defaults to effectively all events.",
    )
    parser.add_argument(
        "--n-subevents",
        type=int,
        default=sys.maxsize,
        help="Maximum subevents per event to export. Defaults to effectively all subevents.",
    )
    parser.add_argument(
        "--raw-sample-period-ns",
        type=float,
        default=None,
        help="Waveform sample period in ns. Standalone export defaults to the historical 4 ns.",
    )
    parser.add_argument(
        "--log-level",
        default="WARNING",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Python logging level while parsing.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    log_level = getattr(logging, args.log_level)
    logging.basicConfig(level=log_level, format="%(name)s: %(message)s")
    for logger_name in [
        "HexCheck",
        "Event",
        "SubEvent",
        "ChannelData",
        "_decode_peak_area",
        "_parse_peak_area_channel",
    ]:
        logging.getLogger(logger_name).setLevel(log_level)

    ROOT.gROOT.SetBatch(True)
    root_path, counts = export_hex_check_data(args)
    if args.quick_look:
        plot_path = root_path.with_name(f"{root_path.stem}_quicklook.png")
        _verify_export(root_path, counts, quick_look=plot_path)
        print(f"Wrote quick-look PNG: {plot_path}")
    print(f"Wrote ROOT: {root_path}")
    print("Rows exported:")
    for record_type in [
        "header",
        "event",
        "raw_sample",
        "peak_height",
        "peak_area",
        "peak_object",
        "charge_parent",
        "peak_subpeak",
        "subpeak_link_status_0",
        "subpeak_link_status_1",
        "subpeak_link_status_2",
    ]:
        print(f"  {record_type}: {counts[record_type]:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
