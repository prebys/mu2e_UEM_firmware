#!/usr/bin/env python3
"""Measure whether incomplete peak-area records depend on beam phase."""

from __future__ import annotations

import argparse
import csv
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
    raise SystemExit("matplotlib is required for phase-missingness plots.") from exc


REPO_ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = REPO_ROOT / "python_analysis" / "exports"
DEFAULT_ROOT = EXPORT_DIR / "data_20260303_134443_2026_03_04_18_40_55.root"
DEFAULT_CHANNELS = (1, 2, 3)
STATUS_VALID = 0
STATUS_INCOMPLETE = 3


def _parse_channels(text: str) -> list[int]:
    channels = [int(part.strip()) for part in text.split(",") if part.strip()]
    if not channels:
        raise argparse.ArgumentTypeError("At least one channel is required.")
    if len(set(channels)) != len(channels):
        raise argparse.ArgumentTypeError("Channel numbers must be unique.")
    return channels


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


def _symmetric_mod(values: np.ndarray | float, period_ns: float) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    return ((values + 0.5 * period_ns) % period_ns) - 0.5 * period_ns


def _find_phase_center(
    times_ns: np.ndarray,
    weights: np.ndarray,
    period_ns: float,
    bin_width_ns: float,
    local_window_ns: float,
) -> dict[str, float]:
    folded = _symmetric_mod(times_ns, period_ns)
    bin_count = int(math.ceil(period_ns / bin_width_ns))
    edges = np.linspace(-0.5 * period_ns, 0.5 * period_ns, bin_count + 1)
    histogram, _ = np.histogram(folded, bins=edges, weights=weights)
    max_bin = int(np.argmax(histogram))
    seed = float(0.5 * (edges[max_bin] + edges[max_bin + 1]))
    distance = _symmetric_mod(folded - seed, period_ns)
    local = np.abs(distance) <= local_window_ns
    if not np.any(local):
        raise RuntimeError("No calibration records lie near the phase-center seed.")
    correction = float(np.average(distance[local], weights=weights[local]))
    return {
        "center_ns": float(_symmetric_mod(seed + correction, period_ns)),
        "seed_bin_center_ns": seed,
        "local_window_ns": float(local_window_ns),
        "effective_bin_width_ns": float(edges[1] - edges[0]),
    }


def _load_arrays(
    root_path: Path,
    channels: list[int],
) -> tuple[np.ndarray, dict[str, np.ndarray], dict[str, np.ndarray]]:
    event_branches = ["internal_event_number"]
    area_branches = [
        "peak_object_id",
        "internal_event_number",
        "event_number",
        "channel_number",
        "area_max_peak_adc",
        "area_full_integral",
        "area_time_trig_to_max_ns",
        "area_time_trig_to_begin_ns",
        "area_time_trig_to_end_ns",
        "area_peak_width_ns",
        "status_code",
    ]
    height_branches = [
        "subpeak_id",
        "internal_event_number",
        "event_number",
        "channel_number",
        "peak_time_ns",
        "peak_height",
        "link_status_code",
    ]
    _require_tree(root_path, "events", event_branches)
    _require_tree(root_path, "peak_objects", area_branches)
    _require_tree(root_path, "peak_subpeaks", height_branches)

    channel_filter = " || ".join(f"channel_number == {channel}" for channel in channels)
    event_raw = ROOT.RDataFrame("events", str(root_path)).AsNumpy(event_branches)
    event_ids = np.asarray(event_raw["internal_event_number"], dtype=np.int64)
    event_ids.sort()
    if len(event_ids) == 0 or len(np.unique(event_ids)) != len(event_ids):
        raise RuntimeError("The events tree must contain unique internal event numbers.")

    area_raw = (
        ROOT.RDataFrame("peak_objects", str(root_path))
        .Filter(f"({channel_filter}) && (status_code == 0 || status_code == 3)")
        .AsNumpy(area_branches)
    )
    areas = {
        "id": np.asarray(area_raw["peak_object_id"], dtype=np.int64),
        "event": np.asarray(area_raw["internal_event_number"], dtype=np.int64),
        "event_number": np.asarray(area_raw["event_number"], dtype=np.int64),
        "channel": np.asarray(area_raw["channel_number"], dtype=np.int16),
        "height": np.abs(np.asarray(area_raw["area_max_peak_adc"], dtype=np.int16)).astype(
            np.float64
        ),
        "integral": np.abs(
            np.asarray(area_raw["area_full_integral"], dtype=np.int64)
        ).astype(np.float64),
        "max_time": np.asarray(area_raw["area_time_trig_to_max_ns"], dtype=np.float64),
        "begin": np.asarray(area_raw["area_time_trig_to_begin_ns"], dtype=np.float64),
        "end": np.asarray(area_raw["area_time_trig_to_end_ns"], dtype=np.float64),
        "width": np.asarray(area_raw["area_peak_width_ns"], dtype=np.float64),
        "status": np.asarray(area_raw["status_code"], dtype=np.int8),
    }

    height_raw = (
        ROOT.RDataFrame("peak_subpeaks", str(root_path))
        .Filter(f"({channel_filter}) && link_status_code == 1")
        .AsNumpy(height_branches)
    )
    orphans = {
        "id": np.asarray(height_raw["subpeak_id"], dtype=np.int64),
        "event": np.asarray(height_raw["internal_event_number"], dtype=np.int64),
        "event_number": np.asarray(height_raw["event_number"], dtype=np.int64),
        "channel": np.asarray(height_raw["channel_number"], dtype=np.int16),
        "time": np.asarray(height_raw["peak_time_ns"], dtype=np.float64),
        "height": np.abs(np.asarray(height_raw["peak_height"], dtype=np.int16)).astype(
            np.float64
        ),
    }
    return event_ids, areas, orphans


