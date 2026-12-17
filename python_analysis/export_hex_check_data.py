#!/usr/bin/env python3
"""Export a closed UEM capture with signed integrals and exact RAW1 or RAW4 transport samples.

Run from the experiment root with python -m python_analysis.export_hex_check_data.
PyROOT is only imported when an export is requested.
"""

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
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

REPO_ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(REPO_ROOT))

from python_analysis.capture_file import CaptureSettings, closed_capture
from python_analysis.dat_io import find_data_file
from python_analysis.event_utils import RAW4_MASK, CaptureFraming, read_capture_header
from python_analysis.hex_check_classes import record_decoder_warnings
from python_analysis.hex_check_config import config


# ROOT schema and UEM wire format have independent versions. Schema 3 adds
# transport words, window offsets and lane time, and makes area aliases signed.
SCHEMA = 3
RAW4_SCHEMA = 4  # Adds the event-level mask only for simultaneous four-ADC captures.
_TYPES = {"I": ("i", "Int_t"), "L": ("q", "Long64_t"), "D": ("d", "Double_t")}
_EVENT = {"internal_event_number": "L", "event_number": "L"}
_CHANNEL = {**_EVENT, "channel_number": "I", "packet_serial": "L"}
_SOURCE = {**_CHANNEL, "sub_event_number": "L", "peak_index": "L"}
_HEIGHT = {"subpeak_id": "L", "peak_position": "I", "peak_tick": "L", "peak_time_ns": "L",
           "peak_sample_time_ns": "L", "peak_height": "I", "peak_height_transport": "I",
           "link_status_code": "I", "containing_parent_count": "I"}
_AREA = {"peak_object_id": "L", "area_max_peak_adc": "I", "area_max_peak_transport": "I",
         "area_full_integral": "L", "area_partial_integral": "L", "area_time_trig_to_max_ns": "L",
         "area_time_trig_to_begin_ns": "L", "area_time_trig_to_end_ns": "L", "area_peak_width_ns": "L"}
_TOTALS = {"raw": "raw_data_length", "peak_height": "height_counts", "peak_area": "area_counts"}
_BRANCHES = {
    "events": {**_EVENT, "timestamp_epoch_us": "L", "n_subevents": "I", "raw_adc_channel": "I",
               "raw_first_tick": "L", "raw_groups": "I",
               **{f"total_{kind}_ch{ch}": "L" for kind in _TOTALS for ch in range(1, 5)}},
    "raw_samples": {**_CHANNEL, "sub_event_number": "L", "sample_index": "L", "sample_time_ns": "D",
                    "raw_value": "I", "raw_transport": "I", "raw_first_tick": "L", "raw_lane": "I"},
    "peak_heights": {**_SOURCE, **_HEIGHT, "linked_peak_object_id": "L"},
    "peak_areas": {**_SOURCE, **_AREA, "area_max_peak": "L", "area_begin_to_max": "L", "area_total": "L",
                   "area_max_peak_raw": "L", "area_full_integral_raw": "L", "area_partial_integral_raw": "L",
                   "area_has_integral": "I", "area_timing_valid": "I", "area_is_charge_parent": "I",
                   "area_status_code": "I"},
    "peak_objects": {**_CHANNEL, **_AREA, "source_sub_event_number": "L", "source_peak_area_index": "L",
                     "is_charge_parent": "I", "status_code": "I", "n_subpeaks": "L"},
    "peak_subpeaks": {**_CHANNEL, **_HEIGHT, "source_sub_event_number": "L", "source_peak_height_index": "L",
                      "parent_peak_object_id": "L"},
}


def _branches(raw4):
    if raw4:
        return {**_BRANCHES, "events": {**_BRANCHES["events"], "raw_adc_channel_mask": "I"}}
    return _BRANCHES


