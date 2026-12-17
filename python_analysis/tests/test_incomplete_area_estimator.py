import numpy as np

from python_analysis.estimate_incomplete_peak_areas import (
    METHOD_4NS_WIDTH_AND_HEIGHT_HEURISTIC,
    METHOD_4NS_WIDTH_HEURISTIC,
    METHOD_8NS_WIDTH_AND_HEIGHT_EXTRAPOLATION,
    METHOD_8NS_WIDTH_EXTRAPOLATION,
    METHOD_FLEXIBLE_INTERPOLATION,
    METHOD_OTHER_PARAMETRIC_EXTRAPOLATION,
    _estimate_incomplete,
    _event_holdout_mask,
    _prediction_metrics,
    _surface_design,
)


class _WidthModel:
    def predict(self, height_adc: np.ndarray, width_ns: np.ndarray) -> np.ndarray:
        return 10.0 * np.asarray(width_ns, dtype=np.float64)

    def as_dict(self) -> dict[str, object]:
        return {"kind": "test width model"}


class _ConstantModel:
    def predict(self, height_adc: np.ndarray, width_ns: np.ndarray) -> np.ndarray:
        return np.full(len(height_adc), 999.0)


def test_event_holdout_keeps_each_event_together_and_is_near_twenty_percent() -> None:
    events = np.repeat(np.arange(10_000), 3)
    heldout = _event_holdout_mask(events)

    assert np.all(heldout.reshape(-1, 3)[:, 0] == heldout.reshape(-1, 3)[:, 1])
    assert np.all(heldout.reshape(-1, 3)[:, 1] == heldout.reshape(-1, 3)[:, 2])
    assert 0.19 <= np.mean(heldout) <= 0.21


def test_surface_design_uses_height_width_and_interactions() -> None:
    design = _surface_design(
        np.asarray([1.0, np.e]),
        np.asarray([12.0, 16.0]),
    )

    assert design.shape == (2, 6)
    assert np.allclose(design[0], [1.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    assert np.allclose(design[1], [1.0, 1.0, 1.0, 1.0, 1.0, 1.0])


def test_prediction_metrics_reports_perfect_record_and_event_totals() -> None:
    actual = np.asarray([10.0, 20.0, 30.0])
    groups = np.asarray([1, 1, 2])

    metrics = _prediction_metrics(actual, actual.copy(), groups)

    assert metrics["count"] == 3
    assert metrics["median_absolute_fractional_error"] == 0.0
    assert metrics["total_predicted_over_total_truth"] == 1.0
    assert metrics["event_total_prediction_over_truth"]["median"] == 1.0


def test_hybrid_estimator_routes_support_and_compound_extrapolations() -> None:
    valid_channel = np.repeat([1, 2, 3], 2)
    incomplete_channel = np.asarray([1, 1, 1, 1, 1, 1, 2, 3])
    data = {
        "channel": np.concatenate((valid_channel, incomplete_channel)),
        "height": np.concatenate(
            (
                np.tile([10.0, 20.0], 3),
                [15.0, 25.0, 15.0, 5.0, 15.0, 5.0, 15.0, 15.0],
            )
        ),
        "width": np.concatenate(
            (
                np.tile([12, 16], 3),
                [12, 12, 8, 8, 4, 4, 12, 12],
            )
        ),
        "area": np.concatenate((np.full(6, 100.0), np.zeros(8))),
        "status": np.concatenate((np.zeros(6, dtype=np.int8), np.full(8, 3))),
        "n_subpeaks": np.concatenate((np.ones(6, dtype=np.int8), np.zeros(8, dtype=np.int8))),
    }
    models = {channel: _WidthModel() for channel in (1, 2, 3)}
    flexible_models = {channel: _ConstantModel() for channel in (1, 2, 3)}
    validation = {
        "narrow_width_stress_tests": {
            f"ch{channel}_train_width_ge_16_predict_12": {
                "height_overlap_only": {"total_predicted_over_total_truth": 2.0}
            }
            for channel in (1, 2, 3)
        }
    }

    summary, plot_data = _estimate_incomplete(
        data,
        models,
        flexible_models,
        validation,
    )

    assert np.allclose(
        plot_data["estimate"],
        [999.0, 120.0, 40.0, 40.0, 10.0, 10.0, 999.0, 999.0],
    )
    assert plot_data["method_code"].tolist() == [
        METHOD_FLEXIBLE_INTERPOLATION,
        METHOD_OTHER_PARAMETRIC_EXTRAPOLATION,
        METHOD_8NS_WIDTH_EXTRAPOLATION,
        METHOD_8NS_WIDTH_AND_HEIGHT_EXTRAPOLATION,
        METHOD_4NS_WIDTH_HEURISTIC,
        METHOD_4NS_WIDTH_AND_HEIGHT_HEURISTIC,
        METHOD_FLEXIBLE_INTERPOLATION,
        METHOD_FLEXIBLE_INTERPOLATION,
    ]
    assert summary["method_summary"]["flexible_interpolation"]["count"] == 3
    assert (
        summary["method_summary"][
            "parametric_8ns_width_and_height_extrapolation"
        ]["count"]
        == 1
    )