def _match_incomplete_to_orphans(
    area_key: np.ndarray,
    area_begin_ns: np.ndarray,
    area_end_ns: np.ndarray,
    orphan_key: np.ndarray,
    orphan_time_ns: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, dict[str, int]]:
    """Match each orphan to the one incomplete interval containing its timestamp."""
    area_key = np.asarray(area_key, dtype=np.int64)
    area_begin_ns = np.asarray(area_begin_ns, dtype=np.float64)
    area_end_ns = np.asarray(area_end_ns, dtype=np.float64)
    orphan_key = np.asarray(orphan_key, dtype=np.int64)
    orphan_time_ns = np.asarray(orphan_time_ns, dtype=np.float64)

    area_order = np.lexsort((area_begin_ns, area_key))
    orphan_order = np.lexsort((orphan_time_ns, orphan_key))
    sorted_area_keys = area_key[area_order]
    sorted_orphan_keys = orphan_key[orphan_order]
    area_boundaries = np.flatnonzero(sorted_area_keys[1:] != sorted_area_keys[:-1]) + 1
    orphan_boundaries = np.flatnonzero(sorted_orphan_keys[1:] != sorted_orphan_keys[:-1]) + 1
    area_starts = np.concatenate(([0], area_boundaries))
    area_stops = np.concatenate((area_boundaries, [len(area_order)]))
    orphan_starts = np.concatenate(([0], orphan_boundaries))
    orphan_stops = np.concatenate((orphan_boundaries, [len(orphan_order)]))
    area_groups = {
        int(sorted_area_keys[start]): (int(start), int(stop))
        for start, stop in zip(area_starts, area_stops)
    }

    matched_orphan = np.full(len(area_key), -1, dtype=np.int64)
    match_count = np.zeros(len(area_key), dtype=np.int16)
    orphan_used = np.zeros(len(orphan_key), dtype=bool)
    interval_overlap_pairs = 0
    for orphan_start, orphan_stop in zip(orphan_starts, orphan_stops):
        key = int(sorted_orphan_keys[orphan_start])
        area_slice = area_groups.get(key)
        if area_slice is None:
            continue
        area_start, area_stop = area_slice
        selected_areas = area_order[area_start:area_stop]
        begins = area_begin_ns[selected_areas]
        ends = area_end_ns[selected_areas]
        interval_overlap_pairs += int(np.count_nonzero(begins[1:] <= ends[:-1]))
        selected_orphans = orphan_order[orphan_start:orphan_stop]
        times = orphan_time_ns[selected_orphans]
        candidate = np.searchsorted(begins, times, side="right") - 1
        has_candidate = candidate >= 0
        safe_candidate = np.maximum(candidate, 0)
        inside = has_candidate & (times <= ends[safe_candidate])
        if not np.any(inside):
            continue
        target_areas = selected_areas[safe_candidate[inside]]
        target_orphans = selected_orphans[inside]
        np.add.at(match_count, target_areas, 1)
        matched_orphan[target_areas] = target_orphans
        orphan_used[target_orphans] = True

    diagnostics = {
        "matched_areas": int(np.count_nonzero(match_count == 1)),
        "unmatched_areas": int(np.count_nonzero(match_count == 0)),
        "multiply_matched_areas": int(np.count_nonzero(match_count > 1)),
        "matched_orphans": int(np.count_nonzero(orphan_used)),
        "unmatched_orphans": int(np.count_nonzero(~orphan_used)),
        "interval_overlap_pairs": int(interval_overlap_pairs),
    }
    return matched_orphan, orphan_used, diagnostics


