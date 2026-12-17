#!/usr/bin/env python3
"""Common-clock extinction analysis for corrected ROOT peak objects."""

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
    from scipy.optimize import minimize_scalar
except ImportError as exc:
    raise SystemExit("scipy is required for the unbinned Rayleigh period fit.") from exc

try:
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-codex")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
except ImportError as exc:
    raise SystemExit("matplotlib is required for extinction plots.") from exc


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = (
    REPO_ROOT
    / "python_analysis"
    / "exports"
    / "data_20260303_134443_2026_03_04_18_40_55.root"
)
METRIC_SPECS = {
    "height_count": {
        "label": "Peak-height records",
        "units": "records",
        "source": "height",
    },
    "height_magnitude": {
        "label": "Peak-height magnitude",
        "units": "summed |ADC height|",
        "source": "height",
    },
    "area_parent_count": {
        "label": "Valid parent areas",
        "units": "parents",
        "source": "area",
    },
    "area_full_charge": {
        "label": "Full area charge",
        "units": "summed |ADC-sample integral|",
        "source": "area",
    },
}


def _parse_channels(text: str) -> list[int]:
    channels = [int(part.strip()) for part in text.split(",") if part.strip()]
    if not channels:
        raise argparse.ArgumentTypeError("At least one channel is required.")
    if len(set(channels)) != len(channels):
        raise argparse.ArgumentTypeError("Channel numbers must be unique.")
    return channels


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
        raise RuntimeError(
            f"Tree '{tree_name}' is missing corrected schema branches: {missing}. "
            "Regenerate the ROOT file with export_hex_check_data.py."
        )


def _load_arrays(root_path: Path, channels: list[int]) -> tuple[np.ndarray, dict[str, np.ndarray], dict[str, np.ndarray]]:
    _require_tree(root_path, "events", ["internal_event_number"])
    _require_tree(
        root_path,
        "peak_heights",
        ["internal_event_number", "channel_number", "peak_time_ns", "peak_height"],
    )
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

    channel_filter = " || ".join(f"channel_number == {channel}" for channel in channels)
    event_arrays = ROOT.RDataFrame("events", str(root_path)).AsNumpy(["internal_event_number"])
    event_ids = np.asarray(event_arrays["internal_event_number"], dtype=np.int64)
    if len(event_ids) == 0:
        raise RuntimeError("ROOT events tree is empty.")
    if len(np.unique(event_ids)) != len(event_ids):
        raise RuntimeError("internal_event_number must be unique in the events tree.")
    event_ids.sort()

    height_raw = (
        ROOT.RDataFrame("peak_heights", str(root_path))
        .Filter(f"({channel_filter})")
        .AsNumpy(["internal_event_number", "channel_number", "peak_time_ns", "peak_height"])
    )
    heights = {
        "event": np.asarray(height_raw["internal_event_number"], dtype=np.int64),
        "channel": np.asarray(height_raw["channel_number"], dtype=np.int16),
        "time_ns": np.asarray(height_raw["peak_time_ns"], dtype=np.float64),
        "magnitude": np.maximum(0.0, -np.asarray(height_raw["peak_height"], dtype=np.float64)),
    }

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
    return event_ids, heights, areas


def _rayleigh_amplitude(times_ns: np.ndarray, weights: np.ndarray, frequency_khz: float) -> float:
    phase = 2.0 * np.pi * frequency_khz * 1.0e-6 * times_ns
    real = float(np.dot(weights, np.cos(phase)))
    imag = float(np.dot(weights, np.sin(phase)))
    total_weight = float(np.sum(weights))
    return math.hypot(real, imag) / total_weight if total_weight else 0.0


