#!/usr/bin/env python3
"""Estimate missing short-pulse areas and quantify how much the data support it."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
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
    from sklearn.ensemble import HistGradientBoostingRegressor
except ImportError as exc:
    raise SystemExit("scikit-learn is required for estimator validation.") from exc

try:
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-codex")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
except ImportError as exc:
    raise SystemExit("matplotlib is required for estimator diagnostics.") from exc


REPO_ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = REPO_ROOT / "python_analysis" / "exports"
DEFAULT_ROOT = EXPORT_DIR / "data_20260303_134443_2026_03_04_18_40_55.root"
CHANNELS = (1, 2, 3)
MIN_MEASURED_WIDTH_NS = 12
STATUS_VALID = 0
STATUS_INCOMPLETE = 3

METHOD_FLEXIBLE_INTERPOLATION = 0
METHOD_OTHER_PARAMETRIC_EXTRAPOLATION = 1
METHOD_8NS_WIDTH_EXTRAPOLATION = 2
METHOD_4NS_WIDTH_HEURISTIC = 3
METHOD_8NS_WIDTH_AND_HEIGHT_EXTRAPOLATION = 4
METHOD_4NS_WIDTH_AND_HEIGHT_HEURISTIC = 5
METHOD_LABELS = {
    METHOD_FLEXIBLE_INTERPOLATION: "flexible_interpolation",
    METHOD_OTHER_PARAMETRIC_EXTRAPOLATION: "parametric_height_or_other_extrapolation",
    METHOD_8NS_WIDTH_EXTRAPOLATION: "parametric_8ns_width_extrapolation",
    METHOD_4NS_WIDTH_HEURISTIC: "parametric_4ns_width_heuristic",
    METHOD_8NS_WIDTH_AND_HEIGHT_EXTRAPOLATION: (
        "parametric_8ns_width_and_height_extrapolation"
    ),
    METHOD_4NS_WIDTH_AND_HEIGHT_HEURISTIC: (
        "parametric_4ns_width_and_height_heuristic"
    ),
}


@dataclass(frozen=True)
class LogSurfaceModel:
    """A transparent log-area surface that can extrapolate in pulse width."""

    coefficients: np.ndarray
    aggregate_scale: float

    def predict(self, height_adc: np.ndarray, width_ns: np.ndarray) -> np.ndarray:
        log_area = _surface_design(height_adc, width_ns) @ self.coefficients
        return np.exp(np.clip(log_area, -20.0, 30.0)) * self.aggregate_scale

    def as_dict(self) -> dict[str, object]:
        return {
            "feature_order": [
                "constant",
                "log_height",
                "width_steps_from_12ns",
                "log_height_x_width_steps",
                "width_steps_squared",
                "log_height_squared",
            ],
            "coefficients": [float(value) for value in self.coefficients],
            "aggregate_scale": float(self.aggregate_scale),
        }


@dataclass(frozen=True)
class FlexibleModel:
    model: HistGradientBoostingRegressor
    aggregate_scale: float
    use_width: bool

    def predict(self, height_adc: np.ndarray, width_ns: np.ndarray) -> np.ndarray:
        features = _flexible_features(height_adc, width_ns, self.use_width)
        log_area = self.model.predict(features)
        return np.exp(np.clip(log_area, -20.0, 30.0)) * self.aggregate_scale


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


def _event_holdout_mask(internal_event: np.ndarray, seed: int = 20260712) -> np.ndarray:
    """Assign complete logical events to a deterministic 20% holdout set."""
    event = np.asarray(internal_event, dtype=np.int64)
    mixed = (event * 1_103_515_245 + seed * 12_345) & 0x7FFFFFFF
    return mixed % 5 == 0


def _surface_design(height_adc: np.ndarray, width_ns: np.ndarray) -> np.ndarray:
    height = np.maximum(np.asarray(height_adc, dtype=np.float64), 1.0)
    width = np.asarray(width_ns, dtype=np.float64)
    log_height = np.log(height)
    width_steps = (width - MIN_MEASURED_WIDTH_NS) / 4.0
    return np.column_stack(
        (
            np.ones(len(height), dtype=np.float64),
            log_height,
            width_steps,
            log_height * width_steps,
            width_steps**2,
            log_height**2,
        )
    )


def _balanced_width_sample(
    width_ns: np.ndarray,
    max_per_width: int,
    rng: np.random.Generator,
) -> np.ndarray:
    selected: list[np.ndarray] = []
    for width in np.unique(width_ns):
        indices = np.flatnonzero(width_ns == width)
        if len(indices) > max_per_width:
            indices = rng.choice(indices, size=max_per_width, replace=False)
        selected.append(indices)
    if not selected:
        return np.empty(0, dtype=np.int64)
    return np.concatenate(selected)


def _fit_log_surface(
    height_adc: np.ndarray,
    width_ns: np.ndarray,
    area_adc_samples: np.ndarray,
    rng: np.random.Generator,
    max_per_width: int,
) -> LogSurfaceModel:
    sample = _balanced_width_sample(width_ns, max_per_width, rng)
    design = _surface_design(height_adc[sample], width_ns[sample])
    target = np.log(area_adc_samples[sample])
    active = np.ones(len(sample), dtype=bool)
    coefficients = np.zeros(design.shape[1], dtype=np.float64)
    for _ in range(4):
        coefficients = np.linalg.lstsq(design[active], target[active], rcond=None)[0]
        residual = target - design @ coefficients
        center = np.median(residual[active])
        mad = np.median(np.abs(residual[active] - center))
        if mad <= 0.0:
            break
        active = np.abs(residual - center) <= 4.5 * 1.4826 * mad

    unscaled = np.exp(
        np.clip(_surface_design(height_adc, width_ns) @ coefficients, -20.0, 30.0)
    )
    aggregate_scale = float(np.sum(area_adc_samples) / np.sum(unscaled))
    return LogSurfaceModel(coefficients, aggregate_scale)


def _flexible_features(
    height_adc: np.ndarray,
    width_ns: np.ndarray,
    use_width: bool,
) -> np.ndarray:
    log_height = np.log(np.maximum(np.asarray(height_adc, dtype=np.float64), 1.0))
    if not use_width:
        return log_height[:, None]
    return np.column_stack((log_height, np.asarray(width_ns, dtype=np.float64)))


def _random_sample(size: int, cap: int, rng: np.random.Generator) -> np.ndarray:
    if size <= cap:
        return np.arange(size, dtype=np.int64)
    return rng.choice(size, size=cap, replace=False)


def _fit_flexible_model(
    height_adc: np.ndarray,
    width_ns: np.ndarray,
    area_adc_samples: np.ndarray,
    use_width: bool,
    rng: np.random.Generator,
    sample_cap: int,
    seed: int,
) -> FlexibleModel:
    sample = _random_sample(len(height_adc), sample_cap, rng)
    features = _flexible_features(height_adc[sample], width_ns[sample], use_width)
    target = np.log(area_adc_samples[sample])
    model = HistGradientBoostingRegressor(
        loss="squared_error",
        learning_rate=0.08,
        max_iter=140,
        max_leaf_nodes=31,
        min_samples_leaf=80,
        l2_regularization=0.1,
        random_state=seed,
    )
    model.fit(features, target)
    unscaled = np.exp(np.clip(model.predict(features), -20.0, 30.0))
    aggregate_scale = float(np.sum(area_adc_samples[sample]) / np.sum(unscaled))
    return FlexibleModel(model, aggregate_scale, use_width)


def _prediction_metrics(
    actual: np.ndarray,
    predicted: np.ndarray,
    groups: np.ndarray | None = None,
) -> dict[str, object]:
    actual = np.asarray(actual, dtype=np.float64)
    predicted = np.asarray(predicted, dtype=np.float64)
    mask = np.isfinite(actual) & np.isfinite(predicted) & (actual > 0.0) & (predicted > 0.0)
    actual = actual[mask]
    predicted = predicted[mask]
    ratio = predicted / actual
    log_actual = np.log(actual)
    log_predicted = np.log(predicted)
    residual_sum = float(np.sum((log_actual - log_predicted) ** 2))
    total_sum = float(np.sum((log_actual - np.mean(log_actual)) ** 2))
    output: dict[str, object] = {
        "count": int(len(actual)),
        "median_prediction_over_truth": float(np.median(ratio)),
        "prediction_over_truth_p16": float(np.percentile(ratio, 16.0)),
        "prediction_over_truth_p84": float(np.percentile(ratio, 84.0)),
        "prediction_over_truth_p05": float(np.percentile(ratio, 5.0)),
        "prediction_over_truth_p95": float(np.percentile(ratio, 95.0)),
        "median_absolute_fractional_error": float(np.median(np.abs(ratio - 1.0))),
        "fraction_within_20_percent": float(np.mean((ratio >= 0.8) & (ratio <= 1.2))),
        "fraction_within_factor_1_5": float(np.mean((ratio >= 2.0 / 3.0) & (ratio <= 1.5))),
        "fraction_within_factor_2": float(np.mean((ratio >= 0.5) & (ratio <= 2.0))),
        "log_r_squared": 1.0 - residual_sum / total_sum if total_sum else None,
        "total_predicted_over_total_truth": float(np.sum(predicted) / np.sum(actual)),
    }
    if groups is not None:
        selected_groups = np.asarray(groups)[mask]
        _, inverse = np.unique(selected_groups, return_inverse=True)
        actual_by_group = np.bincount(inverse, weights=actual)
        predicted_by_group = np.bincount(inverse, weights=predicted)
        group_ratio = predicted_by_group / actual_by_group
        output["event_total_prediction_over_truth"] = {
            "event_count": int(len(group_ratio)),
            "median": float(np.median(group_ratio)),
            "p16": float(np.percentile(group_ratio, 16.0)),
            "p84": float(np.percentile(group_ratio, 84.0)),
            "min": float(np.min(group_ratio)),
            "max": float(np.max(group_ratio)),
        }
    return output


def _method_estimate_summary(
    estimate: np.ndarray,
    method_code: np.ndarray,
) -> dict[str, object]:
    total_count = len(estimate)
    total_area = float(np.sum(estimate))
    output: dict[str, object] = {}
    for code, label in METHOD_LABELS.items():
        values = estimate[method_code == code]
        output[label] = {
            "method_code": code,
            "count": int(len(values)),
            "record_fraction": float(len(values) / total_count) if total_count else 0.0,
            "estimated_area_sum_adc_samples": float(np.sum(values)),
            "estimated_area_sum_fraction": (
                float(np.sum(values) / total_area) if total_area else 0.0
            ),
            "median_estimated_area_adc_samples": (
                float(np.median(values)) if len(values) else None
            ),
        }
    return output


def _load_peak_objects(root_path: Path) -> dict[str, np.ndarray]:
    branches = [
        "peak_object_id",
        "internal_event_number",
        "event_number",
        "channel_number",
        "area_max_peak_adc",
        "area_full_integral",
        "area_peak_width_ns",
        "status_code",
        "n_subpeaks",
    ]
    _require_tree(root_path, "peak_objects", branches)
    raw = ROOT.RDataFrame("peak_objects", str(root_path)).AsNumpy(branches)
    return {
        "peak_object_id": np.asarray(raw["peak_object_id"], dtype=np.int64),
        "internal_event": np.asarray(raw["internal_event_number"], dtype=np.int32),
        "event_number": np.asarray(raw["event_number"], dtype=np.int32),
        "channel": np.asarray(raw["channel_number"], dtype=np.int8),
        "height": np.abs(np.asarray(raw["area_max_peak_adc"], dtype=np.int16)).astype(
            np.float64
        ),
        "area": np.abs(np.asarray(raw["area_full_integral"], dtype=np.int64)).astype(
            np.float64
        )
        / 16.0,
        "width": np.asarray(raw["area_peak_width_ns"], dtype=np.int16),
        "status": np.asarray(raw["status_code"], dtype=np.int8),
        "n_subpeaks": np.asarray(raw["n_subpeaks"], dtype=np.int16),
    }


def _validate_models(
    data: dict[str, np.ndarray],
    rng: np.random.Generator,
    seed: int,
    max_per_width: int,
    flexible_sample_cap: int,
) -> tuple[
    dict[str, object],
    dict[str, np.ndarray],
    dict[int, LogSurfaceModel],
    dict[int, FlexibleModel],
]:
    valid = (
        (data["status"] == STATUS_VALID)
        & (data["n_subpeaks"] == 1)
        & np.isin(data["channel"], CHANNELS)
        & (data["height"] > 0.0)
        & (data["area"] > 0.0)
        & (data["width"] > 0)
    )
    holdout = _event_holdout_mask(data["internal_event"], seed)
    train = valid & ~holdout
    test = valid & holdout

    summary: dict[str, object] = {
        "split": {
            "rule": "deterministic 20% holdout by internal logical event",
            "training_records": int(np.count_nonzero(train)),
            "heldout_records": int(np.count_nonzero(test)),
            "training_events": int(len(np.unique(data["internal_event"][train]))),
            "heldout_events": int(len(np.unique(data["internal_event"][test]))),
        },
        "by_channel": {},
        "combined": {},
        "narrow_width_stress_tests": {},
        "low_height_stress_tests": {},
    }
    plot_actual: list[np.ndarray] = []
    plot_parametric: list[np.ndarray] = []
    plot_flexible: list[np.ndarray] = []
    plot_height_only: list[np.ndarray] = []
    plot_width: list[np.ndarray] = []
    plot_channel: list[np.ndarray] = []
    plot_event: list[np.ndarray] = []
    final_models: dict[int, LogSurfaceModel] = {}
    final_flexible_models: dict[int, FlexibleModel] = {}

    for channel in CHANNELS:
        channel_train = train & (data["channel"] == channel)
        channel_test = test & (data["channel"] == channel)
        train_height = data["height"][channel_train]
        train_width = data["width"][channel_train]
        train_area = data["area"][channel_train]
        test_height = data["height"][channel_test]
        test_width = data["width"][channel_test]
        test_area = data["area"][channel_test]
        test_event = data["internal_event"][channel_test]

        parametric = _fit_log_surface(
            train_height,
            train_width,
            train_area,
            rng,
            max_per_width,
        )
        flexible = _fit_flexible_model(
            train_height,
            train_width,
            train_area,
            True,
            rng,
            flexible_sample_cap,
            seed + channel,
        )
        height_only = _fit_flexible_model(
            train_height,
            train_width,
            train_area,
            False,
            rng,
            flexible_sample_cap,
            seed + 10 + channel,
        )

        parametric_prediction = parametric.predict(test_height, test_width)
        flexible_prediction = flexible.predict(test_height, test_width)
        height_only_prediction = height_only.predict(test_height, test_width)
        width_slices: dict[str, object] = {}
        for label, width_mask in (
            ("12ns", test_width == 12),
            ("16ns", test_width == 16),
            ("20ns", test_width == 20),
            ("24ns_plus", test_width >= 24),
        ):
            width_slices[label] = {
                "parametric_height_width": _prediction_metrics(
                    test_area[width_mask], parametric_prediction[width_mask]
                ),
                "flexible_height_width": _prediction_metrics(
                    test_area[width_mask], flexible_prediction[width_mask]
                ),
            }
        summary["by_channel"][f"ch{channel}"] = {
            "training_records": int(len(train_height)),
            "heldout_records": int(len(test_height)),
            "training_height_range_adc": [
                float(np.min(train_height)),
                float(np.max(train_height)),
            ],
            "training_width_range_ns": [
                int(np.min(train_width)),
                int(np.max(train_width)),
            ],
            "parametric_height_width": _prediction_metrics(
                test_area, parametric_prediction, test_event
            ),
            "flexible_height_width": _prediction_metrics(
                test_area, flexible_prediction, test_event
            ),
            "flexible_height_only": _prediction_metrics(
                test_area, height_only_prediction, test_event
            ),
            "parametric_model": parametric.as_dict(),
            "width_slices": width_slices,
        }

        for target_width, minimum_training_width in ((12, 16), (16, 20)):
            stress_train = channel_train & (data["width"] >= minimum_training_width)
            stress_test = channel_test & (data["width"] == target_width)
            stress_model = _fit_log_surface(
                data["height"][stress_train],
                data["width"][stress_train],
                data["area"][stress_train],
                rng,
                max_per_width,
            )
            stress_prediction = stress_model.predict(
                data["height"][stress_test], data["width"][stress_test]
            )
            train_min_height = float(np.min(data["height"][stress_train]))
            train_max_height = float(np.max(data["height"][stress_train]))
            height_overlap = stress_test & (data["height"] >= train_min_height) & (
                data["height"] <= train_max_height
            )
            key = f"ch{channel}_train_width_ge_{minimum_training_width}_predict_{target_width}"
            summary["narrow_width_stress_tests"][key] = {
                "all_heights": _prediction_metrics(
                    data["area"][stress_test],
                    stress_prediction,
                    data["internal_event"][stress_test],
                ),
                "height_overlap_only": _prediction_metrics(
                    data["area"][height_overlap],
                    stress_model.predict(
                        data["height"][height_overlap], data["width"][height_overlap]
                    ),
                    data["internal_event"][height_overlap],
                ),
            }

        low_height_train = channel_train & (data["height"] >= 30.0)
        low_height_test = channel_test & (data["height"] < 30.0)
        low_height_model = _fit_log_surface(
            data["height"][low_height_train],
            data["width"][low_height_train],
            data["area"][low_height_train],
            rng,
            max_per_width,
        )
        summary["low_height_stress_tests"][f"ch{channel}_train_height_ge_30"] = {
            "test_height_range_adc": [
                float(np.min(data["height"][low_height_test])),
                float(np.max(data["height"][low_height_test])),
            ],
            "metrics": _prediction_metrics(
                data["area"][low_height_test],
                low_height_model.predict(
                    data["height"][low_height_test], data["width"][low_height_test]
                ),
                data["internal_event"][low_height_test],
            ),
        }

        all_channel_valid = valid & (data["channel"] == channel)
        final_models[channel] = _fit_log_surface(
            data["height"][all_channel_valid],
            data["width"][all_channel_valid],
            data["area"][all_channel_valid],
            rng,
            max_per_width,
        )
        final_flexible_models[channel] = _fit_flexible_model(
            data["height"][all_channel_valid],
            data["width"][all_channel_valid],
            data["area"][all_channel_valid],
            True,
            rng,
            flexible_sample_cap,
            seed + 20 + channel,
        )
        plot_actual.append(test_area)
        plot_parametric.append(parametric_prediction)
        plot_flexible.append(flexible_prediction)
        plot_height_only.append(height_only_prediction)
        plot_width.append(test_width)
        plot_channel.append(np.full(len(test_area), channel, dtype=np.int8))
        plot_event.append(test_event)

    actual = np.concatenate(plot_actual)
    parametric_prediction = np.concatenate(plot_parametric)
    flexible_prediction = np.concatenate(plot_flexible)
    height_only_prediction = np.concatenate(plot_height_only)
    heldout_events = np.concatenate(plot_event)
    summary["combined"] = {
        "parametric_height_width": _prediction_metrics(
            actual, parametric_prediction, heldout_events
        ),
        "flexible_height_width": _prediction_metrics(
            actual, flexible_prediction, heldout_events
        ),
        "flexible_height_only": _prediction_metrics(
            actual, height_only_prediction, heldout_events
        ),
    }
    plot_data = {
        "actual": actual,
        "parametric": parametric_prediction,
        "flexible": flexible_prediction,
        "height_only": height_only_prediction,
        "width": np.concatenate(plot_width),
        "channel": np.concatenate(plot_channel),
    }
    return summary, plot_data, final_models, final_flexible_models


def _estimate_incomplete(
    data: dict[str, np.ndarray],
    final_models: dict[int, LogSurfaceModel],
    final_flexible_models: dict[int, FlexibleModel],
    validation: dict[str, object],
) -> tuple[dict[str, object], dict[str, np.ndarray]]:
    incomplete = (
        (data["status"] == STATUS_INCOMPLETE)
        & np.isin(data["channel"], CHANNELS)
        & (data["height"] > 0.0)
        & (data["width"] > 0)
    )
    selected = np.flatnonzero(incomplete)
    estimate = np.zeros(len(selected), dtype=np.float64)
    method_code = np.zeros(len(selected), dtype=np.int8)
    selected_channel = data["channel"][selected]
    selected_height = data["height"][selected]
    selected_width = data["width"][selected]

    by_channel: dict[str, object] = {}
    height_in_support = np.zeros(len(selected), dtype=bool)
    width_in_support = np.zeros(len(selected), dtype=bool)
    training_support: dict[int, tuple[float, float, int, int]] = {}
    valid_one = (
        (data["status"] == STATUS_VALID)
        & (data["n_subpeaks"] == 1)
        & np.isin(data["channel"], CHANNELS)
        & (data["height"] > 0.0)
        & (data["area"] > 0.0)
        & (data["width"] > 0)
    )
    for channel in CHANNELS:
        valid_channel = valid_one & (data["channel"] == channel)
        training_support[channel] = (
            float(np.min(data["height"][valid_channel])),
            float(np.max(data["height"][valid_channel])),
            int(np.min(data["width"][valid_channel])),
            int(np.max(data["width"][valid_channel])),
        )
        local = selected_channel == channel
        min_height, max_height, min_width, max_width = training_support[channel]
        height_in_domain = (selected_height[local] >= min_height) & (
            selected_height[local] <= max_height
        )
        width_in_domain = (selected_width[local] >= min_width) & (
            selected_width[local] <= max_width
        )
        fully_in_domain = height_in_domain & width_in_domain
        local_estimate = final_models[channel].predict(
            selected_height[local], selected_width[local]
        )
        local_method = np.full(
            np.count_nonzero(local),
            METHOD_OTHER_PARAMETRIC_EXTRAPOLATION,
            dtype=np.int8,
        )
        local_estimate[fully_in_domain] = final_flexible_models[channel].predict(
            selected_height[local][fully_in_domain],
            selected_width[local][fully_in_domain],
        )
        local_method[fully_in_domain] = METHOD_FLEXIBLE_INTERPOLATION

        stress_key = f"ch{channel}_train_width_ge_16_predict_12"
        one_step_bias = validation["narrow_width_stress_tests"][stress_key][
            "height_overlap_only"
        ]["total_predicted_over_total_truth"]
        width_8 = selected_width[local] == 8
        width_4 = selected_width[local] <= 4
        local_estimate[width_8] /= one_step_bias
        local_estimate[width_4] /= one_step_bias**2
        local_method[width_8 & height_in_domain] = METHOD_8NS_WIDTH_EXTRAPOLATION
        local_method[width_4 & height_in_domain] = METHOD_4NS_WIDTH_HEURISTIC
        local_method[width_8 & ~height_in_domain] = (
            METHOD_8NS_WIDTH_AND_HEIGHT_EXTRAPOLATION
        )
        local_method[width_4 & ~height_in_domain] = (
            METHOD_4NS_WIDTH_AND_HEIGHT_HEURISTIC
        )
        estimate[local] = local_estimate
        method_code[local] = local_method
        height_in_support[local] = height_in_domain
        width_in_support[local] = width_in_domain
        width_counts = {
            str(int(width)): int(count)
            for width, count in zip(*np.unique(selected_width[local], return_counts=True))
        }
        by_width: dict[str, object] = {}
        for label, width_mask in (
            ("4ns", selected_width[local] <= 4),
            ("8ns", selected_width[local] == 8),
            ("12ns", selected_width[local] == 12),
            ("16ns", selected_width[local] == 16),
            ("20ns_plus", selected_width[local] >= 20),
        ):
            values = estimate[local][width_mask]
            by_width[label] = {
                "count": int(len(values)),
                "median_estimated_area_adc_samples": (
                    float(np.median(values)) if len(values) else None
                ),
                "p16_estimated_area_adc_samples": (
                    float(np.percentile(values, 16.0)) if len(values) else None
                ),
                "p84_estimated_area_adc_samples": (
                    float(np.percentile(values, 84.0)) if len(values) else None
                ),
                "sum_estimated_area_adc_samples": float(np.sum(values)),
            }
        measured_valid_channel = (
            (data["status"] == STATUS_VALID) & (data["channel"] == channel)
        )
        measured_valid_channel_sum = float(np.sum(data["area"][measured_valid_channel]))
        estimated_channel_sum = float(np.sum(local_estimate))
        by_channel[f"ch{channel}"] = {
            "count": int(np.count_nonzero(local)),
            "training_height_range_adc": [min_height, max_height],
            "training_width_range_ns": [min_width, max_width],
            "height_in_training_range_fraction": float(np.mean(height_in_domain)),
            "width_in_training_range_fraction": float(np.mean(width_in_domain)),
            "height_and_width_in_training_range_fraction": float(
                np.mean(height_in_domain & width_in_domain)
            ),
            "one_step_width_extrapolation_bias_correction": float(one_step_bias),
            "method_summary": _method_estimate_summary(
                local_estimate,
                local_method,
            ),
            "width_counts": width_counts,
            "estimated_area_adc_samples": {
                "median": float(np.median(estimate[local])),
                "p16": float(np.percentile(estimate[local], 16.0)),
                "p84": float(np.percentile(estimate[local], 84.0)),
                "sum": estimated_channel_sum,
            },
            "measured_valid_area_sum_adc_samples": measured_valid_channel_sum,
            "estimated_incomplete_over_measured_valid_area_sum": (
                estimated_channel_sum / measured_valid_channel_sum
            ),
            "by_width": by_width,
            "final_parametric_model": final_models[channel].as_dict(),
        }

    measured_valid = (data["status"] == STATUS_VALID) & np.isin(data["channel"], CHANNELS)
    summary = {
        "records": int(len(selected)),
        "estimated_area_adc_samples": {
            "median": float(np.median(estimate)),
            "p16": float(np.percentile(estimate, 16.0)),
            "p84": float(np.percentile(estimate, 84.0)),
            "sum": float(np.sum(estimate)),
        },
        "measured_valid_area_sum_adc_samples": float(np.sum(data["area"][measured_valid])),
        "estimated_incomplete_over_measured_valid_area_sum": float(
            np.sum(estimate) / np.sum(data["area"][measured_valid])
        ),
        "method_summary": _method_estimate_summary(estimate, method_code),
        "by_channel": by_channel,
        "interpretation": (
            "Central values use flexible interpolation only where height and width are measured. "
            "The 8 ns parametric estimate is corrected by the held-out one-step boundary bias; "
            "records below the measured height range require an additional unvalidated "
            "height extrapolation. The 4 ns correction repeats the width factor and remains "
            "an unvalidated two-step heuristic."
        ),
    }
    plot_data = {
        "estimate": estimate,
        "height": selected_height,
        "width": selected_width,
        "channel": selected_channel,
        "method_code": method_code,
        "height_in_support": height_in_support,
        "width_in_support": width_in_support,
    }
    return summary, plot_data


def _plot_reliability(
    output_path: Path,
    validation: dict[str, object],
    data: dict[str, np.ndarray],
    rng: np.random.Generator,
    sample_size: int,
) -> None:
    actual = data["actual"]
    sample = _random_sample(len(actual), sample_size, rng)
    fig, axes = plt.subplots(2, 2, figsize=(13, 9))

    axes[0, 0].hexbin(
        actual[sample],
        data["flexible"][sample],
        gridsize=80,
        bins="log",
        xscale="log",
        yscale="log",
        mincnt=1,
        cmap="viridis",
    )
    low = min(float(np.min(actual[sample])), float(np.min(data["flexible"][sample])))
    high = max(float(np.max(actual[sample])), float(np.max(data["flexible"][sample])))
    axes[0, 0].plot([low, high], [low, high], color="#D55E00", linestyle="--")
    axes[0, 0].set_xlabel("measured area (ADC-samples)")
    axes[0, 0].set_ylabel("predicted area (ADC-samples)")
    axes[0, 0].set_title("Held-out flexible height + width model")

    widths = np.unique(data["width"])
    widths = widths[widths <= 60]
    for name, color in (("parametric", "#0072B2"), ("flexible", "#009E73")):
        medians = []
        lows = []
        highs = []
        shown_widths = []
        ratio = data[name] / actual
        for width in widths:
            mask = data["width"] == width
            if np.count_nonzero(mask) < 100:
                continue
            shown_widths.append(width)
            medians.append(np.median(ratio[mask]))
            lows.append(np.percentile(ratio[mask], 16.0))
            highs.append(np.percentile(ratio[mask], 84.0))
        shown_widths = np.asarray(shown_widths)
        medians = np.asarray(medians)
        axes[0, 1].plot(shown_widths, medians, marker="o", label=name, color=color)
        axes[0, 1].fill_between(shown_widths, lows, highs, alpha=0.15, color=color)
    axes[0, 1].axhline(1.0, color="black", linewidth=1)
    axes[0, 1].set_xlabel("measured parent width (ns)")
    axes[0, 1].set_ylabel("prediction / truth")
    axes[0, 1].set_title("Median and central 68% by width")
    axes[0, 1].legend()
    axes[0, 1].grid(True, alpha=0.25)

    model_names = ["height only", "parametric H+W", "flexible H+W"]
    combined = validation["combined"]
    errors = [
        combined["flexible_height_only"]["median_absolute_fractional_error"],
        combined["parametric_height_width"]["median_absolute_fractional_error"],
        combined["flexible_height_width"]["median_absolute_fractional_error"],
    ]
    axes[1, 0].bar(model_names, errors, color=["#999999", "#0072B2", "#009E73"])
    axes[1, 0].set_ylabel("median absolute fractional error")
    axes[1, 0].set_title("Held-out model comparison")
    axes[1, 0].tick_params(axis="x", rotation=15)
    axes[1, 0].grid(True, axis="y", alpha=0.25)

    labels: list[str] = []
    medians: list[float] = []
    lower: list[float] = []
    upper: list[float] = []
    for channel in CHANNELS:
        key = f"ch{channel}_train_width_ge_16_predict_12"
        metrics = validation["narrow_width_stress_tests"][key]["height_overlap_only"]
        labels.append(f"PMT {channel}")
        medians.append(metrics["median_prediction_over_truth"])
        lower.append(metrics["prediction_over_truth_p16"])
        upper.append(metrics["prediction_over_truth_p84"])
    positions = np.arange(len(labels))
    axes[1, 1].errorbar(
        positions,
        medians,
        yerr=[np.asarray(medians) - lower, np.asarray(upper) - medians],
        fmt="o",
        capsize=4,
        color="#CC79A7",
    )
    axes[1, 1].axhline(1.0, color="black", linewidth=1)
    axes[1, 1].set_xticks(positions, labels)
    axes[1, 1].set_ylabel("prediction / truth")
    axes[1, 1].set_title("One-step extrapolation test: train >=16 ns, predict 12 ns")
    axes[1, 1].grid(True, axis="y", alpha=0.25)

    fig.tight_layout()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=170)
    plt.close(fig)


def _plot_incomplete_population(
    output_path: Path,
    validation_data: dict[str, np.ndarray],
    incomplete_data: dict[str, np.ndarray],
) -> None:
    fig, axes = plt.subplots(2, 2, figsize=(13, 9))
    width_bins = np.arange(2, 66, 4)
    axes[0, 0].hist(
        validation_data["width"],
        bins=width_bins,
        histtype="step",
        linewidth=1.5,
        label="measured held-out",
    )
    axes[0, 0].hist(
        incomplete_data["width"],
        bins=width_bins,
        histtype="step",
        linewidth=1.5,
        label="incomplete",
    )
    axes[0, 0].axvline(MIN_MEASURED_WIDTH_NS, color="#D55E00", linestyle="--")
    axes[0, 0].set_yscale("log")
    axes[0, 0].set_xlabel("recorded width (ns)")
    axes[0, 0].set_ylabel("records")
    axes[0, 0].set_title("Most incomplete records are outside width support")
    axes[0, 0].legend()

    height_bins = np.linspace(0, 120, 121)
    for channel, color in zip(CHANNELS, ("#0072B2", "#D55E00", "#009E73")):
        mask = incomplete_data["channel"] == channel
        axes[0, 1].hist(
            incomplete_data["height"][mask],
            bins=height_bins,
            histtype="step",
            density=True,
            linewidth=1.3,
            color=color,
            label=f"PMT {channel}",
        )
    axes[0, 1].set_yscale("log")
    axes[0, 1].set_xlabel("peak marker magnitude (ADC)")
    axes[0, 1].set_ylabel("density")
    axes[0, 1].set_title("Incomplete-record height markers")
    axes[0, 1].legend()

    for width, color in zip((4, 8, 12, 16), ("#CC79A7", "#E69F00", "#0072B2", "#009E73")):
        mask = incomplete_data["width"] == width
        if np.any(mask):
            axes[1, 0].hist(
                incomplete_data["estimate"][mask],
                bins=np.logspace(0, 4.5, 80),
                histtype="step",
                linewidth=1.3,
                color=color,
                label=f"{width} ns",
            )
    axes[1, 0].set_xscale("log")
    axes[1, 0].set_yscale("log")
    axes[1, 0].set_xlabel("estimated area magnitude (ADC-samples)")
    axes[1, 0].set_ylabel("records")
    axes[1, 0].set_title("Hybrid estimates by recorded width")
    axes[1, 0].legend()

    shown_methods = (
        METHOD_FLEXIBLE_INTERPOLATION,
        METHOD_OTHER_PARAMETRIC_EXTRAPOLATION,
        METHOD_8NS_WIDTH_EXTRAPOLATION,
        METHOD_8NS_WIDTH_AND_HEIGHT_EXTRAPOLATION,
        METHOD_4NS_WIDTH_HEURISTIC,
        METHOD_4NS_WIDTH_AND_HEIGHT_HEURISTIC,
    )
    categories = [
        "in domain",
        "height/other\nextrapolation",
        "8 ns",
        "8 ns + height\nextrapolation",
        "4 ns",
        "4 ns + height\nheuristic",
    ]
    bottoms = np.zeros(len(categories), dtype=np.float64)
    for channel, color in zip(CHANNELS, ("#0072B2", "#D55E00", "#009E73")):
        channel_mask = incomplete_data["channel"] == channel
        values = np.asarray(
            [
                np.count_nonzero(
                    channel_mask & (incomplete_data["method_code"] == method)
                )
                for method in shown_methods
            ],
            dtype=np.float64,
        )
        axes[1, 1].bar(categories, values, bottom=bottoms, color=color, label=f"PMT {channel}")
        bottoms += values
    axes[1, 1].set_yscale("log")
    axes[1, 1].set_ylabel("incomplete records")
    axes[1, 1].set_title("Interpolation and extrapolation classes")
    axes[1, 1].legend()
    axes[1, 1].grid(True, axis="y", alpha=0.25)

    fig.tight_layout()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=170)
    plt.close(fig)


def _write_text_summary(path: Path, summary: dict[str, object]) -> None:
    combined = summary["validation"]["combined"]
    parametric = combined["parametric_height_width"]
    flexible = combined["flexible_height_width"]
    height_only = combined["flexible_height_only"]
    estimate = summary["incomplete_estimates"]
    event_totals = flexible["event_total_prediction_over_truth"]
    lines = [
        "Incomplete peak-area estimator validation",
        f"Input ROOT: {summary['input_root']}",
        "",
        "Held-out measured one-height parents:",
        f"  Records: {summary['validation']['split']['heldout_records']}",
        f"  Height-only median absolute fractional error: "
        f"{height_only['median_absolute_fractional_error']:.2%}",
        f"  Parametric height+width median absolute fractional error: "
        f"{parametric['median_absolute_fractional_error']:.2%}",
        f"  Flexible height+width median absolute fractional error: "
        f"{flexible['median_absolute_fractional_error']:.2%}",
        f"  Flexible model central prediction/truth range: "
        f"{flexible['prediction_over_truth_p16']:.3f} to "
        f"{flexible['prediction_over_truth_p84']:.3f}",
        f"  Flexible held-out event-total central range: "
        f"{event_totals['p16']:.3f} to {event_totals['p84']:.3f}",
        "",
        "Narrow-width support:",
        "  Measured valid one-height parents have minimum width 12 ns.",
    ]
    for channel in CHANNELS:
        stress = summary["validation"]["narrow_width_stress_tests"][
            f"ch{channel}_train_width_ge_16_predict_12"
        ]["height_overlap_only"]
        lines.append(
            f"  PMT {channel}, train >=16 ns and predict 12 ns: median ratio "
            f"{stress['median_prediction_over_truth']:.3f}, central 68% "
            f"{stress['prediction_over_truth_p16']:.3f} to "
            f"{stress['prediction_over_truth_p84']:.3f}"
        )
        low_height = summary["validation"]["low_height_stress_tests"][
            f"ch{channel}_train_height_ge_30"
        ]["metrics"]
        lines.append(
            f"  PMT {channel}, train height >=30 ADC and predict lower measured heights: "
            f"median ratio {low_height['median_prediction_over_truth']:.3f}, central 68% "
            f"{low_height['prediction_over_truth_p16']:.3f} to "
            f"{low_height['prediction_over_truth_p84']:.3f}"
        )
    lines.extend(
        [
            "",
            "Incomplete population:",
            f"  Records estimated: {estimate['records']}",
            f"  Median estimated area: "
            f"{estimate['estimated_area_adc_samples']['median']:.3f} ADC-samples",
            f"  Sum estimated / sum measured valid area: "
            f"{estimate['estimated_incomplete_over_measured_valid_area_sum']:.6f}",
        ]
    )
    for channel in CHANNELS:
        channel_summary = estimate["by_channel"][f"ch{channel}"]
        lines.append(
            f"  PMT {channel} width in measured domain: "
            f"{channel_summary['width_in_training_range_fraction']:.2%}; "
            f"height and width both in domain: "
            f"{channel_summary['height_and_width_in_training_range_fraction']:.2%}; "
            f"estimated incomplete / measured valid area: "
            f"{channel_summary['estimated_incomplete_over_measured_valid_area_sum']:.3f}"
        )
    lines.extend(["", "Estimator classes:"])
    for label, method in estimate["method_summary"].items():
        lines.append(
            f"  {label}: {method['count']} records "
            f"({method['record_fraction']:.2%}), "
            f"{method['estimated_area_sum_fraction']:.2%} of estimated area"
        )
    lines.extend(
        [
            "",
            "Interpretation:",
            "  Flexible interpolation is used only when both height and width are in measured support.",
            "  The 8 ns parametric estimates receive an empirical one-step width-bias correction.",
            "  Short records below the measured height range require width and height extrapolation.",
            "  The 4 ns correction is a repeated two-step heuristic and has no measured validation target.",
            "  Tight held-out event-total agreement does not include the short-record distribution shift.",
            "  Do not store these values as measured area or use them as a primary charge result without raw-waveform or simulation calibration.",
            "",
            "Outputs:",
            f"  {summary['summary_json']}",
            f"  {summary['summary_txt']}",
            f"  {summary['reliability_png']}",
            f"  {summary['incomplete_population_png']}",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Estimate incomplete peak areas and validate the estimate on measured controls."
    )
    parser.add_argument("--input-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output-dir", type=Path, default=EXPORT_DIR)
    parser.add_argument("--output-prefix", default=None)
    parser.add_argument("--seed", type=int, default=20260712)
    parser.add_argument("--max-per-width", type=int, default=50_000)
    parser.add_argument("--flexible-sample-cap", type=int, default=350_000)
    parser.add_argument("--plot-sample-size", type=int, default=300_000)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root_path = args.input_root if args.input_root.is_absolute() else REPO_ROOT / args.input_root
    output_dir = args.output_dir if args.output_dir.is_absolute() else REPO_ROOT / args.output_dir
    if not root_path.exists():
        raise SystemExit(f"Input ROOT file does not exist: {root_path}")
    if min(args.max_per_width, args.flexible_sample_cap, args.plot_sample_size) < 1_000:
        raise SystemExit("Sampling limits must each be at least 1000 records.")

    ROOT.gROOT.SetBatch(True)
    rng = np.random.default_rng(args.seed)
    print("Loading peak objects...", flush=True)
    data = _load_peak_objects(root_path)
    print("Training and validating estimators on measured one-height parents...", flush=True)
    validation, validation_plot_data, final_models, final_flexible_models = _validate_models(
        data,
        rng,
        args.seed,
        args.max_per_width,
        args.flexible_sample_cap,
    )
    print("Applying the hybrid estimator to incomplete area records...", flush=True)
    incomplete_estimates, incomplete_plot_data = _estimate_incomplete(
        data,
        final_models,
        final_flexible_models,
        validation,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = args.output_prefix or f"{root_path.stem}_incomplete_area_estimator"
    summary_json = output_dir / f"{prefix}_summary.json"
    summary_txt = output_dir / f"{prefix}_summary.txt"
    reliability_png = output_dir / f"{prefix}_reliability.png"
    incomplete_population_png = output_dir / f"{prefix}_incomplete_population.png"
    _plot_reliability(
        reliability_png,
        validation,
        validation_plot_data,
        rng,
        args.plot_sample_size,
    )
    _plot_incomplete_population(
        incomplete_population_png,
        validation_plot_data,
        incomplete_plot_data,
    )

    summary = {
        "input_root": str(root_path),
        "seed": args.seed,
        "estimator_definition": {
            "training_population": "status 0 valid parents with exactly one linked height",
            "target": "absolute full integral divided by 16, in ADC-samples",
            "features": "absolute area peak marker and recorded begin-to-end width, fit separately per PMT",
            "parametric_use": "height or width extrapolation",
            "flexible_use": "central estimate where both features are in measured support",
            "8ns_bias_correction": (
                "divide by held-out total bias from training at widths >=16 ns and predicting 12 ns"
            ),
            "4ns_bias_correction": (
                "repeat the one-step correction twice; heuristic without measured 4-8 ns truth"
            ),
            "raw_fields_preserved": True,
        },
        "validation": validation,
        "incomplete_estimates": incomplete_estimates,
        "summary_json": str(summary_json),
        "summary_txt": str(summary_txt),
        "reliability_png": str(reliability_png),
        "incomplete_population_png": str(incomplete_population_png),
    }
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_text_summary(summary_txt, summary)
    print(summary_txt.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