def _distribution(values: np.ndarray) -> dict[str, int | float | None]:
    values = np.asarray(values, dtype=np.float64)
    values = values[np.isfinite(values)]
    if len(values) == 0:
        return {"count": 0, "median": None, "p16": None, "p84": None}
    return {
        "count": int(len(values)),
        "median": float(np.median(values)),
        "p16": float(np.percentile(values, 16.0)),
        "p84": float(np.percentile(values, 84.0)),
    }


def _event_class_counts(
    event_ids: np.ndarray,
    channels: list[int],
    valid_event: np.ndarray,
    valid_channel: np.ndarray,
    valid_inside: np.ndarray,
    incomplete_event: np.ndarray,
    incomplete_channel: np.ndarray,
    incomplete_inside: np.ndarray,
) -> np.ndarray:
    counts = np.zeros((len(event_ids), len(channels), 4), dtype=np.int64)
    channel_positions = {channel: index for index, channel in enumerate(channels)}
    for class_offset, events, source_channels, inside in (
        (0, valid_event, valid_channel, valid_inside),
        (2, incomplete_event, incomplete_channel, incomplete_inside),
    ):
        event_position = np.searchsorted(event_ids, events)
        if np.any(event_ids[event_position] != events):
            raise RuntimeError("A peak record refers to an event missing from the events tree.")
        channel_position = np.asarray(
            [channel_positions[int(channel)] for channel in source_channels],
            dtype=np.int16,
        )
        class_position = class_offset + (~inside).astype(np.int8)
        np.add.at(counts, (event_position, channel_position, class_position), 1)
    return counts


def _ratio(numerator: float, denominator: float) -> float | None:
    return float(numerator / denominator) if denominator else None


def _bootstrap_metrics(
    event_counts: np.ndarray,
    channel_index: int,
    samples: int,
    rng: np.random.Generator,
) -> dict[str, dict[str, float | None]]:
    event_count = event_counts.shape[0]
    multiplicity = rng.multinomial(
        event_count,
        np.full(event_count, 1.0 / event_count),
        size=samples,
    )
    totals = multiplicity @ event_counts[:, channel_index, :]
    valid_in, valid_out, missing_in, missing_out = totals.T.astype(np.float64)
    fraction_in = missing_in / (valid_in + missing_in)
    fraction_out = missing_out / (valid_out + missing_out)
    difference = fraction_out - fraction_in
    risk_ratio = fraction_out / fraction_in
    odds_ratio = (missing_out * valid_in) / (valid_out * missing_in)

    def interval(values: np.ndarray) -> dict[str, float | None]:
        values = values[np.isfinite(values)]
        if len(values) == 0:
            return {"median": None, "p2_5": None, "p97_5": None}
        return {
            "median": float(np.median(values)),
            "p2_5": float(np.percentile(values, 2.5)),
            "p97_5": float(np.percentile(values, 97.5)),
        }

    return {
        "missing_fraction_in": interval(fraction_in),
        "missing_fraction_out": interval(fraction_out),
        "missing_fraction_out_minus_in": interval(difference),
        "missing_fraction_out_over_in": interval(risk_ratio),
        "missing_odds_ratio_out_over_in": interval(odds_ratio),
    }


