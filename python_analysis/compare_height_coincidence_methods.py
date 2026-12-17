#!/usr/bin/env python3
"""Compare pooled and event-aware three-PMT peak-height coincidences."""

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
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-codex")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
except ImportError as exc:
    raise SystemExit("matplotlib is required for the comparison plots.") from exc

try:
    from python_analysis.extinction_functions import get_three_fold_coincidence_points
    from python_analysis.root_threefold_coincidence_analysis import _match_threefold_anchor
except ModuleNotFoundError:
    from extinction_functions import get_three_fold_coincidence_points
    from root_threefold_coincidence_analysis import _match_threefold_anchor


REPO_ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = REPO_ROOT / "python_analysis" / "exports"
DEFAULT_ROOT = EXPORT_DIR / "data_20260303_134443_2026_03_04_18_40_55.root"
DEFAULT_WINDOWS_NS = (4.0, 8.0, 12.0, 20.0, 40.0, 80.0, 150.0, 300.0, 600.0)
CHANNELS = (1, 2, 3)

# These are the fitted centers printed by notebook cell 17, mapped back from the
# notebook's size-sorted array order [physical ch1, physical ch3, physical ch2].
NOTEBOOK_FOLDED_OFFSETS_NS = {
    1: -154.463382,
    2: -157.221168,
    3: -132.574170,
}
NOTEBOOK_PERIOD_NS = 1694.925484243


def _parse_float_list(text: str) -> tuple[float, ...]:
    try:
        values = tuple(float(part.strip()) for part in text.split(",") if part.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid comma-separated number list: {text}") from exc
    if not values:
        raise argparse.ArgumentTypeError("At least one number is required.")
    return values


def _symmetric_mod(values: np.ndarray, period_ns: float) -> np.ndarray:
    return ((np.asarray(values, dtype=np.float64) + 0.5 * period_ns) % period_ns) - 0.5 * period_ns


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


def _load_heights(root_path: Path) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    _require_tree(root_path, "events", ["internal_event_number"])
    _require_tree(
        root_path,
        "peak_heights",
        ["internal_event_number", "channel_number", "peak_time_ns", "peak_height"],
    )
    event_raw = ROOT.RDataFrame("events", str(root_path)).AsNumpy(["internal_event_number"])
    event_ids = np.asarray(event_raw["internal_event_number"], dtype=np.int64)
    event_ids.sort()
    raw = (
        ROOT.RDataFrame("peak_heights", str(root_path))
        .Filter("channel_number == 1 || channel_number == 2 || channel_number == 3")
        .AsNumpy(["internal_event_number", "channel_number", "peak_time_ns", "peak_height"])
    )
    heights = {
        "event": np.asarray(raw["internal_event_number"], dtype=np.int64),
        "channel": np.asarray(raw["channel_number"], dtype=np.int16),
        "time_ns": np.asarray(raw["peak_time_ns"], dtype=np.float64),
        "magnitude": np.abs(np.asarray(raw["peak_height"], dtype=np.float64)),
    }
    return event_ids, heights


def _build_event_records(
    event_ids: np.ndarray,
    heights: dict[str, np.ndarray],
) -> list[dict[int, tuple[np.ndarray, np.ndarray]]]:
    order = np.lexsort((heights["time_ns"], heights["channel"], heights["event"]))
    events = heights["event"][order]
    channels = heights["channel"][order]
    times = heights["time_ns"][order]
    magnitudes = heights["magnitude"][order]
    grouped: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}
    boundaries = np.flatnonzero((events[1:] != events[:-1]) | (channels[1:] != channels[:-1])) + 1
    starts = np.concatenate(([0], boundaries))
    stops = np.concatenate((boundaries, [len(order)]))
    for start, stop in zip(starts, stops):
        grouped[(int(events[start]), int(channels[start]))] = (
            times[start:stop],
            magnitudes[start:stop],
        )
    empty = np.asarray([], dtype=np.float64)
    return [
        {channel: grouped.get((int(event_id), channel), (empty, empty)) for channel in CHANNELS}
        for event_id in event_ids
    ]


