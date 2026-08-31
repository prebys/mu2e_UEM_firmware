# Missing Peak-Area Extrapolation

## Scope

This note summarizes the methods used to estimate charge for incomplete peak-area
records in:

`data_20260303_134443_2026.03.04_18.40.55.dat`

The analysis uses 914 logical events and PMT channels 1-3. No raw waveforms are
available for this run. Consequently, every missing-area value is an estimate,
not a recovered measurement.

The incomplete records matter because discarding them preferentially removes
small peaks. Those records are also much more common out of time, so a
valid-area-only extinction measurement is strongly biased downward.

## Record Populations

- Measured valid parent areas: about 2.13 million.
- Incomplete area records estimated: **5,148,988**.
- Minimum measured valid one-height parent width: **12 ns**.
- Most incomplete records have widths of **4 ns or 8 ns**.
- Analysis threshold register: `-500`, corresponding to a decoded continuous
  boundary of **31.25 ADC** because samples are packed in bits 15:4.

![Incomplete-record population and estimator classes](presentation_assets/missing_peak_area_extrapolation_20260813/01_incomplete_population.png)

The upper-left panel shows the central support problem: measured parents start
at 12 ns, while much of the incomplete population lies below that width. The
lower-right panel separates interpolation from the increasingly uncertain 8 ns
and 4 ns extrapolation classes.

## Why Missing Records Cannot Be Ignored

The missing fraction is phase-dependent for every PMT:

| PMT | Missing fraction in time | Missing fraction out of time | Difference |
|---|---:|---:|---:|
| 1 | 65.18% | 98.64% | +33.46 percentage points |
| 2 | 91.88% | 99.44% | +7.55 percentage points |
| 3 | 91.38% | 99.12% | +7.74 percentage points |

![Folded phase distribution of valid and incomplete records](presentation_assets/missing_peak_area_extrapolation_20260813/02_phase_missingness.png)

Therefore, selecting only records with measured area does not produce a random
subsample. It removes a much larger fraction of out-of-time activity, exactly
the population needed for the extinction numerator.

## Available Observables

For an incomplete record, the analysis can still use:

- PMT channel;
- logical event and timing information;
- peak-height marker when linked to the corresponding orphan height;
- recorded begin/end interval or inferred width;
- the measured height-area-width relationship learned from valid parents.

It cannot use the missing integral itself or raw waveform samples.

## Estimation Methods

### 1. Linear height proxy

Estimate area from peak height alone:

```text
estimated area = channel-dependent scale * peak height
```

This is transparent but ignores pulse width. On measured held-out parents, a
height-only flexible model had **33.85% median absolute fractional error**.

### 2. Linear height times width proxy

Use:

```text
estimated area = channel-dependent scale * peak height * width
```

This captures the basic expectation that wider pulses contain more charge. It
is used as a simple sensitivity alternative rather than the central estimator.

### 3. Parametric height-width surface

A smooth log-area surface is fitted independently for each PMT using height,
width, their interaction, and quadratic terms. It can extrapolate below the
measured width range.

Held-out median absolute fractional error: **14.47%**.

### 4. Flexible height-width model

A gradient-boosted model learns the measured relationship between height,
width, and area without forcing one analytic functional form.

Held-out median absolute fractional error: **14.15%**.

Central 68% prediction/truth interval: **0.829-1.249**.

Held-out event-total prediction/truth interval: **0.994-1.007**.

The event-total result is much tighter because positive and negative
record-level errors average over many peaks. It does not validate the short
records, whose width distribution differs from the training population.

### 5. Hybrid estimator

The central completion combines the models according to available support:

| Record class | Method |
|---|---|
| Height and width inside measured support | Flexible height-width interpolation |
| Other measured-width records outside height support | Parametric extrapolation |
| 8 ns width, supported height | Parametric width extrapolation with measured one-step bias correction |
| 8 ns width, low height | Width and height extrapolation |
| 4 ns width | Repeated two-step width heuristic |

The estimator assignments are:

| Class | Records | Fraction | Fraction of estimated area |
|---|---:|---:|---:|
| Flexible interpolation | 1,773,866 | 34.45% | 54.32% |
| Other parametric extrapolation | 38,430 | 0.75% | 0.98% |
| 8 ns width extrapolation | 1,803,540 | 35.03% | 26.81% |
| 8 ns width plus height extrapolation | 1,325,420 | 25.74% | 16.08% |
| 4 ns width heuristic | 194,364 | 3.77% | 1.71% |
| 4 ns width plus height heuristic | 13,368 | 0.26% | 0.10% |

### 6. Candidate pulse-shape models

Several representative pulse functions were also fitted: box, triangle,
Gaussian, two-sided exponential, Lorentzian, `sech^2`, CR-RC, and generalized
Gaussian. Each candidate is integrated only between its threshold crossings
and compared with measured one-child parent areas.

![Representative candidate pulse functions](presentation_assets/missing_peak_area_extrapolation_20260813/03_candidate_waveforms.png)

These curves are mathematical candidates, not reconstructed waveforms.

![Candidate curves compared with measured widths](presentation_assets/missing_peak_area_extrapolation_20260813/04_width_curves.png)

The best constrained family overall was the **two-sided exponential**, but the
differences among several families were small:

| Model | Five-fold out-of-fold median error |
|---|---:|
| Two-sided exponential | 14.697% |
| Empirical log surface | 14.801% |
| Triangle | 14.863% |
| Generalized Gaussian | 14.874% |
| Gaussian | 15.123% |
| Box | 16.902% |

![Fixed holdout and rotating out-of-fold validation](presentation_assets/missing_peak_area_extrapolation_20260813/05_cross_validation.png)