def _channel_summary(
    channel: int,
    channel_index: int,
    event_counts: np.ndarray,
    unmatched_incomplete: int,
    in_time_width_ns: float,
    out_time_width_ns: float,
    bootstrap_samples: int,
    rng: np.random.Generator,
    valid_height: np.ndarray,
    valid_width: np.ndarray,
    valid_inside: np.ndarray,
    incomplete_height: np.ndarray,
    incomplete_width: np.ndarray,
    incomplete_inside: np.ndarray,
) -> dict[str, object]:
    valid_in, valid_out, missing_in, missing_out = np.sum(
        event_counts[:, channel_index, :], axis=0
    ).astype(np.int64)
    all_in = int(valid_in + missing_in)
    all_out = int(valid_out + missing_out)
    missing_fraction_in = _ratio(int(missing_in), all_in)
    missing_fraction_out = _ratio(int(missing_out), all_out)
    density_scale = in_time_width_ns / out_time_width_ns
    normalized_valid = _ratio(float(valid_out) * density_scale, int(valid_in))
    normalized_missing = _ratio(float(missing_out) * density_scale, int(missing_in))
    normalized_all = _ratio(float(all_out) * density_scale, all_in)
    odds_ratio = _ratio(float(missing_out) * float(valid_in), float(valid_out) * float(missing_in))

    all_unknown_in_fraction = _ratio(
        int(missing_in) + unmatched_incomplete,
        all_in + unmatched_incomplete,
    )
    all_unknown_out_fraction = _ratio(
        int(missing_out) + unmatched_incomplete,
        all_out + unmatched_incomplete,
    )
    all_unknown_in_extinction = _ratio(
        float(all_out) * density_scale,
        all_in + unmatched_incomplete,
    )
    all_unknown_out_extinction = _ratio(
        float(all_out + unmatched_incomplete) * density_scale,
        all_in,
    )

    bootstrap = _bootstrap_metrics(
        event_counts,
        channel_index,
        bootstrap_samples,
        rng,
    )
    difference_interval = bootstrap["missing_fraction_out_minus_in"]
    if difference_interval["p2_5"] is not None and difference_interval["p2_5"] > 0.0:
        conclusion = "missing fraction is higher out of time"
    elif difference_interval["p97_5"] is not None and difference_interval["p97_5"] < 0.0:
        conclusion = "missing fraction is lower out of time"
    else:
        conclusion = "no resolved in/out difference"

    return {
        "channel": channel,
        "classifiable_records": {
            "valid_in": int(valid_in),
            "valid_out": int(valid_out),
            "incomplete_in": int(missing_in),
            "incomplete_out": int(missing_out),
            "all_in": all_in,
            "all_out": all_out,
        },
        "unmatched_incomplete_unknown_phase": int(unmatched_incomplete),
        "missing_fraction": {
            "in": missing_fraction_in,
            "out": missing_fraction_out,
            "out_minus_in": (
                missing_fraction_out - missing_fraction_in
                if missing_fraction_in is not None and missing_fraction_out is not None
                else None
            ),
            "out_over_in": (
                missing_fraction_out / missing_fraction_in
                if missing_fraction_in and missing_fraction_out is not None
                else None
            ),
            "odds_ratio_out_over_in": odds_ratio,
        },
        "density_normalized_out_over_in": {
            "valid_only": normalized_valid,
            "incomplete_only": normalized_missing,
            "all_classifiable": normalized_all,
            "valid_only_over_all_classifiable": (
                normalized_valid / normalized_all
                if normalized_valid is not None and normalized_all
                else None
            ),
        },
        "unknown_phase_extremes": {
            "missing_fraction_in_if_all_unknown_in": all_unknown_in_fraction,
            "missing_fraction_out_if_all_unknown_out": all_unknown_out_fraction,
            "all_object_extinction_if_all_unknown_in": all_unknown_in_extinction,
            "all_object_extinction_if_all_unknown_out": all_unknown_out_extinction,
        },
        "bootstrap_95_percent": bootstrap,
        "feature_distributions": {
            "valid_in_height_adc": _distribution(valid_height[valid_inside]),
            "valid_out_height_adc": _distribution(valid_height[~valid_inside]),
            "incomplete_in_height_adc": _distribution(incomplete_height[incomplete_inside]),
            "incomplete_out_height_adc": _distribution(incomplete_height[~incomplete_inside]),
            "valid_in_width_ns": _distribution(valid_width[valid_inside]),
            "valid_out_width_ns": _distribution(valid_width[~valid_inside]),
            "incomplete_in_width_ns": _distribution(incomplete_width[incomplete_inside]),
            "incomplete_out_width_ns": _distribution(incomplete_width[~incomplete_inside]),
        },
        "conclusion": conclusion,
    }


def _phase_histograms(
    channels: list[int],
    valid_phase: np.ndarray,
    valid_channel: np.ndarray,
    incomplete_phase: np.ndarray,
    incomplete_channel: np.ndarray,
    period_ns: float,
    requested_bin_width_ns: float,
) -> dict[str, object]:
    bin_count = int(math.ceil(period_ns / requested_bin_width_ns))
    edges = np.linspace(-0.5 * period_ns, 0.5 * period_ns, bin_count + 1)
    by_channel: dict[str, object] = {}
    for channel in channels:
        valid_counts, _ = np.histogram(valid_phase[valid_channel == channel], bins=edges)
        incomplete_counts, _ = np.histogram(
            incomplete_phase[incomplete_channel == channel], bins=edges
        )
        total = valid_counts + incomplete_counts
        fraction = np.divide(
            incomplete_counts,
            total,
            out=np.full(len(total), np.nan, dtype=np.float64),
            where=total > 0,
        )
        by_channel[f"ch{channel}"] = {
            "valid": valid_counts.tolist(),
            "incomplete": incomplete_counts.tolist(),
            "missing_fraction": [float(value) if np.isfinite(value) else None for value in fraction],
        }
    return {
        "edges_ns": edges.tolist(),
        "centers_ns": (0.5 * (edges[:-1] + edges[1:])).tolist(),
        "effective_bin_width_ns": float(edges[1] - edges[0]),
        "by_channel": by_channel,
    }