class _Tree:
    def __init__(self, root, name, columns):
        self.tree = root.TTree(name, name)
        self.buffers = {}
        for field, leaf_type in columns.items():
            value = array.array(_TYPES[leaf_type][0], [0])
            self.buffers[field] = value
            self.tree.Branch(field, value, f"{field}/{leaf_type}")

    def fill(self, **row):
        for name, value in self.buffers.items():
            value[0] = row[name]
        if self.tree.Fill() < 0:
            raise OSError(f"Could not fill ROOT tree {self.tree.GetName()}")


def _collect_and_link_event_records(event, object_id_start, subpeak_id_start):
    """Associate heights across subevents by channel and inclusive coarse time.

    Preserve all heights and areas. A height with multiple candidate parents is
    marked ambiguous and assigned to the narrowest, then nearest-maximum area.
    """
    areas = []
    heights = []
    valid = defaultdict(list)
    by_channel = defaultdict(list)
    for sub in event.sub_events:
        for channel in sub.channels:
            for index, area in enumerate(channel.peak_area_list):
                record = dict(area=area, peak_index=index, peak_object_id=object_id_start + len(areas), n_subpeaks=0)
                areas.append(record)
                if area.is_charge_parent:
                    valid[channel.channel_number].append(record)
            for index, peak in enumerate(channel.peak_height_list):
                record = dict(peak=peak, peak_index=index, subpeak_id=subpeak_id_start + len(heights),
                              parent_peak_object_id=-1, containing_parent_count=0, link_status_code=1)
                heights.append(record)
                by_channel[channel.channel_number].append(record)

    for channel, channel_heights in by_channel.items():
        pending = sorted(valid[channel], key=lambda r: r["area"].time_trig_to_begin, reverse=True)
        active = []
        for record in sorted(channel_heights, key=lambda r: r["peak"].time_ns):
            time = record["peak"].time_ns
            while pending and pending[-1]["area"].time_trig_to_begin <= time:
                active.append(pending.pop())
            active = [r for r in active if r["area"].time_trig_to_end >= time]
            if active:
                parent = min(active, key=lambda r: (r["area"].peak_width,
                                                     abs(r["area"].time_trig_to_max - time),
                                                     r["peak_object_id"]))
                parent["n_subpeaks"] += 1
                record.update(parent_peak_object_id=parent["peak_object_id"], containing_parent_count=len(active),
                              link_status_code=0 if len(active) == 1 else 2)
    return areas, heights, object_id_start + len(areas), subpeak_id_start + len(heights)


def _channel(channel):
    return dict(internal_event_number=channel.internal_event_number, event_number=channel.event_number,
                channel_number=channel.channel_number, packet_serial=channel.parent.packet_serial)