def _fit_rayleigh_period(
    times_ns: np.ndarray,
    weights: np.ndarray,
    expected_period_ns: float,
    search_half_width_khz: float,
    coarse_points: int,
) -> dict[str, object]:
    if len(times_ns) < 2 or float(np.sum(weights)) <= 0.0:
        raise ValueError("Need at least two positively weighted records for a Rayleigh fit.")
    if coarse_points < 5:
        raise ValueError("Rayleigh coarse grid needs at least five points.")

    expected_frequency_khz = 1.0e6 / expected_period_ns
    frequencies = np.linspace(
        expected_frequency_khz - search_half_width_khz,
        expected_frequency_khz + search_half_width_khz,
        coarse_points,
    )
    centered_times = np.asarray(times_ns, dtype=np.float64) - float(np.min(times_ns))
    normalized_weights = np.asarray(weights, dtype=np.float64)
    normalized_weights /= float(np.mean(normalized_weights))
    amplitudes = np.asarray(
        [_rayleigh_amplitude(centered_times, normalized_weights, frequency) for frequency in frequencies],
        dtype=np.float64,
    )
    best_index = int(np.argmax(amplitudes))
    lower_index = max(0, best_index - 1)
    upper_index = min(len(frequencies) - 1, best_index + 1)
    if lower_index == upper_index:
        raise RuntimeError("Rayleigh maximum could not be bracketed.")

    result = minimize_scalar(
        lambda frequency: -_rayleigh_amplitude(centered_times, normalized_weights, float(frequency)),
        bounds=(float(frequencies[lower_index]), float(frequencies[upper_index])),
        method="bounded",
        options={"xatol": 1.0e-10, "maxiter": 100},
    )
    if not result.success:
        raise RuntimeError(f"Rayleigh period optimization failed: {result.message}")
    peak_frequency_khz = float(result.x)
    return {
        "frequency_khz": peak_frequency_khz,
        "period_ns": 1.0e6 / peak_frequency_khz,
        "rayleigh_amplitude": float(-result.fun),
        "expected_frequency_khz": expected_frequency_khz,
        "search_half_width_khz": search_half_width_khz,
        "coarse_frequencies_khz": frequencies.tolist(),
        "coarse_amplitudes": amplitudes.tolist(),
        "n_records": int(len(times_ns)),
        "time_span_ns": float(np.max(times_ns) - np.min(times_ns)),
    }


def _fit_period_folds(
    events: np.ndarray,
    times_ns: np.ndarray,
    weights: np.ndarray,
    calibration_event_ids: np.ndarray,
    fitted_period_ns: float,
    n_folds: int,
) -> dict[str, object]:
    fold_periods: list[float] = []
    for fold_event_ids in np.array_split(calibration_event_ids, n_folds):
        if len(fold_event_ids) == 0:
            continue
        mask = np.isin(events, fold_event_ids)
        if np.count_nonzero(mask) < 2:
            continue
        fit = _fit_rayleigh_period(
            times_ns[mask],
            weights[mask],
            expected_period_ns=fitted_period_ns,
            search_half_width_khz=0.02,
            coarse_points=31,
        )
        fold_periods.append(float(fit["period_ns"]))
    return {
        "periods_ns": fold_periods,
        "std_ns": float(np.std(fold_periods, ddof=1)) if len(fold_periods) > 1 else None,
        "min_ns": min(fold_periods) if fold_periods else None,
        "max_ns": max(fold_periods) if fold_periods else None,
    }


def _find_phase_center(
    times_ns: np.ndarray,
    weights: np.ndarray,
    period_ns: float,
    bin_width_ns: float,
    local_window_ns: float,
) -> dict[str, float]:
    folded = _symmetric_mod(times_ns, period_ns)
    edges = np.arange(-0.5 * period_ns, 0.5 * period_ns + bin_width_ns, bin_width_ns)
    histogram, edges = np.histogram(folded, bins=edges, weights=weights)
    max_bin = int(np.argmax(histogram))
    seed = 0.5 * (edges[max_bin] + edges[max_bin + 1])
    distance = _symmetric_mod(folded - seed, period_ns)
    local = np.abs(distance) <= local_window_ns
    correction = float(np.average(distance[local], weights=weights[local])) if np.any(local) else 0.0
    center = float(_symmetric_mod(seed + correction, period_ns))
    return {
        "center_ns": center,
        "seed_bin_center_ns": float(seed),
        "local_window_ns": float(local_window_ns),
        "main_bin_weight": float(histogram[max_bin]),
    }