def _plot_phase(
    path: Path,
    phase_histograms: dict[str, object],
    channels: list[int],
    in_time_window_ns: float,
) -> None:
    centers = np.asarray(phase_histograms["centers_ns"], dtype=np.float64)
    fig, axes = plt.subplots(2, len(channels), figsize=(5.2 * len(channels), 8), sharex=True)
    if len(channels) == 1:
        axes = np.asarray(axes).reshape(2, 1)
    for column, channel in enumerate(channels):
        values = phase_histograms["by_channel"][f"ch{channel}"]
        valid = np.asarray(values["valid"], dtype=np.float64)
        incomplete = np.asarray(values["incomplete"], dtype=np.float64)
        fraction = np.asarray(
            [np.nan if value is None else value for value in values["missing_fraction"]],
            dtype=np.float64,
        )
        axes[0, column].step(centers, valid, where="mid", label="valid area", color="#0072B2")
        axes[0, column].step(
            centers,
            incomplete,
            where="mid",
            label="incomplete with matched height",
            color="#D55E00",
        )
        axes[0, column].set_yscale("log")
        axes[0, column].set_title(f"PMT {channel}")
        axes[0, column].set_ylabel("records per phase bin")
        axes[0, column].grid(True, alpha=0.2)

        axes[1, column].step(centers, fraction, where="mid", color="#009E73")
        axes[1, column].set_ylim(0.0, 1.02)
        axes[1, column].set_xlabel("time relative to main peak modulo period (ns)")
        axes[1, column].set_ylabel("incomplete / (valid + incomplete)")
        axes[1, column].grid(True, alpha=0.25)
        for row in range(2):
            axes[row, column].axvspan(
                -in_time_window_ns,
                in_time_window_ns,
                color="#F0E442",
                alpha=0.16,
            )
            axes[row, column].axvline(-in_time_window_ns, color="black", linewidth=0.8)
            axes[row, column].axvline(in_time_window_ns, color="black", linewidth=0.8)

    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 0.965))
    fig.suptitle("Phase dependence of incomplete area records", y=0.995)
    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.93))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _binned_missing_fraction(
    valid_values: np.ndarray,
    incomplete_values: np.ndarray,
    edges: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    valid, _ = np.histogram(valid_values, bins=edges)
    incomplete, _ = np.histogram(incomplete_values, bins=edges)
    total = valid + incomplete
    fraction = np.divide(
        incomplete,
        total,
        out=np.full(len(total), np.nan, dtype=np.float64),
        where=total > 0,
    )
    return valid, incomplete, fraction


def _plot_features(
    path: Path,
    channels: list[int],
    valid_channel: np.ndarray,
    valid_height: np.ndarray,
    valid_width: np.ndarray,
    incomplete_channel: np.ndarray,
    incomplete_height: np.ndarray,
    incomplete_width: np.ndarray,
) -> None:
    height_edges = np.unique(
        np.concatenate((np.arange(0.0, 62.0, 2.0), [75.0, 100.0, 150.0, 250.0, 400.0]))
    )
    max_width = max(float(np.max(valid_width)), float(np.max(incomplete_width)))
    width_edges = np.arange(2.0, max_width + 6.0, 4.0)
    fig, axes = plt.subplots(2, len(channels), figsize=(5.2 * len(channels), 8))
    if len(channels) == 1:
        axes = np.asarray(axes).reshape(2, 1)
    for column, channel in enumerate(channels):
        valid_mask = valid_channel == channel
        incomplete_mask = incomplete_channel == channel
        _, _, height_fraction = _binned_missing_fraction(
            valid_height[valid_mask],
            incomplete_height[incomplete_mask],
            height_edges,
        )
        _, _, width_fraction = _binned_missing_fraction(
            valid_width[valid_mask],
            incomplete_width[incomplete_mask],
            width_edges,
        )
        axes[0, column].step(
            0.5 * (height_edges[:-1] + height_edges[1:]),
            height_fraction,
            where="mid",
            color="#CC79A7",
        )
        axes[0, column].set_title(f"PMT {channel}")
        axes[0, column].set_xlabel("area maximum marker magnitude (ADC)")
        axes[0, column].set_ylabel("incomplete fraction")
        axes[0, column].set_ylim(0.0, 1.02)
        axes[0, column].grid(True, alpha=0.25)
        axes[1, column].step(
            0.5 * (width_edges[:-1] + width_edges[1:]),
            width_fraction,
            where="mid",
            color="#009E73",
        )
        axes[1, column].set_xlabel("recorded area width (ns)")
        axes[1, column].set_ylabel("incomplete fraction")
        axes[1, column].set_ylim(0.0, 1.02)
        axes[1, column].grid(True, alpha=0.25)
    fig.suptitle("Incomplete-record probability versus measured pulse features")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _write_table(path: Path, by_channel: dict[str, object], channels: list[int]) -> None:
    columns = [
        "channel",
        "valid_in",
        "valid_out",
        "incomplete_in",
        "incomplete_out",
        "unknown_phase_incomplete",
        "missing_fraction_in",
        "missing_fraction_out",
        "missing_fraction_out_minus_in",
        "missing_fraction_out_over_in",
        "missing_odds_ratio_out_over_in",
        "valid_density_normalized_out_over_in",
        "incomplete_density_normalized_out_over_in",
        "all_density_normalized_out_over_in",
        "valid_only_over_all_extinction",
        "bootstrap_difference_p2_5",
        "bootstrap_difference_p97_5",
        "conclusion",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for channel in channels:
            summary = by_channel[f"ch{channel}"]
            counts = summary["classifiable_records"]
            missing = summary["missing_fraction"]
            extinction = summary["density_normalized_out_over_in"]
            difference = summary["bootstrap_95_percent"]["missing_fraction_out_minus_in"]
            writer.writerow(
                {
                    "channel": channel,
                    "valid_in": counts["valid_in"],
                    "valid_out": counts["valid_out"],
                    "incomplete_in": counts["incomplete_in"],
                    "incomplete_out": counts["incomplete_out"],
                    "unknown_phase_incomplete": summary["unmatched_incomplete_unknown_phase"],
                    "missing_fraction_in": missing["in"],
                    "missing_fraction_out": missing["out"],
                    "missing_fraction_out_minus_in": missing["out_minus_in"],
                    "missing_fraction_out_over_in": missing["out_over_in"],
                    "missing_odds_ratio_out_over_in": missing["odds_ratio_out_over_in"],
                    "valid_density_normalized_out_over_in": extinction["valid_only"],
                    "incomplete_density_normalized_out_over_in": extinction["incomplete_only"],
                    "all_density_normalized_out_over_in": extinction["all_classifiable"],
                    "valid_only_over_all_extinction": extinction[
                        "valid_only_over_all_classifiable"
                    ],
                    "bootstrap_difference_p2_5": difference["p2_5"],
                    "bootstrap_difference_p97_5": difference["p97_5"],
                    "conclusion": summary["conclusion"],
                }
            )


def _write_phase_bins(
    path: Path,
    phase_histograms: dict[str, object],
    channels: list[int],
) -> None:
    edges = np.asarray(phase_histograms["edges_ns"], dtype=np.float64)
    centers = np.asarray(phase_histograms["centers_ns"], dtype=np.float64)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "channel",
                "phase_low_ns",
                "phase_high_ns",
                "phase_center_ns",
                "valid_count",
                "incomplete_count",
                "missing_fraction",
            ]
        )
        for channel in channels:
            values = phase_histograms["by_channel"][f"ch{channel}"]
            for index, center in enumerate(centers):
                writer.writerow(
                    [
                        channel,
                        edges[index],
                        edges[index + 1],
                        center,
                        values["valid"][index],
                        values["incomplete"][index],
                        values["missing_fraction"][index],
                    ]
                )