def _fill_event(trees, event, period, counts):
    windows = event.sub_events[0].raw_windows if event.sub_events else ()
    window = windows[0] if windows else None
    totals = {f"total_{name}_ch{ch + 1}": sum(getattr(s.channels[ch], attr) for s in event.sub_events)
              for name, attr in _TOTALS.items() for ch in range(4)}
    trees["events"].fill(internal_event_number=event.internal_event_number, event_number=event.event_number,
                         timestamp_epoch_us=round(event.timestamp.timestamp() * 1e6) if event.timestamp else -1,
                         n_subevents=len(event.sub_events), raw_adc_channel=window.adc_channel if window else -1,
                         raw_adc_channel_mask=RAW4_MASK if event.raw4 else 0,
                         raw_first_tick=window.first_tick if window else -1,
                         raw_groups=len(window.transport_samples) // 4 if window else -1, **totals)
    counts["event"] += 1
    areas, heights, _, _ = _collect_and_link_event_records(event, counts["peak_object"], counts["peak_subpeak"])
    for record in areas:
        area = record["area"]
        common = dict(**_channel(area.channel), peak_object_id=record["peak_object_id"],
                      area_max_peak_adc=area.max_peak_adc, area_max_peak_transport=area.max_peak_transport,
                      area_full_integral=area.full_integral, area_partial_integral=area.partial_integral,
                      area_time_trig_to_max_ns=area.time_trig_to_max, area_time_trig_to_begin_ns=area.time_trig_to_begin,
                      area_time_trig_to_end_ns=area.time_trig_to_end, area_peak_width_ns=area.peak_width)
        trees["peak_areas"].fill(**common, sub_event_number=area.channel.sub_event_number, peak_index=record["peak_index"],
                                 area_max_peak=area.max_peak, area_begin_to_max=area.area_begin_to_max,
                                 area_total=area.area_total, area_max_peak_raw=area.max_peak_raw,
                                 area_full_integral_raw=area.full_integral_raw,
                                 area_partial_integral_raw=area.partial_integral_raw,
                                 area_has_integral=int(area.has_integral), area_timing_valid=int(area.timing_valid),
                                 area_is_charge_parent=int(area.is_charge_parent), area_status_code=area.status_code)
        trees["peak_objects"].fill(**common, source_sub_event_number=area.channel.sub_event_number,
                                   source_peak_area_index=record["peak_index"], n_subpeaks=record["n_subpeaks"],
                                   is_charge_parent=int(area.is_charge_parent), status_code=area.status_code)
        counts["peak_area"] += 1
        counts["peak_object"] += 1
        counts[f"peak_area_status_{area.status_code}"] += 1
        counts["charge_parent"] += int(area.is_charge_parent)

    for record in heights:
        peak = record["peak"]
        common = dict(**_channel(peak.channel), subpeak_id=record["subpeak_id"], peak_position=peak.position,
                      peak_tick=peak.tick, peak_time_ns=peak.time_ns, peak_sample_time_ns=peak.sample_time_ns,
                      peak_height=peak.height, peak_height_transport=peak.height_transport,
                      link_status_code=record["link_status_code"], containing_parent_count=record["containing_parent_count"])
        trees["peak_heights"].fill(**common, sub_event_number=peak.channel.sub_event_number,
                                   peak_index=record["peak_index"], linked_peak_object_id=record["parent_peak_object_id"])
        trees["peak_subpeaks"].fill(**common, source_sub_event_number=peak.channel.sub_event_number,
                                    source_peak_height_index=record["peak_index"],
                                    parent_peak_object_id=record["parent_peak_object_id"])
        counts["peak_height"] += 1
        counts["peak_subpeak"] += 1
        counts[f"subpeak_link_status_{record['link_status_code']}"] += 1

    for sub in event.sub_events:
        for ch in sub.channels:
            if ch.raw_data_list and period is None:
                raise ValueError("Supply calibrated raw_sample_period_ns for waveform samples")
            raw = ch.raw_window
            if raw and config.integer_mode == "s32":
                raise ValueError("RAW1 export requires s12 or s16 scaling")
            for i, sample in enumerate(ch.raw_data_list):
                trees["raw_samples"].fill(**_channel(ch), sub_event_number=sub.sub_event_number, sample_index=i,
                                          sample_time_ns=((4 * raw.first_tick if raw else 0) + i) * period,
                                          raw_value=sample.value, raw_transport=raw.transport_samples[i] if raw else 0,
                                          raw_first_tick=raw.first_tick if raw else -1, raw_lane=i % 4 if raw else -1)
                counts["raw_sample"] += 1


def _verify_export(root, path, counts, quick_look, raw4):
    with root.TFile.Open(str(path), "READ") as check:
        metadata = json.loads(str(check.Get("metadata_json").GetString()))
        if metadata["schema_version"] != (RAW4_SCHEMA if raw4 else SCHEMA):
            raise ValueError("Inconsistent ROOT schema version")
        for name, columns in _branches(raw4).items():
            tree = check.Get(name)
            if not tree or tree.GetEntries() != counts[name.removesuffix("s")]:
                raise ValueError(f"Missing or incomplete ROOT tree {name}")
            for column, leaf_type in columns.items():
                leaf = tree.GetLeaf(column)
                if not leaf or leaf.GetTypeName() != _TYPES[leaf_type][1]:
                    raise ValueError(f"Unexpected ROOT leaf type for {name}.{column}")
        if quick_look:
            hist = root.TH1D("uem_heights", "Peak heights;ADC channel;Records", 4, 0.5, 4.5)
            check.Get("peak_heights").Project(hist.GetName(), "channel_number")
            canvas = root.TCanvas("uem_quicklook", "UEM", 820, 480)
            hist.SetStats(False)
            hist.Draw("HIST")
            canvas.SaveAs(str(quick_look))
            if not quick_look.is_file() or quick_look.stat().st_size == 0:
                raise OSError("Missing ROOT quick-look plot")


def _write(root, path, args, source, provenance, data):
    headers, offset = read_capture_header(data)
    settings = CaptureSettings.from_headers(headers, provenance)
    period = args.raw_sample_period_ns
    # Only legacy, untagged standalone files used the historical 4 ns default.
    if period is None and not args.station_report and settings.identity["legacy"] and settings.raw is None:
        period = 4.0
    framing = CaptureFraming()
    settings_warnings = set()
    counts = Counter({name.removesuffix("s"): 0 for name in _BRANCHES})
    counts["header"] = len(headers)
    with root.TFile(str(path), "CREATE") as output, record_decoder_warnings() as decoder_warnings:
        trees = {name: _Tree(root, name, columns) for name, columns in _branches(settings.raw4).items()}
        for _, event, warnings in settings.decoded_events(data, offset, framing, first=args.event_start,
                                                        stop=args.event_stop):
            settings_warnings.update(warnings)
            event.sub_events = event.sub_events[:args.n_subevents]
            # An untagged RAW1 frame can lack all waveform header fields.
            if args.raw_sample_period_ns is None and any(sub.raw_windows for sub in event.sub_events):
                raise ValueError("Supply calibrated raw_sample_period_ns for waveform windows")
            _fill_event(trees, event, period, counts)
        if not counts["event"]:
            raise ValueError("No decodable acquisitions in requested range")
        warnings = framing.warnings() + sorted(settings_warnings)
        if decoder_warnings:
            warnings.append("The decoder logged warnings")
        counts["decoder_warnings"] = sum(decoder_warnings.values())
        summary = dict(sha256=hashlib.sha256(data).hexdigest(), run_metadata=provenance,
                       firmware_identity=settings.identity, frames=framing.frames, tail_bytes=framing.tail_bytes,
                       unframed_bytes=framing.unframed_bytes, recovered_acquisitions=framing.recovered,
                       split_acquisitions=framing.splits, decoder_warnings=counts["decoder_warnings"],
                       raw_sample_period_ns=period, warnings=warnings,
                       row_counts={name[:-1]: counts[name[:-1]] for name in _BRANCHES})
        if settings.raw4:
            summary["raw_adc_channel_mask"] = RAW4_MASK
        metadata = dict(schema_version=RAW4_SCHEMA if settings.raw4 else SCHEMA,
                        input_file=str(source), headers=headers, capture_summary=summary,
                        file_creation_iso=datetime.fromtimestamp(source.stat().st_ctime).isoformat(),
                        file_creation_iso_semantics="local filesystem ctime, not acquisition time",
                        event_range=[args.event_start, args.event_stop], n_subevents=args.n_subevents,
                        integer_mode=config.integer_mode, raw_sample_period_ns=period,
                        preserves_empty_acquisitions=True,
                        area_word_order={"word_2": "full signed transport sum", "word_3": "partial signed transport sum"},
                        area_status_codes={"0": "valid", "1": "zero full sum", "2": "invalid timing", "3": "both"},
                        subpeak_link_status_codes={"0": "unique", "1": "orphan", "2": "ambiguous"},
                        raw_units="raw_value uses integer_mode. raw_transport holds signed RAW1 or RAW4 words. "
                                  "raw_first_tick and raw_lane are -1 for legacy raw. raw_groups=-1 means absent. "
                                  "RAW4 uses selector 0, mask 15, groups per ADC and channel_number = ADC + 1.",
                        peak_units="Signed 12-bit ADC heights and signed 16-bit transport heights. "
                                   "Coarse wire time in 4 ns ticks, peak_sample_time_ns includes the nominal 1 ns lane.")
        output.cd()
        if root.TObjString(json.dumps(metadata)).Write("metadata_json") <= 0:
            raise OSError("Could not write ROOT metadata")
        for name, tree in trees.items():
            if tree.tree.Write() <= 0:
                raise OSError(f"Could not write ROOT tree {name}")
    return counts, summary


def export_hex_check_data(args):
    import ROOT
    ROOT.gROOT.SetBatch(True)
    if args.raw_sample_period_ns is not None and (
            not math.isfinite(args.raw_sample_period_ns) or args.raw_sample_period_ns <= 0):
        raise ValueError("Raw sample period must be positive and finite")
    selection = Path(find_data_file(args.input))
    source, provenance = closed_capture(REPO_ROOT / "socketudp/data" / selection)
    if not source.stat().st_size:
        raise ValueError("Capture is empty")
    prefix = args.output_prefix or f"{source.stem}_hex_check_export"
    if Path(prefix).name != prefix:
        raise ValueError("Output prefix cannot contain directories")
    output_dir = REPO_ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / f"{prefix}.root"
    plot = destination.with_name(f"{prefix}_quicklook.png") if args.quick_look else None
    if args.station_report and os.path.lexists(args.station_report):
        raise FileExistsError(args.station_report)
    for target in (destination, plot):
        if target is None:
            continue
        if args.station_report and target.resolve() == args.station_report.resolve():
            raise ValueError("Select a separate path for the station report")
        if not args.overwrite and os.path.lexists(target):
            raise FileExistsError(target)
    with TemporaryDirectory(dir=output_dir, prefix=".uem-root-") as tmp:
        path = Path(tmp) / destination.name
        png = Path(tmp) / plot.name if plot else None
        with source.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            counts, summary = _write(ROOT, path, args, source, provenance, data)
        if args.verify_output or png or args.station_report:
            _verify_export(ROOT, path, counts, png, "raw_adc_channel_mask" in summary)
        publish = os.replace if args.overwrite else os.link
        publish(path, destination)
        if png:
            publish(png, plot)
    if args.station_report:
        with args.station_report.open("x") as report:
            json.dump(summary, report)
    for warning in summary["warnings"]:
        logging.warning("%s", warning)
    return destination, counts


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default=config.desired_file_path,
                        help="Absolute .dat path or basename. Defaults to hex_check_config.py.")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "python_analysis/exports")
    parser.add_argument("--output-prefix")
    parser.add_argument("--overwrite", action="store_true", help="Replace the ROOT file and requested quick-look plot.")
    parser.add_argument("--log-level", default="WARNING", choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"))
    parser.add_argument("--station-report", type=Path)
    parser.add_argument("--verify-output", action="store_true")
    parser.add_argument("--quick-look", action="store_true")
    parser.add_argument("--raw-sample-period-ns", type=float,
                        help="Required for station and RAW1/RAW4 waveforms. Legacy standalone files default to 4 ns.")
    parser.add_argument("--event-start", type=int, default=1)
    parser.add_argument("--event-stop", type=int, default=sys.maxsize, help="Exclusive acquisition index")
    parser.add_argument("--n-subevents", type=int, default=sys.maxsize)
    args = parser.parse_args(argv)
    if args.event_start < 0 or args.event_stop <= args.event_start or args.n_subevents < 1:
        parser.error("Invalid event or subevent range")
    return args


def main(argv=None):
    args = parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(name)s: %(message)s")
    path, counts = export_hex_check_data(args)
    print(f"Wrote {path} with {dict(counts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