The fixed 20% test error for the exponential model was **14.692%**, versus
**14.697%** when every event was tested once through rotating five-fold
out-of-fold validation. The negligible difference shows that the result is not
peculiar to one fixed event subset.

However, accuracy is worst at the narrow measured boundary:

| Width | Best candidate median error |
|---|---:|
| 12 ns | 18.00% |
| 16 ns | 18.01% |
| 20 ns | 16.23% |
| 24 ns | 13.48% |
| 28 ns | 11.80% |
| 32 ns | 11.25% |

This supports using pulse functions as a cross-check, but it does **not**
validate extrapolation to 8 ns or 4 ns.

## Estimator Validation

![Held-out estimator reliability](presentation_assets/missing_peak_area_extrapolation_20260813/06_estimator_reliability.png)

Important validation results:

- Height alone is inadequate at the individual-record level.
- Adding width reduces median error from **33.85%** to about **14%**.
- Training on widths at least 16 ns and predicting measured 12 ns records gives
  median prediction/truth ratios of **1.304**, **1.110**, and **1.148** for
  PMTs 1, 2, and 3.
- This one-step test provides an empirical correction for 8 ns estimates.
- No measured target exists for the second extrapolation step to 4 ns.

## Estimated Missing Charge

For all incomplete records, the hybrid estimator gives:

- Median estimated area: **196.25 ADC-samples**.
- Total estimated incomplete area: approximately **1.32 x 10^9 ADC-samples**.
- Estimated incomplete area / measured valid area: **0.5635** overall.

By PMT:

| PMT | Estimated incomplete / measured valid area |
|---|---:|
| 1 | 0.484 |
| 2 | 4.223 |
| 3 | 3.556 |

The large PMT 2 and PMT 3 ratios are plausible given their much greater
fraction of small, incomplete peaks, but they also make those channels highly
dependent on the extrapolation model.

## Effect on Extinction

The extinction quantity reported here is the density-normalized out/in area
ratio using a fixed **1694.925 ns** period and an in-time gate of **+/-125 ns**.

![Extinction comparison among area-completion methods](presentation_assets/missing_peak_area_extrapolation_20260813/07_extinction_comparison.png)

| Method | PMT 1 | PMT 2 | PMT 3 | Combined ADC area |
|---|---:|---:|---:|---:|
| Valid area only | 1.71e-4 | 2.58e-4 | 7.29e-4 | 1.81e-4 |
| Linear height | 3.63e-3 | 1.83e-3 | 4.35e-3 | 3.62e-3 |
| Linear height x width | 1.73e-3 | 1.49e-3 | 3.49e-3 | 1.80e-3 |
| Flexible height | 7.06e-3 | 2.55e-3 | 6.04e-3 | 6.83e-3 |
| Parametric height-width | 2.81e-3 | 1.97e-3 | 4.35e-3 | 2.87e-3 |
| **Hybrid height-width** | **2.45e-3** | **1.93e-3** | **4.23e-3** | **2.52e-3** |

![Folded measured and completed charge](presentation_assets/missing_peak_area_extrapolation_20260813/08_folded_charge.png)

Validation-informed multiple imputation gives:

| PMT | Median extinction | 95% model/bootstrap interval |
|---|---:|---:|
| 1 | 2.51e-3 | 2.41e-3 to 2.62e-3 |
| 2 | 1.92e-3 | 1.71e-3 to 2.12e-3 |
| 3 | 4.25e-3 | 3.90e-3 to 4.63e-3 |
| Combined | 2.58e-3 | 2.48e-3 to 2.68e-3 |

These intervals propagate validation factors and event resampling, but they are
not a calibrated detector systematic. The estimator-family envelope is wider:
the combined height-width methods span **1.80e-3 to 2.87e-3**, a factor of
**1.59**.

## Timing Assignment

- **5,093,108** incomplete records are timed using their matched orphan peak
  height.
- **55,880** unmatched records use an area-endpoint timing rule.
- The endpoint rule is exact on 85.27% of measured controls and within 4 ns on
  100%.
- In/out classification agrees for 99.9977% of controls, so timing inference is
  much less important than area extrapolation for this gate definition.

## Recommended Interpretation

1. Do not use valid-area-only extinction as the main result; missingness is
   strongly phase-dependent.
2. Keep the hybrid height-width result as the central area-completion estimate.
3. Report PMTs separately because their ADC-area scales are not gain calibrated.
4. Use the height-width estimator-family envelope as the present uncertainty on
   functional form.
5. Treat 8 ns estimates as corrected but extrapolated.
6. Treat 4 ns estimates as explicitly heuristic.
7. Keep peak-count and height-weighted extinction as independent diagnostics.
8. Do not write estimated areas back as measured ROOT fields; preserve method
   codes and uncertainty classes.

## Bottom Line

Including incomplete records changes the inferred extinction from the
artificially small valid-area-only scale of roughly `10^-4` to a model-dependent
few `10^-3`. Height plus width predicts measured areas substantially better than
height alone, and the result is stable under rotating event folds. Nevertheless,
the majority of incomplete records require extrapolation beyond measured width
support, so the completed-area extinction remains a secondary, model-dependent
result rather than a fully calibrated charge measurement.

## Reproducibility

Primary scripts:

- `python_analysis/estimate_incomplete_peak_areas.py`
- `python_analysis/analyze_phase_dependent_missingness.py`
- `python_analysis/compare_imputed_area_extinction.py`
- `python_analysis/fit_peak_area_pulse_shapes.py`

Detailed machine-readable outputs are in `python_analysis/exports`, including
the corresponding JSON summaries and CSV tables.