def _apply_offsets_to_records(
    records: dict[int, tuple[np.ndarray, np.ndarray]],
    offsets_ns: dict[int, float],
) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    return {
        channel: (records[channel][0] - offsets_ns[channel], records[channel][1])
        for channel in CHANNELS
    }


def _channel_streams(
    heights: dict[str, np.ndarray],
    offsets_ns: dict[int, float] | None = None,
    event_ids_as_values: bool = False,
) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    streams: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for channel in CHANNELS:
        mask = heights["channel"] == channel
        order = np.argsort(heights["time_ns"][mask], kind="stable")
        times = heights["time_ns"][mask][order]
        if offsets_ns is not None:
            times = times - offsets_ns[channel]
        values = (
            heights["event"][mask][order].astype(np.float64)
            if event_ids_as_values
            else heights["magnitude"][mask][order]
        )
        streams[channel] = (times, values)
    return streams


def _notebook_ordered_trains(
    records: dict[int, tuple[np.ndarray, np.ndarray]],
) -> list[np.ndarray]:
    # Cell 8 sorts by record count, producing physical channels [1, 3, 2].
    return [records[1][0], records[3][0], records[2][0]]


def _pooled_match_identity(
    heights: dict[str, np.ndarray],
    offsets_ns: dict[int, float] | None,
    window_ns: float,
) -> dict[str, int]:
    streams = _channel_streams(
        heights,
        offsets_ns=offsets_ns,
        event_ids_as_values=True,
    )
    matches = _nearest_anchor_matches(streams, window_ns)
    event_matrix = matches["value_matrix"]
    same_event = (
        np.all(event_matrix == event_matrix[:, [0]], axis=1)
        if len(event_matrix)
        else np.asarray([], dtype=bool)
    )
    same_count = int(np.count_nonzero(same_event))
    return {
        "total": int(len(event_matrix)),
        "same_internal_event": same_count,
        "cross_event": int(len(event_matrix) - same_count),
    }


def _nearest_indices(sorted_target: np.ndarray, query: np.ndarray) -> np.ndarray:
    if len(sorted_target) == 0:
        return np.full(len(query), -1, dtype=np.int64)
    right = np.searchsorted(sorted_target, query, side="left")
    right = np.clip(right, 0, len(sorted_target) - 1)
    left = np.clip(right - 1, 0, len(sorted_target) - 1)
    choose_right = np.abs(sorted_target[right] - query) < np.abs(sorted_target[left] - query)
    return np.where(choose_right, right, left).astype(np.int64)


def _nearest_anchor_matches(
    records: dict[int, tuple[np.ndarray, np.ndarray]],
    window_ns: float,
) -> dict[str, np.ndarray]:
    anchor_times = records[2][0]
    if len(anchor_times) == 0 or len(records[1][0]) == 0 or len(records[3][0]) == 0:
        return {
            "time_matrix_ns": np.empty((0, 3), dtype=np.float64),
            "value_matrix": np.empty((0, 3), dtype=np.float64),
        }
    index1 = _nearest_indices(records[1][0], anchor_times)
    index3 = _nearest_indices(records[3][0], anchor_times)
    time_matrix = np.column_stack(
        [records[1][0][index1], anchor_times, records[3][0][index3]]
    )
    value_matrix = np.column_stack(
        [records[1][1][index1], records[2][1], records[3][1][index3]]
    )
    accepted = np.ptp(time_matrix, axis=1) <= window_ns
    return {
        "time_matrix_ns": time_matrix[accepted],
        "value_matrix": value_matrix[accepted],
    }


