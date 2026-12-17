import numpy as np

from python_analysis.compare_imputed_area_extinction import (
    _aggregate_indexed,
    _apply_endpoint_offsets,
    _index_by_id,
    _learn_endpoint_offsets,
    _normalized_extinction,
    _prediction_factor_parameters,
)


def test_index_by_id_preserves_requested_order() -> None:
    source = np.asarray([30, 10, 20])
    requested = np.asarray([20, 30, 10])

    assert _index_by_id(source, requested).tolist() == [2, 0, 1]


def test_density_normalized_extinction_accounts_for_window_widths() -> None:
    ratio = _normalized_extinction(250.0, 1444.925, 1694.925, 125.0)

    assert np.isclose(ratio, 1.0)


def test_aggregate_indexed_separates_events_channels_and_time_classes() -> None:
    result = _aggregate_indexed(
        2,
        2,
        np.asarray([0, 0, 1, 1]),
        np.asarray([0, 1, 0, 0]),
        np.asarray([True, False, True, False]),
        np.asarray([1.0, 2.0, 3.0, 4.0]),
    )

    assert result.tolist() == [
        [[1.0, 0.0], [0.0, 2.0]],
        [[3.0, 4.0], [0.0, 0.0]],
    ]


def test_endpoint_rule_uses_modal_offset_and_observed_range() -> None:
    channels = np.asarray([1, 1, 1, 1, 1])
    widths = np.asarray([8, 8, 8, 12, 12])
    ends = np.asarray([100.0, 200.0, 300.0, 400.0, 500.0])
    true_times = np.asarray([100.0, 200.0, 296.0, 396.0, 500.0])

    rules = _learn_endpoint_offsets(channels, widths, ends, true_times)

    assert rules[(1, 8)]["mode_ns"] == 0.0
    assert rules[(1, 8)]["max_ns"] == 4.0
    assert rules[(1, 12)]["mode_ns"] == 0.0
    inferred = _apply_endpoint_offsets(
        np.asarray([1, 1]),
        np.asarray([8, 12]),
        np.asarray([600.0, 700.0]),
        rules,
        "max_ns",
    )
    assert inferred.tolist() == [596.0, 696.0]


def test_prediction_factor_inverts_corrected_prediction_truth() -> None:
    metrics = {
        "total_predicted_over_total_truth": 1.2,
        "event_total_prediction_over_truth": {
            "median": 1.2,
            "p16": 1.0,
            "p84": 1.44,
        },
    }

    parameters = _prediction_factor_parameters(metrics, correction=1.2)

    assert np.isclose(parameters["median_true_over_prediction"], 1.0)
    assert np.isclose(parameters["log_sigma"], 0.5 * np.log(1.44))