def _event_phase_jitter(
    events: np.ndarray,
    times_ns: np.ndarray,
    weights: np.ndarray,
    event_ids: np.ndarray,
    period_ns: float,
    center_ns: float,
) -> dict[str, object]:
    offsets: list[float] = []
    used_events: list[int] = []
    angular_scale = 2.0 * np.pi / period_ns
    for event_id in event_ids:
        mask = events == event_id
        if not np.any(mask) or float(np.sum(weights[mask])) <= 0.0:
            continue
        angles = angular_scale * times_ns[mask]
        value = np.sum(weights[mask] * np.exp(1j * angles))
        event_center = float(np.angle(value) / angular_scale)
        offsets.append(float(_symmetric_mod(event_center - center_ns, period_ns)))
        used_events.append(int(event_id))
    offset_array = np.asarray(offsets, dtype=np.float64)
    median = float(np.median(offset_array)) if len(offset_array) else None
    mad = float(np.median(np.abs(offset_array - median))) if len(offset_array) else None
    return {
        "event_ids": used_events,
        "offsets_ns": offsets,
        "median_ns": median,
        "mad_ns": mad,
        "std_ns": float(np.std(offset_array, ddof=1)) if len(offset_array) > 1 else None,
    }


def _event_channel_sums(
    event_ids: np.ndarray,
    record_events: np.ndarray,
    record_channels: np.ndarray,
    values: np.ndarray,
    inside: np.ndarray,
    channels: list[int],
) -> tuple[np.ndarray, np.ndarray]:
    event_index = np.searchsorted(event_ids, record_events)
    if np.any(event_index >= len(event_ids)) or np.any(event_ids[event_index] != record_events):
        raise RuntimeError("Record tree contains an internal event not present in the events tree.")
    channel_lookup = {channel: index for index, channel in enumerate(channels)}
    channel_index = np.fromiter(
        (channel_lookup[int(channel)] for channel in record_channels),
        dtype=np.int64,
        count=len(record_channels),
    )
    flat_index = event_index * len(channels) + channel_index
    shape = (len(event_ids), len(channels))
    in_values = np.bincount(
        flat_index[inside],
        weights=values[inside],
        minlength=shape[0] * shape[1],
    ).reshape(shape)
    out_values = np.bincount(
        flat_index[~inside],
        weights=values[~inside],
        minlength=shape[0] * shape[1],
    ).reshape(shape)
    return in_values, out_values


