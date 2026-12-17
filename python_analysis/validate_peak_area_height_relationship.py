#!/usr/bin/env python3
"""Validate linked peak-height and parent-area relationships in the ROOT export."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Iterable

import numpy as np

try:
    import ROOT
except ImportError as exc:
    raise SystemExit(
        "PyROOT is not available in this Python environment. "
        "Run this script from a ROOT-enabled shell."
    ) from exc

try:
    from scipy.stats import spearmanr
except ImportError as exc:
    raise SystemExit("scipy is required for rank-correlation checks.") from exc

try:
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-codex")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
except ImportError as exc:
    raise SystemExit("matplotlib is required for validation plots.") from exc


REPO_ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = REPO_ROOT / "python_analysis" / "exports"
DEFAULT_ROOT = EXPORT_DIR / "data_20260303_134443_2026_03_04_18_40_55.root"
CHANNELS = (1, 2, 3)
HEIGHT_RECORD_CAP_PER_SUBEVENT = 80
AREA_RECORD_CAP_PER_SUBEVENT = 80


def _require_tree(root_path: Path, tree_name: str, branches: Iterable[str]) -> None:
    root_file = ROOT.TFile.Open(str(root_path))
    if not root_file or root_file.IsZombie():
        raise RuntimeError(f"Could not open ROOT file: {root_path}")
    tree = root_file.Get(tree_name)
    if not tree:
        root_file.Close()
        raise RuntimeError(f"ROOT file is missing the '{tree_name}' tree.")
    missing = [branch for branch in branches if not tree.GetBranch(branch)]
    root_file.Close()
    if missing:
        raise RuntimeError(f"Tree '{tree_name}' is missing required branches: {missing}")


def _compact_key(
    internal_event: np.ndarray,
    event_number: np.ndarray,
    channel: np.ndarray,
) -> np.ndarray:
    return (
        (np.asarray(internal_event, dtype=np.int64) << 32)
        | (np.asarray(event_number, dtype=np.int64) << 4)
        | np.asarray(channel, dtype=np.int64)
    )


def _subevent_key(
    internal_event: np.ndarray,
    event_number: np.ndarray,
    subevent: np.ndarray,
    channel: np.ndarray,
) -> np.ndarray:
    return (
        (_compact_key(internal_event, event_number, channel) << 8)
        | np.asarray(subevent, dtype=np.int64)
    )


def _lookup_counts(keys: np.ndarray, unique_keys: np.ndarray, counts: np.ndarray) -> np.ndarray:
    positions = np.searchsorted(unique_keys, keys)
    output = np.zeros(len(keys), dtype=np.int32)
    valid = (positions < len(unique_keys)) & (unique_keys[np.minimum(positions, len(unique_keys) - 1)] == keys)
    output[valid] = counts[positions[valid]]
    return output


def _correlation_summary(
    x: np.ndarray,
    y: np.ndarray,
    rng: np.random.Generator,
    rank_sample_size: int,
) -> dict[str, float | int | None]:
    mask = np.isfinite(x) & np.isfinite(y) & (x > 0.0) & (y > 0.0)
    x = np.asarray(x[mask], dtype=np.float64)
    y = np.asarray(y[mask], dtype=np.float64)
    if len(x) < 3:
        return {
            "count": int(len(x)),
            "pearson_linear": None,
            "pearson_log10": None,
            "spearman": None,
            "log10_fit_slope": None,
            "log10_fit_intercept": None,
            "log10_fit_r_squared": None,
        }
    pearson_linear = float(np.corrcoef(x, y)[0, 1])
    log_x = np.log10(x)
    log_y = np.log10(y)
    pearson_log = float(np.corrcoef(log_x, log_y)[0, 1])
    if len(x) > rank_sample_size:
        sample = rng.choice(len(x), size=rank_sample_size, replace=False)
    else:
        sample = np.arange(len(x))
    spearman = float(spearmanr(x[sample], y[sample]).statistic)
    slope, intercept = np.polyfit(log_x[sample], log_y[sample], 1)
    fitted = slope * log_x[sample] + intercept
    residual_sum = float(np.sum((log_y[sample] - fitted) ** 2))
    total_sum = float(np.sum((log_y[sample] - np.mean(log_y[sample])) ** 2))
    return {
        "count": int(len(x)),
        "pearson_linear": pearson_linear,
        "pearson_log10": pearson_log,
        "spearman": spearman,
        "rank_and_fit_sample_size": int(len(sample)),
        "log10_fit_slope": float(slope),
        "log10_fit_intercept": float(intercept),
        "log10_fit_r_squared": 1.0 - residual_sum / total_sum if total_sum else None,
    }


def _load_linked_correlation_data(
    root_path: Path,
    rng: np.random.Generator,
    rank_sample_size: int,
) -> tuple[dict[str, object], dict[str, np.ndarray]]:
    parent_branches = [
        "peak_object_id",
        "channel_number",
        "area_max_peak_adc",
        "area_full_integral",
        "area_time_trig_to_max_ns",
        "area_time_trig_to_end_ns",
        "area_peak_width_ns",
        "status_code",
        "n_subpeaks",
    ]
    _require_tree(root_path, "peak_objects", parent_branches)
    _require_tree(
        root_path,
        "peak_subpeaks",
        ["parent_peak_object_id", "peak_height", "peak_time_ns"],
    )
    parent_raw = ROOT.RDataFrame("peak_objects", str(root_path)).AsNumpy(parent_branches)
    parent_id = np.asarray(parent_raw["peak_object_id"], dtype=np.int64)
    if not np.array_equal(parent_id, np.arange(len(parent_id), dtype=np.int64)):
        raise RuntimeError("peak_object_id must be dense and ordered for aggregate linking.")
    channel = np.asarray(parent_raw["channel_number"], dtype=np.int8)
    max_adc = np.asarray(parent_raw["area_max_peak_adc"], dtype=np.int16)
    full_integral = np.asarray(parent_raw["area_full_integral"], dtype=np.int64)
    area_max_time = np.asarray(parent_raw["area_time_trig_to_max_ns"], dtype=np.int64)
    area_end_time = np.asarray(parent_raw["area_time_trig_to_end_ns"], dtype=np.int64)
    width_ns = np.asarray(parent_raw["area_peak_width_ns"], dtype=np.float64)
    status = np.asarray(parent_raw["status_code"], dtype=np.int8)
    stored_n_subpeaks = np.asarray(parent_raw["n_subpeaks"], dtype=np.int32)
    del parent_raw, parent_id

    sub_raw = ROOT.RDataFrame("peak_subpeaks", str(root_path)).AsNumpy(
        ["parent_peak_object_id", "peak_height", "peak_time_ns"]
    )
    sub_parent = np.asarray(sub_raw["parent_peak_object_id"], dtype=np.int64)
    sub_height = np.abs(np.asarray(sub_raw["peak_height"], dtype=np.float64))
    sub_time = np.asarray(sub_raw["peak_time_ns"], dtype=np.int64)
    del sub_raw
    linked = sub_parent >= 0
    linked_parent = sub_parent[linked]
    linked_height = sub_height[linked]
    linked_time = sub_time[linked]
    linked_count = np.bincount(linked_parent, minlength=len(channel)).astype(np.int32)
    summed_height = np.bincount(
        linked_parent,
        weights=linked_height,
        minlength=len(channel),
    )
    max_height = np.zeros(len(channel), dtype=np.float64)
    np.maximum.at(max_height, linked_parent, linked_height)
    max_height_time = np.zeros(len(channel), dtype=np.int64)
    deepest = linked_height == max_height[linked_parent]
    np.maximum.at(
        max_height_time,
        linked_parent[deepest],
        linked_time[deepest],
    )
    if not np.array_equal(linked_count, stored_n_subpeaks):
        raise RuntimeError("Stored n_subpeaks does not match the peak_subpeaks parent IDs.")
    del sub_parent, sub_height, sub_time, linked_parent, linked_height, linked_time

    valid = status == 0
    valid_with_height = valid & (linked_count > 0)
    valid_without_height = valid & (linked_count == 0)
    invalid = status == 3
    area_adc_samples = np.abs(full_integral).astype(np.float64) / 16.0
    valid_area = area_adc_samples[valid_with_height]
    valid_sum_height = summed_height[valid_with_height]
    valid_max_height = max_height[valid_with_height]
    valid_width_ns = width_ns[valid_with_height]
    valid_n_subpeaks = linked_count[valid_with_height]
    valid_channel = channel[valid_with_height]
    valid_area_max = np.abs(max_adc[valid_with_height]).astype(np.float64)
    valid_area_max_time = area_max_time[valid_with_height]
    valid_area_end_time = area_end_time[valid_with_height]
    valid_max_height_time = max_height_time[valid_with_height]
    width_weighted_height = valid_sum_height * np.maximum(valid_width_ns / 4.0, 1.0)

    correlations: dict[str, object] = {
        "all_channels": {
            "area_vs_summed_height": _correlation_summary(
                valid_sum_height, valid_area, rng, rank_sample_size
            ),
            "area_vs_max_height": _correlation_summary(
                valid_max_height, valid_area, rng, rank_sample_size
            ),
            "area_vs_summed_height_times_parent_width": _correlation_summary(
                width_weighted_height, valid_area, rng, rank_sample_size
            ),
        },
        "by_channel": {},
        "by_subpeak_multiplicity": {},
    }
    for selected_channel in CHANNELS:
        mask = valid_channel == selected_channel
        correlations["by_channel"][f"ch{selected_channel}"] = {
            "area_vs_summed_height": _correlation_summary(
                valid_sum_height[mask], valid_area[mask], rng, rank_sample_size
            ),
            "area_vs_max_height": _correlation_summary(
                valid_max_height[mask], valid_area[mask], rng, rank_sample_size
            ),
            "parent_count": int(np.count_nonzero(mask)),
        }
    for label, mask in [
        ("1", valid_n_subpeaks == 1),
        ("2", valid_n_subpeaks == 2),
        ("3", valid_n_subpeaks == 3),
        ("4", valid_n_subpeaks == 4),
        ("5_plus", valid_n_subpeaks >= 5),
    ]:
        correlations["by_subpeak_multiplicity"][label] = {
            "area_vs_summed_height": _correlation_summary(
                valid_sum_height[mask], valid_area[mask], rng, rank_sample_size
            ),
            "parent_count": int(np.count_nonzero(mask)),
            "median_area_adc_samples": (
                float(np.median(valid_area[mask])) if np.any(mask) else None
            ),
            "median_summed_height_adc": (
                float(np.median(valid_sum_height[mask])) if np.any(mask) else None
            ),
        }

    max_match = valid_area_max == valid_max_height
    max_mismatch = ~max_match
    mismatch_end_minus_deepest = (
        valid_area_end_time[max_mismatch] - valid_max_height_time[max_mismatch]
    )
    mismatch_deepest_minus_stored_max_time = (
        valid_max_height_time[max_mismatch] - valid_area_max_time[max_mismatch]
    )
    effective_width_samples = valid_area / valid_sum_height
    bookkeeping = {
        "all_area_records": int(len(channel)),
        "valid_charge_parents": int(np.count_nonzero(valid)),
        "valid_with_linked_heights": int(np.count_nonzero(valid_with_height)),
        "valid_without_linked_heights": int(np.count_nonzero(valid_without_height)),
        "valid_without_linked_height_fraction": float(
            np.count_nonzero(valid_without_height) / np.count_nonzero(valid)
        ),
        "zero_integral_invalid_timing_records": int(np.count_nonzero(invalid)),
        "linked_height_records": int(np.sum(linked_count)),
        "area_max_matches_largest_linked_height": int(np.count_nonzero(max_match)),
        "area_max_matches_largest_linked_height_fraction": float(np.mean(max_match)),
        "area_max_mismatches": {
            "total": int(np.count_nonzero(max_mismatch)),
            "linked_height_deeper_than_area_max": int(
                np.count_nonzero(valid_max_height[max_mismatch] > valid_area_max[max_mismatch])
            ),
            "linked_height_shallower_than_area_max": int(
                np.count_nonzero(valid_max_height[max_mismatch] < valid_area_max[max_mismatch])
            ),
            "deepest_linked_height_exactly_at_area_end": int(
                np.count_nonzero(mismatch_end_minus_deepest == 0)
            ),
            "deepest_height_minus_stored_max_time_ns": {
                "median": (
                    float(np.median(mismatch_deepest_minus_stored_max_time))
                    if len(mismatch_deepest_minus_stored_max_time)
                    else None
                ),
                "p16": (
                    float(np.percentile(mismatch_deepest_minus_stored_max_time, 16.0))
                    if len(mismatch_deepest_minus_stored_max_time)
                    else None
                ),
                "p84": (
                    float(np.percentile(mismatch_deepest_minus_stored_max_time, 84.0))
                    if len(mismatch_deepest_minus_stored_max_time)
                    else None
                ),
            },
        },
        "effective_width_samples": {
            "median": float(np.median(effective_width_samples)),
            "p16": float(np.percentile(effective_width_samples, 16.0)),
            "p84": float(np.percentile(effective_width_samples, 84.0)),
            "p95": float(np.percentile(effective_width_samples, 95.0)),
        },
    }
    plot_data = {
        "area": valid_area,
        "sum_height": valid_sum_height,
        "max_height": valid_max_height,
        "width_ns": valid_width_ns,
        "n_subpeaks": valid_n_subpeaks,
        "channel": valid_channel,
        "effective_width_samples": effective_width_samples,
    }
    return {"correlations": correlations, "bookkeeping": bookkeeping}, plot_data


def _load_linkage_classification(root_path: Path) -> tuple[dict[str, object], dict[str, np.ndarray]]:
    area_branches = [
        "peak_object_id",
        "internal_event_number",
        "event_number",
        "source_sub_event_number",
        "channel_number",
        "source_peak_area_index",
        "area_max_peak_adc",
        "area_full_integral",
        "area_time_trig_to_max_ns",
        "area_time_trig_to_begin_ns",
        "area_time_trig_to_end_ns",
        "area_peak_width_ns",
        "status_code",
        "n_subpeaks",
    ]
    height_branches = [
        "subpeak_id",
        "internal_event_number",
        "event_number",
        "source_sub_event_number",
        "channel_number",
        "source_peak_height_index",
        "peak_time_ns",
        "peak_height",
        "link_status_code",
    ]
    area_raw = ROOT.RDataFrame("peak_objects", str(root_path)).AsNumpy(area_branches)
    height_raw = ROOT.RDataFrame("peak_subpeaks", str(root_path)).AsNumpy(height_branches)

    area_internal = np.asarray(area_raw["internal_event_number"], dtype=np.int32)
    area_event = np.asarray(area_raw["event_number"], dtype=np.int32)
    area_subevent = np.asarray(area_raw["source_sub_event_number"], dtype=np.int16)
    area_channel = np.asarray(area_raw["channel_number"], dtype=np.int8)
    area_index = np.asarray(area_raw["source_peak_area_index"], dtype=np.int16)
    area_max_adc = np.asarray(area_raw["area_max_peak_adc"], dtype=np.int16)
    area_full_integral = np.asarray(area_raw["area_full_integral"], dtype=np.int64)
    area_max_time = np.asarray(area_raw["area_time_trig_to_max_ns"], dtype=np.int64)
    area_begin = np.asarray(area_raw["area_time_trig_to_begin_ns"], dtype=np.int64)
    area_end = np.asarray(area_raw["area_time_trig_to_end_ns"], dtype=np.int64)
    area_width = np.asarray(area_raw["area_peak_width_ns"], dtype=np.int32)
    area_status = np.asarray(area_raw["status_code"], dtype=np.int8)
    area_n_subpeaks = np.asarray(area_raw["n_subpeaks"], dtype=np.int32)
    del area_raw

    height_id = np.asarray(height_raw["subpeak_id"], dtype=np.int64)
    height_internal = np.asarray(height_raw["internal_event_number"], dtype=np.int32)
    height_event = np.asarray(height_raw["event_number"], dtype=np.int32)
    height_subevent = np.asarray(height_raw["source_sub_event_number"], dtype=np.int16)
    height_channel = np.asarray(height_raw["channel_number"], dtype=np.int8)
    height_index = np.asarray(height_raw["source_peak_height_index"], dtype=np.int16)
    height_time = np.asarray(height_raw["peak_time_ns"], dtype=np.int64)
    height_signed = np.asarray(height_raw["peak_height"], dtype=np.int16)
    height_value = np.abs(height_signed).astype(np.int16)
    link_status = np.asarray(height_raw["link_status_code"], dtype=np.int8)
    del height_raw

    area_key = _compact_key(area_internal, area_event, area_channel)
    height_key = _compact_key(height_internal, height_event, height_channel)
    invalid_mask = area_status == 3
    invalid_indices = np.flatnonzero(invalid_mask)
    orphan_indices = np.flatnonzero(link_status == 1)
    invalid_order = np.lexsort((area_begin[invalid_indices], area_key[invalid_indices]))
    orphan_order = np.lexsort((height_time[orphan_indices], height_key[orphan_indices]))
    invalid_indices = invalid_indices[invalid_order]
    orphan_indices = orphan_indices[orphan_order]
    invalid_keys = area_key[invalid_indices]
    orphan_keys = height_key[orphan_indices]
    invalid_boundaries = np.flatnonzero(invalid_keys[1:] != invalid_keys[:-1]) + 1
    orphan_boundaries = np.flatnonzero(orphan_keys[1:] != orphan_keys[:-1]) + 1
    invalid_starts = np.concatenate(([0], invalid_boundaries))
    invalid_stops = np.concatenate((invalid_boundaries, [len(invalid_indices)]))
    orphan_starts = np.concatenate(([0], orphan_boundaries))
    orphan_stops = np.concatenate((orphan_boundaries, [len(orphan_indices)]))
    invalid_groups = {
        int(invalid_keys[start]): (int(start), int(stop))
        for start, stop in zip(invalid_starts, invalid_stops)
    }
    invalid_contained_height_count = np.zeros(len(invalid_indices), dtype=np.int16)
    invalid_contained_max_height = np.zeros(len(invalid_indices), dtype=np.int16)
    orphan_inside_invalid = np.zeros(len(orphan_indices), dtype=bool)
    interval_overlap_pairs = 0

    for orphan_start, orphan_stop in zip(orphan_starts, orphan_stops):
        key = int(orphan_keys[orphan_start])
        area_slice = invalid_groups.get(key)
        if area_slice is None:
            continue
        area_start, area_stop = area_slice
        selected_areas = invalid_indices[area_start:area_stop]
        begins = area_begin[selected_areas]
        ends = area_end[selected_areas]
        interval_overlap_pairs += int(np.count_nonzero(begins[1:] <= ends[:-1]))
        selected_heights = orphan_indices[orphan_start:orphan_stop]
        times = height_time[selected_heights]
        candidate = np.searchsorted(begins, times, side="right") - 1
        has_candidate = candidate >= 0
        safe_candidate = np.maximum(candidate, 0)
        inside = has_candidate & (times <= ends[safe_candidate])
        if not np.any(inside):
            continue
        local_area = safe_candidate[inside]
        local_height = np.flatnonzero(inside)
        orphan_inside_invalid[orphan_start + local_height] = True
        np.add.at(invalid_contained_height_count, area_start + local_area, 1)
        np.maximum.at(
            invalid_contained_max_height,
            area_start + local_area,
            height_value[selected_heights[inside]],
        )

    invalid_has_height = invalid_contained_height_count > 0
    invalid_max_match = (
        np.abs(area_max_adc[invalid_indices]).astype(np.int16)
        == invalid_contained_max_height
    ) & invalid_has_height

    valid_mask = area_status == 0
    valid_without_height_mask = valid_mask & (area_n_subpeaks == 0)
    valid_with_height_mask = valid_mask & (area_n_subpeaks > 0)
    valid_without_indices = np.flatnonzero(valid_without_height_mask)

    height_order = np.lexsort((height_time, height_key))
    sorted_height_key = height_key[height_order]
    height_boundaries = np.flatnonzero(sorted_height_key[1:] != sorted_height_key[:-1]) + 1
    height_starts = np.concatenate(([0], height_boundaries))
    height_stops = np.concatenate((height_boundaries, [len(height_order)]))
    height_groups = {
        int(sorted_height_key[start]): (int(start), int(stop))
        for start, stop in zip(height_starts, height_stops)
    }
    nearest_distance_to_max = np.full(len(valid_without_indices), np.inf, dtype=np.float64)
    nearest_distance_to_interval = np.full(len(valid_without_indices), np.inf, dtype=np.float64)
    nearest_height_value = np.zeros(len(valid_without_indices), dtype=np.int16)
    for output_index, parent_index in enumerate(valid_without_indices):
        group = height_groups.get(int(area_key[parent_index]))
        if group is None:
            continue
        start, stop = group
        selected = height_order[start:stop]
        times = height_time[selected]
        position = int(np.searchsorted(times, area_max_time[parent_index], side="left"))
        candidates = [candidate for candidate in (position - 1, position) if 0 <= candidate < len(times)]
        if not candidates:
            continue
        nearest = min(candidates, key=lambda candidate: abs(int(times[candidate]) - int(area_max_time[parent_index])))
        nearest_time = int(times[nearest])
        nearest_distance_to_max[output_index] = abs(nearest_time - int(area_max_time[parent_index]))
        if nearest_time < area_begin[parent_index]:
            interval_distance = int(area_begin[parent_index]) - nearest_time
        elif nearest_time > area_end[parent_index]:
            interval_distance = nearest_time - int(area_end[parent_index])
        else:
            interval_distance = 0
        nearest_distance_to_interval[output_index] = interval_distance
        nearest_height_value[output_index] = height_value[selected[nearest]]

    height_subkey = _subevent_key(
        height_internal,
        height_event,
        height_subevent,
        height_channel,
    )
    area_subkey = _subevent_key(area_internal, area_event, area_subevent, area_channel)
    unique_height_subkeys, height_counts = np.unique(height_subkey, return_counts=True)
    unique_area_subkeys, area_counts = np.unique(area_subkey, return_counts=True)
    noheight_height_count = _lookup_counts(
        area_subkey[valid_without_indices], unique_height_subkeys, height_counts
    )
    noheight_area_count = _lookup_counts(
        area_subkey[valid_without_indices], unique_area_subkeys, area_counts
    )
    invalid_without_height_indices = invalid_indices[~invalid_has_height]
    invalid_noheight_height_count = _lookup_counts(
        area_subkey[invalid_without_height_indices], unique_height_subkeys, height_counts
    )
    invalid_noheight_area_count = _lookup_counts(
        area_subkey[invalid_without_height_indices], unique_area_subkeys, area_counts
    )
    valid_height_count = _lookup_counts(
        area_subkey[valid_mask], unique_height_subkeys, height_counts
    )
    valid_area_count = _lookup_counts(
        area_subkey[valid_mask], unique_area_subkeys, area_counts
    )

    by_channel: dict[str, object] = {}
    for channel in CHANNELS:
        area_ch = area_channel == channel
        height_ch = height_channel == channel
        invalid_ch_local = area_channel[invalid_indices] == channel
        orphan_ch_local = height_channel[orphan_indices] == channel
        by_channel[f"ch{channel}"] = {
            "valid_with_height": int(np.count_nonzero(valid_with_height_mask & area_ch)),
            "valid_without_height": int(np.count_nonzero(valid_without_height_mask & area_ch)),
            "invalid_zero_integral": int(np.count_nonzero(invalid_mask & area_ch)),
            "linked_heights": int(np.count_nonzero((link_status == 0) & height_ch)),
            "orphan_heights": int(np.count_nonzero((link_status == 1) & height_ch)),
            "orphan_heights_inside_invalid_area": int(
                np.count_nonzero(orphan_inside_invalid & orphan_ch_local)
            ),
            "invalid_areas_with_contained_orphan": int(
                np.count_nonzero(invalid_has_height & invalid_ch_local)
            ),
        }

    finite_nearest = np.isfinite(nearest_distance_to_interval)
    orphan_elsewhere_indices = orphan_indices[~orphan_inside_invalid]
    orphan_elsewhere_records = [
        {
            "subpeak_id": int(height_id[index]),
            "internal_event_number": int(height_internal[index]),
            "event_number": int(height_event[index]),
            "source_sub_event_number": int(height_subevent[index]),
            "channel_number": int(height_channel[index]),
            "source_peak_height_index": int(height_index[index]),
            "peak_time_ns": int(height_time[index]),
            "peak_height_adc": int(height_signed[index]),
        }
        for index in orphan_elsewhere_indices[:20]
    ]
    classification = {
        "height_records": {
            "total": int(len(height_time)),
            "uniquely_linked_to_valid_parent": int(np.count_nonzero(link_status == 0)),
            "orphan_no_valid_parent": int(np.count_nonzero(link_status == 1)),
            "ambiguous": int(np.count_nonzero(link_status == 2)),
            "orphan_inside_zero_integral_invalid_area": int(np.count_nonzero(orphan_inside_invalid)),
            "orphan_inside_zero_integral_invalid_area_fraction": float(
                np.count_nonzero(orphan_inside_invalid) / max(np.count_nonzero(link_status == 1), 1)
            ),
            "orphan_elsewhere": int(len(orphan_elsewhere_indices)),
            "orphan_elsewhere_records_first_20": orphan_elsewhere_records,
        },
        "invalid_area_records": {
            "total": int(len(invalid_indices)),
            "with_at_least_one_contained_orphan_height": int(np.count_nonzero(invalid_has_height)),
            "with_at_least_one_contained_orphan_height_fraction": float(np.mean(invalid_has_height)),
            "with_exactly_one_contained_orphan_height": int(
                np.count_nonzero(invalid_contained_height_count == 1)
            ),
            "with_multiple_contained_orphan_heights": int(
                np.count_nonzero(invalid_contained_height_count > 1)
            ),
            "without_contained_orphan_height": int(len(invalid_without_height_indices)),
            "without_height_source_subevent_at_height_cap": int(
                np.count_nonzero(
                    invalid_noheight_height_count >= HEIGHT_RECORD_CAP_PER_SUBEVENT
                )
            ),
            "without_height_source_subevent_at_height_cap_fraction": float(
                np.mean(invalid_noheight_height_count >= HEIGHT_RECORD_CAP_PER_SUBEVENT)
            ),
            "without_height_source_subevent_at_area_cap": int(
                np.count_nonzero(
                    invalid_noheight_area_count >= AREA_RECORD_CAP_PER_SUBEVENT
                )
            ),
            "without_height_source_subevent_at_area_cap_fraction": float(
                np.mean(invalid_noheight_area_count >= AREA_RECORD_CAP_PER_SUBEVENT)
            ),
            "max_adc_matches_largest_contained_orphan": int(np.count_nonzero(invalid_max_match)),
            "max_adc_matches_largest_contained_orphan_fraction_among_nonempty": float(
                np.count_nonzero(invalid_max_match) / max(np.count_nonzero(invalid_has_height), 1)
            ),
            "interval_overlap_pairs": int(interval_overlap_pairs),
            "width_ns": {
                "median": float(np.median(area_width[invalid_indices])),
                "p95": float(np.percentile(area_width[invalid_indices], 95.0)),
                "max": int(np.max(area_width[invalid_indices])),
            },
        },
        "valid_areas_without_linked_height": {
            "total": int(len(valid_without_indices)),
            "fraction_of_valid_areas": float(len(valid_without_indices) / np.count_nonzero(valid_mask)),
            "source_subevent_at_height_cap": int(
                np.count_nonzero(noheight_height_count >= HEIGHT_RECORD_CAP_PER_SUBEVENT)
            ),
            "source_subevent_at_height_cap_fraction": float(
                np.mean(noheight_height_count >= HEIGHT_RECORD_CAP_PER_SUBEVENT)
            ),
            "source_subevent_at_area_cap": int(
                np.count_nonzero(noheight_area_count >= AREA_RECORD_CAP_PER_SUBEVENT)
            ),
            "source_subevent_at_area_cap_fraction": float(
                np.mean(noheight_area_count >= AREA_RECORD_CAP_PER_SUBEVENT)
            ),
            "source_peak_area_index_median": float(np.median(area_index[valid_without_indices])),
            "source_peak_area_index_p95": float(np.percentile(area_index[valid_without_indices], 95.0)),
            "nearest_height_distance_to_area_max_ns": {
                "median": float(np.median(nearest_distance_to_max[np.isfinite(nearest_distance_to_max)])),
                "p16": float(np.percentile(nearest_distance_to_max[np.isfinite(nearest_distance_to_max)], 16.0)),
                "p84": float(np.percentile(nearest_distance_to_max[np.isfinite(nearest_distance_to_max)], 84.0)),
            },
            "nearest_height_distance_outside_interval_ns": {
                "within_4_ns": int(np.count_nonzero(finite_nearest & (nearest_distance_to_interval <= 4.0))),
                "within_8_ns": int(np.count_nonzero(finite_nearest & (nearest_distance_to_interval <= 8.0))),
                "within_20_ns": int(np.count_nonzero(finite_nearest & (nearest_distance_to_interval <= 20.0))),
                "within_100_ns": int(np.count_nonzero(finite_nearest & (nearest_distance_to_interval <= 100.0))),
                "median": float(np.median(nearest_distance_to_interval[finite_nearest])),
            },
            "nearest_height_matches_area_max_adc": int(
                np.count_nonzero(
                    nearest_height_value
                    == np.abs(area_max_adc[valid_without_indices]).astype(np.int16)
                )
            ),
        },
        "valid_area_subevent_caps_baseline": {
            "height_cap_fraction_all_valid": float(
                np.mean(valid_height_count >= HEIGHT_RECORD_CAP_PER_SUBEVENT)
            ),
            "area_cap_fraction_all_valid": float(
                np.mean(valid_area_count >= AREA_RECORD_CAP_PER_SUBEVENT)
            ),
        },
        "by_channel": by_channel,
    }
    plot_data = {
        "nearest_interval_distance": nearest_distance_to_interval[finite_nearest],
        "noheight_height_count": noheight_height_count,
        "noheight_area_count": noheight_area_count,
        "invalid_contained_count": invalid_contained_height_count,
        "area_categories": np.asarray(
            [
                np.count_nonzero(valid_with_height_mask),
                np.count_nonzero(valid_without_height_mask),
                np.count_nonzero(invalid_has_height),
                np.count_nonzero(~invalid_has_height),
            ],
            dtype=np.int64,
        ),
        "height_categories": np.asarray(
            [
                np.count_nonzero(link_status == 0),
                np.count_nonzero(orphan_inside_invalid),
                np.count_nonzero((link_status == 1)) - np.count_nonzero(orphan_inside_invalid),
            ],
            dtype=np.int64,
        ),
    }
    return classification, plot_data


def _plot_correlations(
    path: Path,
    data: dict[str, np.ndarray],
    rng: np.random.Generator,
    plot_sample_size: int,
) -> None:
    if len(data["area"]) > plot_sample_size:
        sample = rng.choice(len(data["area"]), size=plot_sample_size, replace=False)
    else:
        sample = np.arange(len(data["area"]))
    area = data["area"][sample]
    sum_height = data["sum_height"][sample]
    width_ns = data["width_ns"][sample]
    n_subpeaks = data["n_subpeaks"][sample]
    channel = data["channel"][sample]
    effective_width = data["effective_width_samples"][sample]

    fig, axes = plt.subplots(2, 2, figsize=(13, 9))
    histogram = axes[0, 0].hexbin(
        np.log10(sum_height),
        np.log10(area),
        gridsize=85,
        mincnt=1,
        bins="log",
        cmap="viridis",
    )
    axes[0, 0].set_xlabel("log10 summed linked |height| (ADC)")
    axes[0, 0].set_ylabel("log10 |full integral| / 16 (ADC-samples)")
    axes[0, 0].set_title("Valid parent charge versus summed subpeak height")
    fig.colorbar(histogram, ax=axes[0, 0], label="log10 sampled parents per hex")

    colors = {1: "#1E88E5", 2: "#D55E00", 3: "#009E73"}
    bins = np.logspace(
        np.log10(max(float(np.min(sum_height)), 1.0)),
        np.log10(float(np.max(sum_height))),
        35,
    )
    for selected_channel in CHANNELS:
        mask = channel == selected_channel
        indices = np.digitize(sum_height[mask], bins) - 1
        centers: list[float] = []
        medians: list[float] = []
        for bin_index in range(len(bins) - 1):
            values = area[mask][indices == bin_index]
            if len(values) < 10:
                continue
            centers.append(float(np.sqrt(bins[bin_index] * bins[bin_index + 1])))
            medians.append(float(np.median(values)))
        axes[0, 1].plot(centers, medians, marker="o", markersize=3, color=colors[selected_channel], label=f"PMT {selected_channel}")
    axes[0, 1].set_xscale("log")
    axes[0, 1].set_yscale("log")
    axes[0, 1].set_xlabel("summed linked |height| (ADC)")
    axes[0, 1].set_ylabel("median |full integral| / 16 (ADC-samples)")
    axes[0, 1].set_title("Median trend by PMT")
    axes[0, 1].grid(True, which="both", alpha=0.25)
    axes[0, 1].legend()

    multiplicities = [1, 2, 3, 4, 5]
    box_values = [
        effective_width[n_subpeaks == value]
        if value < 5
        else effective_width[n_subpeaks >= 5]
        for value in multiplicities
    ]
    box_values = [values[np.isfinite(values) & (values > 0.0)] for values in box_values]
    axes[1, 0].boxplot(box_values, tick_labels=["1", "2", "3", "4", "5+"], showfliers=False)
    axes[1, 0].set_yscale("log")
    axes[1, 0].set_xlabel("linked subpeaks per parent")
    axes[1, 0].set_ylabel("area / summed height (effective samples)")
    axes[1, 0].set_title("Integral-to-height scale versus multiplicity")
    axes[1, 0].grid(True, axis="y", which="both", alpha=0.25)

    axes[1, 1].hexbin(
        np.maximum(width_ns / 4.0, 1.0),
        effective_width,
        gridsize=70,
        mincnt=1,
        bins="log",
        xscale="log",
        yscale="log",
        cmap="magma",
    )
    axes[1, 1].set_xlabel("parent begin-to-end width (4 ns samples)")
    axes[1, 1].set_ylabel("area / summed height (effective samples)")
    axes[1, 1].set_title("Pulse width explains part of the remaining scatter")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _plot_bookkeeping(path: Path, data: dict[str, np.ndarray]) -> None:
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.5))
    area_labels = ["valid + heights", "valid, no height", "zero/invalid + height", "zero/invalid, no height"]
    height_labels = ["linked valid", "orphan in zero/invalid area", "orphan elsewhere"]
    axes[0, 0].bar(np.arange(4), data["area_categories"], color=["#009E73", "#E69F00", "#56B4E9", "#777777"])
    axes[0, 0].set_xticks(np.arange(4), area_labels, rotation=18, ha="right")
    axes[0, 0].set_yscale("log")
    axes[0, 0].set_ylabel("area records")
    axes[0, 0].set_title("Area-record categories")
    axes[0, 0].grid(True, axis="y", which="both", alpha=0.25)

    axes[0, 1].bar(np.arange(3), data["height_categories"], color=["#009E73", "#56B4E9", "#D55E00"])
    axes[0, 1].set_xticks(np.arange(3), height_labels, rotation=18, ha="right")
    axes[0, 1].set_yscale("log")
    axes[0, 1].set_ylabel("height records")
    axes[0, 1].set_title("Why height records are not linked")
    axes[0, 1].grid(True, axis="y", which="both", alpha=0.25)

    finite_distance = data["nearest_interval_distance"]
    bins = np.logspace(0.0, np.log10(max(float(np.max(finite_distance)), 2.0)), 70)
    axes[1, 0].hist(finite_distance[finite_distance > 0.0], bins=bins, histtype="step", linewidth=1.4)
    axes[1, 0].set_xscale("log")
    axes[1, 0].set_yscale("log")
    axes[1, 0].set_xlabel("nearest stored height outside valid area interval (ns)")
    axes[1, 0].set_ylabel("valid areas without a linked height")
    axes[1, 0].set_title("Missing-height area timing")
    axes[1, 0].grid(True, which="both", alpha=0.25)

    height_counts = data["noheight_height_count"]
    area_counts = data["noheight_area_count"]
    axes[1, 1].scatter(height_counts, area_counts, s=5, alpha=0.2)
    axes[1, 1].axvline(HEIGHT_RECORD_CAP_PER_SUBEVENT, color="#D55E00", linestyle="--", label="height cap")
    axes[1, 1].axhline(AREA_RECORD_CAP_PER_SUBEVENT, color="#1E88E5", linestyle="--", label="area cap")
    axes[1, 1].set_xlabel("stored heights in source subevent")
    axes[1, 1].set_ylabel("stored areas in source subevent")
    axes[1, 1].set_title("Readout saturation for valid areas missing heights")
    axes[1, 1].grid(True, alpha=0.25)
    axes[1, 1].legend()
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _write_text_summary(path: Path, summary: dict[str, object]) -> None:
    bookkeeping = summary["linked_parent_validation"]["bookkeeping"]
    all_correlations = summary["linked_parent_validation"]["correlations"]["all_channels"]
    correlation = all_correlations["area_vs_summed_height"]
    width_correlation = all_correlations["area_vs_summed_height_times_parent_width"]
    classification = summary["linkage_classification"]
    valid_missing = classification["valid_areas_without_linked_height"]
    invalid = classification["invalid_area_records"]
    heights = classification["height_records"]
    max_mismatches = bookkeeping["area_max_mismatches"]
    lines = [
        "Peak-area / linked-height validation",
        f"Input ROOT: {summary['input_root']}",
        "",
        "Valid parent correlation:",
        f"  Parents with linked heights: {bookkeeping['valid_with_linked_heights']}",
        f"  Pearson linear area vs summed height: {correlation['pearson_linear']:.6f}",
        f"  Pearson log10 area vs summed height: {correlation['pearson_log10']:.6f}",
        f"  Spearman area vs summed height: {correlation['spearman']:.6f}",
        f"  Spearman area vs summed height x parent width: "
        f"{width_correlation['spearman']:.6f}",
        f"  Area max equals largest linked height: "
        f"{bookkeeping['area_max_matches_largest_linked_height_fraction']:.4%}",
        f"  Area-max mismatches with a deeper height exactly at area end: "
        f"{max_mismatches['deepest_linked_height_exactly_at_area_end']} / "
        f"{max_mismatches['total']}",
        "",
        "Valid areas without linked heights:",
        f"  {valid_missing['total']} / {bookkeeping['valid_charge_parents']} "
        f"({valid_missing['fraction_of_valid_areas']:.4%})",
        f"  Source subevent at 80-height cap: "
        f"{valid_missing['source_subevent_at_height_cap_fraction']:.4%}",
        "",
        "Orphan heights and incomplete area records:",
        f"  Orphan heights: {heights['orphan_no_valid_parent']}",
        f"  Orphans inside zero-integral/invalid area windows: "
        f"{heights['orphan_inside_zero_integral_invalid_area']} "
        f"({heights['orphan_inside_zero_integral_invalid_area_fraction']:.4%})",
        f"  Orphans outside both valid and incomplete area windows: "
        f"{heights['orphan_elsewhere']}",
        f"  Zero-integral/invalid areas with contained orphan height: "
        f"{invalid['with_at_least_one_contained_orphan_height']} / {invalid['total']} "
        f"({invalid['with_at_least_one_contained_orphan_height_fraction']:.4%})",
        f"  Zero-integral/invalid areas without a stored height: "
        f"{invalid['without_contained_orphan_height']}",
        f"  Their source subevent is at the 80-height cap: "
        f"{invalid['without_height_source_subevent_at_height_cap_fraction']:.4%}",
        "",
        "Firmware interpretation:",
        "  A normal area is only emitted after peak_found; valid area objects should therefore own a height.",
        "  In SendSum2, peak_found and all_above_threshold can occur on the same clock. The height and area marker are emitted, but sum_pulse, sum0, and max-time are not latched on that branch.",
        "  Height and area FIFOs are independent, and their full flags are not used to block or flag writes.",
        "",
        "Outputs:",
        f"  {summary['summary_json']}",
        f"  {summary['summary_txt']}",
        f"  {summary['correlation_png']}",
        f"  {summary['bookkeeping_png']}",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate parent areas against linked peak heights.")
    parser.add_argument("--input-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output-dir", type=Path, default=EXPORT_DIR)
    parser.add_argument("--output-prefix", default=None)
    parser.add_argument("--rank-sample-size", type=int, default=300000)
    parser.add_argument("--plot-sample-size", type=int, default=350000)
    parser.add_argument("--seed", type=int, default=20260712)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root_path = args.input_root if args.input_root.is_absolute() else REPO_ROOT / args.input_root
    output_dir = args.output_dir if args.output_dir.is_absolute() else REPO_ROOT / args.output_dir
    if not root_path.exists():
        raise SystemExit(f"Input ROOT file does not exist: {root_path}")
    if args.rank_sample_size < 1000 or args.plot_sample_size < 1000:
        raise SystemExit("Use at least 1000 records for correlation and plot samples.")

    ROOT.gROOT.SetBatch(True)
    rng = np.random.default_rng(args.seed)
    print("Aggregating linked heights by parent area...", flush=True)
    linked_validation, correlation_plot_data = _load_linked_correlation_data(
        root_path,
        rng,
        args.rank_sample_size,
    )
    print("Classifying orphan heights and incomplete area records...", flush=True)
    linkage_classification, bookkeeping_plot_data = _load_linkage_classification(root_path)

    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = args.output_prefix or f"{root_path.stem}_area_height_validation"
    summary_json = output_dir / f"{prefix}_summary.json"
    summary_txt = output_dir / f"{prefix}_summary.txt"
    correlation_png = output_dir / f"{prefix}_correlation.png"
    bookkeeping_png = output_dir / f"{prefix}_bookkeeping.png"
    _plot_correlations(
        correlation_png,
        correlation_plot_data,
        rng,
        args.plot_sample_size,
    )
    _plot_bookkeeping(bookkeeping_png, bookkeeping_plot_data)

    summary = {
        "input_root": str(root_path),
        "seed": args.seed,
        "linked_parent_validation": linked_validation,
        "linkage_classification": linkage_classification,
        "firmware_findings": {
            "normal_area_requires_peak": (
                "sumarea_module emits area words only when sum0_stop indicates peak_found"
            ),
            "short_pulse_incomplete_record_path": (
                "SendSum2 can see all_above_threshold and peak_found on the same clock; "
                "SendStrobeCheck then emits the record without the SendSum3 sum/max latches"
            ),
            "area_end_maximum_lag": (
                "all area-max mismatches have a deeper linked height exactly at the area end; "
                "the delayed minpeak update is not reflected in the emitted area marker"
            ),
            "independent_fifo_overflow_visibility": (
                "peakfinding connects independent height and area FIFO full outputs but does not use them"
            ),
            "fifo_depths": {
                "sumarea_fifo_input_words": 65536,
                "sumarea_words_per_record": 6,
                "peakhigh_fifo_input_records_64bit": 16384,
                "configured_readout_records_per_subevent": 80,
            },
        },
        "summary_json": str(summary_json),
        "summary_txt": str(summary_txt),
        "correlation_png": str(correlation_png),
        "bookkeeping_png": str(bookkeeping_png),
    }
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_text_summary(summary_txt, summary)
    print(summary_txt.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
