#!/usr/bin/env python3
"""Three-PMT parent-area coincidence extinction analysis."""

from __future__ import annotations

import argparse
import json
import math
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
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-codex")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
except ImportError as exc:
    raise SystemExit("matplotlib is required for coincidence plots.") from exc


REPO_ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = REPO_ROOT / "python_analysis" / "exports"
DEFAULT_ROOT = EXPORT_DIR / "data_20260303_134443_2026_03_04_18_40_55.root"
DEFAULT_CLOCK_SUMMARY = (
    EXPORT_DIR
    / "data_20260303_134443_2026_03_04_18_40_55_corrected_extinction_summary.json"
)
DEFAULT_WINDOWS_NS = (
    4.0,
    8.0,
    12.0,
    16.0,
    20.0,
    24.0,
    32.0,
    40.0,
    60.0,
    80.0,
    120.0,
    160.0,
    200.0,
    240.0,
)
DEFAULT_SHIFT_FRACTIONS = (-0.40, -0.25, 0.25, 0.40)
METRICS = {
    "count": "Three-fold coincidence count",
    "normalized_charge": "Geometric-mean normalized parent charge",
}


def _parse_float_list(text: str) -> tuple[float, ...]:
    try:
        values = tuple(float(part.strip()) for part in text.split(",") if part.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid comma-separated number list: {text}") from exc
    if not values:
        raise argparse.ArgumentTypeError("At least one number is required.")
    return values


def _symmetric_mod(values: np.ndarray | float, period: float) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    return ((array + 0.5 * period) % period) - 0.5 * period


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


def _load_parent_areas(
    root_path: Path,
    channels: tuple[int, int, int],
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    _require_tree(root_path, "events", ["internal_event_number"])
    _require_tree(
        root_path,
        "peak_objects",
        [
            "internal_event_number",
            "channel_number",
            "area_time_trig_to_max_ns",
            "area_full_integral",
            "is_charge_parent",
        ],
    )

    event_raw = ROOT.RDataFrame("events", str(root_path)).AsNumpy(["internal_event_number"])
    event_ids = np.asarray(event_raw["internal_event_number"], dtype=np.int64)
    event_ids.sort()
    if len(event_ids) == 0 or len(np.unique(event_ids)) != len(event_ids):
        raise RuntimeError("The events tree must contain unique internal event numbers.")

    channel_filter = " || ".join(f"channel_number == {channel}" for channel in channels)
    area_raw = (
        ROOT.RDataFrame("peak_objects", str(root_path))
        .Filter(f"is_charge_parent == 1 && ({channel_filter})")
        .AsNumpy(
            [
                "internal_event_number",
                "channel_number",
                "area_time_trig_to_max_ns",
                "area_full_integral",
            ]
        )
    )
    areas = {
        "event": np.asarray(area_raw["internal_event_number"], dtype=np.int64),
        "channel": np.asarray(area_raw["channel_number"], dtype=np.int16),
        "time_ns": np.asarray(area_raw["area_time_trig_to_max_ns"], dtype=np.float64),
        "charge": np.abs(np.asarray(area_raw["area_full_integral"], dtype=np.float64)),
    }
    record_event_index = np.searchsorted(event_ids, areas["event"])
    if (
        np.any(record_event_index >= len(event_ids))
        or np.any(event_ids[record_event_index] != areas["event"])
    ):
        raise RuntimeError("A parent-area record refers to an event absent from the events tree.")
    return event_ids, areas


def _phase_offset_for_channel(
    times_ns: np.ndarray,
    charges: np.ndarray,
    common_center_ns: float,
    period_ns: float,
    bin_width_ns: float,
    local_window_ns: float,
) -> dict[str, float | int]:
    if len(times_ns) == 0 or float(np.sum(charges)) <= 0.0:
        raise ValueError("Cannot estimate a channel offset without positively weighted records.")
    folded = _symmetric_mod(times_ns - common_center_ns, period_ns)
    edges = np.arange(-0.5 * period_ns, 0.5 * period_ns + bin_width_ns, bin_width_ns)
    histogram, edges = np.histogram(folded, bins=edges, weights=charges)
    max_bin = int(np.argmax(histogram))
    seed = 0.5 * (edges[max_bin] + edges[max_bin + 1])
    residual = _symmetric_mod(folded - seed, period_ns)
    local = np.abs(residual) <= local_window_ns
    correction = float(np.average(residual[local], weights=charges[local]))
    offset = float(_symmetric_mod(seed + correction, period_ns))
    return {
        "offset_ns": offset,
        "phase_center_before_alignment_ns": float(
            _symmetric_mod(common_center_ns + offset, period_ns)
        ),
        "seed_offset_ns": float(seed),
        "calibration_record_count": int(len(times_ns)),
        "local_record_count": int(np.count_nonzero(local)),
        "local_charge": float(np.sum(charges[local])),
    }


def _align_channels(
    areas: dict[str, np.ndarray],
    calibration_event_ids: np.ndarray,
    channels: tuple[int, int, int],
    common_center_ns: float,
    period_ns: float,
    bin_width_ns: float,
    local_window_ns: float,
) -> tuple[np.ndarray, dict[int, dict[str, float | int]]]:
    calibration = np.isin(areas["event"], calibration_event_ids)
    aligned_times = np.asarray(areas["time_ns"], dtype=np.float64).copy()
    details: dict[int, dict[str, float | int]] = {}
    for channel in channels:
        mask = calibration & (areas["channel"] == channel)
        detail = _phase_offset_for_channel(
            areas["time_ns"][mask],
            areas["charge"][mask],
            common_center_ns,
            period_ns,
            bin_width_ns,
            local_window_ns,
        )
        details[channel] = detail
        aligned_times[areas["channel"] == channel] -= float(detail["offset_ns"])
    return aligned_times, details


def _charge_normalizations(
    areas: dict[str, np.ndarray],
    aligned_times: np.ndarray,
    calibration_event_ids: np.ndarray,
    channels: tuple[int, int, int],
    common_center_ns: float,
    period_ns: float,
    in_time_window_ns: float,
) -> dict[int, float]:
    calibration = np.isin(areas["event"], calibration_event_ids)
    phase = _symmetric_mod(aligned_times - common_center_ns, period_ns)
    normalizations: dict[int, float] = {}
    for channel in channels:
        mask = calibration & (areas["channel"] == channel) & (np.abs(phase) <= in_time_window_ns)
        values = areas["charge"][mask]
        values = values[values > 0.0]
        if len(values) == 0:
            raise RuntimeError(f"Channel {channel} has no in-time calibration charge records.")
        normalizations[channel] = float(np.median(values))
    return normalizations


def _build_event_data(
    event_ids: np.ndarray,
    areas: dict[str, np.ndarray],
    aligned_times: np.ndarray,
    channels: tuple[int, int, int],
) -> list[dict[int, tuple[np.ndarray, np.ndarray]]]:
    order = np.lexsort((aligned_times, areas["channel"], areas["event"]))
    sorted_event = areas["event"][order]
    sorted_channel = areas["channel"][order]
    sorted_time = aligned_times[order]
    sorted_charge = areas["charge"][order]

    grouped: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}
    if len(order):
        boundaries = np.flatnonzero(
            (sorted_event[1:] != sorted_event[:-1])
            | (sorted_channel[1:] != sorted_channel[:-1])
        ) + 1
        starts = np.concatenate(([0], boundaries))
        stops = np.concatenate((boundaries, [len(order)]))
        for start, stop in zip(starts, stops):
            key = (int(sorted_event[start]), int(sorted_channel[start]))
            grouped[key] = (sorted_time[start:stop], sorted_charge[start:stop])

    empty = np.asarray([], dtype=np.float64)
    return [
        {
            channel: grouped.get((int(event_id), channel), (empty, empty))
            for channel in channels
        }
        for event_id in event_ids
    ]


def _bucket_shift_scan(
    event_data: list[dict[int, tuple[np.ndarray, np.ndarray]]],
    channels: tuple[int, int, int],
    anchor_channel: int,
    common_center_ns: float,
    period_ns: float,
    in_time_window_ns: float,
    shift_range: int,
) -> dict[str, object]:
    other_channels = tuple(channel for channel in channels if channel != anchor_channel)
    shifts = np.arange(-shift_range, shift_range + 1, dtype=np.int64)
    scores = np.zeros((len(shifts), len(shifts)), dtype=np.int64)
    for records in event_data:
        bucket_sets: dict[int, set[int]] = {}
        for channel in channels:
            channel_times = records[channel][0]
            phase = _symmetric_mod(channel_times - common_center_ns, period_ns)
            in_time = np.abs(phase) <= in_time_window_ns
            buckets = np.rint(
                (channel_times[in_time] - common_center_ns) / period_ns
            ).astype(np.int64)
            bucket_sets[channel] = set(np.unique(buckets).tolist())
        anchor_buckets = bucket_sets[anchor_channel]
        if not anchor_buckets:
            continue
        for first_index, first_shift in enumerate(shifts):
            shifted_first = {
                bucket + int(first_shift) for bucket in bucket_sets[other_channels[0]]
            }
            pair_overlap = anchor_buckets & shifted_first
            if not pair_overlap:
                continue
            for second_index, second_shift in enumerate(shifts):
                shifted_second = {
                    bucket + int(second_shift) for bucket in bucket_sets[other_channels[1]]
                }
                scores[first_index, second_index] += len(pair_overlap & shifted_second)

    best_score = int(np.max(scores)) if scores.size else 0
    best_indices = np.argwhere(scores == best_score)
    best_offsets = [
        {
            f"ch{other_channels[0]}_shift_periods": int(shifts[first_index]),
            f"ch{other_channels[1]}_shift_periods": int(shifts[second_index]),
            "overlapping_buckets": best_score,
        }
        for first_index, second_index in best_indices
    ]
    zero_index = int(np.flatnonzero(shifts == 0)[0])
    zero_score = int(scores[zero_index, zero_index])
    return {
        "definition": (
            "unique in-time accelerator buckets shared by all PMTs after applying candidate "
            "whole-period offsets to the two non-anchor channels"
        ),
        "anchor_channel": anchor_channel,
        "other_channels": list(other_channels),
        "shifts_periods": shifts.tolist(),
        "overlap_scores": scores.tolist(),
        "zero_shift_overlapping_buckets": zero_score,
        "zero_shift_score_percentile": float(100.0 * np.mean(scores <= zero_score)),
        "best_overlapping_buckets": best_score,
        "best_offsets": best_offsets,
        "applied_to_matching": False,
    }


def _match_threefold_anchor(
    records: dict[int, tuple[np.ndarray, np.ndarray]],
    channels: tuple[int, int, int],
    anchor_channel: int,
    max_span_ns: float,
) -> dict[str, np.ndarray]:
    """Match each sparse anchor to the closest unused records on the other channels."""
    if anchor_channel not in channels:
        raise ValueError("The anchor channel must be one of the three input channels.")
    if max_span_ns <= 0.0:
        raise ValueError("The coincidence span must be positive.")

    other_channels = tuple(channel for channel in channels if channel != anchor_channel)
    times = {channel: np.asarray(records[channel][0], dtype=np.float64) for channel in channels}
    charges = {channel: np.asarray(records[channel][1], dtype=np.float64) for channel in channels}
    used = {
        channel: np.zeros(len(times[channel]), dtype=bool)
        for channel in other_channels
    }
    matched_indices: dict[int, list[int]] = {channel: [] for channel in channels}

    channel_a, channel_b = other_channels
    for anchor_index, anchor_time in enumerate(times[anchor_channel]):
        a_start = int(np.searchsorted(times[channel_a], anchor_time - max_span_ns, side="left"))
        a_stop = int(np.searchsorted(times[channel_a], anchor_time + max_span_ns, side="right"))
        b_start = int(np.searchsorted(times[channel_b], anchor_time - max_span_ns, side="left"))
        b_stop = int(np.searchsorted(times[channel_b], anchor_time + max_span_ns, side="right"))
        candidates_a = np.flatnonzero(~used[channel_a][a_start:a_stop]) + a_start
        candidates_b = np.flatnonzero(~used[channel_b][b_start:b_stop]) + b_start
        if len(candidates_a) == 0 or len(candidates_b) == 0:
            continue

        best: tuple[float, float, float, int, int] | None = None
        for index_a in candidates_a:
            time_a = float(times[channel_a][index_a])
            for index_b in candidates_b:
                time_b = float(times[channel_b][index_b])
                minimum = min(float(anchor_time), time_a, time_b)
                maximum = max(float(anchor_time), time_a, time_b)
                span = maximum - minimum
                if span > max_span_ns:
                    continue
                mean_time = (float(anchor_time) + time_a + time_b) / 3.0
                score = (
                    span,
                    abs(mean_time - float(anchor_time)),
                    abs(time_a - float(anchor_time)) + abs(time_b - float(anchor_time)),
                    int(index_a),
                    int(index_b),
                )
                if best is None or score < best:
                    best = score
        if best is None:
            continue
        index_a = best[3]
        index_b = best[4]
        used[channel_a][index_a] = True
        used[channel_b][index_b] = True
        matched_indices[anchor_channel].append(anchor_index)
        matched_indices[channel_a].append(index_a)
        matched_indices[channel_b].append(index_b)

    count = len(matched_indices[anchor_channel])
    if count == 0:
        return {
            "time_matrix_ns": np.empty((0, 3), dtype=np.float64),
            "charge_matrix": np.empty((0, 3), dtype=np.float64),
        }
    time_matrix = np.column_stack(
        [times[channel][np.asarray(matched_indices[channel], dtype=np.int64)] for channel in channels]
    )
    charge_matrix = np.column_stack(
        [charges[channel][np.asarray(matched_indices[channel], dtype=np.int64)] for channel in channels]
    )
    return {"time_matrix_ns": time_matrix, "charge_matrix": charge_matrix}


def _evaluate_window(
    event_data: list[dict[int, tuple[np.ndarray, np.ndarray]]],
    event_ids: np.ndarray,
    channels: tuple[int, int, int],
    anchor_channel: int,
    max_span_ns: float,
    common_center_ns: float,
    period_ns: float,
    in_time_window_ns: float,
    charge_normalizations: dict[int, float],
    shift_channel: int | None = None,
    shift_ns: float = 0.0,
    collect_records: bool = False,
) -> dict[str, object]:
    count_in = np.zeros(len(event_ids), dtype=np.float64)
    count_out = np.zeros(len(event_ids), dtype=np.float64)
    charge_in = np.zeros(len(event_ids), dtype=np.float64)
    charge_out = np.zeros(len(event_ids), dtype=np.float64)
    collected: dict[str, list[np.ndarray]] = {
        "event": [],
        "phase_ns": [],
        "span_ns": [],
        "normalized_charge": [],
    }
    for channel in channels:
        collected[f"time_ch{channel}_ns"] = []

    normalization_vector = np.asarray(
        [charge_normalizations[channel] for channel in channels], dtype=np.float64
    )
    for event_index, records in enumerate(event_data):
        shifted_records = records
        if shift_channel is not None:
            shifted_records = dict(records)
            shifted_records[shift_channel] = (
                records[shift_channel][0] + shift_ns,
                records[shift_channel][1],
            )
        matches = _match_threefold_anchor(
            shifted_records,
            channels,
            anchor_channel,
            max_span_ns,
        )
        time_matrix = matches["time_matrix_ns"]
        if len(time_matrix) == 0:
            continue
        charge_matrix = matches["charge_matrix"]
        triplet_time = np.mean(time_matrix, axis=1)
        phase = _symmetric_mod(triplet_time - common_center_ns, period_ns)
        inside = np.abs(phase) <= in_time_window_ns
        normalized_charge = np.cbrt(np.prod(charge_matrix / normalization_vector, axis=1))

        count_in[event_index] = float(np.count_nonzero(inside))
        count_out[event_index] = float(np.count_nonzero(~inside))
        charge_in[event_index] = float(np.sum(normalized_charge[inside]))
        charge_out[event_index] = float(np.sum(normalized_charge[~inside]))
        if collect_records:
            collected["event"].append(
                np.full(len(time_matrix), int(event_ids[event_index]), dtype=np.int64)
            )
            collected["phase_ns"].append(phase)
            collected["span_ns"].append(np.ptp(time_matrix, axis=1))
            collected["normalized_charge"].append(normalized_charge)
            for column, channel in enumerate(channels):
                collected[f"time_ch{channel}_ns"].append(time_matrix[:, column])

    output: dict[str, object] = {
        "count_in_by_event": count_in,
        "count_out_by_event": count_out,
        "normalized_charge_in_by_event": charge_in,
        "normalized_charge_out_by_event": charge_out,
    }
    if collect_records:
        output["records"] = {
            key: np.concatenate(values) if values else np.asarray([], dtype=np.float64)
            for key, values in collected.items()
        }
    return output


def _bootstrap_ratio_summary(
    in_by_event: np.ndarray,
    out_by_event: np.ndarray,
    bootstrap_multiplicity: np.ndarray,
    density_scale: float,
    holdout_mask: np.ndarray,
    calculate_zero_count_limit: bool = False,
) -> dict[str, object]:
    total_in = float(np.sum(in_by_event))
    total_out = float(np.sum(out_by_event))
    ratio = total_out / total_in if total_in > 0.0 else None
    boot_in = bootstrap_multiplicity @ in_by_event
    boot_out = bootstrap_multiplicity @ out_by_event
    samples = np.full(len(boot_in), np.nan, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        np.divide(boot_out, boot_in, out=samples, where=boot_in > 0.0)
    samples = samples[np.isfinite(samples)]
    holdout_in = float(np.sum(in_by_event[holdout_mask]))
    holdout_out = float(np.sum(out_by_event[holdout_mask]))
    holdout_ratio = holdout_out / holdout_in if holdout_in > 0.0 else None
    zero_out_upper_90 = (
        math.exp(-math.log(0.10) / total_in) - 1.0
        if calculate_zero_count_limit and total_in > 0.0 and abs(total_out) < 1.0e-12
        else None
    )

    bootstrap = {
        "median": float(np.percentile(samples, 50.0)) if len(samples) else None,
        "low_16": float(np.percentile(samples, 16.0)) if len(samples) else None,
        "high_84": float(np.percentile(samples, 84.0)) if len(samples) else None,
        "std": float(np.std(samples, ddof=1)) if len(samples) > 1 else None,
        "finite_samples": int(len(samples)),
    }
    return {
        "in_value": total_in,
        "out_value": total_out,
        "integrated_out_over_in": ratio,
        "density_normalized_out_over_in": ratio * density_scale if ratio is not None else None,
        "zero_out_conditional_upper_90": zero_out_upper_90,
        "zero_out_density_normalized_upper_90": (
            zero_out_upper_90 * density_scale if zero_out_upper_90 is not None else None
        ),
        "bootstrap_integrated": bootstrap,
        "holdout_in_value": holdout_in,
        "holdout_out_value": holdout_out,
        "holdout_integrated_out_over_in": holdout_ratio,
        "holdout_density_normalized_out_over_in": (
            holdout_ratio * density_scale if holdout_ratio is not None else None
        ),
    }


def _metric_event_arrays(evaluation: dict[str, object], metric: str) -> tuple[np.ndarray, np.ndarray]:
    prefix = "count" if metric == "count" else "normalized_charge"
    return (
        np.asarray(evaluation[f"{prefix}_in_by_event"], dtype=np.float64),
        np.asarray(evaluation[f"{prefix}_out_by_event"], dtype=np.float64),
    )


def _evaluate_result_sets(
    raw: dict[str, object],
    controls: list[dict[str, object]],
    bootstrap_multiplicity: np.ndarray,
    density_scale: float,
    holdout_mask: np.ndarray,
) -> tuple[dict[str, dict[str, dict[str, object]]], dict[str, tuple[np.ndarray, np.ndarray]]]:
    results: dict[str, dict[str, dict[str, object]]] = {}
    accidental_event_arrays: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for metric in METRICS:
        raw_in, raw_out = _metric_event_arrays(raw, metric)
        control_in = np.stack([_metric_event_arrays(control, metric)[0] for control in controls])
        control_out = np.stack([_metric_event_arrays(control, metric)[1] for control in controls])
        accidental_in = np.mean(control_in, axis=0)
        accidental_out = np.mean(control_out, axis=0)
        corrected_in = raw_in - accidental_in
        corrected_out = raw_out - accidental_out
        accidental_event_arrays[metric] = (accidental_in, accidental_out)
        results[metric] = {
            "raw": _bootstrap_ratio_summary(
                raw_in,
                raw_out,
                bootstrap_multiplicity,
                density_scale,
                holdout_mask,
                calculate_zero_count_limit=metric == "count",
            ),
            "time_shift_control": _bootstrap_ratio_summary(
                accidental_in,
                accidental_out,
                bootstrap_multiplicity,
                density_scale,
                holdout_mask,
            ),
            "raw_minus_time_shift": _bootstrap_ratio_summary(
                corrected_in,
                corrected_out,
                bootstrap_multiplicity,
                density_scale,
                holdout_mask,
            ),
        }
    return results, accidental_event_arrays


def _compact_control_summary(
    evaluation: dict[str, object],
    shift_channel: int,
    shift_fraction: float,
    shift_ns: float,
) -> dict[str, object]:
    output: dict[str, object] = {
        "shift_channel": shift_channel,
        "shift_fraction_of_period": shift_fraction,
        "shift_ns": shift_ns,
    }
    for metric in METRICS:
        values_in, values_out = _metric_event_arrays(evaluation, metric)
        total_in = float(np.sum(values_in))
        total_out = float(np.sum(values_out))
        output[metric] = {
            "in_value": total_in,
            "out_value": total_out,
            "integrated_out_over_in": total_out / total_in if total_in > 0.0 else None,
        }
    return output


def _event_blocks(
    event_ids: np.ndarray,
    raw_in: np.ndarray,
    raw_out: np.ndarray,
    accidental_in: np.ndarray,
    accidental_out: np.ndarray,
    block_size: int,
) -> list[dict[str, object]]:
    n_blocks = max(1, math.ceil(len(event_ids) / block_size))
    blocks: list[dict[str, object]] = []
    for indices in np.array_split(np.arange(len(event_ids)), n_blocks):
        block_raw_in = float(np.sum(raw_in[indices]))
        block_raw_out = float(np.sum(raw_out[indices]))
        block_corrected_in = float(np.sum(raw_in[indices] - accidental_in[indices]))
        block_corrected_out = float(np.sum(raw_out[indices] - accidental_out[indices]))
        blocks.append(
            {
                "event_start": int(event_ids[indices[0]]),
                "event_stop": int(event_ids[indices[-1]]),
                "event_count": int(len(indices)),
                "raw_in": block_raw_in,
                "raw_out": block_raw_out,
                "raw_out_over_in": block_raw_out / block_raw_in if block_raw_in > 0.0 else None,
                "corrected_in": block_corrected_in,
                "corrected_out": block_corrected_out,
                "corrected_out_over_in": (
                    block_corrected_out / block_corrected_in
                    if block_corrected_in > 0.0
                    else None
                ),
            }
        )
    return blocks


def _histogram_payload(
    records: dict[str, np.ndarray],
    channels: tuple[int, int, int],
    period_ns: float,
    phase_bin_width_ns: float,
    selected_window_ns: float,
) -> dict[str, object]:
    phase_edges = np.arange(
        -0.5 * period_ns,
        0.5 * period_ns + phase_bin_width_ns,
        phase_bin_width_ns,
    )
    count_hist, phase_edges = np.histogram(records["phase_ns"], bins=phase_edges)
    charge_hist, _ = np.histogram(
        records["phase_ns"],
        bins=phase_edges,
        weights=records["normalized_charge"],
    )
    residual_edges = np.linspace(-selected_window_ns, selected_window_ns, 81)
    residuals: dict[str, list[float]] = {}
    reference = records[f"time_ch{channels[0]}_ns"]
    for channel in channels[1:]:
        histogram, _ = np.histogram(
            records[f"time_ch{channel}_ns"] - reference,
            bins=residual_edges,
        )
        residuals[f"ch{channel}_minus_ch{channels[0]}"] = histogram.astype(float).tolist()
    span_edges = np.linspace(0.0, selected_window_ns, 51)
    span_hist, _ = np.histogram(records["span_ns"], bins=span_edges)
    return {
        "phase_bin_centers_ns": (0.5 * (phase_edges[:-1] + phase_edges[1:])).tolist(),
        "phase_count": count_hist.astype(float).tolist(),
        "phase_normalized_charge": charge_hist.astype(float).tolist(),
        "residual_bin_centers_ns": (0.5 * (residual_edges[:-1] + residual_edges[1:])).tolist(),
        "residual_counts": residuals,
        "span_bin_centers_ns": (0.5 * (span_edges[:-1] + span_edges[1:])).tolist(),
        "span_count": span_hist.astype(float).tolist(),
    }


def _record_quantiles(records: dict[str, np.ndarray], channels: tuple[int, int, int]) -> dict[str, object]:
    quantile_levels = [0.16, 0.50, 0.84, 0.95, 0.99]
    output: dict[str, object] = {
        "triplet_count": int(len(records["phase_ns"])),
        "span_ns": {
            str(level): float(np.quantile(records["span_ns"], level))
            for level in quantile_levels
        },
    }
    reference = records[f"time_ch{channels[0]}_ns"]
    for channel in channels[1:]:
        residual = records[f"time_ch{channel}_ns"] - reference
        output[f"ch{channel}_minus_ch{channels[0]}_ns"] = {
            str(level): float(np.quantile(residual, level))
            for level in quantile_levels
        }
    return output


def _plot_window_scan(path: Path, window_scan: list[dict[str, object]]) -> None:
    def finite_value(value: float | None) -> float:
        return np.nan if value is None else float(value)

    windows = np.asarray([entry["window_ns"] for entry in window_scan], dtype=np.float64)
    raw_ratio = np.asarray(
        [
            finite_value(entry["results"]["count"]["raw"]["integrated_out_over_in"])
            for entry in window_scan
        ],
        dtype=np.float64,
    )
    corrected_ratio = np.asarray(
        [
            finite_value(
                entry["results"]["count"]["raw_minus_time_shift"][
                    "integrated_out_over_in"
                ]
            )
            for entry in window_scan
        ],
        dtype=np.float64,
    )
    control_ratio = np.asarray(
        [
            finite_value(
                entry["results"]["count"]["time_shift_control"]["integrated_out_over_in"]
            )
            for entry in window_scan
        ],
        dtype=np.float64,
    )
    raw_upper_90 = np.asarray(
        [
            finite_value(entry["results"]["count"]["raw"]["zero_out_conditional_upper_90"])
            for entry in window_scan
        ],
        dtype=np.float64,
    )
    in_counts = np.asarray(
        [entry["results"]["count"]["raw"]["in_value"] for entry in window_scan]
    )
    out_counts = np.asarray(
        [entry["results"]["count"]["raw"]["out_value"] for entry in window_scan]
    )

    fig, (ratio_axis, count_axis) = plt.subplots(1, 2, figsize=(12.5, 4.8))
    positive_raw = np.isfinite(raw_ratio) & (raw_ratio > 0.0)
    if np.any(positive_raw):
        ratio_axis.plot(windows[positive_raw], raw_ratio[positive_raw], marker="o", label="Raw three-fold")
    upper_limit = np.isfinite(raw_upper_90) & (raw_upper_90 > 0.0)
    if np.any(upper_limit):
        ratio_axis.plot(
            windows[upper_limit],
            raw_upper_90[upper_limit],
            marker="v",
            linestyle="--",
            label="Raw 90% upper limit (zero out)",
        )
    positive_corrected = corrected_ratio > 0.0
    if np.any(positive_corrected):
        ratio_axis.plot(
            windows[positive_corrected],
            corrected_ratio[positive_corrected],
            marker="o",
            label="Raw - time-shift control",
        )
    positive_control = np.isfinite(control_ratio) & (control_ratio > 0.0)
    if np.any(positive_control):
        ratio_axis.plot(
            windows[positive_control],
            control_ratio[positive_control],
            marker=".",
            linestyle="--",
            label="Time-shift control",
        )
    plotted_ratios = np.concatenate(
        [raw_ratio[positive_raw], raw_upper_90[upper_limit], corrected_ratio[positive_corrected], control_ratio[positive_control]]
    )
    if len(plotted_ratios):
        ratio_axis.set_yscale("log")
    ratio_axis.set_xlabel("maximum three-PMT time span (ns)")
    ratio_axis.set_ylabel("integrated out / in")
    ratio_axis.set_title("Three-fold extinction versus coincidence span")
    ratio_axis.grid(True, which="both", alpha=0.25)
    ratio_axis.legend(fontsize="small")

    count_axis.plot(windows, in_counts, marker="o", label="In-time")
    count_axis.plot(windows, out_counts, marker="o", label="Out-of-time")
    count_axis.set_yscale("symlog", linthresh=1.0)
    count_axis.set_xlabel("maximum three-PMT time span (ns)")
    count_axis.set_ylabel("matched triplets")
    count_axis.set_title("Coincidence yield")
    count_axis.grid(True, which="both", alpha=0.25)
    count_axis.legend()
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _plot_selected_diagnostics(
    path: Path,
    histograms: dict[str, object],
    bucket_shift_scan: dict[str, object],
    selected_window_ns: float,
    in_time_window_ns: float,
    selected_results: dict[str, dict[str, dict[str, object]]],
) -> None:
    phase_x = np.asarray(histograms["phase_bin_centers_ns"], dtype=np.float64)
    phase_count = np.asarray(histograms["phase_count"], dtype=np.float64)
    phase_charge = np.asarray(histograms["phase_normalized_charge"], dtype=np.float64)
    residual_x = np.asarray(histograms["residual_bin_centers_ns"], dtype=np.float64)

    fig, axes = plt.subplots(2, 2, figsize=(12.5, 8.2))
    count_axis, charge_axis, residual_axis, bucket_axis = axes.ravel()
    count_axis.step(phase_x, np.where(phase_count > 0.0, phase_count, np.nan), where="mid")
    count_axis.axvspan(-in_time_window_ns, in_time_window_ns, color="#f28e2b", alpha=0.15)
    count_axis.set_xlim(float(phase_x[0]), float(phase_x[-1]))
    count_axis.set_yscale("log")
    count_axis.set_ylabel("triplets / bin")
    count_result = selected_results["count"]["raw"]
    if count_result["zero_out_conditional_upper_90"] is not None:
        count_title = (
            "Count fold: 0 out; 90% upper limit "
            f"{count_result['zero_out_conditional_upper_90']:.3g}"
        )
    else:
        count_title = f"Count fold: raw out/in = {count_result['integrated_out_over_in']:.4g}"
    count_axis.set_title(count_title)
    count_axis.grid(True, which="both", alpha=0.25)

    charge_axis.step(
        phase_x,
        np.where(phase_charge > 0.0, phase_charge, np.nan),
        where="mid",
        color="#2a9d8f",
    )
    charge_axis.axvspan(-in_time_window_ns, in_time_window_ns, color="#f28e2b", alpha=0.15)
    charge_axis.set_xlim(float(phase_x[0]), float(phase_x[-1]))
    charge_axis.set_yscale("log")
    charge_axis.set_ylabel("normalized triplet charge / bin")
    charge_axis.set_title(
        "Charge diagnostic: out/in = "
        f"{selected_results['normalized_charge']['raw']['integrated_out_over_in']:.4g}"
    )
    charge_axis.grid(True, which="both", alpha=0.25)

    for label, values in histograms["residual_counts"].items():
        residual_axis.step(residual_x, values, where="mid", label=label.replace("_", " "))
    residual_axis.set_xlabel("aligned PMT time difference (ns)")
    residual_axis.set_ylabel("matched triplets")
    residual_axis.set_title(f"Selected full span <= {selected_window_ns:g} ns")
    residual_axis.grid(True, alpha=0.25)
    residual_axis.legend(fontsize="small")

    shifts = np.asarray(bucket_shift_scan["shifts_periods"], dtype=np.int64)
    scores = np.asarray(bucket_shift_scan["overlap_scores"], dtype=np.float64)
    image = bucket_axis.imshow(
        scores,
        origin="lower",
        interpolation="nearest",
        aspect="auto",
        extent=(shifts[0] - 0.5, shifts[-1] + 0.5, shifts[0] - 0.5, shifts[-1] + 0.5),
        cmap="viridis",
    )
    bucket_axis.scatter([0], [0], marker="x", color="white", s=70, linewidth=2, label="No shift")
    best = bucket_shift_scan["best_offsets"][0]
    other_channels = bucket_shift_scan["other_channels"]
    bucket_axis.scatter(
        [best[f"ch{other_channels[1]}_shift_periods"]],
        [best[f"ch{other_channels[0]}_shift_periods"]],
        marker="s",
        facecolors="none",
        edgecolors="#e63946",
        s=90,
        linewidth=2,
        label="Best scan point",
    )
    bucket_axis.set_xlabel(f"channel {other_channels[1]} whole-period shift")
    bucket_axis.set_ylabel(f"channel {other_channels[0]} whole-period shift")
    bucket_axis.set_title("Shared in-time bucket scan")
    bucket_axis.legend(fontsize="small", loc="upper right")
    fig.colorbar(image, ax=bucket_axis, label="shared occupied buckets")

    count_axis.set_xlabel("time relative to common phase modulo period (ns)")
    charge_axis.set_xlabel("time relative to common phase modulo period (ns)")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _write_text_summary(path: Path, summary: dict[str, object]) -> None:
    def format_value(value: float | None) -> str:
        return "undefined" if value is None else f"{value:.9g}"

    selected = summary["selected_window"]
    count = selected["results"]["count"]
    charge = selected["results"]["normalized_charge"]
    raw_count = count["raw"]
    if raw_count["zero_out_conditional_upper_90"] is not None:
        raw_ratio_line = (
            "  Raw out/in: 0 observed; exact conditional 90% upper limit "
            f"{raw_count['zero_out_conditional_upper_90']:.9g}"
        )
    else:
        interval = raw_count["bootstrap_integrated"]
        raw_ratio_line = (
            f"  Raw out/in: {raw_count['integrated_out_over_in']:.9g} "
            f"[{interval['low_16']:.9g}, {interval['high_84']:.9g}]"
        )
    lines = [
        "Three-PMT parent-area coincidence extinction analysis",
        f"Input ROOT: {summary['input_root']}",
        f"Events: {summary['event_count']}",
        f"Valid parent records by channel: {summary['record_counts_by_channel']}",
        f"Common period: {summary['period_ns']:.9f} ns",
        f"Common phase center: {summary['common_phase_center_ns']:.6f} ns",
        f"Channel timing offsets removed: {summary['channel_alignment']}",
        f"Coincidence definition: closest unused PMT 1/3 records per PMT 2 anchor; "
        f"full three-time span <= {selected['window_ns']:.1f} ns",
        f"Window rationale: {summary['window_selection']['selected_fraction_of_plateau']:.3%} "
        f"of plateau retained; first scanned span at or above 95% is "
        f"{summary['window_selection']['first_window_at_95_percent_plateau_ns']:.1f} ns",
        f"In-time phase gate: +/-{summary['in_time_window_ns']:.1f} ns",
        "",
        "Selected-window count extinction:",
        f"  Raw in/out: {count['raw']['in_value']:.0f} / {count['raw']['out_value']:.0f}",
        raw_ratio_line,
        f"  Width-normalized zero-out 90% upper limit: "
        f"{format_value(count['raw']['zero_out_density_normalized_upper_90'])}",
        f"  Width-normalized raw out/in: {count['raw']['density_normalized_out_over_in']:.9g}",
        f"  Time-shift control in/out: {count['time_shift_control']['in_value']:.3f} / "
        f"{count['time_shift_control']['out_value']:.3f}",
        f"  Raw-minus-control out/in: "
        f"{format_value(count['raw_minus_time_shift']['integrated_out_over_in'])}",
        "",
        "Selected-window normalized-charge diagnostic:",
        f"  Raw out/in: {charge['raw']['integrated_out_over_in']:.9g}",
        f"  Raw-minus-control out/in: "
        f"{format_value(charge['raw_minus_time_shift']['integrated_out_over_in'])}",
        "",
        "Notes:",
        "  Count extinction is the primary three-fold observable.",
        "  Charge weighting is the geometric mean after per-PMT median normalization; it is not an absolute charge calibration.",
        "  The off-phase time-shift average is a control estimate, not a complete detector-background model.",
        f"  Whole-period scan: zero shift has {summary['whole_period_bucket_scan']['zero_shift_overlapping_buckets']} "
        f"shared buckets ({summary['whole_period_bucket_scan']['zero_shift_score_percentile']:.1f}th percentile); "
        f"best scan score is {summary['whole_period_bucket_scan']['best_overlapping_buckets']}.",
        "  Whole-period scan offsets are diagnostic only and were not applied to the coincidence result.",
        "",
        "Outputs:",
        f"  {summary['summary_json']}",
        f"  {summary['summary_txt']}",
        f"  {summary['window_scan_png']}",
        f"  {summary['selected_diagnostics_png']}",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Measure three-PMT parent-area coincidence extinction."
    )
    parser.add_argument("--input-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--clock-summary", type=Path, default=DEFAULT_CLOCK_SUMMARY)
    parser.add_argument("--output-dir", type=Path, default=EXPORT_DIR)
    parser.add_argument("--output-prefix", default=None)
    parser.add_argument("--windows-ns", type=_parse_float_list, default=DEFAULT_WINDOWS_NS)
    parser.add_argument("--selected-window-ns", type=float, default=80.0)
    parser.add_argument("--anchor-channel", type=int, default=2)
    parser.add_argument("--calibration-events", type=int, default=100)
    parser.add_argument("--in-time-window-ns", type=float, default=125.0)
    parser.add_argument("--alignment-bin-width-ns", type=float, default=4.0)
    parser.add_argument("--alignment-local-window-ns", type=float, default=125.0)
    parser.add_argument("--phase-bin-width-ns", type=float, default=4.0)
    parser.add_argument(
        "--accidental-shift-fractions",
        type=_parse_float_list,
        default=DEFAULT_SHIFT_FRACTIONS,
    )
    parser.add_argument("--bootstrap-samples", type=int, default=2000)
    parser.add_argument("--bootstrap-seed", type=int, default=20260711)
    parser.add_argument("--event-block-size", type=int, default=50)
    parser.add_argument("--bucket-shift-range", type=int, default=5)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root_path = args.input_root if args.input_root.is_absolute() else REPO_ROOT / args.input_root
    clock_path = (
        args.clock_summary if args.clock_summary.is_absolute() else REPO_ROOT / args.clock_summary
    )
    output_dir = args.output_dir if args.output_dir.is_absolute() else REPO_ROOT / args.output_dir
    if not root_path.exists():
        raise SystemExit(f"Input ROOT file does not exist: {root_path}")
    if not clock_path.exists():
        raise SystemExit(f"Clock summary does not exist: {clock_path}")
    windows = tuple(sorted(set(float(value) for value in args.windows_ns)))
    if any(value <= 0.0 for value in windows):
        raise SystemExit("All coincidence windows must be positive.")
    if args.selected_window_ns not in windows:
        raise SystemExit("The selected coincidence window must also appear in --windows-ns.")
    if args.bootstrap_samples < 10 or args.calibration_events < 2:
        raise SystemExit("Use at least ten bootstrap samples and two calibration events.")
    if args.bucket_shift_range < 1:
        raise SystemExit("The bucket shift range must be at least one period.")
    if any(abs(value) < 0.05 or abs(value) > 0.45 for value in args.accidental_shift_fractions):
        raise SystemExit("Accidental shifts must be 0.05 to 0.45 periods away from zero.")

    channels = (1, 2, 3)
    if args.anchor_channel not in channels:
        raise SystemExit("The anchor channel must be 1, 2, or 3.")
    ROOT.gROOT.SetBatch(True)
    clock_summary = json.loads(clock_path.read_text(encoding="utf-8"))
    period_ns = float(clock_summary["calibration"]["period_fit"]["period_ns"])
    common_center_ns = float(clock_summary["calibration"]["phase"]["center_ns"])
    if 2.0 * args.in_time_window_ns >= period_ns:
        raise SystemExit("The in-time phase gate must be narrower than one period.")

    event_ids, areas = _load_parent_areas(root_path, channels)
    calibration_event_ids = event_ids[: min(args.calibration_events, len(event_ids))]
    aligned_times, channel_alignment = _align_channels(
        areas,
        calibration_event_ids,
        channels,
        common_center_ns,
        period_ns,
        args.alignment_bin_width_ns,
        args.alignment_local_window_ns,
    )
    charge_normalizations = _charge_normalizations(
        areas,
        aligned_times,
        calibration_event_ids,
        channels,
        common_center_ns,
        period_ns,
        args.in_time_window_ns,
    )
    event_data = _build_event_data(event_ids, areas, aligned_times, channels)
    bucket_shift_scan = _bucket_shift_scan(
        event_data,
        channels,
        args.anchor_channel,
        common_center_ns,
        period_ns,
        args.in_time_window_ns,
        args.bucket_shift_range,
    )

    in_width_ns = 2.0 * args.in_time_window_ns
    out_width_ns = period_ns - in_width_ns
    density_scale = in_width_ns / out_width_ns
    rng = np.random.default_rng(args.bootstrap_seed)
    bootstrap_multiplicity = rng.multinomial(
        len(event_ids),
        np.full(len(event_ids), 1.0 / len(event_ids)),
        size=args.bootstrap_samples,
    ).astype(np.int16)
    holdout_mask = ~np.isin(event_ids, calibration_event_ids)

    window_scan: list[dict[str, object]] = []
    selected_raw: dict[str, object] | None = None
    selected_controls: list[dict[str, object]] = []
    selected_accidental_arrays: dict[str, tuple[np.ndarray, np.ndarray]] | None = None
    for window_ns in windows:
        print(f"Evaluating {window_ns:g} ns three-fold span...", flush=True)
        raw = _evaluate_window(
            event_data,
            event_ids,
            channels,
            args.anchor_channel,
            window_ns,
            common_center_ns,
            period_ns,
            args.in_time_window_ns,
            charge_normalizations,
            collect_records=window_ns == args.selected_window_ns,
        )
        controls: list[dict[str, object]] = []
        compact_controls: list[dict[str, object]] = []
        for shift_channel in channels:
            for shift_fraction in args.accidental_shift_fractions:
                shift_ns = float(shift_fraction * period_ns)
                control = _evaluate_window(
                    event_data,
                    event_ids,
                    channels,
                    args.anchor_channel,
                    window_ns,
                    common_center_ns,
                    period_ns,
                    args.in_time_window_ns,
                    charge_normalizations,
                    shift_channel=shift_channel,
                    shift_ns=shift_ns,
                )
                controls.append(control)
                if window_ns == args.selected_window_ns:
                    compact_controls.append(
                        _compact_control_summary(
                            control, shift_channel, float(shift_fraction), shift_ns
                        )
                    )
        results, accidental_arrays = _evaluate_result_sets(
            raw,
            controls,
            bootstrap_multiplicity,
            density_scale,
            holdout_mask,
        )
        window_scan.append({"window_ns": window_ns, "results": results})
        if window_ns == args.selected_window_ns:
            selected_raw = raw
            selected_controls = compact_controls
            selected_accidental_arrays = accidental_arrays

    if selected_raw is None or selected_accidental_arrays is None:
        raise RuntimeError("Selected-window results were not collected.")
    selected_results = next(
        entry["results"] for entry in window_scan if entry["window_ns"] == args.selected_window_ns
    )
    plateau_in_count = max(
        float(entry["results"]["count"]["raw"]["in_value"]) for entry in window_scan
    )
    first_window_at_95 = next(
        float(entry["window_ns"])
        for entry in window_scan
        if float(entry["results"]["count"]["raw"]["in_value"]) >= 0.95 * plateau_in_count
    )
    selected_in_count = float(selected_results["count"]["raw"]["in_value"])
    window_selection = {
        "plateau_in_count_within_scan": plateau_in_count,
        "first_window_at_95_percent_plateau_ns": first_window_at_95,
        "selected_window_ns": args.selected_window_ns,
        "selected_in_count": selected_in_count,
        "selected_fraction_of_plateau": (
            selected_in_count / plateau_in_count if plateau_in_count > 0.0 else None
        ),
    }
    selected_records = selected_raw["records"]
    histograms = _histogram_payload(
        selected_records,
        channels,
        period_ns,
        args.phase_bin_width_ns,
        args.selected_window_ns,
    )
    raw_count_in, raw_count_out = _metric_event_arrays(selected_raw, "count")
    accidental_count_in, accidental_count_out = selected_accidental_arrays["count"]
    blocks = _event_blocks(
        event_ids,
        raw_count_in,
        raw_count_out,
        accidental_count_in,
        accidental_count_out,
        args.event_block_size,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = args.output_prefix or f"{root_path.stem}_threefold_coincidence"
    summary_json = output_dir / f"{prefix}_summary.json"
    summary_txt = output_dir / f"{prefix}_summary.txt"
    window_scan_png = output_dir / f"{prefix}_window_scan.png"
    selected_diagnostics_png = output_dir / f"{prefix}_selected_diagnostics.png"
    _plot_window_scan(window_scan_png, window_scan)
    _plot_selected_diagnostics(
        selected_diagnostics_png,
        histograms,
        bucket_shift_scan,
        args.selected_window_ns,
        args.in_time_window_ns,
        selected_results,
    )

    record_counts = {
        f"ch{channel}": int(np.count_nonzero(areas["channel"] == channel))
        for channel in channels
    }
    summary = {
        "input_root": str(root_path),
        "clock_summary": str(clock_path),
        "event_count": int(len(event_ids)),
        "channels": list(channels),
        "anchor_channel": args.anchor_channel,
        "record_counts_by_channel": record_counts,
        "period_ns": period_ns,
        "common_phase_center_ns": common_center_ns,
        "in_time_window_ns": args.in_time_window_ns,
        "in_time_width_ns": in_width_ns,
        "out_time_width_ns": out_width_ns,
        "density_normalization_scale": density_scale,
        "calibration_event_ids": calibration_event_ids.tolist(),
        "channel_alignment": {f"ch{key}": value for key, value in channel_alignment.items()},
        "charge_normalization": {
            "definition": "median valid-parent full integral in the aligned in-time calibration sample",
            "by_channel": {f"ch{key}": value for key, value in charge_normalizations.items()},
        },
        "coincidence_definition": {
            "time_field": "area_time_trig_to_max_ns",
            "matching": "PMT 2 anchor matched to closest unused records on PMTs 1 and 3",
            "window_meaning": "maximum aligned timestamp minus minimum aligned timestamp",
            "one_to_one": True,
        },
        "whole_period_bucket_scan": bucket_shift_scan,
        "window_selection": window_selection,
        "accidental_control": {
            "method": "shift one PMT by an off-phase fraction of the accelerator period within each event",
            "shift_fractions": list(args.accidental_shift_fractions),
            "shifted_channels": list(channels),
            "control_count": len(selected_controls),
            "selected_window_controls": selected_controls,
            "caveat": "control estimate only; it does not model all correlated detector backgrounds",
        },
        "bootstrap_samples": args.bootstrap_samples,
        "bootstrap_seed": args.bootstrap_seed,
        "metric_definitions": {
            "count": "one per accepted three-fold matched triplet",
            "normalized_charge": (
                "geometric mean of the three full parent integrals after per-channel median normalization"
            ),
        },
        "window_scan": window_scan,
        "selected_window": {
            "window_ns": args.selected_window_ns,
            "results": selected_results,
            "record_quantiles": _record_quantiles(selected_records, channels),
            "histograms": histograms,
            "event_blocks": blocks,
        },
        "summary_json": str(summary_json),
        "summary_txt": str(summary_txt),
        "window_scan_png": str(window_scan_png),
        "selected_diagnostics_png": str(selected_diagnostics_png),
    }
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_text_summary(summary_txt, summary)
    print(summary_txt.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