def _ratio_summary(
    in_by_event_channel: np.ndarray,
    out_by_event_channel: np.ndarray,
    channels: list[int],
    bootstrap_multiplicity: np.ndarray,
    density_scale: float,
    holdout_event_mask: np.ndarray,
) -> dict[str, dict[str, object]]:
    labels = [f"ch{channel}" for channel in channels] + ["all"]
    in_values = np.column_stack([in_by_event_channel, np.sum(in_by_event_channel, axis=1)])
    out_values = np.column_stack([out_by_event_channel, np.sum(out_by_event_channel, axis=1)])
    boot_in = bootstrap_multiplicity @ in_values
    boot_out = bootstrap_multiplicity @ out_values
    boot_ratio = np.full(boot_out.shape, np.nan, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        np.divide(boot_out, boot_in, out=boot_ratio, where=boot_in != 0)

    results: dict[str, dict[str, object]] = {}
    for column, label in enumerate(labels):
        total_in = float(np.sum(in_values[:, column]))
        total_out = float(np.sum(out_values[:, column]))
        integrated = total_out / total_in if total_in else None
        samples = boot_ratio[:, column]
        samples = samples[np.isfinite(samples)]
        holdout_in = float(np.sum(in_values[holdout_event_mask, column]))
        holdout_out = float(np.sum(out_values[holdout_event_mask, column]))
        holdout_ratio = holdout_out / holdout_in if holdout_in else None
        results[label] = {
            "in_value": total_in,
            "out_value": total_out,
            "integrated_out_over_in": integrated,
            "density_normalized_out_over_in": integrated * density_scale if integrated is not None else None,
            "bootstrap_integrated": {
                "median": float(np.percentile(samples, 50.0)),
                "low_16": float(np.percentile(samples, 16.0)),
                "high_84": float(np.percentile(samples, 84.0)),
                "std": float(np.std(samples, ddof=1)),
            },
            "bootstrap_density_normalized": {
                "median": float(np.percentile(samples, 50.0) * density_scale),
                "low_16": float(np.percentile(samples, 16.0) * density_scale),
                "high_84": float(np.percentile(samples, 84.0) * density_scale),
                "std": float(np.std(samples, ddof=1) * density_scale),
            },
            "holdout_in_value": holdout_in,
            "holdout_out_value": holdout_out,
            "holdout_integrated_out_over_in": holdout_ratio,
            "holdout_density_normalized_out_over_in": (
                holdout_ratio * density_scale if holdout_ratio is not None else None
            ),
        }
    return results


def _folded_histograms(
    phases: np.ndarray,
    values: np.ndarray,
    channels_array: np.ndarray,
    channels: list[int],
    edges: np.ndarray,
) -> dict[str, list[float]]:
    histograms: dict[str, list[float]] = {}
    for label, mask in [("all", np.ones(len(phases), dtype=bool))] + [
        (f"ch{channel}", channels_array == channel) for channel in channels
    ]:
        histogram, _ = np.histogram(phases[mask], bins=edges, weights=values[mask])
        histograms[label] = histogram.astype(float).tolist()
    return histograms


def _plot_folded_profiles(
    output_path: Path,
    bin_centers: np.ndarray,
    folded_profiles: dict[str, dict[str, list[float]]],
    results: dict[str, dict[str, dict[str, object]]],
    channels: list[int],
    in_time_window_ns: float,
    logarithmic: bool,
) -> None:
    labels = ["all"] + [f"ch{channel}" for channel in channels]
    fig, axes = plt.subplots(len(labels), 1, figsize=(11, 2.6 * len(labels)), sharex=True)
    axes = np.atleast_1d(axes)
    for axis, label in zip(axes, labels):
        height = np.asarray(folded_profiles["height_magnitude"][label], dtype=float)
        area = np.asarray(folded_profiles["area_full_charge"][label], dtype=float)
        height_norm = max(float(results["height_magnitude"][label]["in_value"]), 1.0)
        area_norm = max(float(results["area_full_charge"][label]["in_value"]), 1.0)
        height /= height_norm
        area /= area_norm
        if logarithmic:
            height[height <= 0.0] = np.nan
            area[area <= 0.0] = np.nan
        axis.plot(bin_centers, height, label="Peak-height magnitude", linewidth=1.2)
        axis.plot(bin_centers, area, label="Full area charge", linewidth=1.2)
        axis.axvspan(-in_time_window_ns, in_time_window_ns, alpha=0.12, color="#f28e2b")
        axis.axvline(0.0, color="#222222", linewidth=0.8)
        if logarithmic:
            axis.set_yscale("log")
        area_ratio = results["area_full_charge"][label]["integrated_out_over_in"]
        axis.set_title(f"{label}: full-area Qout/Qin = {area_ratio:.4g}")
        axis.set_ylabel("fraction of in-time total per bin")
        axis.grid(True, alpha=0.25)
    axes[0].legend(loc="upper right")
    axes[-1].set_xlabel("time relative to common phase modulo period (ns)")
    fig.tight_layout()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=170)
    plt.close(fig)