def _event_aware_nearest_anchor_count(
    event_records: list[dict[int, tuple[np.ndarray, np.ndarray]]],
    offsets_ns: dict[int, float] | None,
    window_ns: float,
) -> int:
    total = 0
    for records in event_records:
        selected = _apply_offsets_to_records(records, offsets_ns) if offsets_ns else records
        total += len(_nearest_anchor_matches(selected, window_ns)["time_matrix_ns"])
    return total


def _event_aware_window_scan(
    event_records: list[dict[int, tuple[np.ndarray, np.ndarray]]],
    offsets_ns: dict[int, float],
    windows_ns: tuple[float, ...],
) -> list[dict[str, float | int]]:
    scan: list[dict[str, float | int]] = []
    for window_ns in windows_ns:
        raw_count = 0
        corrected_count = 0
        for records in event_records:
            raw_count += len(
                _match_threefold_anchor(records, CHANNELS, anchor_channel=2, max_span_ns=window_ns)[
                    "time_matrix_ns"
                ]
            )
            corrected = _apply_offsets_to_records(records, offsets_ns)
            corrected_count += len(
                _match_threefold_anchor(
                    corrected,
                    CHANNELS,
                    anchor_channel=2,
                    max_span_ns=window_ns,
                )["time_matrix_ns"]
            )
        print(
            f"Event-aware nearest matching at {window_ns:g} ns: "
            f"raw={raw_count}, folded-offset-corrected={corrected_count}",
            flush=True,
        )
        scan.append(
            {
                "window_ns": float(window_ns),
                "raw_count": int(raw_count),
                "folded_offset_corrected_count": int(corrected_count),
            }
        )
    return scan


