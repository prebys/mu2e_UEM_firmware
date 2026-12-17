#!/usr/bin/env python3
"""Exploratory FFT analysis for corrected ROOT parent-area records."""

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
    raise SystemExit(
        "matplotlib is not available in this Python environment. "
        "Install matplotlib before running this plotting script."
    ) from exc

from root_peak_height_fft import (  # noqa: E402
    DEFAULT_ROOT,
    REPO_ROOT,
    _fft_period,
    _parse_channels,
    _selected_events,
    _symmetric_mod,
)


def _signed_u32(value: int) -> int:
    value = int(value) & 0xFFFFFFFF
    if value & 0x80000000:
        return value - 0x100000000
    return value


def _area_time(tree: ROOT.TTree, area_time_field: str) -> float:
    begin_ns = float(tree.area_time_trig_to_begin_ns)
    end_ns = float(tree.area_time_trig_to_end_ns)
    if area_time_field == "begin":
        return begin_ns
    if area_time_field == "end":
        return end_ns
    if area_time_field == "max":
        return float(tree.area_time_trig_to_max_ns)
    return 0.5 * (begin_ns + end_ns)


def _load_peak_area_times(
    root_path: Path,
    channels: Iterable[int],
    max_events: int | None,
    weight_mode: str,
    area_time_field: str,
) -> tuple[dict[str, dict[str, np.ndarray]], list[int], dict[str, int]]:
    root_file = ROOT.TFile.Open(str(root_path))
    if not root_file or root_file.IsZombie():
        raise RuntimeError(f"Could not open ROOT file: {root_path}")

    event_ids = _selected_events(root_file, max_events)
    selected = set(event_ids)
    max_selected = max(selected) if selected else None

    tree = root_file.Get("peak_areas")
    if not tree:
        raise RuntimeError("ROOT file is missing the 'peak_areas' tree.")

    corrected_schema = bool(tree.GetBranch("area_full_integral")) and bool(
        tree.GetBranch("area_is_charge_parent")
    )
    tree.SetBranchStatus("*", 0)
    branch_names = [
        "internal_event_number",
        "channel_number",
        "area_total",
        "area_time_trig_to_begin_ns",
        "area_time_trig_to_end_ns",
        "area_time_trig_to_max_ns",
    ]
    if corrected_schema:
        branch_names.extend(["area_full_integral", "area_is_charge_parent"])
    else:
        print(
            "WARNING: corrected area branches are absent; regenerate this ROOT file with "
            "export_hex_check_data.py before using area results."
        )
    for branch_name in branch_names:
        tree.SetBranchStatus(branch_name, 1)

    wanted_channels = set(channels)
    times_by_label: dict[str, list[float]] = {f"ch{ch}": [] for ch in channels}
    weights_by_label: dict[str, list[float]] = {f"ch{ch}": [] for ch in channels}
    area_weights_by_label: dict[str, list[float]] = {f"ch{ch}": [] for ch in channels}
    times_by_label["all"] = []
    weights_by_label["all"] = []
    area_weights_by_label["all"] = []

    seen_events: set[int] = set()
    entries_read = 0
    skipped_nonfinite_time = 0
    skipped_negative_width = 0
    skipped_non_charge_parent = 0

    for idx in range(int(tree.GetEntries())):
        tree.GetEntry(idx)
        entries_read += 1
        event_id = int(tree.internal_event_number)
        if selected and event_id not in selected:
            if max_selected is not None and event_id > max_selected and seen_events >= selected:
                break
            continue

        seen_events.add(event_id)
        channel = int(tree.channel_number)
        if channel not in wanted_channels:
            continue
        if corrected_schema and not bool(tree.area_is_charge_parent):
            skipped_non_charge_parent += 1
            continue

        begin_ns = float(tree.area_time_trig_to_begin_ns)
        end_ns = float(tree.area_time_trig_to_end_ns)
        area_time = _area_time(tree, area_time_field)
        if not np.isfinite(area_time):
            skipped_nonfinite_time += 1
            continue
        if area_time_field == "center" and end_ns < begin_ns:
            skipped_negative_width += 1
            continue

        signed_area = (
            int(tree.area_full_integral)
            if corrected_schema
            else _signed_u32(int(tree.area_total))
        )
        area_weight = abs(float(signed_area))
        weight = area_weight if weight_mode == "signed-area-magnitude" else 1.0

        label = f"ch{channel}"
        times_by_label[label].append(area_time)
        weights_by_label[label].append(weight)
        area_weights_by_label[label].append(area_weight)
        times_by_label["all"].append(area_time)
        weights_by_label["all"].append(weight)
        area_weights_by_label["all"].append(area_weight)

    root_file.Close()

    arrays: dict[str, dict[str, np.ndarray]] = {}
    for label, times in times_by_label.items():
        order = np.argsort(times)
        arrays[label] = {
            "times_ns": np.asarray(times, dtype=float)[order],
            "weights": np.asarray(weights_by_label[label], dtype=float)[order],
            "area_weights": np.asarray(area_weights_by_label[label], dtype=float)[order],
        }

    load_info = {
        "peak_area_entries_read": entries_read,
        "selected_event_count": len(event_ids),
        "seen_selected_event_count": len(seen_events & selected),
        "skipped_nonfinite_time": skipped_nonfinite_time,
        "skipped_negative_width": skipped_negative_width,
        "skipped_non_charge_parent": skipped_non_charge_parent,
        "corrected_parent_filter_applied": int(corrected_schema),
    }
    return arrays, event_ids, load_info


