#!/usr/bin/env python3
"""Compare extinction estimates after several incomplete-area treatments."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
from pathlib import Path

import numpy as np

if __package__:
    from .analyze_phase_dependent_missingness import (
        DEFAULT_ROOT,
        EXPORT_DIR,
        STATUS_INCOMPLETE,
        STATUS_VALID,
        _compact_key,
        _find_phase_center,
        _load_arrays,
        _match_incomplete_to_orphans,
        _symmetric_mod,
    )
    from .estimate_incomplete_peak_areas import (
        CHANNELS,
        METHOD_4NS_WIDTH_AND_HEIGHT_HEURISTIC,
        METHOD_4NS_WIDTH_HEURISTIC,
        METHOD_8NS_WIDTH_AND_HEIGHT_EXTRAPOLATION,
        METHOD_8NS_WIDTH_EXTRAPOLATION,
        METHOD_FLEXIBLE_INTERPOLATION,
        METHOD_LABELS,
        METHOD_OTHER_PARAMETRIC_EXTRAPOLATION,
        _estimate_incomplete,
        _fit_flexible_model,
        _load_peak_objects,
        _validate_models,
    )
else:
    from analyze_phase_dependent_missingness import (
        DEFAULT_ROOT,
        EXPORT_DIR,
        STATUS_INCOMPLETE,
        STATUS_VALID,
        _compact_key,
        _find_phase_center,
        _load_arrays,
        _match_incomplete_to_orphans,
        _symmetric_mod,
    )
    from estimate_incomplete_peak_areas import (
        CHANNELS,
        METHOD_4NS_WIDTH_AND_HEIGHT_HEURISTIC,
        METHOD_4NS_WIDTH_HEURISTIC,
        METHOD_8NS_WIDTH_AND_HEIGHT_EXTRAPOLATION,
        METHOD_8NS_WIDTH_EXTRAPOLATION,
        METHOD_FLEXIBLE_INTERPOLATION,
        METHOD_LABELS,
        METHOD_OTHER_PARAMETRIC_EXTRAPOLATION,
        _estimate_incomplete,
        _fit_flexible_model,
        _load_peak_objects,
        _validate_models,
    )

try:
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-codex")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
except ImportError as exc:
    raise SystemExit("matplotlib is required for comparison plots.") from exc


AREA_METHODS = (
    "measured_valid_only",
    "linear_height_imputation",
    "linear_height_width_imputation",
    "flexible_height_only_imputation",
    "parametric_height_width_imputation",
    "hybrid_height_width_imputation",
)
AREA_LABELS = {
    "measured_valid_only": "valid area only",
    "linear_height_imputation": "linear height",
    "linear_height_width_imputation": "linear height x width",
    "flexible_height_only_imputation": "flexible height",
    "parametric_height_width_imputation": "parametric H+W",
    "hybrid_height_width_imputation": "hybrid H+W",
}
AREA_DESCRIPTIONS = {
    "measured_valid_only": "Measured status-0 area; status-3 area is set to zero.",
    "linear_height_imputation": (
        "Status-3 area is peak height times a per-PMT ratio-of-sums calibration."
    ),
    "linear_height_width_imputation": (
        "Status-3 area is height times width times a per-PMT ratio-of-sums calibration."
    ),
    "flexible_height_only_imputation": (
        "Status-3 area comes from the held-out-tested flexible height-only model."
    ),
    "parametric_height_width_imputation": (
        "Status-3 area comes from the transparent parametric height+width surface without "
        "short-width bias correction."
    ),
    "hybrid_height_width_imputation": (
        "Flexible interpolation is used in measured support; corrected parametric or "
        "heuristic extrapolation is used outside support."
    ),
}
PROXY_METHODS = (
    "parent_object_count",
    "parent_max_height",
    "parent_max_height_width",
)
PROXY_LABELS = {
    "parent_object_count": "parent count",
    "parent_max_height": "parent max height",
    "parent_max_height_width": "parent max height x width",
}
METHOD_CODES = (
    METHOD_FLEXIBLE_INTERPOLATION,
    METHOD_OTHER_PARAMETRIC_EXTRAPOLATION,
    METHOD_8NS_WIDTH_EXTRAPOLATION,
    METHOD_4NS_WIDTH_HEURISTIC,
    METHOD_8NS_WIDTH_AND_HEIGHT_EXTRAPOLATION,
    METHOD_4NS_WIDTH_AND_HEIGHT_HEURISTIC,
)


def _index_by_id(source_ids: np.ndarray, requested_ids: np.ndarray) -> np.ndarray:
    """Return source positions for requested unique integer IDs."""
    source = np.asarray(source_ids, dtype=np.int64)
    requested = np.asarray(requested_ids, dtype=np.int64)
    if len(np.unique(source)) != len(source):
        raise RuntimeError("Source IDs are not unique.")
    order = np.argsort(source)
    sorted_source = source[order]
    positions = np.searchsorted(sorted_source, requested)
    valid = positions < len(sorted_source)
    safe = np.minimum(positions, max(len(sorted_source) - 1, 0))
    if len(sorted_source) == 0 or not np.all(valid & (sorted_source[safe] == requested)):
        missing = requested[~(valid & (sorted_source[safe] == requested))]
        raise RuntimeError(f"Could not map {len(missing)} peak-object IDs.")
    return order[positions]


def _normalized_extinction(
    in_weight: float | np.ndarray,
    out_weight: float | np.ndarray,
    period_ns: float,
    in_time_window_ns: float,
) -> float | np.ndarray:
    scale = (2.0 * in_time_window_ns) / (period_ns - 2.0 * in_time_window_ns)
    in_weight = np.asarray(in_weight, dtype=np.float64)
    out_weight = np.asarray(out_weight, dtype=np.float64)
    ratio = np.divide(
        out_weight * scale,
        in_weight,
        out=np.full(np.broadcast(in_weight, out_weight).shape, np.nan),
        where=in_weight != 0.0,
    )
    return float(ratio) if ratio.ndim == 0 else ratio


def _aggregate_indexed(
    event_count: int,
    channel_count: int,
    event_position: np.ndarray,
    channel_position: np.ndarray,
    inside: np.ndarray,
    weights: np.ndarray,
) -> np.ndarray:
    """Aggregate record weights into event x channel x (in, out)."""
    event_position = np.asarray(event_position, dtype=np.int64)
    channel_position = np.asarray(channel_position, dtype=np.int64)
    inside = np.asarray(inside, dtype=bool)
    weights = np.asarray(weights, dtype=np.float64)
    flat = (event_position * channel_count + channel_position) * 2 + (~inside)
    return np.bincount(
        flat,
        weights=weights,
        minlength=event_count * channel_count * 2,
    ).reshape(event_count, channel_count, 2)


def _record_positions(
    event_ids: np.ndarray,
    channels: list[int],
    record_events: np.ndarray,
    record_channels: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    event_position = np.searchsorted(event_ids, record_events)
    event_safe = np.minimum(event_position, len(event_ids) - 1)
    if np.any((event_position >= len(event_ids)) | (event_ids[event_safe] != record_events)):
        raise RuntimeError("A peak record refers to an event absent from the events tree.")
    channel_values = np.asarray(channels, dtype=np.int64)
    channel_position = np.searchsorted(channel_values, record_channels)
    channel_safe = np.minimum(channel_position, len(channel_values) - 1)
    if np.any(
        (channel_position >= len(channel_values))
        | (channel_values[channel_safe] != record_channels)
    ):
        raise RuntimeError("A peak record uses an unexpected channel.")
    return event_position, channel_position


def _learn_endpoint_offsets(
    channels: np.ndarray,
    widths_ns: np.ndarray,
    end_ns: np.ndarray,
    true_time_ns: np.ndarray,
) -> dict[tuple[int, int], dict[str, float | int]]:
    """Learn modal and observed endpoint offsets for each PMT/width group."""
    channels = np.asarray(channels, dtype=np.int16)
    widths = np.asarray(widths_ns, dtype=np.int16)
    offsets = np.asarray(end_ns, dtype=np.float64) - np.asarray(
        true_time_ns, dtype=np.float64
    )
    output: dict[tuple[int, int], dict[str, float | int]] = {}
    for channel, width in np.unique(np.column_stack((channels, widths)), axis=0):
        selected = (channels == channel) & (widths == width)
        values, counts = np.unique(offsets[selected], return_counts=True)
        mode_index = int(np.argmax(counts))
        output[(int(channel), int(width))] = {
            "count": int(np.sum(counts)),
            "mode_ns": float(values[mode_index]),
            "min_ns": float(np.min(values)),
            "max_ns": float(np.max(values)),
            "mode_fraction": float(counts[mode_index] / np.sum(counts)),
        }
    return output


def _apply_endpoint_offsets(
    channels: np.ndarray,
    widths_ns: np.ndarray,
    end_ns: np.ndarray,
    rules: dict[tuple[int, int], dict[str, float | int]],
    field: str,
) -> np.ndarray:
    offsets = np.empty(len(end_ns), dtype=np.float64)
    for index, (channel, width) in enumerate(zip(channels, widths_ns)):
        rule = rules.get((int(channel), int(width)))
        if rule is None:
            same_width = [
                value for (rule_channel, rule_width), value in rules.items() if rule_width == width
            ]
            if not same_width:
                raise RuntimeError(f"No endpoint timing rule exists for width {width} ns.")
            rule = max(same_width, key=lambda value: int(value["count"]))
        offsets[index] = float(rule[field])
    return np.asarray(end_ns, dtype=np.float64) - offsets


def _phase_inside(times_ns: np.ndarray, center_ns: float, period_ns: float, gate_ns: float) -> np.ndarray:
    return np.abs(_symmetric_mod(times_ns - center_ns, period_ns)) <= gate_ns


def _ratio_interval(values: np.ndarray) -> dict[str, float]:
    values = np.asarray(values, dtype=np.float64)
    values = values[np.isfinite(values)]
    return {
        "median": float(np.median(values)),
        "p2_5": float(np.percentile(values, 2.5)),
        "p16": float(np.percentile(values, 16.0)),
        "p84": float(np.percentile(values, 84.0)),
        "p97_5": float(np.percentile(values, 97.5)),
    }


def _summarize_event_weights(
    event_weights: np.ndarray,
    bootstrap_multiplicity: np.ndarray,
    channels: list[int],
    period_ns: float,
    gate_ns: float,
) -> dict[str, object]:
    total = np.sum(event_weights, axis=0)
    boot = (bootstrap_multiplicity @ event_weights.reshape(len(event_weights), -1)).reshape(
        len(bootstrap_multiplicity), len(channels), 2
    )
    output: dict[str, object] = {}
    for channel_index, channel in enumerate(channels):
        ratios = _normalized_extinction(
            boot[:, channel_index, 0],
            boot[:, channel_index, 1],
            period_ns,
            gate_ns,
        )
        output[f"ch{channel}"] = {
            "in_weight": float(total[channel_index, 0]),
            "out_weight": float(total[channel_index, 1]),
            "density_normalized_out_over_in": float(
                _normalized_extinction(
                    total[channel_index, 0], total[channel_index, 1], period_ns, gate_ns
                )
            ),
            "event_bootstrap_95_percent": _ratio_interval(ratios),
        }
    combined_total = np.sum(total, axis=0)
    combined_boot = np.sum(boot, axis=1)
    output["combined"] = {
        "in_weight": float(combined_total[0]),
        "out_weight": float(combined_total[1]),
        "density_normalized_out_over_in": float(
            _normalized_extinction(combined_total[0], combined_total[1], period_ns, gate_ns)
        ),
        "event_bootstrap_95_percent": _ratio_interval(
            _normalized_extinction(
                combined_boot[:, 0], combined_boot[:, 1], period_ns, gate_ns
            )
        ),
    }
    return output


def _prediction_factor_parameters(
    metrics: dict[str, object], correction: float = 1.0
) -> dict[str, float]:
    """Convert prediction/truth validation into true/prediction log factors."""
    event_metrics = metrics.get("event_total_prediction_over_truth")
    if event_metrics:
        median = float(event_metrics["median"])
        lower = float(event_metrics["p16"])
        upper = float(event_metrics["p84"])
        source = "held-out event-total prediction/truth"
    else:
        median = float(metrics["median_prediction_over_truth"])
        lower = float(metrics["prediction_over_truth_p16"])
        upper = float(metrics["prediction_over_truth_p84"])
        source = "held-out record prediction/truth"
    if min(median, lower, upper, correction) <= 0.0:
        raise RuntimeError("Validation ratios and corrections must be positive.")
    return {
        "log_median_true_over_prediction": float(math.log(correction / median)),
        "log_sigma": float(0.5 * math.log(upper / lower)),
        "median_true_over_prediction": float(correction / median),
        "source_prediction_over_truth_median": median,
        "source_prediction_over_truth_p16": lower,
        "source_prediction_over_truth_p84": upper,
        "central_prediction_correction": float(correction),
        "source": source,
    }


def _draw_factor(
    parameters: dict[str, float], samples: int, rng: np.random.Generator
) -> np.ndarray:
    log_factor = rng.normal(
        parameters["log_median_true_over_prediction"],
        parameters["log_sigma"],
        size=samples,
    )
    return np.exp(np.clip(log_factor, math.log(0.25), math.log(4.0)))


def _uncertainty_parameters(validation: dict[str, object]) -> dict[str, object]:
    output: dict[str, object] = {}
    for channel in CHANNELS:
        channel_validation = validation["by_channel"][f"ch{channel}"]
        width_metrics = validation["narrow_width_stress_tests"][
            f"ch{channel}_train_width_ge_16_predict_12"
        ]["height_overlap_only"]
        low_height_metrics = validation["low_height_stress_tests"][
            f"ch{channel}_train_height_ge_30"
        ]["metrics"]
        output[f"ch{channel}"] = {
            "flexible": _prediction_factor_parameters(
                channel_validation["flexible_height_width"]
            ),
            "parametric": _prediction_factor_parameters(
                channel_validation["parametric_height_width"]
            ),
            "one_width_step": _prediction_factor_parameters(
                width_metrics,
                correction=float(width_metrics["total_predicted_over_total_truth"]),
            ),
            "low_height": _prediction_factor_parameters(low_height_metrics),
        }
    return output


def _multiple_imputation(
    valid_event_weights: np.ndarray,
    incomplete_components: np.ndarray,
    bootstrap_multiplicity: np.ndarray,
    channels: list[int],
    validation: dict[str, object],
    period_ns: float,
    gate_ns: float,
    rng: np.random.Generator,
) -> tuple[dict[str, object], dict[str, object]]:
    samples = len(bootstrap_multiplicity)
    valid_boot = (
        bootstrap_multiplicity @ valid_event_weights.reshape(len(valid_event_weights), -1)
    ).reshape(samples, len(channels), 2)
    incomplete_boot = (
        bootstrap_multiplicity
        @ incomplete_components.reshape(len(incomplete_components), -1)
    ).reshape(samples, len(channels), len(METHOD_CODES), 2)
    parameters = _uncertainty_parameters(validation)
    factors = np.empty((samples, len(channels), len(METHOD_CODES)), dtype=np.float64)
    for channel_index, channel in enumerate(channels):
        channel_parameters = parameters[f"ch{channel}"]
        flexible = _draw_factor(channel_parameters["flexible"], samples, rng)
        parametric = _draw_factor(channel_parameters["parametric"], samples, rng)
        width_step = _draw_factor(channel_parameters["one_width_step"], samples, rng)
        low_height = _draw_factor(channel_parameters["low_height"], samples, rng)
        factors[:, channel_index, METHOD_CODES.index(METHOD_FLEXIBLE_INTERPOLATION)] = flexible
        factors[:, channel_index, METHOD_CODES.index(METHOD_OTHER_PARAMETRIC_EXTRAPOLATION)] = parametric
        factors[:, channel_index, METHOD_CODES.index(METHOD_8NS_WIDTH_EXTRAPOLATION)] = width_step
        factors[:, channel_index, METHOD_CODES.index(METHOD_4NS_WIDTH_HEURISTIC)] = width_step**2
        factors[:, channel_index, METHOD_CODES.index(METHOD_8NS_WIDTH_AND_HEIGHT_EXTRAPOLATION)] = width_step * low_height
        factors[:, channel_index, METHOD_CODES.index(METHOD_4NS_WIDTH_AND_HEIGHT_HEURISTIC)] = width_step**2 * low_height

    total = valid_boot + np.sum(incomplete_boot * factors[..., None], axis=2)
    output: dict[str, object] = {}
    for channel_index, channel in enumerate(channels):
        ratios = _normalized_extinction(
            total[:, channel_index, 0], total[:, channel_index, 1], period_ns, gate_ns
        )
        output[f"ch{channel}"] = _ratio_interval(ratios)
    combined = np.sum(total, axis=1)
    output["combined"] = _ratio_interval(
        _normalized_extinction(combined[:, 0], combined[:, 1], period_ns, gate_ns)
    )
    return output, parameters


def _fit_alternative_imputations(
    data: dict[str, np.ndarray],
    selected: np.ndarray,
    final_parametric_models: dict[int, object],
    hybrid_estimate: np.ndarray,
    rng: np.random.Generator,
    seed: int,
    flexible_sample_cap: int,
) -> tuple[dict[str, np.ndarray], dict[str, object]]:
    valid_one = (
        (data["status"] == STATUS_VALID)
        & (data["n_subpeaks"] == 1)
        & np.isin(data["channel"], CHANNELS)
        & (data["height"] > 0.0)
        & (data["area"] > 0.0)
        & (data["width"] > 0)
    )
    predictions = {
        method: np.zeros(len(selected), dtype=np.float64) for method in AREA_METHODS
    }
    predictions["hybrid_height_width_imputation"] = np.asarray(
        hybrid_estimate, dtype=np.float64
    ).copy()
    calibration: dict[str, object] = {}
    selected_channel = data["channel"][selected]
    for channel in CHANNELS:
        train = valid_one & (data["channel"] == channel)
        local = selected_channel == channel
        train_height = data["height"][train]
        train_width = data["width"][train].astype(np.float64)
        train_area = data["area"][train]
        height_scale = float(np.sum(train_area) / np.sum(train_height))
        height_width_scale = float(
            np.sum(train_area) / np.sum(train_height * train_width)
        )
        height_only_model = _fit_flexible_model(
            train_height,
            train_width,
            train_area,
            False,
            rng,
            flexible_sample_cap,
            seed + 100 + channel,
        )
        height = data["height"][selected][local]
        width = data["width"][selected][local].astype(np.float64)
        predictions["linear_height_imputation"][local] = height_scale * height
        predictions["linear_height_width_imputation"][local] = (
            height_width_scale * height * width
        )
        predictions["flexible_height_only_imputation"][local] = height_only_model.predict(
            height, width
        )
        predictions["parametric_height_width_imputation"][local] = (
            final_parametric_models[channel].predict(height, width)
        )
        calibration[f"ch{channel}"] = {
            "training_records": int(np.count_nonzero(train)),
            "linear_height_area_per_adc": height_scale,
            "linear_height_width_area_per_adc_ns": height_width_scale,
        }
    return predictions, calibration


def _timing_sensitivity(
    valid_event_weights: np.ndarray,
    event_count: int,
    channel_count: int,
    incomplete_event_position: np.ndarray,
    incomplete_channel_position: np.ndarray,
    incomplete_weights: np.ndarray,
    inside_variants: dict[str, np.ndarray],
    channels: list[int],
    period_ns: float,
    gate_ns: float,
) -> dict[str, dict[str, float]]:
    ratios: dict[str, dict[str, float]] = {f"ch{ch}": {} for ch in channels}
    ratios["combined"] = {}
    for variant, inside in inside_variants.items():
        incomplete_event_weights = _aggregate_indexed(
            event_count,
            channel_count,
            incomplete_event_position,
            incomplete_channel_position,
            inside,
            incomplete_weights,
        )
        total = np.sum(valid_event_weights + incomplete_event_weights, axis=0)
        for channel_index, channel in enumerate(channels):
            ratios[f"ch{channel}"][variant] = float(
                _normalized_extinction(
                    total[channel_index, 0], total[channel_index, 1], period_ns, gate_ns
                )
            )
        combined = np.sum(total, axis=0)
        ratios["combined"][variant] = float(
            _normalized_extinction(combined[0], combined[1], period_ns, gate_ns)
        )
    output: dict[str, dict[str, float]] = {}
    for scope, values in ratios.items():
        output[scope] = {
            **values,
            "minimum": float(min(values.values())),
            "maximum": float(max(values.values())),
        }
    return output


def _write_csv(path: Path, summary: dict[str, object]) -> None:
    columns = [
        "group",
        "method",
        "scope",
        "units",
        "in_weight",
        "out_weight",
        "density_normalized_out_over_in",
        "event_bootstrap_p2_5",
        "event_bootstrap_p97_5",
        "endpoint_timing_minimum",
        "endpoint_timing_maximum",
        "multiple_imputation_p2_5",
        "multiple_imputation_median",
        "multiple_imputation_p97_5",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for group_name in ("area_completion", "direct_parent_proxy"):
            for method, method_summary in summary["methods"][group_name].items():
                for scope, values in method_summary["by_scope"].items():
                    bootstrap = values["event_bootstrap_95_percent"]
                    timing = method_summary["endpoint_timing_sensitivity"][scope]
                    mi = (
                        summary["hybrid_multiple_imputation"][scope]
                        if method == "hybrid_height_width_imputation"
                        else None
                    )
                    writer.writerow(
                        {
                            "group": group_name,
                            "method": method,
                            "scope": scope,
                            "units": method_summary["units"],
                            "in_weight": values["in_weight"],
                            "out_weight": values["out_weight"],
                            "density_normalized_out_over_in": values[
                                "density_normalized_out_over_in"
                            ],
                            "event_bootstrap_p2_5": bootstrap["p2_5"],
                            "event_bootstrap_p97_5": bootstrap["p97_5"],
                            "endpoint_timing_minimum": timing["minimum"],
                            "endpoint_timing_maximum": timing["maximum"],
                            "multiple_imputation_p2_5": mi["p2_5"] if mi else None,
                            "multiple_imputation_median": mi["median"] if mi else None,
                            "multiple_imputation_p97_5": mi["p97_5"] if mi else None,
                        }
                    )


def _plot_comparison(path: Path, summary: dict[str, object], channels: list[int]) -> None:
    fig, axes = plt.subplots(2, 1, figsize=(13, 10), constrained_layout=True)
    colors = ("#0072B2", "#D55E00", "#009E73")
    x = np.arange(len(AREA_METHODS))
    for channel, color in zip(channels, colors):
        values = []
        lower = []
        upper = []
        for method in AREA_METHODS:
            result = summary["methods"]["area_completion"][method]["by_scope"][
                f"ch{channel}"
            ]
            ratio = result["density_normalized_out_over_in"]
            interval = result["event_bootstrap_95_percent"]
            values.append(ratio)
            lower.append(ratio - interval["p2_5"])
            upper.append(interval["p97_5"] - ratio)
        axes[0].errorbar(
            x,
            values,
            yerr=[lower, upper],
            marker="o",
            capsize=3,
            linewidth=1.3,
            color=color,
            label=f"PMT {channel}",
        )
        hybrid_index = AREA_METHODS.index("hybrid_height_width_imputation")
        mi = summary["hybrid_multiple_imputation"][f"ch{channel}"]
        axes[0].errorbar(
            [hybrid_index + 0.08],
            [mi["median"]],
            yerr=[[mi["median"] - mi["p2_5"]], [mi["p97_5"] - mi["median"]]],
            marker="s",
            markersize=5,
            capsize=4,
            linestyle="none",
            color=color,
            alpha=0.8,
        )
    axes[0].set_yscale("log")
    axes[0].set_xticks(x, [AREA_LABELS[name] for name in AREA_METHODS], rotation=15)
    axes[0].set_ylabel("density-normalized out / in")
    axes[0].set_title("Area extinction under alternative missing-area treatments")
    axes[0].grid(True, axis="y", alpha=0.25)
    axes[0].legend(ncol=3)

    proxy_x = np.arange(len(PROXY_METHODS))
    for channel, color in zip(channels, colors):
        values = [
            summary["methods"]["direct_parent_proxy"][method]["by_scope"][f"ch{channel}"][
                "density_normalized_out_over_in"
            ]
            for method in PROXY_METHODS
        ]
        axes[1].plot(proxy_x, values, marker="o", color=color, label=f"PMT {channel}")
    axes[1].set_yscale("log")
    axes[1].set_xticks(proxy_x, [PROXY_LABELS[name] for name in PROXY_METHODS])
    axes[1].set_ylabel("density-normalized out / in")
    axes[1].set_title("Direct parent-object proxies; these are not measured charge")
    axes[1].grid(True, axis="y", alpha=0.25)
    axes[1].legend(ncol=3)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _plot_folded_charge(
    path: Path,
    channels: list[int],
    valid_phase: np.ndarray,
    valid_channel: np.ndarray,
    valid_area: np.ndarray,
    incomplete_phase: np.ndarray,
    incomplete_channel: np.ndarray,
    hybrid_area: np.ndarray,
    period_ns: float,
    gate_ns: float,
    bin_width_ns: float,
) -> None:
    bin_count = int(math.ceil(period_ns / bin_width_ns))
    edges = np.linspace(-0.5 * period_ns, 0.5 * period_ns, bin_count + 1)
    centers = 0.5 * (edges[:-1] + edges[1:])
    effective_width = edges[1] - edges[0]
    fig, axes = plt.subplots(1, len(channels), figsize=(5.2 * len(channels), 4.8), sharex=True)
    if len(channels) == 1:
        axes = np.asarray([axes])
    for axis, channel in zip(axes, channels):
        valid = valid_channel == channel
        incomplete = incomplete_channel == channel
        measured, _ = np.histogram(
            valid_phase[valid], bins=edges, weights=valid_area[valid]
        )
        imputed, _ = np.histogram(
            incomplete_phase[incomplete], bins=edges, weights=hybrid_area[incomplete]
        )
        axis.step(centers, measured / effective_width, where="mid", color="#0072B2", label="valid measured")
        axis.step(centers, imputed / effective_width, where="mid", color="#D55E00", label="imputed incomplete")
        axis.step(centers, (measured + imputed) / effective_width, where="mid", color="#009E73", label="completed total")
        axis.axvspan(-gate_ns, gate_ns, color="#F0E442", alpha=0.16)
        axis.set_yscale("log")
        axis.set_title(f"PMT {channel}")
        axis.set_xlabel("time relative to main peak modulo period (ns)")
        axis.set_ylabel("ADC-samples / ns")
        axis.grid(True, alpha=0.2)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 1.02))
    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.92))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _write_text_summary(path: Path, summary: dict[str, object]) -> None:
    lines = [
        "Incomplete-area extinction comparison",
        f"Input ROOT: {summary['input_root']}",
        f"Events: {summary['event_count']}",
        f"Fixed period: {summary['period_ns']:.6f} ns",
        f"Common phase center: {summary['phase_calibration']['center_ns']:.6f} ns",
        f"In-time gate: +/- {summary['in_time_window_ns']:.3f} ns",
        "",
        "Incomplete timing:",
        f"  Matched to stored orphan heights: {summary['linkage']['matched_areas']:,}",
        f"  Recovered from area endpoint rule: {summary['linkage']['endpoint_inferred_areas']:,}",
        f"  Endpoint rule exact on matched controls: {summary['endpoint_timing_validation']['modal_rule_exact_fraction']:.2%}",
        f"  Endpoint rule within 4 ns on matched controls: {summary['endpoint_timing_validation']['modal_rule_within_4ns_fraction']:.2%}",
        f"  In/out classification agreement: {summary['endpoint_timing_validation']['modal_rule_gate_agreement_fraction']:.4%}",
        "",
        "Density-normalized area extinction (out/in):",
    ]
    header = "  method".ljust(36) + "PMT 1".rjust(14) + "PMT 2".rjust(14) + "PMT 3".rjust(14) + "combined".rjust(14)
    lines.append(header)
    for method in AREA_METHODS:
        result = summary["methods"]["area_completion"][method]["by_scope"]
        values = [result[f"ch{channel}"]["density_normalized_out_over_in"] for channel in CHANNELS]
        values.append(result["combined"]["density_normalized_out_over_in"])
        lines.append(AREA_LABELS[method].join(("  ", "")).ljust(36) + "".join(f"{value:14.6e}" for value in values))
    lines.extend(["", "Hybrid validation-informed multiple imputation (event bootstrap included):"])
    for scope in ("ch1", "ch2", "ch3", "combined"):
        interval = summary["hybrid_multiple_imputation"][scope]
        lines.append(
            f"  {scope}: median {interval['median']:.6e}; 95% interval "
            f"{interval['p2_5']:.6e} to {interval['p97_5']:.6e}"
        )
    lines.extend(["", "Cross-method sensitivity envelopes:"])
    for scope in ("ch1", "ch2", "ch3", "combined"):
        all_methods = summary["cross_method_sensitivity"][scope]["all_imputations"]
        height_width = summary["cross_method_sensitivity"][scope][
            "height_width_imputations"
        ]
        lines.append(
            f"  {scope}: all imputation families {all_methods['minimum']:.6e} to "
            f"{all_methods['maximum']:.6e} (factor {all_methods['maximum_over_minimum']:.2f}); "
            f"height+width families {height_width['minimum']:.6e} to "
            f"{height_width['maximum']:.6e} (factor "
            f"{height_width['maximum_over_minimum']:.2f})"
        )
    lines.extend(["", "Direct parent-object proxy extinction (not charge):"])
    for method in PROXY_METHODS:
        result = summary["methods"]["direct_parent_proxy"][method]["by_scope"]
        values = [result[f"ch{channel}"]["density_normalized_out_over_in"] for channel in CHANNELS]
        lines.append(
            f"  {PROXY_LABELS[method]:<28}" + "".join(f" PMT {channel}: {value:.6e};" for channel, value in zip(CHANNELS, values))
        )
    lines.extend(["", "Estimated incomplete area / measured valid area:"])
    for method in AREA_METHODS[1:]:
        fractions = summary["methods"]["area_completion"][method]["estimated_incomplete_over_measured_valid_by_channel"]
        lines.append(
            f"  {AREA_LABELS[method]:<28}" + "".join(f" PMT {channel}: {fractions[f'ch{channel}']:.3f};" for channel in CHANNELS)
        )
    lines.extend(
        [
            "",
            "Interpretation limits:",
            "  The measured-valid-only result is biased because missingness is phase dependent.",
            "  Linear and model-based rows are sensitivity alternatives, not independent measurements.",
            "  The hybrid row is the central completion, but 8 ns estimates are extrapolated and 4 ns estimates remain heuristic.",
            "  The multiple-imputation interval treats validation factors as correlated by PMT and estimator class; it is a model-sensitivity interval, not a calibrated detector systematic.",
            "  The cross-method envelope is wider than the hybrid interval and is the more honest current statement of estimator-form uncertainty.",
            "  The combined row sums uncalibrated PMT ADC area and should not replace per-PMT results.",
            "  No ROOT data or measured field was modified.",
            "",
            "Outputs:",
            f"  {summary['summary_json']}",
            f"  {summary['summary_txt']}",
            f"  {summary['comparison_csv']}",
            f"  {summary['comparison_png']}",
            f"  {summary['folded_charge_png']}",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare area-weighted extinction under several missing-area estimates."
    )
    parser.add_argument("--input-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output-dir", type=Path, default=EXPORT_DIR)
    parser.add_argument("--output-prefix", default=None)
    parser.add_argument("--period-ns", type=float, default=1694.925)
    parser.add_argument("--in-time-window-ns", type=float, default=125.0)
    parser.add_argument("--phase-bin-width-ns", type=float, default=4.0)
    parser.add_argument("--folded-plot-bin-width-ns", type=float, default=8.0)
    parser.add_argument("--calibration-events", type=int, default=100)
    parser.add_argument("--bootstrap-samples", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=20260715)
    parser.add_argument("--max-per-width", type=int, default=50_000)
    parser.add_argument("--flexible-sample-cap", type=int, default=350_000)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    repo_root = Path(__file__).resolve().parents[1]
    root_path = args.input_root if args.input_root.is_absolute() else repo_root / args.input_root
    output_dir = args.output_dir if args.output_dir.is_absolute() else repo_root / args.output_dir
    if not root_path.exists():
        raise SystemExit(f"Input ROOT file does not exist: {root_path}")
    if args.period_ns <= 2.0 * args.in_time_window_ns:
        raise SystemExit("The period must exceed the full in-time gate width.")
    if min(args.bootstrap_samples, args.max_per_width, args.flexible_sample_cap) < 100:
        raise SystemExit("Sampling limits are too small.")

    channels = list(CHANNELS)
    rng = np.random.default_rng(args.seed)
    print("Loading area objects, orphan heights, and event IDs...", flush=True)
    event_ids, areas, orphans = _load_arrays(root_path, channels)
    model_data = _load_peak_objects(root_path)
    valid_mask = areas["status"] == STATUS_VALID
    incomplete_mask = areas["status"] == STATUS_INCOMPLETE
    incomplete_indices = np.flatnonzero(incomplete_mask)

    print("Linking incomplete records to stored orphan heights...", flush=True)
    matched_orphan, orphan_used, linkage = _match_incomplete_to_orphans(
        _compact_key(
            areas["event"][incomplete_mask],
            areas["event_number"][incomplete_mask],
            areas["channel"][incomplete_mask],
        ),
        areas["begin"][incomplete_mask],
        areas["end"][incomplete_mask],
        _compact_key(orphans["event"], orphans["event_number"], orphans["channel"]),
        orphans["time"],
    )
    if linkage["multiply_matched_areas"] or linkage["interval_overlap_pairs"]:
        raise RuntimeError(f"Incomplete-area linkage is ambiguous: {linkage}")
    matched_local = matched_orphan >= 0
    matched_area = incomplete_indices[matched_local]
    matched_height = matched_orphan[matched_local]
    unmatched_local = ~matched_local
    unmatched_area = incomplete_indices[unmatched_local]

    timing_rules = _learn_endpoint_offsets(
        areas["channel"][matched_area],
        areas["width"][matched_area],
        areas["end"][matched_area],
        orphans["time"][matched_height],
    )
    predicted_matched_time = _apply_endpoint_offsets(
        areas["channel"][matched_area],
        areas["width"][matched_area],
        areas["end"][matched_area],
        timing_rules,
        "mode_ns",
    )
    incomplete_time = np.empty(len(incomplete_indices), dtype=np.float64)
    incomplete_time[matched_local] = orphans["time"][matched_height]
    incomplete_time[unmatched_local] = _apply_endpoint_offsets(
        areas["channel"][unmatched_area],
        areas["width"][unmatched_area],
        areas["end"][unmatched_area],
        timing_rules,
        "mode_ns",
    )
    incomplete_time_min_offset = incomplete_time.copy()
    incomplete_time_max_offset = incomplete_time.copy()
    incomplete_time_min_offset[unmatched_local] = _apply_endpoint_offsets(
        areas["channel"][unmatched_area],
        areas["width"][unmatched_area],
        areas["end"][unmatched_area],
        timing_rules,
        "min_ns",
    )
    incomplete_time_max_offset[unmatched_local] = _apply_endpoint_offsets(
        areas["channel"][unmatched_area],
        areas["width"][unmatched_area],
        areas["end"][unmatched_area],
        timing_rules,
        "max_ns",
    )

    calibration_event_ids = event_ids[: min(args.calibration_events, len(event_ids))]
    calibration_mask = valid_mask & np.isin(areas["event"], calibration_event_ids)
    phase_calibration = _find_phase_center(
        areas["max_time"][calibration_mask],
        areas["integral"][calibration_mask],
        args.period_ns,
        args.phase_bin_width_ns,
        args.in_time_window_ns,
    )
    center_ns = phase_calibration["center_ns"]
    valid_time = areas["max_time"][valid_mask]
    valid_inside = _phase_inside(
        valid_time, center_ns, args.period_ns, args.in_time_window_ns
    )
    incomplete_inside = _phase_inside(
        incomplete_time, center_ns, args.period_ns, args.in_time_window_ns
    )
    inside_variants = {
        "modal_endpoint_rule": incomplete_inside,
        "minimum_observed_endpoint_offset": _phase_inside(
            incomplete_time_min_offset,
            center_ns,
            args.period_ns,
            args.in_time_window_ns,
        ),
        "maximum_observed_endpoint_offset": _phase_inside(
            incomplete_time_max_offset,
            center_ns,
            args.period_ns,
            args.in_time_window_ns,
        ),
    }
    matched_actual_inside = _phase_inside(
        orphans["time"][matched_height],
        center_ns,
        args.period_ns,
        args.in_time_window_ns,
    )
    matched_predicted_inside = _phase_inside(
        predicted_matched_time,
        center_ns,
        args.period_ns,
        args.in_time_window_ns,
    )
    timing_error = predicted_matched_time - orphans["time"][matched_height]

    print("Training the common validation models and alternative imputations...", flush=True)
    validation, _, final_parametric_models, final_flexible_models = _validate_models(
        model_data,
        rng,
        args.seed,
        args.max_per_width,
        args.flexible_sample_cap,
    )
    _, hybrid_data = _estimate_incomplete(
        model_data, final_parametric_models, final_flexible_models, validation
    )
    model_selected_mask = (
        (model_data["status"] == STATUS_INCOMPLETE)
        & np.isin(model_data["channel"], CHANNELS)
        & (model_data["height"] > 0.0)
        & (model_data["width"] > 0)
    )
    model_selected = np.flatnonzero(model_selected_mask)
    if len(model_selected) != len(incomplete_indices):
        raise RuntimeError(
            "The estimator and phase selections contain different incomplete-record counts."
        )
    predictions_model_order, calibration = _fit_alternative_imputations(
        model_data,
        model_selected,
        final_parametric_models,
        hybrid_data["estimate"],
        rng,
        args.seed,
        args.flexible_sample_cap,
    )
    phase_to_model = _index_by_id(
        model_data["peak_object_id"][model_selected],
        areas["id"][incomplete_indices],
    )
    predictions = {
        method: values[phase_to_model] for method, values in predictions_model_order.items()
    }
    method_code = hybrid_data["method_code"][phase_to_model]

    valid_event_position, valid_channel_position = _record_positions(
        event_ids, channels, areas["event"][valid_mask], areas["channel"][valid_mask]
    )
    incomplete_event_position, incomplete_channel_position = _record_positions(
        event_ids,
        channels,
        areas["event"][incomplete_indices],
        areas["channel"][incomplete_indices],
    )
    valid_area = areas["integral"][valid_mask] / 16.0
    valid_event_weights = _aggregate_indexed(
        len(event_ids),
        len(channels),
        valid_event_position,
        valid_channel_position,
        valid_inside,
        valid_area,
    )
    bootstrap_multiplicity = rng.multinomial(
        len(event_ids),
        np.full(len(event_ids), 1.0 / len(event_ids)),
        size=args.bootstrap_samples,
    )

    method_output: dict[str, object] = {
        "area_completion": {},
        "direct_parent_proxy": {},
    }
    measured_valid_by_channel = {
        f"ch{channel}": float(np.sum(valid_area[areas["channel"][valid_mask] == channel]))
        for channel in channels
    }
    for method in AREA_METHODS:
        incomplete_weight = predictions[method]
        incomplete_event_weights = _aggregate_indexed(
            len(event_ids),
            len(channels),
            incomplete_event_position,
            incomplete_channel_position,
            incomplete_inside,
            incomplete_weight,
        )
        event_weights = valid_event_weights + incomplete_event_weights
        estimated_by_channel = {
            f"ch{channel}": float(
                np.sum(incomplete_weight[areas["channel"][incomplete_indices] == channel])
            )
            for channel in channels
        }
        method_output["area_completion"][method] = {
            "label": AREA_LABELS[method],
            "description": AREA_DESCRIPTIONS[method],
            "units": "ADC-samples",
            "by_scope": _summarize_event_weights(
                event_weights,
                bootstrap_multiplicity,
                channels,
                args.period_ns,
                args.in_time_window_ns,
            ),
            "estimated_incomplete_area_by_channel": estimated_by_channel,
            "estimated_incomplete_over_measured_valid_by_channel": {
                key: estimated_by_channel[key] / measured_valid_by_channel[key]
                for key in measured_valid_by_channel
            },
            "endpoint_timing_sensitivity": _timing_sensitivity(
                valid_event_weights,
                len(event_ids),
                len(channels),
                incomplete_event_position,
                incomplete_channel_position,
                incomplete_weight,
                inside_variants,
                channels,
                args.period_ns,
                args.in_time_window_ns,
            ),
        }

    proxy_weights = {
        "parent_object_count": (
            np.ones(np.count_nonzero(valid_mask)),
            np.ones(len(incomplete_indices)),
            "objects",
        ),
        "parent_max_height": (
            areas["height"][valid_mask],
            areas["height"][incomplete_indices],
            "ADC",
        ),
        "parent_max_height_width": (
            areas["height"][valid_mask] * areas["width"][valid_mask],
            areas["height"][incomplete_indices] * areas["width"][incomplete_indices],
            "ADC-ns",
        ),
    }
    for method, (valid_weight, incomplete_weight, units) in proxy_weights.items():
        valid_proxy_events = _aggregate_indexed(
            len(event_ids),
            len(channels),
            valid_event_position,
            valid_channel_position,
            valid_inside,
            valid_weight,
        )
        incomplete_proxy_events = _aggregate_indexed(
            len(event_ids),
            len(channels),
            incomplete_event_position,
            incomplete_channel_position,
            incomplete_inside,
            incomplete_weight,
        )
        method_output["direct_parent_proxy"][method] = {
            "label": PROXY_LABELS[method],
            "units": units,
            "by_scope": _summarize_event_weights(
                valid_proxy_events + incomplete_proxy_events,
                bootstrap_multiplicity,
                channels,
                args.period_ns,
                args.in_time_window_ns,
            ),
            "endpoint_timing_sensitivity": _timing_sensitivity(
                valid_proxy_events,
                len(event_ids),
                len(channels),
                incomplete_event_position,
                incomplete_channel_position,
                incomplete_weight,
                inside_variants,
                channels,
                args.period_ns,
                args.in_time_window_ns,
            ),
        }

    incomplete_components = np.zeros(
        (len(event_ids), len(channels), len(METHOD_CODES), 2), dtype=np.float64
    )
    hybrid_estimate = predictions["hybrid_height_width_imputation"]
    for method_index, code in enumerate(METHOD_CODES):
        selected_code = method_code == code
        incomplete_components[:, :, method_index, :] = _aggregate_indexed(
            len(event_ids),
            len(channels),
            incomplete_event_position[selected_code],
            incomplete_channel_position[selected_code],
            incomplete_inside[selected_code],
            hybrid_estimate[selected_code],
        )
    print("Bootstrapping events and validation-informed imputation factors...", flush=True)
    multiple_imputation, uncertainty_parameters = _multiple_imputation(
        valid_event_weights,
        incomplete_components,
        bootstrap_multiplicity,
        channels,
        validation,
        args.period_ns,
        args.in_time_window_ns,
        rng,
    )
    cross_method_sensitivity: dict[str, object] = {}
    height_width_methods = (
        "linear_height_width_imputation",
        "parametric_height_width_imputation",
        "hybrid_height_width_imputation",
    )
    for scope in ("ch1", "ch2", "ch3", "combined"):
        all_values = np.asarray(
            [
                method_output["area_completion"][method]["by_scope"][scope][
                    "density_normalized_out_over_in"
                ]
                for method in AREA_METHODS[1:]
            ],
            dtype=np.float64,
        )
        height_width_values = np.asarray(
            [
                method_output["area_completion"][method]["by_scope"][scope][
                    "density_normalized_out_over_in"
                ]
                for method in height_width_methods
            ],
            dtype=np.float64,
        )
        cross_method_sensitivity[scope] = {
            "all_imputations": {
                "methods": list(AREA_METHODS[1:]),
                "minimum": float(np.min(all_values)),
                "maximum": float(np.max(all_values)),
                "maximum_over_minimum": float(np.max(all_values) / np.min(all_values)),
            },
            "height_width_imputations": {
                "methods": list(height_width_methods),
                "minimum": float(np.min(height_width_values)),
                "maximum": float(np.max(height_width_values)),
                "maximum_over_minimum": float(
                    np.max(height_width_values) / np.min(height_width_values)
                ),
            },
        }

    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = args.output_prefix or f"{root_path.stem}_imputed_area_extinction"
    summary_json = output_dir / f"{prefix}_summary.json"
    summary_txt = output_dir / f"{prefix}_summary.txt"
    comparison_csv = output_dir / f"{prefix}_comparison.csv"
    comparison_png = output_dir / f"{prefix}_comparison.png"
    folded_charge_png = output_dir / f"{prefix}_folded_charge.png"
    timing_rule_json = {
        f"ch{channel}_width{width}ns": values
        for (channel, width), values in sorted(timing_rules.items())
    }
    summary = {
        "input_root": str(root_path),
        "event_count": int(len(event_ids)),
        "channels": channels,
        "period_ns": float(args.period_ns),
        "in_time_window_ns": float(args.in_time_window_ns),
        "density_normalization_scale": float(
            (2.0 * args.in_time_window_ns)
            / (args.period_ns - 2.0 * args.in_time_window_ns)
        ),
        "phase_calibration": {
            **phase_calibration,
            "event_count": int(len(calibration_event_ids)),
            "source": "first calibration events, valid measured area weighting",
        },
        "linkage": {
            **linkage,
            "endpoint_inferred_areas": int(np.count_nonzero(unmatched_local)),
            "unused_orphan_heights": int(np.count_nonzero(~orphan_used)),
        },
        "endpoint_timing_validation": {
            "definition": (
                "For incomplete records lacking a stored height, infer peak time as area end "
                "minus the modal endpoint offset learned separately by PMT and width."
            ),
            "observed_offset_values_ns": np.unique(
                areas["end"][matched_area] - orphans["time"][matched_height]
            ).tolist(),
            "modal_rule_exact_fraction": float(np.mean(timing_error == 0.0)),
            "modal_rule_within_4ns_fraction": float(np.mean(np.abs(timing_error) <= 4.0)),
            "modal_rule_gate_agreement_fraction": float(
                np.mean(matched_actual_inside == matched_predicted_inside)
            ),
            "rules": timing_rule_json,
            "sensitivity_variants": list(inside_variants),
        },
        "estimator_training": {
            "population": "status-0 parents with exactly one linked height, fit separately per PMT",
            "target": "absolute full integral / 16 in ADC-samples",
            "linear_calibration": calibration,
            "heldout_combined": validation["combined"],
            "hybrid_method_counts": {
                METHOD_LABELS[code]: int(np.count_nonzero(method_code == code))
                for code in METHOD_CODES
            },
        },
        "methods": method_output,
        "hybrid_multiple_imputation": multiple_imputation,
        "cross_method_sensitivity": cross_method_sensitivity,
        "multiple_imputation_definition": {
            "event_resampling": f"{args.bootstrap_samples} event-level bootstrap draws",
            "factor_correlation": (
                "One validation-derived multiplicative factor per draw, PMT, and estimator "
                "class; the same factor is shared by in-time and out-of-time records."
            ),
            "four_ns_rule": "repeat the sampled one-width-step factor twice",
            "width_plus_low_height_rule": (
                "multiply independent width-step and low-height stress-test factors"
            ),
            "interpretation": (
                "model-sensitivity interval, not a calibrated detector systematic or proof "
                "that the extrapolation model is correct"
            ),
            "parameters": uncertainty_parameters,
        },
        "summary_json": str(summary_json),
        "summary_txt": str(summary_txt),
        "comparison_csv": str(comparison_csv),
        "comparison_png": str(comparison_png),
        "folded_charge_png": str(folded_charge_png),
    }
    _write_csv(comparison_csv, summary)
    _plot_comparison(comparison_png, summary, channels)
    valid_phase = _symmetric_mod(valid_time - center_ns, args.period_ns)
    incomplete_phase = _symmetric_mod(incomplete_time - center_ns, args.period_ns)
    _plot_folded_charge(
        folded_charge_png,
        channels,
        valid_phase,
        areas["channel"][valid_mask],
        valid_area,
        incomplete_phase,
        areas["channel"][incomplete_indices],
        hybrid_estimate,
        args.period_ns,
        args.in_time_window_ns,
        args.folded_plot_bin_width_ns,
    )
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_text_summary(summary_txt, summary)
    print(summary_txt.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