def _write_text_summary(path: Path, summary: dict[str, object]) -> None:
    lines = [
        "Phase-dependent incomplete-area audit",
        f"Input ROOT: {summary['input_root']}",
        f"Fixed period: {summary['period_ns']:.6f} ns",
        f"Phase center: {summary['phase_calibration']['center_ns']:.6f} ns",
        f"In-time gate: +/- {summary['in_time_window_ns']:.3f} ns",
        "",
        "Per-PMT classifiable records:",
        "  PMT   valid in/out       incomplete in/out     missing fraction in/out   difference",
    ]
    for channel in summary["channels"]:
        channel_summary = summary["by_channel"][f"ch{channel}"]
        counts = channel_summary["classifiable_records"]
        missing = channel_summary["missing_fraction"]
        interval = channel_summary["bootstrap_95_percent"][
            "missing_fraction_out_minus_in"
        ]
        lines.append(
            f"  {channel:<5} {counts['valid_in']:>9,}/{counts['valid_out']:<9,} "
            f"{counts['incomplete_in']:>9,}/{counts['incomplete_out']:<9,} "
            f"{missing['in']:.4%}/{missing['out']:.4%} "
            f"{missing['out_minus_in']:+.4%} "
            f"(95% event bootstrap {interval['p2_5']:+.4%} to {interval['p97_5']:+.4%})"
        )
    lines.extend(["", "Density-normalized out/in record ratios:"])
    for channel in summary["channels"]:
        channel_summary = summary["by_channel"][f"ch{channel}"]
        ratios = channel_summary["density_normalized_out_over_in"]
        lines.append(
            f"  PMT {channel}: valid {ratios['valid_only']:.6e}; "
            f"incomplete {ratios['incomplete_only']:.6e}; "
            f"all classifiable {ratios['all_classifiable']:.6e}; "
            f"valid/all {ratios['valid_only_over_all_classifiable']:.6f}"
        )
    lines.extend(["", "Unknown-phase incomplete records:"])
    for channel in summary["channels"]:
        channel_summary = summary["by_channel"][f"ch{channel}"]
        extremes = channel_summary["unknown_phase_extremes"]
        lines.append(
            f"  PMT {channel}: {channel_summary['unmatched_incomplete_unknown_phase']:,}; "
            f"all-object extinction bounds if all unknown are in/out: "
            f"{extremes['all_object_extinction_if_all_unknown_in']:.6e} to "
            f"{extremes['all_object_extinction_if_all_unknown_out']:.6e}"
        )
    lines.extend(["", "Conclusions:"])
    for channel in summary["channels"]:
        lines.append(f"  PMT {channel}: {summary['by_channel'][f'ch{channel}']['conclusion']}.")
    lines.extend(
        [
            "",
            "Timing definitions:",
            "  Valid records use the parent area maximum timestamp.",
            "  Incomplete records use the uniquely contained orphan-height timestamp.",
            "  Unmatched incomplete records are excluded from the central phase table and bracketed separately.",
            "",
            "Outputs:",
            f"  {summary['summary_json']}",
            f"  {summary['summary_txt']}",
            f"  {summary['table_csv']}",
            f"  {summary['phase_bins_csv']}",
            f"  {summary['phase_png']}",
            f"  {summary['features_png']}",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Quantify whether incomplete area records depend on folded beam phase."
    )
    parser.add_argument("--input-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output-dir", type=Path, default=EXPORT_DIR)
    parser.add_argument("--output-prefix", default=None)
    parser.add_argument("--channels", type=_parse_channels, default=list(DEFAULT_CHANNELS))
    parser.add_argument("--period-ns", type=float, default=1694.925)
    parser.add_argument("--in-time-window-ns", type=float, default=125.0)
    parser.add_argument("--phase-bin-width-ns", type=float, default=4.0)
    parser.add_argument("--calibration-events", type=int, default=100)
    parser.add_argument("--bootstrap-samples", type=int, default=2000)
    parser.add_argument("--bootstrap-seed", type=int, default=20260714)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root_path = args.input_root if args.input_root.is_absolute() else REPO_ROOT / args.input_root
    output_dir = args.output_dir if args.output_dir.is_absolute() else REPO_ROOT / args.output_dir
    if not root_path.exists():
        raise SystemExit(f"Input ROOT file does not exist: {root_path}")
    if args.period_ns <= 0.0 or args.in_time_window_ns <= 0.0:
        raise SystemExit("Period and in-time window must be positive.")
    if 2.0 * args.in_time_window_ns >= args.period_ns:
        raise SystemExit("The in-time gate must be narrower than one period.")
    if args.calibration_events < 2 or args.bootstrap_samples < 10:
        raise SystemExit("Use at least two calibration events and ten bootstrap samples.")

    ROOT.gROOT.SetBatch(True)
    print("Loading valid/incomplete area objects and orphan heights...", flush=True)
    event_ids, areas, orphans = _load_arrays(root_path, args.channels)
    valid_mask = areas["status"] == STATUS_VALID
    incomplete_mask = areas["status"] == STATUS_INCOMPLETE
    incomplete_indices = np.flatnonzero(incomplete_mask)
    area_key = _compact_key(
        areas["event"][incomplete_mask],
        areas["event_number"][incomplete_mask],
        areas["channel"][incomplete_mask],
    )
    orphan_key = _compact_key(
        orphans["event"],
        orphans["event_number"],
        orphans["channel"],
    )
    print("Matching incomplete area windows to orphan heights...", flush=True)
    matched_orphan, orphan_used, linkage = _match_incomplete_to_orphans(
        area_key,
        areas["begin"][incomplete_mask],
        areas["end"][incomplete_mask],
        orphan_key,
        orphans["time"],
    )
    if linkage["multiply_matched_areas"] or linkage["interval_overlap_pairs"]:
        raise RuntimeError(f"Incomplete-area matching is ambiguous: {linkage}")

    matched_local = matched_orphan >= 0
    matched_area_indices = incomplete_indices[matched_local]
    matched_height_indices = matched_orphan[matched_local]
    marker_match = (
        areas["height"][matched_area_indices]
        == orphans["height"][matched_height_indices]
    )
    linkage["max_marker_matches_height"] = int(np.count_nonzero(marker_match))
    linkage["max_marker_matches_height_fraction"] = float(np.mean(marker_match))

    calibration_event_ids = event_ids[: min(args.calibration_events, len(event_ids))]
    calibration_mask = valid_mask & np.isin(areas["event"], calibration_event_ids)
    if np.count_nonzero(calibration_mask) < 2:
        raise RuntimeError("Too few valid area records in the calibration events.")
    phase_calibration = _find_phase_center(
        areas["max_time"][calibration_mask],
        areas["integral"][calibration_mask],
        args.period_ns,
        args.phase_bin_width_ns,
        args.in_time_window_ns,
    )
    center_ns = phase_calibration["center_ns"]
    valid_phase = _symmetric_mod(areas["max_time"][valid_mask] - center_ns, args.period_ns)
    incomplete_phase = _symmetric_mod(
        orphans["time"][matched_height_indices] - center_ns,
        args.period_ns,
    )
    valid_inside = np.abs(valid_phase) <= args.in_time_window_ns
    incomplete_inside = np.abs(incomplete_phase) <= args.in_time_window_ns
    valid_event = areas["event"][valid_mask]
    valid_channel = areas["channel"][valid_mask]
    incomplete_event = areas["event"][matched_area_indices]
    incomplete_channel = areas["channel"][matched_area_indices]

    event_counts = _event_class_counts(
        event_ids,
        args.channels,
        valid_event,
        valid_channel,
        valid_inside,
        incomplete_event,
        incomplete_channel,
        incomplete_inside,
    )
    in_time_width_ns = 2.0 * args.in_time_window_ns
    out_time_width_ns = args.period_ns - in_time_width_ns
    rng = np.random.default_rng(args.bootstrap_seed)
    by_channel: dict[str, object] = {}
    for channel_index, channel in enumerate(args.channels):
        valid_channel_mask = valid_channel == channel
        incomplete_channel_mask = incomplete_channel == channel
        unmatched_channel = int(
            np.count_nonzero(
                (areas["channel"][incomplete_indices] == channel) & ~matched_local
            )
        )
        by_channel[f"ch{channel}"] = _channel_summary(
            channel,
            channel_index,
            event_counts,
            unmatched_channel,
            in_time_width_ns,
            out_time_width_ns,
            args.bootstrap_samples,
            rng,
            areas["height"][valid_mask][valid_channel_mask],
            areas["width"][valid_mask][valid_channel_mask],
            valid_inside[valid_channel_mask],
            areas["height"][matched_area_indices][incomplete_channel_mask],
            areas["width"][matched_area_indices][incomplete_channel_mask],
            incomplete_inside[incomplete_channel_mask],
        )

    phase_histograms = _phase_histograms(
        args.channels,
        valid_phase,
        valid_channel,
        incomplete_phase,
        incomplete_channel,
        args.period_ns,
        args.phase_bin_width_ns,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = args.output_prefix or f"{root_path.stem}_phase_missingness"
    summary_json = output_dir / f"{prefix}_summary.json"
    summary_txt = output_dir / f"{prefix}_summary.txt"
    table_csv = output_dir / f"{prefix}_table.csv"
    phase_bins_csv = output_dir / f"{prefix}_phase_bins.csv"
    phase_png = output_dir / f"{prefix}_folded_phase.png"
    features_png = output_dir / f"{prefix}_features.png"

    _write_table(table_csv, by_channel, args.channels)
    _write_phase_bins(phase_bins_csv, phase_histograms, args.channels)
    _plot_phase(phase_png, phase_histograms, args.channels, args.in_time_window_ns)
    _plot_features(
        features_png,
        args.channels,
        valid_channel,
        areas["height"][valid_mask],
        areas["width"][valid_mask],
        incomplete_channel,
        areas["height"][matched_area_indices],
        areas["width"][matched_area_indices],
    )

    summary = {
        "input_root": str(root_path),
        "channels": args.channels,
        "event_count": int(len(event_ids)),
        "period_ns": float(args.period_ns),
        "in_time_window_ns": float(args.in_time_window_ns),
        "in_time_width_ns": in_time_width_ns,
        "out_time_width_ns": out_time_width_ns,
        "density_normalization_scale": in_time_width_ns / out_time_width_ns,
        "phase_calibration": {
            **phase_calibration,
            "event_count": int(len(calibration_event_ids)),
            "event_ids": calibration_event_ids.tolist(),
            "source": "valid area full-integral weighting",
        },
        "timing_definition": {
            "valid": "area_time_trig_to_max_ns",
            "incomplete": "timestamp of uniquely contained orphan height",
            "unmatched_incomplete": "unknown phase; excluded centrally and bracketed",
        },
        "linkage": {
            **linkage,
            "orphan_elsewhere_records": int(np.count_nonzero(~orphan_used)),
        },
        "by_channel": by_channel,
        "phase_histograms": phase_histograms,
        "summary_json": str(summary_json),
        "summary_txt": str(summary_txt),
        "table_csv": str(table_csv),
        "phase_bins_csv": str(phase_bins_csv),
        "phase_png": str(phase_png),
        "features_png": str(features_png),
    }
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_text_summary(summary_txt, summary)
    print(summary_txt.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
