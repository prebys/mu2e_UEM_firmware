import numpy as np

from python_analysis.analyze_phase_dependent_missingness import (
    _event_class_counts,
    _match_incomplete_to_orphans,
    _symmetric_mod,
)


def test_symmetric_mod_centers_values_on_zero() -> None:
    values = np.asarray([-11.0, -5.0, 0.0, 5.0, 11.0])

    folded = _symmetric_mod(values, 10.0)

    assert np.allclose(folded, [-1.0, -5.0, 0.0, -5.0, 1.0])


def test_incomplete_matching_respects_event_channel_and_containment() -> None:
    area_key = np.asarray([101, 101, 202])
    area_begin = np.asarray([10.0, 30.0, 10.0])
    area_end = np.asarray([20.0, 40.0, 20.0])
    orphan_key = np.asarray([101, 101, 101, 202, 303])
    orphan_time = np.asarray([15.0, 35.0, 50.0, 12.0, 15.0])

    matched, used, diagnostics = _match_incomplete_to_orphans(
        area_key,
        area_begin,
        area_end,
        orphan_key,
        orphan_time,
    )

    assert matched.tolist() == [0, 1, 3]
    assert used.tolist() == [True, True, False, True, False]
    assert diagnostics["matched_areas"] == 3
    assert diagnostics["unmatched_orphans"] == 2
    assert diagnostics["interval_overlap_pairs"] == 0


def test_event_class_counts_separates_valid_missing_and_phase() -> None:
    counts = _event_class_counts(
        event_ids=np.asarray([1, 2]),
        channels=[1, 2],
        valid_event=np.asarray([1, 1, 2]),
        valid_channel=np.asarray([1, 2, 1]),
        valid_inside=np.asarray([True, False, False]),
        incomplete_event=np.asarray([1, 2, 2]),
        incomplete_channel=np.asarray([1, 1, 2]),
        incomplete_inside=np.asarray([False, True, True]),
    )

    assert counts[0, 0].tolist() == [1, 0, 0, 1]
    assert counts[0, 1].tolist() == [0, 1, 0, 0]
    assert counts[1, 0].tolist() == [0, 1, 1, 0]
    assert counts[1, 1].tolist() == [0, 0, 1, 0]