def _plot_summary(
    output_path: Path,
    results: dict[str, dict[str, dict[str, object]]],
    event_blocks: list[dict[str, object]],
    channels: list[int],
) -> None:
    labels = [f"ch{channel}" for channel in channels] + ["all"]
    x = np.arange(len(labels), dtype=float)
    offsets = np.linspace(-0.24, 0.24, len(METRIC_SPECS))
    fig, (ratio_axis, stability_axis) = plt.subplots(1, 2, figsize=(13, 5.2))
    for offset, (metric, spec) in zip(offsets, METRIC_SPECS.items()):
        values = np.asarray([results[metric][label]["integrated_out_over_in"] for label in labels])
        low = np.asarray([results[metric][label]["bootstrap_integrated"]["low_16"] for label in labels])
        high = np.asarray([results[metric][label]["bootstrap_integrated"]["high_84"] for label in labels])
        ratio_axis.errorbar(
            x + offset,
            values,
            yerr=np.vstack([values - low, high - values]),
            marker="o",
            linestyle="none",
            capsize=2.5,
            label=spec["label"],
        )
    ratio_axis.set_xticks(x, labels)
    ratio_axis.set_yscale("log")
    ratio_axis.set_ylabel("integrated out / in")
    ratio_axis.set_title("Common-clock ratios with event-bootstrap 68% intervals")
    ratio_axis.grid(True, which="both", alpha=0.25)
    ratio_axis.legend(fontsize="small")

    block_centers = [0.5 * (block["event_start"] + block["event_stop"]) for block in event_blocks]
    block_ratios = [block["area_full_charge_out_over_in"] for block in event_blocks]
    stability_axis.plot(block_centers, block_ratios, marker="o", linewidth=1.0)
    stability_axis.axhline(
        results["area_full_charge"]["all"]["integrated_out_over_in"],
        color="#222222",
        linewidth=1.0,
        label="Full-file ratio",
    )
    stability_axis.set_yscale("log")
    stability_axis.set_xlabel("internal event number")
    stability_axis.set_ylabel("full-area Qout/Qin")
    stability_axis.set_title("Event-block stability")
    stability_axis.grid(True, which="both", alpha=0.25)
    stability_axis.legend()
    fig.tight_layout()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=170)
    plt.close(fig)