def _measure_fold_center_and_counts(
    times_ns: np.ndarray,
    weights: np.ndarray,
    area_weights: np.ndarray,
    period_ns: float,
    fold_bin_width_ns: float,
    center_window_ns: float,
    in_time_window_ns: float,
) -> dict[str, object]:
    folded = _symmetric_mod(times_ns, period_ns)
    bins = np.arange(
        -0.5 * period_ns,
        0.5 * period_ns + fold_bin_width_ns,
        fold_bin_width_ns,
    )
    counts, edges = np.histogram(folded, bins=bins, weights=weights)
    max_bin = int(np.argmax(counts))
    bin_center = 0.5 * (edges[max_bin] + edges[max_bin + 1])

    distance_from_bin_center = _symmetric_mod(folded - bin_center, period_ns)
    local_mask = np.abs(distance_from_bin_center) <= center_window_ns
    if np.any(local_mask):
        local_weights = weights[local_mask]
        if float(np.sum(local_weights)) > 0.0:
            correction = float(np.average(distance_from_bin_center[local_mask], weights=local_weights))
        else:
            correction = float(np.mean(distance_from_bin_center[local_mask]))
        center_ns = float(_symmetric_mod(np.array([bin_center + correction]), period_ns)[0])
    else:
        center_ns = float(bin_center)

    centered = _symmetric_mod(folded - center_ns, period_ns)
    in_time_mask = np.abs(centered) <= in_time_window_ns
    in_time_count = int(np.count_nonzero(in_time_mask))
    total_count = int(len(centered))
    out_of_time_count = total_count - in_time_count
    in_time_weight = float(np.sum(weights[in_time_mask]))
    total_weight = float(np.sum(weights))
    out_of_time_weight = total_weight - in_time_weight
    in_time_area_sum = float(np.sum(area_weights[in_time_mask]))
    total_area_sum = float(np.sum(area_weights))
    out_of_time_area_sum = total_area_sum - in_time_area_sum

    return {
        "fold_center_ns": center_ns,
        "fold_center_seed_bin_center_ns": float(bin_center),
        "fold_center_window_ns": float(center_window_ns),
        "in_time_window_ns": float(in_time_window_ns),
        "in_time_count": in_time_count,
        "out_of_time_count": out_of_time_count,
        "total_count": total_count,
        "in_time_fraction": float(in_time_count / total_count) if total_count else None,
        "out_of_time_fraction": float(out_of_time_count / total_count) if total_count else None,
        "count_extinction_ratio_out_over_in": (
            float(out_of_time_count / in_time_count) if in_time_count else None
        ),
        "in_time_weight": in_time_weight,
        "out_of_time_weight": out_of_time_weight,
        "total_weight": total_weight,
        "in_time_weight_fraction": float(in_time_weight / total_weight) if total_weight else None,
        "out_of_time_weight_fraction": float(out_of_time_weight / total_weight) if total_weight else None,
        "in_time_area_sum": in_time_area_sum,
        "out_of_time_area_sum": out_of_time_area_sum,
        "total_area_sum": total_area_sum,
        "in_time_area_fraction": (
            float(in_time_area_sum / total_area_sum) if total_area_sum else None
        ),
        "out_of_time_area_fraction": (
            float(out_of_time_area_sum / total_area_sum) if total_area_sum else None
        ),
        "area_extinction_ratio_out_over_in": (
            float(out_of_time_area_sum / in_time_area_sum) if in_time_area_sum else None
        ),
        "main_peak_histogram_bin_weight": float(counts[max_bin]),
    }


