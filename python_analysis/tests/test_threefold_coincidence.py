import numpy as np

from python_analysis.root_threefold_coincidence_analysis import _match_threefold_anchor


CHANNELS = (1, 2, 3)


def _records(ch1: list[float], ch2: list[float], ch3: list[float]):
    return {
        1: (np.asarray(ch1, dtype=float), np.ones(len(ch1), dtype=float)),
        2: (np.asarray(ch2, dtype=float), np.ones(len(ch2), dtype=float)),
        3: (np.asarray(ch3, dtype=float), np.ones(len(ch3), dtype=float)),
    }


def test_match_uses_closest_available_triplet() -> None:
    matches = _match_threefold_anchor(
        _records([0.0, 10.0], [9.0], [8.0]),
        CHANNELS,
        anchor_channel=2,
        max_span_ns=3.0,
    )

    assert matches["time_matrix_ns"].tolist() == [[10.0, 9.0, 8.0]]


def test_match_does_not_reuse_records() -> None:
    matches = _match_threefold_anchor(
        _records([0.0], [0.0, 1.0], [0.0]),
        CHANNELS,
        anchor_channel=2,
        max_span_ns=2.0,
    )

    assert len(matches["time_matrix_ns"]) == 1


def test_match_applies_full_three_time_span() -> None:
    matches = _match_threefold_anchor(
        _records([-4.0], [0.0], [4.0]),
        CHANNELS,
        anchor_channel=2,
        max_span_ns=6.0,
    )

    assert len(matches["time_matrix_ns"]) == 0