def _write_text_summary(path: Path, summary: dict[str, object]) -> None:
    calibration = summary["calibration"]
    lines = [
        "Corrected common-clock ROOT extinction analysis",
        f"Input ROOT: {summary['input_root']}",
        f"Events: {summary['event_count']}",
        f"Channels: {summary['channels']}",
        f"Calibration events: {calibration['event_ids'][0]}..{calibration['event_ids'][-1]}",
        f"Rayleigh period: {calibration['period_fit']['period_ns']:.9f} ns",
        f"Fold-period event-group std: {calibration['period_folds']['std_ns']}",
        f"Common phase center: {calibration['phase']['center_ns']:.3f} ns",
        f"In-time gate: +/-{summary['in_time_window_ns']:.1f} ns",
        f"Integrated out width: {summary['out_time_width_ns']:.6f} ns",
        "",
        "Full-file ratios (integrated out/in; density-normalized out/in):",
    ]
    labels = ["all"] + [f"ch{channel}" for channel in summary["channels"]]
    for metric, spec in METRIC_SPECS.items():
        lines.append(f"  {spec['label']}:")
        for label in labels:
            result = summary["results"][metric][label]
            interval = result["bootstrap_integrated"]
            lines.append(
                f"    {label}: {result['integrated_out_over_in']:.9g} "
                f"[{interval['low_16']:.9g}, {interval['high_84']:.9g}], "
                f"density={result['density_normalized_out_over_in']:.9g}, "
                f"holdout={result['holdout_integrated_out_over_in']:.9g}"
            )
    lines.extend(
        [
            "",
            "Outputs:",
            f"  {summary['summary_json']}",
            f"  {summary['summary_txt']}",
            f"  {summary['folded_linear_png']}",
            f"  {summary['folded_log_png']}",
            f"  {summary['ratio_summary_png']}",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Measure common-clock peak-height and corrected parent-area extinction observables."
    )
    parser.add_argument("--input-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "python_analysis" / "exports")
    parser.add_argument("--output-prefix", default=None)
    parser.add_argument("--channels", type=_parse_channels, default=_parse_channels("1,2,3"))
    parser.add_argument("--expected-period-ns", type=float, default=1694.925)
    parser.add_argument("--rayleigh-search-half-width-khz", type=float, default=0.05)
    parser.add_argument("--rayleigh-coarse-points", type=int, default=81)
    parser.add_argument("--calibration-events", type=int, default=100)
    parser.add_argument("--calibration-folds", type=int, default=5)
    parser.add_argument("--in-time-window-ns", type=float, default=125.0)
    parser.add_argument("--phase-center-window-ns", type=float, default=125.0)
    parser.add_argument("--fold-bin-width-ns", type=float, default=4.0)
    parser.add_argument("--bootstrap-samples", type=int, default=2000)
    parser.add_argument("--bootstrap-seed", type=int, default=20260710)
    parser.add_argument("--event-block-size", type=int, default=50)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root_path = args.input_root if args.input_root.is_absolute() else REPO_ROOT / args.input_root
    output_dir = args.output_dir if args.output_dir.is_absolute() else REPO_ROOT / args.output_dir
    if not root_path.exists():
        raise SystemExit(f"Input ROOT file does not exist: {root_path}")
    if args.calibration_events < 2 or args.bootstrap_samples < 10:
        raise SystemExit("Use at least two calibration events and ten bootstrap samples.")
    if args.in_time_window_ns <= 0.0 or 2.0 * args.in_time_window_ns >= args.expected_period_ns:
        raise SystemExit("The in-time gate must be positive and narrower than one period.")

    ROOT.gROOT.SetBatch(True)
    event_ids, heights, areas = _load_arrays(root_path, args.channels)
    calibration_event_ids = event_ids[: min(args.calibration_events, len(event_ids))]
    calibration_mask = np.isin(areas["event"], calibration_event_ids)
    if np.count_nonzero(calibration_mask) < 2:
        raise RuntimeError("Calibration events contain too few valid parent areas.")

    period_fit = _fit_rayleigh_period(
        areas["time_ns"][calibration_mask],
        areas["charge"][calibration_mask],
        expected_period_ns=args.expected_period_ns,
        search_half_width_khz=args.rayleigh_search_half_width_khz,
        coarse_points=args.rayleigh_coarse_points,
    )
    period_ns = float(period_fit["period_ns"])
    period_folds = _fit_period_folds(
        areas["event"],
        areas["time_ns"],
        areas["charge"],
        calibration_event_ids,
        fitted_period_ns=period_ns,
        n_folds=args.calibration_folds,
    )
    phase = _find_phase_center(
        areas["time_ns"][calibration_mask],
        areas["charge"][calibration_mask],
        period_ns=period_ns,
        bin_width_ns=args.fold_bin_width_ns,
        local_window_ns=args.phase_center_window_ns,
    )
    center_ns = float(phase["center_ns"])
    phase_jitter = _event_phase_jitter(
        areas["event"][calibration_mask],
        areas["time_ns"][calibration_mask],
        areas["charge"][calibration_mask],
        calibration_event_ids,
        period_ns,
        center_ns,
    )

    height_phase = _symmetric_mod(heights["time_ns"] - center_ns, period_ns)
    area_phase = _symmetric_mod(areas["time_ns"] - center_ns, period_ns)
    height_inside = np.abs(height_phase) <= args.in_time_window_ns
    area_inside = np.abs(area_phase) <= args.in_time_window_ns
    in_time_width_ns = 2.0 * args.in_time_window_ns
    out_time_width_ns = period_ns - in_time_width_ns
    density_scale = in_time_width_ns / out_time_width_ns

    rng = np.random.default_rng(args.bootstrap_seed)
    bootstrap_multiplicity = rng.multinomial(
        len(event_ids),
        np.full(len(event_ids), 1.0 / len(event_ids)),
        size=args.bootstrap_samples,
    ).astype(np.int16)
    holdout_event_mask = ~np.isin(event_ids, calibration_event_ids)

    metric_inputs = {
        "height_count": (heights, np.ones(len(heights["time_ns"]), dtype=np.float64), height_inside),
        "height_magnitude": (heights, heights["magnitude"], height_inside),
        "area_parent_count": (areas, np.ones(len(areas["time_ns"]), dtype=np.float64), area_inside),
        "area_full_charge": (areas, areas["charge"], area_inside),
    }
    results: dict[str, dict[str, dict[str, object]]] = {}
    event_metric_sums: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for metric, (source, values, inside) in metric_inputs.items():
        in_sums, out_sums = _event_channel_sums(
            event_ids,
            source["event"],
            source["channel"],
            values,
            inside,
            args.channels,
        )
        event_metric_sums[metric] = (in_sums, out_sums)
        results[metric] = _ratio_summary(
            in_sums,
            out_sums,
            args.channels,
            bootstrap_multiplicity,
            density_scale,
            holdout_event_mask,
        )

    edges = np.arange(-0.5 * period_ns, 0.5 * period_ns + args.fold_bin_width_ns, args.fold_bin_width_ns)
    bin_centers = 0.5 * (edges[:-1] + edges[1:])
    folded_profiles = {
        "height_count": _folded_histograms(
            height_phase,
            np.ones(len(height_phase), dtype=np.float64),
            heights["channel"],
            args.channels,
            edges,
        ),
        "height_magnitude": _folded_histograms(
            height_phase,
            heights["magnitude"],
            heights["channel"],
            args.channels,
            edges,
        ),
        "area_parent_count": _folded_histograms(
            area_phase,
            np.ones(len(area_phase), dtype=np.float64),
            areas["channel"],
            args.channels,
            edges,
        ),
        "area_full_charge": _folded_histograms(
            area_phase,
            areas["charge"],
            areas["channel"],
            args.channels,
            edges,
        ),
    }

    area_in_by_event, area_out_by_event = event_metric_sums["area_full_charge"]
    area_in_all = np.sum(area_in_by_event, axis=1)
    area_out_all = np.sum(area_out_by_event, axis=1)
    event_blocks: list[dict[str, object]] = []
    n_blocks = max(1, math.ceil(len(event_ids) / args.event_block_size))
    for block_indices in np.array_split(np.arange(len(event_ids)), n_blocks):
        block_in = float(np.sum(area_in_all[block_indices]))
        block_out = float(np.sum(area_out_all[block_indices]))
        event_blocks.append(
            {
                "event_start": int(event_ids[block_indices[0]]),
                "event_stop": int(event_ids[block_indices[-1]]),
                "event_count": int(len(block_indices)),
                "area_full_charge_in": block_in,
                "area_full_charge_out": block_out,
                "area_full_charge_out_over_in": block_out / block_in if block_in else None,
            }
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    output_prefix = args.output_prefix or f"{root_path.stem}_corrected_extinction"
    summary_json = output_dir / f"{output_prefix}_summary.json"
    summary_txt = output_dir / f"{output_prefix}_summary.txt"
    folded_linear_png = output_dir / f"{output_prefix}_folded_linear.png"
    folded_log_png = output_dir / f"{output_prefix}_folded_log.png"
    ratio_summary_png = output_dir / f"{output_prefix}_ratios_and_stability.png"

    _plot_folded_profiles(
        folded_linear_png,
        bin_centers,
        folded_profiles,
        results,
        args.channels,
        args.in_time_window_ns,
        logarithmic=False,
    )
    _plot_folded_profiles(
        folded_log_png,
        bin_centers,
        folded_profiles,
        results,
        args.channels,
        args.in_time_window_ns,
        logarithmic=True,
    )
    _plot_summary(ratio_summary_png, results, event_blocks, args.channels)

    summary = {
        "input_root": str(root_path),
        "input_root_size_bytes": root_path.stat().st_size,
        "event_count": int(len(event_ids)),
        "channels": args.channels,
        "expected_period_ns": args.expected_period_ns,
        "in_time_window_ns": args.in_time_window_ns,
        "in_time_width_ns": in_time_width_ns,
        "out_time_width_ns": out_time_width_ns,
        "density_normalization_scale": density_scale,
        "fold_bin_width_ns": args.fold_bin_width_ns,
        "bootstrap_samples": args.bootstrap_samples,
        "bootstrap_seed": args.bootstrap_seed,
        "record_counts": {
            "peak_heights": int(len(heights["time_ns"])),
            "valid_parent_areas": int(len(areas["time_ns"])),
        },
        "calibration": {
            "event_ids": calibration_event_ids.tolist(),
            "period_fit": period_fit,
            "period_folds": period_folds,
            "phase": phase,
            "event_phase_jitter": phase_jitter,
        },
        "metric_definitions": METRIC_SPECS,
        "results": results,
        "event_blocks": event_blocks,
        "folded_profiles": {
            "bin_centers_ns": bin_centers.tolist(),
            "histograms": folded_profiles,
        },
        "summary_json": str(summary_json),
        "summary_txt": str(summary_txt),
        "folded_linear_png": str(folded_linear_png),
        "folded_log_png": str(folded_log_png),
        "ratio_summary_png": str(ratio_summary_png),
    }
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_text_summary(summary_txt, summary)
    print(summary_txt.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