def _plot_results(
    results: dict[str, dict[str, object]],
    data_by_label: dict[str, dict[str, np.ndarray]],
    output_path: Path,
    fold_bin_width_ns: float,
    in_time_window_ns: float,
) -> None:
    labels = [label for label in ["all", "ch1", "ch2", "ch3", "ch4"] if label in results]
    fig, axes = plt.subplots(len(labels), 2, figsize=(12, 3.0 * len(labels)), squeeze=False)

    for row, label in enumerate(labels):
        result = results[label]
        ax_fft, ax_fold = axes[row]

        freqs = np.asarray(result["plot_freqs_khz"], dtype=float)
        amps = np.asarray(result["plot_amplitudes"], dtype=float)
        ax_fft.plot(freqs, amps, color="#1f77b4", linewidth=1.0)
        ax_fft.axvline(float(result["peak_frequency_khz"]), color="#d62728", linewidth=1.0)
        ax_fft.set_title(
            f"{label}: FFT peak {float(result['peak_frequency_khz']):.6f} kHz, "
            f"period {float(result['period_ns']):.6f} ns"
        )
        ax_fft.set_xlabel("Frequency (kHz)")
        ax_fft.set_ylabel("Amplitude")
        ax_fft.grid(True, alpha=0.25)

        times = data_by_label[label]["times_ns"]
        weights = data_by_label[label]["weights"]
        folded = _symmetric_mod(times, float(result["period_ns"]))
        centered = _symmetric_mod(folded - float(result["fold_center_ns"]), float(result["period_ns"]))
        bins = np.arange(
            -0.5 * float(result["period_ns"]),
            0.5 * float(result["period_ns"]) + fold_bin_width_ns,
            fold_bin_width_ns,
        )
        ax_fold.hist(
            centered,
            bins=bins,
            weights=weights,
            histtype="stepfilled",
            color="#2ca02c",
            alpha=0.75,
        )
        ax_fold.axvspan(-in_time_window_ns, in_time_window_ns, color="#ff7f0e", alpha=0.18)
        ax_fold.axvline(0.0, color="#111111", linewidth=0.8)
        ax_fold.set_title(
            f"{label}: centered folded area times, "
            f"in={int(result['in_time_count']):,}, out={int(result['out_of_time_count']):,}"
        )
        ax_fold.set_xlabel("centered time modulo period (ns)")
        ax_fold.set_ylabel("weighted area record count")
        ax_fold.grid(True, alpha=0.25)

    fig.tight_layout()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=160)
    plt.close(fig)


def _format_ratio(value: object) -> str:
    return "None" if value is None else f"{float(value):.6g}"


