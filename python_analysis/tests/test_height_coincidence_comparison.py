import numpy as np

from python_analysis.compare_height_coincidence_methods import (
    _apply_offsets_to_records,
    _nearest_anchor_matches,
    _nearest_indices,
)


def _records():
    return {
        1: (np.asarray([100.0]), np.asarray([11.0])),
        2: (np.asarray([102.0]), np.asarray([22.0])),
        3: (np.asarray([104.0]), np.asarray([33.0])),
    }


def test_nearest_indices_selects_closest_sorted_target() -> None:
    target = np.asarray([0.0, 10.0, 20.0])
    query = np.asarray([1.0, 16.0, 25.0])

    assert _nearest_indices(target, query).tolist() == [0, 2, 2]


def test_nearest_anchor_match_preserves_source_values() -> None:
    matches = _nearest_anchor_matches(_records(), window_ns=4.0)

    assert matches["time_matrix_ns"].tolist() == [[100.0, 102.0, 104.0]]
    assert matches["value_matrix"].tolist() == [[11.0, 22.0, 33.0]]


def test_relative_offsets_can_align_raw_channel_delays() -> None:
    corrected = _apply_offsets_to_records(
        _records(),
        offsets_ns={1: 0.0, 2: 2.0, 3: 4.0},
    )
    matches = _nearest_anchor_matches(corrected, window_ns=0.1)

    assert matches["time_matrix_ns"].tolist() == [[100.0, 100.0, 100.0]]
