import numpy as np

from python_analysis.fit_peak_area_pulse_shapes import (
    PULSE_FAMILIES,
    event_fold,
    pulse_waveform,
    threshold_interval_mean,
)


def test_event_fold_keeps_logical_events_together_and_balanced() -> None:
    events = np.repeat(np.arange(10_000), 4)
    folds = event_fold(events, n_folds=5)

    grouped = folds.reshape(-1, 4)
    assert np.all(grouped == grouped[:, :1])
    fractions = np.bincount(folds, minlength=5) / len(folds)
    assert np.all((fractions > 0.19) & (fractions < 0.21))


def test_threshold_interval_means_are_bounded_and_approach_one() -> None:
    ratios = np.asarray([1.000001, 1.2, 2.0, 5.0])

    for family in PULSE_FAMILIES:
        values = threshold_interval_mean(family, ratios, power=1.3)
        assert np.all(np.isfinite(values))
        assert np.all(values > 0.0)
        assert np.all(values <= 1.0 + 1.0e-10)
        assert np.isclose(values[0], 1.0, rtol=1.0e-5)


def test_symmetric_waveforms_cross_threshold_at_requested_width() -> None:
    threshold = 31.25
    height = 50.0
    width = 16.0
    crossing_times = np.asarray([-width / 2.0, width / 2.0])

    for family in ("triangle", "gaussian", "laplace", "lorentzian", "sech2"):
        values = pulse_waveform(
            family,
            crossing_times,
            height,
            threshold,
            width,
        )
        assert np.allclose(values, threshold)


def test_cr_rc_crossing_span_matches_requested_width() -> None:
    threshold = 31.25
    height = 50.0
    width = 20.0
    time = np.linspace(-50.0, 80.0, 200_001)
    waveform = pulse_waveform("cr_rc", time, height, threshold, width)
    above = time[waveform >= threshold]

    assert np.isclose(above[-1] - above[0], width, atol=0.002)
    assert np.isclose(np.max(waveform), height, rtol=1.0e-6)
