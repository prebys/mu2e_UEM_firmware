import numpy as np

from python_analysis.validate_peak_area_height_relationship import (
    _compact_key,
    _correlation_summary,
    _lookup_counts,
    _subevent_key,
)


def test_compact_keys_keep_event_channel_and_subevent_distinct() -> None:
    internal = np.asarray([1, 1, 1, 2])
    event = np.asarray([7, 7, 8, 7])
    channel = np.asarray([1, 2, 1, 1])
    subevent = np.asarray([0, 0, 0, 0])

    event_keys = _compact_key(internal, event, channel)
    subevent_keys = _subevent_key(internal, event, subevent, channel)

    assert len(np.unique(event_keys)) == 4
    assert len(np.unique(subevent_keys)) == 4


def test_lookup_counts_returns_zero_for_missing_keys() -> None:
    unique_keys = np.asarray([10, 20, 40], dtype=np.int64)
    counts = np.asarray([3, 5, 7], dtype=np.int64)

    result = _lookup_counts(
        np.asarray([40, 10, 30, 50], dtype=np.int64),
        unique_keys,
        counts,
    )

    assert result.tolist() == [7, 3, 0, 0]


def test_correlation_summary_recovers_monotonic_power_law() -> None:
    x = np.arange(1.0, 101.0)
    y = 4.0 * x**1.5

    result = _correlation_summary(
        x,
        y,
        np.random.default_rng(5),
        rank_sample_size=1_000,
    )

    assert result["count"] == 100
    assert np.isclose(result["spearman"], 1.0)
    assert np.isclose(result["log10_fit_slope"], 1.5)
    assert np.isclose(result["log10_fit_r_squared"], 1.0)
