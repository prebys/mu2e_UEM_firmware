#!/usr/bin/env python3
"""Compare threshold-truncated pulse shapes against measured peak-area records.

The ROOT file contains peak height, area, and firmware begin/end times, but no
waveform samples.  This script therefore tests a limited question: if the
reported width is treated as the interval between threshold crossings, which
candidate pulse family best predicts the measured integral from height and
width?  It does not claim to reconstruct a unique analog waveform.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
from typing import Iterable, Protocol

import numpy as np

try:
    import ROOT
except ImportError as exc:
    raise SystemExit(
        "PyROOT is not available in this Python environment. "
        "Run this script from a ROOT-enabled shell."
    ) from exc

try:
    from scipy.optimize import least_squares
    from scipy.special import gamma, gammainc, lambertw
except ImportError as exc:
    raise SystemExit("scipy is required for pulse-shape fitting.") from exc

try:
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-codex")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
except ImportError as exc:
    raise SystemExit("matplotlib is required for pulse-shape plots.") from exc


REPO_ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = REPO_ROOT / "python_analysis" / "exports"
DEFAULT_ROOT = EXPORT_DIR / "data_20260303_134443_2026_03_04_18_40_55.root"
CHANNELS = (1, 2, 3)
DEFAULT_SEED = 20260712
DEFAULT_FOLDS = 5
DEFAULT_FIXED_FOLD = 0
MIN_MEASURED_WIDTH_NS = 12.0
PACKED_ADC_SCALE = 16.0

PULSE_FAMILIES = (
    "box",
    "triangle",
    "gaussian",
    "laplace",
    "lorentzian",
    "sech2",
    "cr_rc",
    "generalized_gaussian",
)
EMPIRICAL_MODEL = "empirical_log_surface"
MODEL_ORDER = (*PULSE_FAMILIES, EMPIRICAL_MODEL)
MODEL_LABELS = {
    "box": "Box",
    "triangle": "Triangle",
    "gaussian": "Gaussian",
    "laplace": "Two-sided exponential",
    "lorentzian": "Lorentzian",
    "sech2": "sech^2",
    "cr_rc": "CR-RC",
    "generalized_gaussian": "Generalized Gaussian",
    EMPIRICAL_MODEL: "Empirical log surface",
}
MODEL_COLORS = {
    "box": "#777777",
    "triangle": "#E69F00",
    "gaussian": "#0072B2",
    "laplace": "#D55E00",
    "lorentzian": "#CC79A7",
    "sech2": "#009E73",
    "cr_rc": "#56B4E9",
    "generalized_gaussian": "#6B4C2A",
    EMPIRICAL_MODEL: "#8A2BE2",
}


class AreaModel(Protocol):
    def predict(self, height_adc: np.ndarray, width_ns: np.ndarray) -> np.ndarray:
        ...

    def as_dict(self) -> dict[str, object]:
        ...


@dataclass(frozen=True)
class PulseAreaModel:
    family: str
    threshold_adc: float
    log_scale: float
    width_offset_ns: float
    power: float = 2.0

    @property
    def scale(self) -> float:
        return float(np.exp(self.log_scale))

    def predict(self, height_adc: np.ndarray, width_ns: np.ndarray) -> np.ndarray:
        height = np.asarray(height_adc, dtype=np.float64)
        width = np.asarray(width_ns, dtype=np.float64)
        if np.any(height <= self.threshold_adc):
            raise ValueError("Pulse models require height strictly above threshold.")
        effective_width = width + self.width_offset_ns
        if np.any(effective_width <= 0.0):
            raise ValueError("Pulse model produced a non-positive effective width.")
        factor = threshold_interval_mean(
            self.family,
            height / self.threshold_adc,
            self.power,
        )
        return self.scale * height * effective_width * factor

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": "threshold_truncated_pulse",
            "family": self.family,
            "threshold_adc": float(self.threshold_adc),
            "scale": self.scale,
            "width_offset_ns": float(self.width_offset_ns),
            "power": float(self.power),
        }


@dataclass(frozen=True)
class EmpiricalLogSurfaceModel:
    coefficients: np.ndarray
    aggregate_scale: float

    def predict(self, height_adc: np.ndarray, width_ns: np.ndarray) -> np.ndarray:
        log_area = _surface_design(height_adc, width_ns) @ self.coefficients
        return np.exp(np.clip(log_area, -20.0, 30.0)) * self.aggregate_scale

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": EMPIRICAL_MODEL,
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


def event_fold(
    internal_event: np.ndarray,
    n_folds: int = DEFAULT_FOLDS,
    seed: int = DEFAULT_SEED,
) -> np.ndarray:
    """Assign complete logical events to deterministic folds."""
    if n_folds < 2:
        raise ValueError("n_folds must be at least two.")
    event = np.asarray(internal_event, dtype=np.int64)
    mixed = (event * 1_103_515_245 + seed * 12_345) & 0x7FFFFFFF
    return mixed % n_folds


def _generalized_gaussian_interval_mean(ratio: np.ndarray, power: float) -> np.ndarray:
    log_ratio = np.log(ratio)
    exponent = 1.0 / power
    lower_gamma = gamma(exponent) * gammainc(exponent, log_ratio)
    result = lower_gamma / (power * np.power(log_ratio, exponent))
    return np.where(log_ratio < 1.0e-9, 1.0, result)


def threshold_interval_mean(
    family: str,
    height_over_threshold: np.ndarray,
    power: float = 2.0,
) -> np.ndarray:
    """Mean normalized pulse amplitude between the two threshold crossings."""
    ratio = np.asarray(height_over_threshold, dtype=np.float64)
    if np.any(ratio <= 1.0):
        raise ValueError("height_over_threshold must be greater than one.")
    q = 1.0 / ratio

    if family == "box":
        return np.ones_like(ratio)
    if family == "triangle":
        return 0.5 * (1.0 + q)
    if family == "gaussian":
        return _generalized_gaussian_interval_mean(ratio, 2.0)
    if family == "laplace":
        return _generalized_gaussian_interval_mean(ratio, 1.0)
    if family == "generalized_gaussian":
        return _generalized_gaussian_interval_mean(ratio, power)
    if family == "lorentzian":
        crossing = np.sqrt(ratio - 1.0)
        return np.arctan(crossing) / crossing
    if family == "sech2":
        crossing = np.arccosh(np.sqrt(ratio))
        return np.tanh(crossing) / crossing
    if family == "cr_rc":
        argument = -q / np.e
        rising = -lambertw(argument, 0).real
        falling = -lambertw(argument, -1).real
        integral = np.e * (
            (rising + 1.0) * np.exp(-rising)
            - (falling + 1.0) * np.exp(-falling)
        )
        return integral / (falling - rising)
    raise ValueError(f"Unknown pulse family: {family}")


def _crossing_coordinates(
    family: str,
    threshold_over_height: float,
    power: float,
) -> tuple[float, float]:
    q = float(threshold_over_height)
    if not 0.0 < q < 1.0:
        raise ValueError("threshold_over_height must lie strictly between zero and one.")
    if family == "box":
        return -0.5, 0.5
    if family == "triangle":
        crossing = 1.0 - q
        return -crossing, crossing
    if family in ("gaussian", "laplace", "generalized_gaussian"):
        local_power = {"gaussian": 2.0, "laplace": 1.0}.get(family, power)
        crossing = (-np.log(q)) ** (1.0 / local_power)
        return -float(crossing), float(crossing)
    if family == "lorentzian":
        crossing = np.sqrt(1.0 / q - 1.0)
        return -float(crossing), float(crossing)
    if family == "sech2":
        crossing = np.arccosh(1.0 / np.sqrt(q))
        return -float(crossing), float(crossing)
    if family == "cr_rc":
        argument = -q / np.e
        rising = -lambertw(argument, 0).real - 1.0
        falling = -lambertw(argument, -1).real - 1.0
        return float(rising), float(falling)
    raise ValueError(f"Unknown pulse family: {family}")


def _normalized_pulse(family: str, coordinate: np.ndarray, power: float) -> np.ndarray:
    x = np.asarray(coordinate, dtype=np.float64)
    if family == "box":
        return (np.abs(x) <= 0.5).astype(np.float64)
    if family == "triangle":
        return np.maximum(1.0 - np.abs(x), 0.0)
    if family == "gaussian":
        return np.exp(-(np.abs(x) ** 2.0))
    if family == "laplace":
        return np.exp(-np.abs(x))
    if family == "generalized_gaussian":
        return np.exp(-(np.abs(x) ** power))
    if family == "lorentzian":
        return 1.0 / (1.0 + x**2)
    if family == "sech2":
        return 1.0 / np.cosh(x) ** 2
    if family == "cr_rc":
        shifted = x + 1.0
        return np.where(shifted >= 0.0, shifted * np.exp(1.0 - shifted), 0.0)
    raise ValueError(f"Unknown pulse family: {family}")


def pulse_waveform(
    family: str,
    time_ns: np.ndarray,
    height_adc: float,
    threshold_adc: float,
    threshold_width_ns: float,
    power: float = 2.0,
) -> np.ndarray:
    """Construct a normalized candidate whose crossing span is threshold_width_ns."""
    if height_adc <= threshold_adc:
        raise ValueError("height_adc must be above threshold_adc.")
    left, right = _crossing_coordinates(family, threshold_adc / height_adc, power)
    scale_ns = threshold_width_ns / (right - left)
    coordinate = np.asarray(time_ns, dtype=np.float64) / scale_ns
    return height_adc * _normalized_pulse(family, coordinate, power)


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


def _load_metadata(root_path: Path) -> dict[str, object]:
    root_file = ROOT.TFile.Open(str(root_path))
    if not root_file or root_file.IsZombie():
        raise RuntimeError(f"Could not open ROOT file: {root_path}")
    metadata_object = root_file.Get("metadata_json")
    if not metadata_object:
        root_file.Close()
        raise RuntimeError("ROOT file is missing metadata_json.")
    metadata = json.loads(str(metadata_object.GetString().Data()))
    root_file.Close()
    return metadata


def _packed_threshold_from_metadata(metadata: dict[str, object]) -> int:
    prefix = "# Peakfinding Threshold:"
    for line in metadata.get("headers", []):
        if str(line).startswith(prefix):
            return int(str(line).split(":", 1)[1].strip())
    raise RuntimeError("metadata_json does not contain a peakfinding threshold header.")


def _load_peak_objects(root_path: Path) -> dict[str, np.ndarray]:
    branches = [
        "internal_event_number",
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
        "event": np.asarray(raw["internal_event_number"], dtype=np.int64),
        "channel": np.asarray(raw["channel_number"], dtype=np.int8),
        "height": np.abs(
            np.asarray(raw["area_max_peak_adc"], dtype=np.int16)
        ).astype(np.float64),
        "area": np.abs(
            np.asarray(raw["area_full_integral"], dtype=np.int64)
        ).astype(np.float64)
        / PACKED_ADC_SCALE,
        "width": np.asarray(raw["area_peak_width_ns"], dtype=np.float64),
        "status": np.asarray(raw["status_code"], dtype=np.int8),
        "n_subpeaks": np.asarray(raw["n_subpeaks"], dtype=np.int16),
    }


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


def _fit_pulse_model(
    family: str,
    threshold_adc: float,
    height_adc: np.ndarray,
    width_ns: np.ndarray,
    area_adc_samples: np.ndarray,
    sample: np.ndarray,
) -> PulseAreaModel:
    sample_height = height_adc[sample]
    sample_width = width_ns[sample]
    sample_area = area_adc_samples[sample]
    minimum_width = float(np.min(width_ns))

    initial_factor = threshold_interval_mean(
        family,
        sample_height / threshold_adc,
        2.0,
    )
    initial_scale = np.median(
        sample_area / (sample_height * sample_width * initial_factor)
    )
    initial = [float(np.log(initial_scale)), -3.0]
    lower = [-4.0, -minimum_width + 0.25]
    upper = [4.0, 30.0]
    if family == "generalized_gaussian":
        initial.append(float(np.log(1.0)))
        lower.append(float(np.log(0.35)))
        upper.append(float(np.log(8.0)))

    def model_from_parameters(parameters: np.ndarray) -> PulseAreaModel:
        power = float(np.exp(parameters[2])) if len(parameters) == 3 else 2.0
        return PulseAreaModel(
            family=family,
            threshold_adc=threshold_adc,
            log_scale=float(parameters[0]),
            width_offset_ns=float(parameters[1]),
            power=power,
        )

    def residual(parameters: np.ndarray) -> np.ndarray:
        prediction = model_from_parameters(parameters).predict(
            sample_height,
            sample_width,
        )
        return np.log(prediction / sample_area)

    fit = least_squares(
        residual,
        initial,
        bounds=(lower, upper),
        loss="soft_l1",
        f_scale=0.20,
        max_nfev=120,
    )
    model = model_from_parameters(fit.x)
    uncalibrated = model.predict(height_adc, width_ns)
    aggregate_correction = float(np.sum(area_adc_samples) / np.sum(uncalibrated))
    return replace(model, log_scale=model.log_scale + np.log(aggregate_correction))


def _fit_empirical_surface(
    height_adc: np.ndarray,
    width_ns: np.ndarray,
    area_adc_samples: np.ndarray,
    sample: np.ndarray,
) -> EmpiricalLogSurfaceModel:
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
    return EmpiricalLogSurfaceModel(coefficients, aggregate_scale)


def _fit_model(
    name: str,
    threshold_adc: float,
    height_adc: np.ndarray,
    width_ns: np.ndarray,
    area_adc_samples: np.ndarray,
    sample: np.ndarray,
) -> AreaModel:
    if name == EMPIRICAL_MODEL:
        return _fit_empirical_surface(
            height_adc,
            width_ns,
            area_adc_samples,
            sample,
        )
    return _fit_pulse_model(
        name,
        threshold_adc,
        height_adc,
        width_ns,
        area_adc_samples,
        sample,
    )


def _prediction_metrics(
    actual: np.ndarray,
    predicted: np.ndarray,
    event: np.ndarray | None = None,
) -> dict[str, object]:
    actual = np.asarray(actual, dtype=np.float64)
    predicted = np.asarray(predicted, dtype=np.float64)
    valid = (
        np.isfinite(actual)
        & np.isfinite(predicted)
        & (actual > 0.0)
        & (predicted > 0.0)
    )
    actual = actual[valid]
    predicted = predicted[valid]
    ratio = predicted / actual
    log_actual = np.log(actual)
    log_prediction = np.log(predicted)
    residual_sum = float(np.sum((log_actual - log_prediction) ** 2))
    total_sum = float(np.sum((log_actual - np.mean(log_actual)) ** 2))
    result: dict[str, object] = {
        "count": int(len(actual)),
        "median_prediction_over_truth": float(np.median(ratio)),
        "prediction_over_truth_p16": float(np.percentile(ratio, 16.0)),
        "prediction_over_truth_p84": float(np.percentile(ratio, 84.0)),
        "median_absolute_fractional_error": float(np.median(np.abs(ratio - 1.0))),
        "fraction_within_20_percent": float(np.mean(np.abs(ratio - 1.0) <= 0.20)),
        "total_predicted_over_total_truth": float(np.sum(predicted) / np.sum(actual)),
        "log_r_squared": 1.0 - residual_sum / total_sum if total_sum else None,
    }
    if event is not None:
        selected_event = np.asarray(event, dtype=np.int64)[valid]
        _, inverse = np.unique(selected_event, return_inverse=True)
        actual_by_event = np.bincount(inverse, weights=actual)
        predicted_by_event = np.bincount(inverse, weights=predicted)
        event_ratio = predicted_by_event / actual_by_event
        result["event_total_prediction_over_truth"] = {
            "event_count": int(len(event_ratio)),
            "median": float(np.median(event_ratio)),
            "p16": float(np.percentile(event_ratio, 16.0)),
            "p84": float(np.percentile(event_ratio, 84.0)),
            "min": float(np.min(event_ratio)),
            "max": float(np.max(event_ratio)),
        }
    return result


def _metrics_for_mask(
    data: dict[str, np.ndarray],
    predictions: dict[str, np.ndarray],
    mask: np.ndarray,
) -> dict[str, object]:
    result: dict[str, object] = {}
    for name in MODEL_ORDER:
        result[name] = _prediction_metrics(
            data["area"][mask],
            predictions[name][mask],
            data["event"][mask],
        )
    return result


def _run_cross_validation(
    data: dict[str, np.ndarray],
    cohort: np.ndarray,
    folds: np.ndarray,
    threshold_adc: float,
    n_folds: int,
    max_per_width: int,
    seed: int,
) -> tuple[dict[str, np.ndarray], dict[str, object]]:
    predictions = {
        name: np.full(len(data["area"]), np.nan, dtype=np.float64)
        for name in MODEL_ORDER
    }
    fit_parameters: dict[str, object] = {}

    for fold in range(n_folds):
        fold_key = f"fold_{fold}"
        fit_parameters[fold_key] = {}
        for channel in CHANNELS:
            train = cohort & (folds != fold) & (data["channel"] == channel)
            test = cohort & (folds == fold) & (data["channel"] == channel)
            train_index = np.flatnonzero(train)
            test_index = np.flatnonzero(test)
            if len(train_index) == 0 or len(test_index) == 0:
                raise RuntimeError(f"Empty train/test partition for fold {fold}, channel {channel}.")
            train_height = data["height"][train_index]
            train_width = data["width"][train_index]
            train_area = data["area"][train_index]
            rng = np.random.default_rng(seed + 1000 * fold + channel)
            sample = _balanced_width_sample(train_width, max_per_width, rng)
            channel_parameters: dict[str, object] = {}
            for name in MODEL_ORDER:
                model = _fit_model(
                    name,
                    threshold_adc,
                    train_height,
                    train_width,
                    train_area,
                    sample,
                )
                predictions[name][test_index] = model.predict(
                    data["height"][test_index],
                    data["width"][test_index],
                )
                channel_parameters[name] = model.as_dict()
            fit_parameters[fold_key][f"ch{channel}"] = channel_parameters
    return predictions, fit_parameters


def _fit_full_models(
    data: dict[str, np.ndarray],
    cohort: np.ndarray,
    threshold_adc: float,
    max_per_width: int,
    seed: int,
) -> dict[int, dict[str, AreaModel]]:
    result: dict[int, dict[str, AreaModel]] = {}
    for channel in CHANNELS:
        selected = np.flatnonzero(cohort & (data["channel"] == channel))
        height = data["height"][selected]
        width = data["width"][selected]
        area = data["area"][selected]
        rng = np.random.default_rng(seed + 10_000 + channel)
        sample = _balanced_width_sample(width, max_per_width, rng)
        result[channel] = {
            name: _fit_model(name, threshold_adc, height, width, area, sample)
            for name in MODEL_ORDER
        }
    return result


def _binned_area_summary(
    height: np.ndarray,
    area: np.ndarray,
    bin_width_adc: float = 2.0,
    min_count: int = 50,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    bin_id = np.floor(height / bin_width_adc).astype(np.int32)
    x_values: list[float] = []
    medians: list[float] = []
    lows: list[float] = []
    highs: list[float] = []
    for value in np.unique(bin_id):
        selected = bin_id == value
        if np.count_nonzero(selected) < min_count:
            continue
        x_values.append(float(np.median(height[selected])))
        medians.append(float(np.median(area[selected])))
        lows.append(float(np.percentile(area[selected], 16.0)))
        highs.append(float(np.percentile(area[selected], 84.0)))
    return tuple(np.asarray(values) for values in (x_values, medians, lows, highs))


def _plot_width_curves(
    path: Path,
    data: dict[str, np.ndarray],
    cohort: np.ndarray,
    models: dict[int, dict[str, AreaModel]],
    threshold_adc: float,
    plot_widths: tuple[int, ...],
) -> None:
    fig, axes = plt.subplots(2, 3, figsize=(16, 9), sharey=False)
    shown_models = (
        "box",
        "gaussian",
        "laplace",
        "lorentzian",
        "cr_rc",
        "generalized_gaussian",
        EMPIRICAL_MODEL,
    )
    for axis, width in zip(axes.flat, plot_widths):
        selected = cohort & (data["channel"] == 1) & (data["width"] == width)
        height = data["height"][selected]
        area = data["area"][selected]
        x, median, low, high = _binned_area_summary(height, area)
        axis.fill_between(x, low, high, color="#BBBBBB", alpha=0.35, label="data 16-84%")
        axis.plot(x, median, color="black", linewidth=2.0, label="data median")
        if len(height):
            maximum = float(np.percentile(height, 99.5))
            curve_height = np.linspace(threshold_adc + 0.05, maximum, 250)
            curve_width = np.full_like(curve_height, float(width))
            for name in shown_models:
                linestyle = "--" if name == EMPIRICAL_MODEL else "-"
                axis.plot(
                    curve_height,
                    models[1][name].predict(curve_height, curve_width),
                    color=MODEL_COLORS[name],
                    linestyle=linestyle,
                    linewidth=1.3,
                    label=MODEL_LABELS[name],
                )
        axis.axvline(threshold_adc, color="#555555", linestyle=":", linewidth=1.0)
        axis.set_title(f"PMT 1, reported width {width} ns")
        axis.set_xlabel("stored peak marker magnitude (ADC)")
        axis.set_ylabel("measured area (ADC-samples)")
        axis.grid(True, alpha=0.22)
    handles, labels = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=5, fontsize="small")
    fig.suptitle("Candidate pulse-family curves against measured one-child parents")
    fig.tight_layout(rect=(0.0, 0.08, 1.0, 0.96))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _plot_candidate_waveforms(
    path: Path,
    threshold_adc: float,
    models: dict[int, dict[str, AreaModel]],
    best_pulse: str,
) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(14, 5.5))
    height = 50.0
    width = 16.0
    time = np.linspace(-45.0, 60.0, 1600)
    fitted_generalized = models[1]["generalized_gaussian"]
    assert isinstance(fitted_generalized, PulseAreaModel)
    for family in PULSE_FAMILIES:
        power = fitted_generalized.power if family == "generalized_gaussian" else 2.0
        axes[0].plot(
            time,
            pulse_waveform(family, time, height, threshold_adc, width, power),
            color=MODEL_COLORS[family],
            linewidth=1.5,
            label=MODEL_LABELS[family],
        )
    axes[0].axhline(threshold_adc, color="black", linestyle="--", linewidth=1.0)
    axes[0].set_xlim(-30.0, 45.0)
    axes[0].set_ylim(0.0, 54.0)
    axes[0].set_xlabel("time from pulse maximum (ns)")
    axes[0].set_ylabel("pulse magnitude (ADC)")
    axes[0].set_title("Families scaled to a 16 ns threshold span")
    axes[0].legend(fontsize="small", ncol=2)
    axes[0].grid(True, alpha=0.22)

    best_model = models[1][best_pulse]
    assert isinstance(best_model, PulseAreaModel)
    for candidate_width, color in zip((12, 16, 20, 24, 28, 32), plt.cm.viridis(np.linspace(0.1, 0.9, 6))):
        axes[1].plot(
            time,
            pulse_waveform(
                best_pulse,
                time,
                height,
                threshold_adc,
                float(candidate_width),
                best_model.power,
            ),
            color=color,
            linewidth=1.6,
            label=f"{candidate_width} ns",
        )
    axes[1].axhline(threshold_adc, color="black", linestyle="--", linewidth=1.0)
    axes[1].set_xlim(-35.0, 45.0)
    axes[1].set_ylim(0.0, 54.0)
    axes[1].set_xlabel("time from pulse maximum (ns)")
    axes[1].set_ylabel("pulse magnitude (ADC)")
    axes[1].set_title(f"{MODEL_LABELS[best_pulse]} examples by threshold span")
    axes[1].legend(ncol=2)
    axes[1].grid(True, alpha=0.22)

    fig.suptitle("Representative mathematical pulses, not recovered raw waveforms")
    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.95))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _plot_validation(
    path: Path,
    summary: dict[str, object],
) -> None:
    fixed = summary["validation"]["fixed_holdout"]["combined"]
    oof = summary["validation"]["out_of_fold"]["combined"]
    folds = summary["validation"]["out_of_fold"]["by_fold"]
    labels = [MODEL_LABELS[name] for name in MODEL_ORDER]
    positions = np.arange(len(MODEL_ORDER))
    fixed_error = np.asarray(
        [fixed[name]["median_absolute_fractional_error"] for name in MODEL_ORDER]
    )
    oof_error = np.asarray(
        [oof[name]["median_absolute_fractional_error"] for name in MODEL_ORDER]
    )
    by_width = summary["validation"]["out_of_fold"]["by_width_ns"]
    fold_error = np.asarray(
        [
            [folds[f"fold_{fold}"][name]["median_absolute_fractional_error"] for fold in range(summary["configuration"]["n_folds"])]
            for name in MODEL_ORDER
        ]
    )

    fig, axes = plt.subplots(2, 2, figsize=(15, 10))
    order = np.argsort(oof_error)
    axes[0, 0].barh(
        positions,
        oof_error[order],
        color=[MODEL_COLORS[MODEL_ORDER[index]] for index in order],
    )
    axes[0, 0].set_yticks(positions, [labels[index] for index in order])
    axes[0, 0].invert_yaxis()
    axes[0, 0].set_xlabel("median absolute fractional error")
    axes[0, 0].set_title("Five-fold out-of-fold accuracy")
    axes[0, 0].grid(True, axis="x", alpha=0.22)

    bar_width = 0.38
    axes[0, 1].bar(positions - bar_width / 2, fixed_error, bar_width, label="fixed fold 0")
    axes[0, 1].bar(positions + bar_width / 2, oof_error, bar_width, label="rotating five-fold OOF")
    axes[0, 1].set_xticks(positions, labels, rotation=35, ha="right")
    axes[0, 1].set_ylabel("median absolute fractional error")
    axes[0, 1].set_title("Fixed test set versus all out-of-fold predictions")
    axes[0, 1].legend()
    axes[0, 1].grid(True, axis="y", alpha=0.22)

    axes[1, 0].boxplot(fold_error.T, tick_labels=labels, showfliers=False)
    axes[1, 0].tick_params(axis="x", rotation=35)
    axes[1, 0].set_ylabel("median absolute fractional error")
    axes[1, 0].set_title("Variation among held-out event folds")
    axes[1, 0].grid(True, axis="y", alpha=0.22)

    shown_widths = np.asarray(sorted(int(value) for value in by_width))
    shown_widths = shown_widths[shown_widths <= 60]
    for name in (
        "box",
        "gaussian",
        "laplace",
        "generalized_gaussian",
        EMPIRICAL_MODEL,
    ):
        errors = [
            by_width[str(width)][name]["median_absolute_fractional_error"]
            for width in shown_widths
        ]
        axes[1, 1].plot(
            shown_widths,
            errors,
            marker="o",
            markersize=3.5,
            linewidth=1.4,
            color=MODEL_COLORS[name],
            label=MODEL_LABELS[name],
        )
    axes[1, 1].set_xlabel("reported parent width (ns)")
    axes[1, 1].set_ylabel("median absolute fractional error")
    axes[1, 1].set_title("OOF accuracy by reported width")
    axes[1, 1].legend(fontsize="small")
    axes[1, 1].grid(True, alpha=0.22)

    fig.suptitle("Event-safe pulse-shape model validation")
    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.96))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _write_comparison_csv(path: Path, summary: dict[str, object]) -> None:
    fieldnames = [
        "scheme",
        "population",
        "model",
        "count",
        "median_prediction_over_truth",
        "prediction_over_truth_p16",
        "prediction_over_truth_p84",
        "median_absolute_fractional_error",
        "fraction_within_20_percent",
        "total_predicted_over_total_truth",
        "log_r_squared",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="ascii") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        validation = summary["validation"]
        for scheme in ("fixed_holdout", "out_of_fold"):
            for population, metrics_by_model in validation[scheme].items():
                if population not in ("combined", "ch1", "ch2", "ch3"):
                    continue
                for model, metrics in metrics_by_model.items():
                    writer.writerow(
                        {
                            "scheme": scheme,
                            "population": population,
                            "model": model,
                            **{key: metrics[key] for key in fieldnames[3:]},
                        }
                    )


def _write_text_summary(path: Path, summary: dict[str, object]) -> None:
    cohort = summary["cohort"]
    fixed = summary["validation"]["fixed_holdout"]["combined"]
    oof = summary["validation"]["out_of_fold"]["combined"]
    best_pulse = summary["model_ranking"]["best_physical_pulse_oof"]
    fixed_best = fixed[best_pulse]
    oof_best = oof[best_pulse]
    empirical = oof[EMPIRICAL_MODEL]
    lines = [
        "Peak-area pulse-shape comparison",
        f"Input ROOT: {summary['input_root']}",
        "",
        "Firmware-informed inputs:",
        f"  Header threshold register: {summary['threshold']['packed_register_value']}",
        f"  Decoded continuous threshold boundary: {summary['threshold']['decoded_adc']:.4f} ADC",
        "  Area integral is divided by 16 because ADC samples are packed in bits 15:4.",
        "  Candidate areas are integrated only between their threshold crossings.",
        "",
        "Validation cohort:",
        f"  Valid one-child parents in width range: {cohort['valid_one_child_in_width_range']:,}",
        f"  Above-threshold records used for pulse-shape fits: {cohort['shape_fit_records']:,}",
        f"  Stored markers at or below threshold, excluded: {cohort['excluded_marker_at_or_below_threshold']:,}",
        "",
        "Best constrained pulse family:",
        f"  {MODEL_LABELS[best_pulse]}",
        f"  Fixed fold median absolute fractional error: {fixed_best['median_absolute_fractional_error']:.3%}",
        f"  Five-fold OOF median absolute fractional error: {oof_best['median_absolute_fractional_error']:.3%}",
        f"  Fixed minus OOF error: {(fixed_best['median_absolute_fractional_error'] - oof_best['median_absolute_fractional_error']):+.3%}",
        f"  OOF central prediction/truth range: {oof_best['prediction_over_truth_p16']:.3f} to {oof_best['prediction_over_truth_p84']:.3f}",
        f"  OOF total predicted / total measured: {oof_best['total_predicted_over_total_truth']:.4f}",
        "",
        "Empirical reference on the same records:",
        f"  OOF median absolute fractional error: {empirical['median_absolute_fractional_error']:.3%}",
        f"  OOF total predicted / total measured: {empirical['total_predicted_over_total_truth']:.4f}",
        "",
        "All models, fixed versus rotating OOF median absolute fractional error:",
    ]
    for name in MODEL_ORDER:
        lines.append(
            f"  {MODEL_LABELS[name]}: {fixed[name]['median_absolute_fractional_error']:.3%} "
            f"fixed, {oof[name]['median_absolute_fractional_error']:.3%} OOF"
        )
    lines.extend(
        [
            "",
            "Width-sliced OOF results:",
        ]
    )
    by_width = summary["validation"]["out_of_fold"]["by_width_ns"]
    for width in (12, 16, 20, 24, 28, 32):
        metrics = by_width[str(width)]
        best_width_pulse = min(
            PULSE_FAMILIES,
            key=lambda name: metrics[name]["median_absolute_fractional_error"],
        )
        lines.append(
            f"  {width} ns: {MODEL_LABELS[best_width_pulse]} best pulse, "
            f"{metrics[best_width_pulse]['median_absolute_fractional_error']:.3%} error; "
            f"empirical {metrics[EMPIRICAL_MODEL]['median_absolute_fractional_error']:.3%}"
        )
    lines.extend(
        [
            "",
            "Interpretation:",
            "  The fixed test set is fold 0 only. Rotating OOF predictions test every event once.",
            "  Similar fixed and OOF metrics indicate that the result is not peculiar to one event subset.",
            "  Close performance among pulse families means height-area-width summaries do not identify a unique waveform.",
            "  These fits do not validate extrapolation to below-threshold/incomplete peak markers.",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


def _build_summary(
    root_path: Path,
    metadata: dict[str, object],
    data: dict[str, np.ndarray],
    base_valid: np.ndarray,
    cohort: np.ndarray,
    folds: np.ndarray,
    predictions: dict[str, np.ndarray],
    fit_parameters: dict[str, object],
    full_models: dict[int, dict[str, AreaModel]],
    threshold_register: int,
    threshold_adc: float,
    args: argparse.Namespace,
) -> dict[str, object]:
    fixed_mask = cohort & (folds == args.fixed_fold)
    fixed: dict[str, object] = {"combined": _metrics_for_mask(data, predictions, fixed_mask)}
    oof: dict[str, object] = {"combined": _metrics_for_mask(data, predictions, cohort)}
    for channel in CHANNELS:
        fixed[f"ch{channel}"] = _metrics_for_mask(
            data,
            predictions,
            fixed_mask & (data["channel"] == channel),
        )
        oof[f"ch{channel}"] = _metrics_for_mask(
            data,
            predictions,
            cohort & (data["channel"] == channel),
        )
    by_fold = {
        f"fold_{fold}": _metrics_for_mask(data, predictions, cohort & (folds == fold))
        for fold in range(args.n_folds)
    }
    by_width = {
        str(int(width)): _metrics_for_mask(
            data,
            predictions,
            cohort & (data["width"] == width),
        )
        for width in np.unique(data["width"][cohort])
    }
    pulse_ranking = sorted(
        PULSE_FAMILIES,
        key=lambda name: oof["combined"][name]["median_absolute_fractional_error"],
    )
    all_ranking = sorted(
        MODEL_ORDER,
        key=lambda name: oof["combined"][name]["median_absolute_fractional_error"],
    )
    width_counts = {
        str(int(width)): int(np.count_nonzero(cohort & (data["width"] == width)))
        for width in np.unique(data["width"][cohort])
    }
    return {
        "input_root": str(root_path),
        "metadata": metadata,
        "threshold": {
            "packed_register_value": int(threshold_register),
            "packed_adc_scale": PACKED_ADC_SCALE,
            "decoded_adc": float(threshold_adc),
            "decode_rule": "abs(register) / 16; strict FPGA comparison means integer peaks begin at the next ADC count",
        },
        "configuration": {
            "channels": list(CHANNELS),
            "minimum_width_ns": float(args.min_width_ns),
            "maximum_width_ns": float(args.max_width_ns),
            "n_folds": int(args.n_folds),
            "fixed_fold": int(args.fixed_fold),
            "seed": int(args.seed),
            "max_training_records_per_width": int(args.max_per_width),
            "split_unit": "internal logical event",
        },
        "cohort": {
            "all_peak_objects": int(len(data["area"])),
            "valid_one_child_in_width_range": int(np.count_nonzero(base_valid)),
            "shape_fit_records": int(np.count_nonzero(cohort)),
            "excluded_marker_at_or_below_threshold": int(np.count_nonzero(base_valid & ~cohort)),
            "events": int(len(np.unique(data["event"][cohort]))),
            "by_channel": {
                f"ch{channel}": int(np.count_nonzero(cohort & (data["channel"] == channel)))
                for channel in CHANNELS
            },
            "by_width_ns": width_counts,
        },
        "candidate_definition": {
            "target": "abs(area_full_integral) / 16 in ADC-samples",
            "predictors": "stored abs(area_max_peak_adc) and area_peak_width_ns",
            "integration": "candidate pulse integral between its two threshold crossings",
            "free_parameters": "per channel scale and width offset; generalized Gaussian also fits power",
            "aggregate_calibration": "training total predicted area is scaled to training total measured area",
            "empirical_reference": EMPIRICAL_MODEL,
        },
        "validation": {
            "fixed_holdout": fixed,
            "out_of_fold": {
                **oof,
                "by_fold": by_fold,
                "by_width_ns": by_width,
            },
        },
        "fit_parameters": {
            "cross_validation": fit_parameters,
            "full_data": {
                f"ch{channel}": {
                    name: full_models[channel][name].as_dict() for name in MODEL_ORDER
                }
                for channel in CHANNELS
            },
        },
        "model_ranking": {
            "physical_pulses_oof": pulse_ranking,
            "all_models_oof": all_ranking,
            "best_physical_pulse_oof": pulse_ranking[0],
            "best_model_oof": all_ranking[0],
        },
        "limitations": [
            "No raw waveforms are present, so candidate families are not uniquely identifiable.",
            "The stored peak marker can lie below the decoded threshold because it is not a cycle-accurate copy of the triggering sample; those records are excluded here.",
            "The reported width is a 4 ns-quantized state-machine interval, not a measured analog FWHM.",
            "The fitted width offset absorbs pipeline and quantization effects and is not an analog pulse parameter.",
            "Performance on measured above-threshold parents does not validate extrapolation to incomplete 4 ns or 8 ns records.",
        ],
    }


def _parse_plot_widths(value: str) -> tuple[int, ...]:
    widths = tuple(int(item.strip()) for item in value.split(",") if item.strip())
    if len(widths) != 6:
        raise argparse.ArgumentTypeError("--plot-widths must contain exactly six values.")
    return widths


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fit candidate pulse families to measured ROOT peak-area records."
    )
    parser.add_argument("--input-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output-dir", type=Path, default=EXPORT_DIR)
    parser.add_argument("--min-width-ns", type=float, default=12.0)
    parser.add_argument("--max-width-ns", type=float, default=80.0)
    parser.add_argument("--n-folds", type=int, default=DEFAULT_FOLDS)
    parser.add_argument("--fixed-fold", type=int, default=DEFAULT_FIXED_FOLD)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--max-per-width", type=int, default=1500)
    parser.add_argument(
        "--plot-widths",
        type=_parse_plot_widths,
        default=(12, 16, 20, 24, 28, 32),
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    root_path = args.input_root if args.input_root.is_absolute() else REPO_ROOT / args.input_root
    output_dir = args.output_dir if args.output_dir.is_absolute() else REPO_ROOT / args.output_dir
    if not root_path.exists():
        raise SystemExit(f"Input ROOT file does not exist: {root_path}")
    if not 0 <= args.fixed_fold < args.n_folds:
        raise SystemExit("--fixed-fold must be in [0, n_folds).")
    if args.min_width_ns <= 0.0 or args.max_width_ns < args.min_width_ns:
        raise SystemExit("Invalid width range.")

    ROOT.gROOT.SetBatch(True)
    metadata = _load_metadata(root_path)
    threshold_register = _packed_threshold_from_metadata(metadata)
    if metadata.get("integer_mode") != "s12":
        raise SystemExit("This threshold decode currently requires metadata integer_mode == 's12'.")
    threshold_adc = abs(threshold_register) / PACKED_ADC_SCALE
    data = _load_peak_objects(root_path)
    folds = event_fold(data["event"], args.n_folds, args.seed)

    base_valid = (
        (data["status"] == 0)
        & (data["n_subpeaks"] == 1)
        & np.isin(data["channel"], CHANNELS)
        & (data["height"] > 0.0)
        & (data["area"] > 0.0)
        & (data["width"] >= args.min_width_ns)
        & (data["width"] <= args.max_width_ns)
    )
    cohort = base_valid & (data["height"] > threshold_adc)
    if not np.any(cohort):
        raise SystemExit("No records satisfy the pulse-shape fit cohort.")

    print(
        f"Fitting {np.count_nonzero(cohort):,} above-threshold one-child parents "
        f"with {args.n_folds}-fold event-level validation.",
        flush=True,
    )
    predictions, fit_parameters = _run_cross_validation(
        data,
        cohort,
        folds,
        threshold_adc,
        args.n_folds,
        args.max_per_width,
        args.seed,
    )
    print("Fitting final full-data curves for plotting.", flush=True)
    full_models = _fit_full_models(
        data,
        cohort,
        threshold_adc,
        args.max_per_width,
        args.seed,
    )
    summary = _build_summary(
        root_path,
        metadata,
        data,
        base_valid,
        cohort,
        folds,
        predictions,
        fit_parameters,
        full_models,
        threshold_register,
        threshold_adc,
        args,
    )

    stem = root_path.stem
    prefix = output_dir / f"{stem}_pulse_shape_comparison"
    json_path = prefix.with_name(prefix.name + "_summary.json")
    text_path = prefix.with_name(prefix.name + "_summary.txt")
    csv_path = prefix.with_name(prefix.name + "_metrics.csv")
    curves_path = prefix.with_name(prefix.name + "_width_curves.png")
    waveforms_path = prefix.with_name(prefix.name + "_candidate_waveforms.png")
    validation_path = prefix.with_name(prefix.name + "_cross_validation.png")

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="ascii")
    _write_text_summary(text_path, summary)
    _write_comparison_csv(csv_path, summary)
    best_pulse = summary["model_ranking"]["best_physical_pulse_oof"]
    _plot_width_curves(
        curves_path,
        data,
        cohort,
        full_models,
        threshold_adc,
        args.plot_widths,
    )
    _plot_candidate_waveforms(
        waveforms_path,
        threshold_adc,
        full_models,
        best_pulse,
    )
    _plot_validation(validation_path, summary)

    print(f"Summary: {text_path}")
    print(f"Detailed JSON: {json_path}")
    print(f"Metrics CSV: {csv_path}")
    print(f"Width curves: {curves_path}")
    print(f"Candidate waveforms: {waveforms_path}")
    print(f"Cross-validation: {validation_path}")


if __name__ == "__main__":
    main()