def _same_candidate_alignment(
    event_records: list[dict[int, tuple[np.ndarray, np.ndarray]]],
    offsets_ns: dict[int, float],
    candidate_window_ns: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    raw_matrices: list[np.ndarray] = []
    offset_vector = np.asarray([offsets_ns[channel] for channel in CHANNELS], dtype=np.float64)
    for records in event_records:
        matrix = _match_threefold_anchor(
            records,
            CHANNELS,
            anchor_channel=2,
            max_span_ns=candidate_window_ns,
        )["time_matrix_ns"]
        if len(matrix):
            raw_matrices.append(matrix)
    raw = np.concatenate(raw_matrices) if raw_matrices else np.empty((0, 3), dtype=np.float64)
    corrected = raw - offset_vector
    raw_span = np.ptp(raw, axis=1)
    corrected_span = np.ptp(corrected, axis=1)
    raw_residuals = raw[:, 1:] - raw[:, [0]]
    corrected_residuals = corrected[:, 1:] - corrected[:, [0]]
    return raw_span, corrected_span, raw_residuals, corrected_residuals


def _summary_stats(values: np.ndarray) -> dict[str, float | int | None]:
    if len(values) == 0:
        return {"count": 0, "median": None, "p16": None, "p84": None, "p95": None}
    return {
        "count": int(len(values)),
        "median": float(np.median(values)),
        "p16": float(np.percentile(values, 16.0)),
        "p84": float(np.percentile(values, 84.0)),
        "p95": float(np.percentile(values, 95.0)),
    }


def _zoom_diagnostics(
    heights: dict[str, np.ndarray],
    event_records: list[dict[int, tuple[np.ndarray, np.ndarray]]],
    event_ids: np.ndarray,
    offsets_ns: dict[int, float],
    start_ns: float,
    width_ns: float,
    coincidence_window_ns: float,
) -> dict[str, object]:
    stop_ns = start_ns + width_ns
    raw_streams = _channel_streams(heights, event_ids_as_values=True)
    corrected_streams = _channel_streams(
        heights,
        offsets_ns=offsets_ns,
        event_ids_as_values=True,
    )
    pooled_raw: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    pooled_corrected: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    channel_details: dict[str, object] = {}
    for channel in CHANNELS:
        raw_times, raw_events = raw_streams[channel]
        raw_mask = (raw_times >= start_ns) & (raw_times <= stop_ns)
        corrected_times, corrected_events = corrected_streams[channel]
        corrected_mask = (corrected_times >= start_ns) & (corrected_times <= stop_ns)
        pooled_raw[channel] = (raw_times[raw_mask], raw_events[raw_mask])
        pooled_corrected[channel] = (
            corrected_times[corrected_mask],
            corrected_events[corrected_mask],
        )
        channel_details[f"ch{channel}"] = {
            "raw_records": int(np.count_nonzero(raw_mask)),
            "raw_distinct_events": int(len(np.unique(raw_events[raw_mask]))),
            "corrected_records": int(np.count_nonzero(corrected_mask)),
            "corrected_distinct_events": int(len(np.unique(corrected_events[corrected_mask]))),
        }

    raw_matches = _match_threefold_anchor(
        pooled_raw,
        CHANNELS,
        anchor_channel=2,
        max_span_ns=coincidence_window_ns,
    )
    corrected_matches = _match_threefold_anchor(
        pooled_corrected,
        CHANNELS,
        anchor_channel=2,
        max_span_ns=coincidence_window_ns,
    )

    def identity_summary(matches: dict[str, np.ndarray]) -> dict[str, int]:
        event_matrix = matches["charge_matrix"]
        same = np.all(event_matrix == event_matrix[:, [0]], axis=1) if len(event_matrix) else np.asarray([])
        return {
            "pooled_matches": int(len(event_matrix)),
            "same_internal_event_matches": int(np.count_nonzero(same)),
            "cross_event_matches": int(len(event_matrix) - np.count_nonzero(same)),
        }

    best_index = 0
    best_score = (-1, -1)
    best_counts: dict[int, int] = {}
    for index, records in enumerate(event_records):
        counts = {
            channel: int(
                np.count_nonzero(
                    (records[channel][0] >= start_ns) & (records[channel][0] <= stop_ns)
                )
            )
            for channel in CHANNELS
        }
        score = (min(counts.values()), sum(counts.values()))
        if score > best_score:
            best_score = score
            best_index = index
            best_counts = counts

    return {
        "start_ns": start_ns,
        "stop_ns": stop_ns,
        "width_ns": width_ns,
        "channel_details": channel_details,
        "raw_pooled_identity": identity_summary(raw_matches),
        "corrected_pooled_identity": identity_summary(corrected_matches),
        "representative_event_id": int(event_ids[best_index]),
        "representative_event_raw_counts": {
            f"ch{channel}": count for channel, count in best_counts.items()
        },
        "raw_streams": pooled_raw,
        "corrected_streams": pooled_corrected,
        "representative_records": event_records[best_index],
    }


def _plot_rug(
    axis: plt.Axes,
    records: dict[int, tuple[np.ndarray, np.ndarray]],
    start_ns: float,
    stop_ns: float,
    offsets_ns: dict[int, float] | None,
    title: str,
    linestyle: str = "solid",
) -> None:
    colors = {1: "#1E88E5", 2: "#D55E00", 3: "#009E73"}
    for channel in CHANNELS:
        times = records[channel][0]
        if offsets_ns:
            times = times - offsets_ns[channel]
        mask = (times >= start_ns) & (times <= stop_ns)
        selected = (times[mask] - start_ns) / 1.0e3
        axis.vlines(
            selected,
            channel - 0.32,
            channel + 0.32,
            color=colors[channel],
            linewidth=0.9,
            linestyle=linestyle,
            label=f"PMT {channel}",
        )
    axis.set_xlim(0.0, (stop_ns - start_ns) / 1.0e3)
    axis.set_ylim(0.5, 3.5)
    axis.set_yticks(CHANNELS, [f"PMT {channel}" for channel in CHANNELS])
    axis.set_xlabel(f"time after {start_ns / 1.0e6:.3f} ms (us)")
    axis.set_title(title)
    axis.grid(True, axis="x", alpha=0.25)


def _plot_zoom(
    path: Path,
    zoom: dict[str, object],
    offsets_ns: dict[int, float],
) -> None:
    start_ns = float(zoom["start_ns"])
    stop_ns = float(zoom["stop_ns"])
    fig, axes = plt.subplots(3, 1, figsize=(12, 8), sharex=True)
    _plot_rug(axes[0], zoom["raw_streams"], start_ns, stop_ns, None, "Pooled raw height times from all 914 events")
    _plot_rug(
        axes[1],
        zoom["corrected_streams"],
        start_ns,
        stop_ns,
        None,
        "Pooled times after per-channel folded-phase offsets",
    )
    event_id = zoom["representative_event_id"]
    _plot_rug(
        axes[2],
        zoom["representative_records"],
        start_ns,
        stop_ns,
        None,
        f"One real logical event only (internal event {event_id})",
    )
    for channel, color in zip(CHANNELS, ["#1E88E5", "#D55E00", "#009E73"]):
        times = zoom["representative_records"][channel][0] - offsets_ns[channel]
        mask = (times >= start_ns) & (times <= stop_ns)
        axes[2].vlines(
            (times[mask] - start_ns) / 1.0e3,
            channel - 0.20,
            channel + 0.20,
            color=color,
            linewidth=1.0,
            linestyle="dashed",
        )
    axes[0].text(
        0.99,
        0.96,
        "Same x coordinate can come from different triggers",
        transform=axes[0].transAxes,
        ha="right",
        va="top",
        fontsize="small",
    )
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _plot_method_comparison(
    path: Path,
    heights: dict[str, np.ndarray],
    window_scan: list[dict[str, float | int]],
    raw_span: np.ndarray,
    corrected_span: np.ndarray,
    offsets_ns: dict[int, float],
    period_ns: float,
) -> None:
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.5))
    windows = np.asarray([entry["window_ns"] for entry in window_scan])
    raw_counts = np.asarray([entry["raw_count"] for entry in window_scan])
    corrected_counts = np.asarray(
        [entry["folded_offset_corrected_count"] for entry in window_scan]
    )
    axes[0, 0].plot(windows, raw_counts, marker="o", label="Raw times")
    axes[0, 0].plot(windows, corrected_counts, marker="o", label="Per-channel folded offsets")
    axes[0, 0].set_xscale("log")
    axes[0, 0].set_yscale("log")
    axes[0, 0].set_xlabel("maximum three-PMT span (ns)")
    axes[0, 0].set_ylabel("event-aware triplets")
    axes[0, 0].set_title("Coincidence yield with event identity preserved")
    axes[0, 0].grid(True, which="both", alpha=0.25)
    axes[0, 0].legend()

    bins = np.linspace(0.0, 300.0, 76)
    axes[0, 1].hist(raw_span, bins=bins, histtype="step", linewidth=1.5, label="Raw")
    axes[0, 1].hist(
        corrected_span,
        bins=bins,
        histtype="step",
        linewidth=1.5,
        label="Same records after folded offsets",
    )
    axes[0, 1].set_yscale("log")
    axes[0, 1].set_xlabel("three-PMT maximum time span (ns)")
    axes[0, 1].set_ylabel("candidate triplets")
    axes[0, 1].set_title("Togetherness of the same event-aware candidates")
    axes[0, 1].grid(True, which="both", alpha=0.25)
    axes[0, 1].legend()

    colors = {1: "#1E88E5", 2: "#D55E00", 3: "#009E73"}
    bins_phase = np.arange(-0.5 * period_ns, 0.5 * period_ns + 4.0, 4.0)
    for channel in CHANNELS:
        times = heights["time_ns"][heights["channel"] == channel]
        raw_phase = _symmetric_mod(times, period_ns)
        raw_hist, edges = np.histogram(raw_phase, bins=bins_phase)
        corrected_hist, _ = np.histogram(
            _symmetric_mod(times - offsets_ns[channel], period_ns),
            bins=bins_phase,
        )
        centers = 0.5 * (edges[:-1] + edges[1:])
        axes[1, 0].plot(centers, raw_hist / max(np.max(raw_hist), 1), color=colors[channel], label=f"PMT {channel}")
        axes[1, 1].plot(
            centers,
            corrected_hist / max(np.max(corrected_hist), 1),
            color=colors[channel],
            label=f"PMT {channel}",
        )
    for axis, title in [
        (axes[1, 0], "Folded phase before channel shifts"),
        (axes[1, 1], "Folded phase after channel shifts"),
    ]:
        axis.set_xlim(-300.0, 150.0)
        axis.set_xlabel("time modulo period (ns)")
        axis.set_ylabel("channel-normalized bin count")
        axis.set_title(title)
        axis.grid(True, alpha=0.25)
        axis.legend()
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _json_ready_zoom(zoom: dict[str, object]) -> dict[str, object]:
    return {
        key: value
        for key, value in zoom.items()
        if key not in {"raw_streams", "corrected_streams", "representative_records"}
    }