def _write_text_summary(path: Path, summary: dict[str, object]) -> None:
    lines = [
        "ROOT peak-area FFT and folded-histogram summary",
        f"Input ROOT: {summary['input_root']}",
        f"Selected events: {summary['selected_event_ids']}",
        f"Channels: {summary['channels']}",
        f"Area time field: {summary['area_time_field']}",
        f"Weight mode: {summary['weight_mode']}",
        "Area-weighted sums use abs(corrected signed full-window integral).",
        "",
        "Results:",
    ]
    for label, result in summary["results"].items():
        lines.append(
            f"  {label}: n={result['n_peak_areas']:,}, "
            f"freq={result['peak_frequency_khz']:.9f} kHz, "
            f"period={result['period_ns']:.9f} ns, "
            f"center={result['fold_center_ns']:.3f} ns, "
            f"in±{result['in_time_window_ns']:.0f}ns={result['in_time_count']:,}, "
            f"out={result['out_of_time_count']:,}, "
            f"count_out/in={_format_ratio(result['count_extinction_ratio_out_over_in'])}, "
            f"area_in={result['in_time_area_sum']:.0f}, "
            f"area_out={result['out_of_time_area_sum']:.0f}, "
            f"area_out/in={_format_ratio(result['area_extinction_ratio_out_over_in'])}, "
            f"time_span={result['time_span_ns'] / 1e6:.6f} ms"
        )
    lines.extend([
        "",
        "Load info:",
        f"  {summary['load_info']}",
        "",
        "Outputs:",
        f"  {summary['summary_json']}",
        f"  {summary['summary_txt']}",
        f"  {summary['plot_png']}",
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Take an FFT of ROOT peak-area times and plot folded modulo histograms."
    )
    parser.add_argument("--input-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "python_analysis" / "exports")
    parser.add_argument("--output-prefix", default=None)
    parser.add_argument("--max-events", type=int, default=None)
    parser.add_argument("--channels", type=_parse_channels, default=_parse_channels("1,2,3"))
    parser.add_argument("--area-time-field", choices=["center", "begin", "end", "max"], default="max")
    parser.add_argument("--weight-mode", choices=["count", "signed-area-magnitude"], default="count")
    parser.add_argument("--fft-bin-width-ns", type=float, default=64.0)
    parser.add_argument("--fold-bin-width-ns", type=float, default=8.0)
    parser.add_argument("--center-window-ns", type=float, default=125.0)
    parser.add_argument("--in-time-window-ns", type=float, default=125.0)
    parser.add_argument("--expected-period-ns", type=float, default=1694.925)
    parser.add_argument("--search-half-width-khz", type=float, default=5.0)
    parser.add_argument("--zero-pad-factor", type=int, default=4)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root_path = args.input_root
    if not root_path.is_absolute():
        root_path = REPO_ROOT / root_path
    if not root_path.exists():
        raise SystemExit(f"Input ROOT file does not exist: {root_path}")

    output_dir = args.output_dir if args.output_dir.is_absolute() else REPO_ROOT / args.output_dir
    max_events_suffix = "all_events" if args.max_events is None else f"{args.max_events}_events"
    output_prefix = args.output_prefix or f"{root_path.stem}_peak_area_fft_{max_events_suffix}"
    output_dir.mkdir(parents=True, exist_ok=True)

    data_by_label, event_ids, load_info = _load_peak_area_times(
        root_path,
        channels=args.channels,
        max_events=args.max_events,
        weight_mode=args.weight_mode,
        area_time_field=args.area_time_field,
    )

    expected_frequency_khz = 1.0e6 / args.expected_period_ns
    results: dict[str, dict[str, object]] = {}
    for label, arrays in data_by_label.items():
        if len(arrays["times_ns"]) < 2:
            continue

        period_result = _fft_period(
            arrays["times_ns"],
            arrays["weights"],
            bin_width_ns=args.fft_bin_width_ns,
            expected_frequency_khz=expected_frequency_khz,
            search_half_width_khz=args.search_half_width_khz,
            zero_pad_factor=args.zero_pad_factor,
        )
        period_result["n_peak_areas"] = period_result.pop("n_peak_heights")
        period_result.update(_measure_fold_center_and_counts(
            arrays["times_ns"],
            arrays["weights"],
            arrays["area_weights"],
            period_ns=float(period_result["period_ns"]),
            fold_bin_width_ns=args.fold_bin_width_ns,
            center_window_ns=args.center_window_ns,
            in_time_window_ns=args.in_time_window_ns,
        ))
        results[label] = period_result

    plot_path = output_dir / f"{output_prefix}_fft_and_folded_hist.png"
    summary_json = output_dir / f"{output_prefix}_summary.json"
    summary_txt = output_dir / f"{output_prefix}_summary.txt"
    _plot_results(results, data_by_label, plot_path, args.fold_bin_width_ns, args.in_time_window_ns)

    serializable_results = {}
    for label, result in results.items():
        serializable_results[label] = {
            key: value for key, value in result.items()
            if key not in {"plot_freqs_khz", "plot_amplitudes"}
        }

    summary = {
        "input_root": str(root_path),
        "selected_event_ids": event_ids,
        "channels": args.channels,
        "area_time_field": args.area_time_field,
        "weight_mode": args.weight_mode,
        "fft_bin_width_ns": args.fft_bin_width_ns,
        "fold_bin_width_ns": args.fold_bin_width_ns,
        "center_window_ns": args.center_window_ns,
        "in_time_window_ns": args.in_time_window_ns,
        "expected_period_ns": args.expected_period_ns,
        "expected_frequency_khz": expected_frequency_khz,
        "search_half_width_khz": args.search_half_width_khz,
        "zero_pad_factor": args.zero_pad_factor,
        "load_info": load_info,
        "results": serializable_results,
        "summary_json": str(summary_json),
        "summary_txt": str(summary_txt),
        "plot_png": str(plot_path),
    }
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_text_summary(summary_txt, summary)

    print(summary_txt.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