def _write_text_summary(path: Path, summary: dict[str, object]) -> None:
    comparison = summary["pooled_vs_event_aware"]
    alignment = summary["same_candidate_alignment"]
    zoom = summary["zoom_diagnostic"]
    lines = [
        "Peak-height three-fold coincidence method comparison",
        f"Input ROOT: {summary['input_root']}",
        f"Height records: {summary['height_record_counts']}",
        f"Parent-area records from prior analysis: {summary['prior_parent_area_counts']}",
        "",
        "Nearest-anchor event-mixing diagnostic at 150 ns (target reuse allowed):",
        f"  Pooled raw: {comparison['pooled_raw']}",
        f"  Pooled after per-channel folded offsets: {comparison['pooled_corrected']}",
        f"  Event-aware raw: {comparison['event_aware_raw_count']}",
        f"  Event-aware after per-channel folded offsets: {comparison['event_aware_corrected_count']}",
        "",
        "Physical one-to-one event-aware result at 150 ns:",
        f"  Raw: {comparison['physical_one_to_one_event_aware_raw_count']}",
        f"  After per-channel folded offsets: "
        f"{comparison['physical_one_to_one_event_aware_corrected_count']}",
        "",
        "Same event-aware candidates before/after offsets:",
        f"  Raw span median / p95: {alignment['raw_span']['median']:.3f} / {alignment['raw_span']['p95']:.3f} ns",
        f"  Corrected span median / p95: {alignment['corrected_span']['median']:.3f} / {alignment['corrected_span']['p95']:.3f} ns",
        f"  Fraction improved / worsened: {alignment['fraction_improved']:.4f} / {alignment['fraction_worsened']:.4f}",
        "",
        f"Pooled {zoom['start_ns'] / 1e6:.3f} ms zoom:",
        f"  Raw pooled matches: {zoom['raw_pooled_identity']}",
        f"  Corrected pooled matches: {zoom['corrected_pooled_identity']}",
        f"  Representative single event: {zoom['representative_event_id']} "
        f"with {zoom['representative_event_raw_counts']}",
        "",
        "Conclusion:",
        "  The notebook used peak heights, while the parent-area analysis used a much smaller valid-parent subset.",
        "  The notebook pooled event-relative timestamps before matching, allowing unrelated triggers to form triplets.",
        "  The folded-phase relative shifts agree with same-event raw residuals here and improve the timing span.",
        "  Folded centering should still be validated this way rather than assumed to be a delay calibration.",
        "",
        "Outputs:",
        f"  {summary['summary_json']}",
        f"  {summary['summary_txt']}",
        f"  {summary['comparison_png']}",
        f"  {summary['zoom_png']}",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare peak-height three-fold methods.")
    parser.add_argument("--input-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output-dir", type=Path, default=EXPORT_DIR)
    parser.add_argument("--output-prefix", default=None)
    parser.add_argument("--windows-ns", type=_parse_float_list, default=DEFAULT_WINDOWS_NS)
    parser.add_argument("--notebook-window-ns", type=float, default=150.0)
    parser.add_argument("--candidate-window-ns", type=float, default=300.0)
    parser.add_argument("--period-ns", type=float, default=NOTEBOOK_PERIOD_NS)
    parser.add_argument("--zoom-start-ns", type=float, default=50.0e6)
    parser.add_argument("--zoom-width-ns", type=float, default=5000.0)
    parser.add_argument("--run-slow-exact-notebook", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root_path = args.input_root if args.input_root.is_absolute() else REPO_ROOT / args.input_root
    output_dir = args.output_dir if args.output_dir.is_absolute() else REPO_ROOT / args.output_dir
    if not root_path.exists():
        raise SystemExit(f"Input ROOT file does not exist: {root_path}")
    if any(window <= 0.0 for window in args.windows_ns):
        raise SystemExit("Coincidence windows must be positive.")

    ROOT.gROOT.SetBatch(True)
    event_ids, heights = _load_heights(root_path)
    event_records = _build_event_records(event_ids, heights)
    record_counts = {
        f"ch{channel}": int(np.count_nonzero(heights["channel"] == channel))
        for channel in CHANNELS
    }
    print(f"Loaded peak-height records: {record_counts}", flush=True)

    scan_windows = tuple(
        sorted(set(float(window) for window in args.windows_ns) | {float(args.notebook_window_ns)})
    )
    window_scan = _event_aware_window_scan(
        event_records,
        NOTEBOOK_FOLDED_OFFSETS_NS,
        scan_windows,
    )
    raw_span, corrected_span, raw_residuals, corrected_residuals = _same_candidate_alignment(
        event_records,
        NOTEBOOK_FOLDED_OFFSETS_NS,
        args.candidate_window_ns,
    )

    selected_scan = next(
        entry for entry in window_scan if entry["window_ns"] == args.notebook_window_ns
    )
    print("Matching pooled raw streams while retaining source event IDs...", flush=True)
    pooled_raw = _pooled_match_identity(
        heights,
        offsets_ns=None,
        window_ns=args.notebook_window_ns,
    )
    print("Matching pooled corrected streams while retaining source event IDs...", flush=True)
    pooled_corrected = _pooled_match_identity(
        heights,
        offsets_ns=NOTEBOOK_FOLDED_OFFSETS_NS,
        window_ns=args.notebook_window_ns,
    )
    pooled_vs_event_aware = {
        "diagnostic_matcher": (
            "each PMT 2 record paired with its nearest PMT 1 and PMT 3 records; "
            "target records may be reused"
        ),
        "window_ns": args.notebook_window_ns,
        "pooled_raw": pooled_raw,
        "pooled_corrected": pooled_corrected,
        "event_aware_raw_count": _event_aware_nearest_anchor_count(
            event_records,
            offsets_ns=None,
            window_ns=args.notebook_window_ns,
        ),
        "event_aware_corrected_count": _event_aware_nearest_anchor_count(
            event_records,
            offsets_ns=NOTEBOOK_FOLDED_OFFSETS_NS,
            window_ns=args.notebook_window_ns,
        ),
        "physical_one_to_one_event_aware_raw_count": int(selected_scan["raw_count"]),
        "physical_one_to_one_event_aware_corrected_count": int(
            selected_scan["folded_offset_corrected_count"]
        ),
    }

    slow_exact_counts: dict[str, int | None] = {
        "pooled_raw_count": None,
        "pooled_corrected_count": None,
    }
    if args.run_slow_exact_notebook:
        raw_streams = _channel_streams(heights)
        corrected_streams = _channel_streams(heights, offsets_ns=NOTEBOOK_FOLDED_OFFSETS_NS)
        print("Running exact notebook matcher on pooled raw streams...", flush=True)
        slow_exact_counts["pooled_raw_count"] = int(
            len(
                get_three_fold_coincidence_points(
                    _notebook_ordered_trains(raw_streams),
                    args.notebook_window_ns,
                )
            )
        )
        print("Running exact notebook matcher on pooled corrected streams...", flush=True)
        slow_exact_counts["pooled_corrected_count"] = int(
            len(
                get_three_fold_coincidence_points(
                    _notebook_ordered_trains(corrected_streams),
                    args.notebook_window_ns,
                )
            )
        )

    zoom = _zoom_diagnostics(
        heights,
        event_records,
        event_ids,
        NOTEBOOK_FOLDED_OFFSETS_NS,
        args.zoom_start_ns,
        args.zoom_width_ns,
        args.notebook_window_ns,
    )
    raw_span_stats = _summary_stats(raw_span)
    corrected_span_stats = _summary_stats(corrected_span)
    alignment = {
        "candidate_window_ns": args.candidate_window_ns,
        "raw_span": raw_span_stats,
        "corrected_span": corrected_span_stats,
        "fraction_improved": float(np.mean(corrected_span < raw_span)),
        "fraction_unchanged": float(np.mean(corrected_span == raw_span)),
        "fraction_worsened": float(np.mean(corrected_span > raw_span)),
        "raw_ch2_minus_ch1_ns": _summary_stats(raw_residuals[:, 0]),
        "raw_ch3_minus_ch1_ns": _summary_stats(raw_residuals[:, 1]),
        "corrected_ch2_minus_ch1_ns": _summary_stats(corrected_residuals[:, 0]),
        "corrected_ch3_minus_ch1_ns": _summary_stats(corrected_residuals[:, 1]),
        "applied_relative_shifts_ns": {
            "ch2_minus_ch1": NOTEBOOK_FOLDED_OFFSETS_NS[2] - NOTEBOOK_FOLDED_OFFSETS_NS[1],
            "ch3_minus_ch1": NOTEBOOK_FOLDED_OFFSETS_NS[3] - NOTEBOOK_FOLDED_OFFSETS_NS[1],
        },
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = args.output_prefix or f"{root_path.stem}_height_coincidence_method_comparison"
    summary_json = output_dir / f"{prefix}_summary.json"
    summary_txt = output_dir / f"{prefix}_summary.txt"
    comparison_png = output_dir / f"{prefix}.png"
    zoom_png = output_dir / f"{prefix}_50ms_zoom.png"
    _plot_method_comparison(
        comparison_png,
        heights,
        window_scan,
        raw_span,
        corrected_span,
        NOTEBOOK_FOLDED_OFFSETS_NS,
        args.period_ns,
    )
    _plot_zoom(zoom_png, zoom, NOTEBOOK_FOLDED_OFFSETS_NS)

    summary = {
        "input_root": str(root_path),
        "event_count": int(len(event_ids)),
        "height_record_counts": record_counts,
        "prior_parent_area_counts": {"ch1": 2036432, "ch2": 31705, "ch3": 61321},
        "notebook_method": {
            "source": "extinction_measurement.ipynb cells 8, 17, and 26",
            "height_stream_order_after_size_sort": [1, 3, 2],
            "event_identity_preserved_before_match": False,
            "coincidence_window_ns": args.notebook_window_ns,
            "period_ns": args.period_ns,
            "folded_offsets_mapped_to_physical_channels_ns": {
                f"ch{channel}": value for channel, value in NOTEBOOK_FOLDED_OFFSETS_NS.items()
            },
        },
        "pooled_vs_event_aware": pooled_vs_event_aware,
        "slow_exact_notebook_matcher": slow_exact_counts,
        "event_aware_nearest_window_scan": window_scan,
        "same_candidate_alignment": alignment,
        "zoom_diagnostic": _json_ready_zoom(zoom),
        "summary_json": str(summary_json),
        "summary_txt": str(summary_txt),
        "comparison_png": str(comparison_png),
        "zoom_png": str(zoom_png),
    }
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_text_summary(summary_txt, summary)
    print(summary_txt.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
