<style>
body {
  font-size: 26px;
  line-height: 1.25;
  max-width: 1180px;
  margin: 0 auto;
}
h1 {
  font-size: 60px;
  margin-top: 1.2em;
  margin-bottom: 0.35em;
}
h2 {
  font-size: 40px;
  margin-top: 0.7em;
}
p, li {
  font-size: 27px;
}
img {
  display: block;
  max-width: 100%;
  max-height: 690px;
  margin: 0.5em auto;
}
table {
  width: 100%;
  border-collapse: collapse;
  margin: 0.8em 0;
}
th, td {
  border-bottom: 2px solid #bbb;
  padding: 0.45em 0.55em;
  text-align: left;
  vertical-align: top;
  font-size: 22px;
}
th {
  background: #eef4f8;
}
.caption {
  font-size: 23px;
  font-weight: 600;
  margin-top: 0.2em;
}
.small {
  font-size: 19px;
  color: #555;
}
.big {
  font-size: 36px;
  font-weight: 700;
}
.huge {
  font-size: 48px;
  line-height: 1.15;
  font-weight: 750;
}
.eq {
  font-size: 32px;
  text-align: center;
  font-weight: 600;
}
.box {
  border: 3px solid #315b7d;
  border-radius: 12px;
  padding: 0.7em 0.9em;
  margin: 0.9em 0;
  background: #f5f9fc;
}
.warning {
  border: 3px solid #a14b32;
  border-radius: 12px;
  padding: 0.7em 0.9em;
  margin: 0.9em 0;
  background: #fff7f2;
}
.good {
  color: #176b4b;
  font-weight: 700;
}
.bad {
  color: #9b3326;
  font-weight: 700;
}
.center {
  text-align: center;
}
hr {
  margin: 4em 0;
}
</style>

# Improving a PMT Extinction Estimate

## Peak counts, peak heights, measured areas, missing-area reconstruction, and coincidence

<p class="caption">Internal preliminary analysis of one FPGA PMT dataset. This is not a calibrated particle-count measurement or a final Mu2e extinction result.</p>

---

# The Simple Question

The data contain a strong periodic in-time signal with smaller activity between pulses.

We want to estimate:

<p class="eq">out-of-time detector response / in-time detector response</p>

But there are several possible definitions of detector response:

- Number of local peaks.
- Sum of peak-height magnitudes.
- Sum of FPGA-integrated peak areas.
- Reconstructed area when the FPGA area record is incomplete.
- Same-event coincidence among all three PMTs.

<div class="box">
<p class="huge">The main methodological question is what one detected pulse should contribute to the extinction numerator and denominator.</p>
</div>

---

# Dataset and Observable

- Input: `data_20260303_134443_2026.03.04_18.40.55.dat`.
- ROOT export: 914 logical events.
- PMTs analyzed: channels 1, 2, and 3.
- Channel 4 is excluded.
- Beam period used here: approximately **1694.925 ns**.
- In-time window: **±125 ns** around the main folded peak.

The reported quantity is width normalized:

<p class="eq">
$E = \frac{Q_{\mathrm{out}}/\Delta t_{\mathrm{out}}}
{Q_{\mathrm{in}}/\Delta t_{\mathrm{in}}}
= \frac{Q_{\mathrm{out}}}{Q_{\mathrm{in}}}
\frac{250\ \mathrm{ns}}{1694.925\ \mathrm{ns}-250\ \mathrm{ns}}$
</p>


<p class="caption">Each PMT is reported separately because the three PMT gains and acceptances have not been converted to a shared physical charge scale.</p>

---

# The Measurement Ladder

| Scheme | What is summed? | Main benefit | Main limitation |
|---|---|---|---|
| Peak count | One unit per height record | Most direct and complete | Multiple local peaks can belong to one pulse |
| Height weighted | Absolute peak-height ADC | Gives larger pulses more weight | Height is not integrated charge |
| Valid area only | Measured FPGA full integral | Closest recorded charge observable | Millions of short pulses have no valid integral |
| Completed area | Measured valid area plus estimated missing area | Best current attempt at total charge | Depends on extrapolation assumptions |
| Three-fold coincidence | Same-event peaks seen by all three PMTs | Rejects single-PMT activity | Defines a sparse, different observable |

<div class="box">
<p class="big">Peak count is the most robust record-level measurement.</p>
<p class="big">Completed area is the most physically motivated charge-like measurement currently available.</p>
</div>

---

# Height Peaks and Area Parents

The two firmware streams are not one-to-one columns.

<p class="huge center">
one threshold excursion<br>
↓<br>
one parent area object<br>
↓<br>
one or more local height subpeaks
</p>

The derived ROOT representation links records using:

- Same logical event.
- Same firmware event number.
- Same PMT channel.
- Height time contained within the area's begin/end interval.

The measured area intervals do not overlap, so a height has at most one parent.

<p class="caption">This parent/child model keeps the original height and area streams unchanged while adding a physically useful pulse grouping.</p>

---

# !! The Main Area-Record Problem

The file contains **7,278,446** parent-area records:

- **2,129,458** have a valid measured charge integral.
- **5,148,988** have zero integral or invalid maximum timing.
- **5,093,108** of those incomplete records contain exactly one otherwise orphaned height.
- Only **55,880** incomplete records lack a stored height row.

![Peak-area and linked-height bookkeeping](presentation_assets/extinction_measurement_20260716/01_area_bookkeeping.png)

<div class="warning">
<p class="huge">The five million "empty areas" are mostly not empty physical pulses.</p>
<p class="big">They are area summaries whose height marker and interval survived, but whose integral and maximum-time metadata were not latched correctly.</p>
</div>

---

# Very Rough Firmware Interpretation

The dominant incomplete record is consistent with a short-pulse state-machine boundary:

1. `peak_found` and `all_above_threshold` occur on the same FPGA clock.
2. The area marker and record framing are emitted.
3. The normal sum and maximum-time latch stage is skipped.
4. The resulting parent has useful height/width information but no valid full integral.

There are also readout-cap effects:

- The height and area streams are independent.
- Readout stores at most 80 records per subevent.
- The 55,880 incomplete parents without a stored height all occur at the height cap.
- Another 12,257 valid areas lack stored height children for the same reason.

<p class="small">A separate rare bookkeeping edge affects 659 valid parents: a deeper final height occurs at the area endpoint, 16 to 24 ns after the stored area maximum. This is only about 0.031% of linked valid parents.</p>

---

# !! Why Valid-Area-Only Is Biased

Incomplete area records are not missing randomly in beam phase.

![Phase dependence of incomplete area records](presentation_assets/extinction_measurement_20260716/02_phase_missingness.png)

- PMT 1 incomplete fraction: **65.2% in time**, **98.6% out of time**.
- PMT 2 incomplete fraction: **91.9% in time**, **99.4% out of time**.
- PMT 3 incomplete fraction: **91.4% in time**, **99.1% out of time**.

<div class="warning">
<p class="huge">Throwing away incomplete areas preferentially throws away out-of-time pulses.</p>
</div>

<p class="caption">This explains why the valid-area-only extinction result is much lower than peak-count and height-weighted results.</p>

---

# Can the Missing Area Be Estimated?

On valid parents, measured area is correlated with the retained height information.

![Measured area versus linked height observables](presentation_assets/extinction_measurement_20260716/03_area_height_correlation.png)

- Area versus summed child height: Spearman correlation approximately **0.52**.
- Area versus summed height times parent width: Spearman correlation approximately **0.87**.
- The stored parent maximum equals the largest linked height in **99.969%** of valid linked parents.

<div class="box">
<p class="huge">Height alone contains useful charge information.</p>
<p class="huge">Height plus width is substantially more predictive.</p>
</div>

---

# !! Estimator Validation

Models were trained only on valid parents with exactly one linked height, then tested on held-out complete events.

![Held-out missing-area estimator validation](presentation_assets/extinction_measurement_20260716/04_estimator_validation.png)

- Flexible height-only median absolute fractional error: **33.85%**.
- Parametric height plus width error: **14.47%**.
- Flexible height plus width error: **14.15%**.
- Flexible prediction/truth central 68% range: **0.829 to 1.249**.
- Held-out event-total prediction/truth central range: **0.994 to 1.007**.

<p class="caption">The event-total agreement is encouraging, but it only validates pulses within the measured-width population.</p>

---

# The Extrapolation Problem

Valid measured one-height parents have a minimum width of **12 ns**.

Many incomplete parents are shorter:

![Incomplete-area population and estimator classes](presentation_assets/extinction_measurement_20260716/05_incomplete_population.png)

- **34.45%**: height and width inside measured support.
- **35.03%**: 8 ns width extrapolation.
- **25.74%**: 8 ns width plus below-support height extrapolation.
- About **4.03%**: 4 ns two-step heuristic, with or without height extrapolation.

<div class="warning">
<p class="big">The largest uncertainty is not ordinary fit error.</p>
<p class="big">It is applying the fit to short pulses for which no measured full-area truth exists.</p>
</div>

---

# Area-Completion Schemes Tried

Every scheme keeps valid measured areas unchanged and changes only the incomplete records.

1. **Linear height:** area proportional to peak height.
2. **Linear height × width:** area proportional to the retained height-width product.
3. **Flexible height-only model:** nonlinear calibration from height to area.
4. **Parametric height + width:** transparent surface that can extrapolate in width.
5. **Hybrid height + width:** flexible interpolation in measured support, corrected parametric extrapolation outside support.

The hybrid is the current central completion:

- Use measured full integral for valid parents.
- Use flexible height + width interpolation where supported.
- Correct the 8 ns extrapolation using a held-out 16 ns to 12 ns stress test.
- Treat 4 ns records as an explicitly labeled heuristic.

---

# Recovering Timing for Every Incomplete Parent

For **5,093,108** records, the corresponding orphan height supplies the pulse time directly.

For the remaining **55,880** height-capped records:

- The area begin/end interval is still valid.
- In matched controls, the true height time is always at `area_end` or 4 ns before it.
- A PMT-and-width-specific endpoint rule is exact for **85.27%** of controls.
- It is within **4 ns for 100%** of controls.
- It preserves in-time/out-of-time classification for **99.9977%** of controls.

<div class="box">
<p class="huge">All incomplete parents can therefore be included in the folded phase analysis without using the stale area maximum time.</p>
</div>

---

# !! Main Area-Completion Comparison

![Extinction under alternative missing-area treatments](presentation_assets/extinction_measurement_20260716/06_area_method_comparison.png)

<p class="caption">Top: measured area plus alternative missing-area estimates. Bottom: direct parent-count, height, and height-width proxies that are not measured charge.</p>

The choice of completion method changes the result substantially, especially for PMT 1.

---

# Exact Density-Normalized Results

| Area treatment | PMT 1 | PMT 2 | PMT 3 |
|---|---:|---:|---:|
| Valid measured area only | 1.71 × 10<sup>-4</sup> | 2.58 × 10<sup>-4</sup> | 7.29 × 10<sup>-4</sup> |
| Linear height | 3.63 × 10<sup>-3</sup> | 1.83 × 10<sup>-3</sup> | 4.35 × 10<sup>-3</sup> |
| Linear height × width | 1.73 × 10<sup>-3</sup> | 1.49 × 10<sup>-3</sup> | 3.49 × 10<sup>-3</sup> |
| Flexible height only | 7.06 × 10<sup>-3</sup> | 2.55 × 10<sup>-3</sup> | 6.04 × 10<sup>-3</sup> |
| Parametric height + width | 2.81 × 10<sup>-3</sup> | 1.97 × 10<sup>-3</sup> | 4.35 × 10<sup>-3</sup> |
| **Hybrid height + width** | **2.45 × 10<sup>-3</sup>** | **1.93 × 10<sup>-3</sup>** | **4.23 × 10<sup>-3</sup>** |

The hybrid completion raises the result above valid-area-only by factors of approximately:

- **14.3** for PMT 1.
- **7.5** for PMT 2.
- **5.8** for PMT 3.

<p class="caption">This is the direct consequence of recovering the small, predominantly out-of-time pulse population.</p>

---

# What Uncertainty Dominates?

Validation-informed hybrid intervals, including event bootstrap:

- PMT 1: **2.41 × 10<sup>-3</sup> to 2.62 × 10<sup>-3</sup>**.
- PMT 2: **1.71 × 10<sup>-3</sup> to 2.12 × 10<sup>-3</sup>**.
- PMT 3: **3.90 × 10<sup>-3</sup> to 4.63 × 10<sup>-3</sup>**.

But the spread among reasonable height-width estimator forms is wider:

- PMT 1: **1.73 × 10<sup>-3</sup> to 2.81 × 10<sup>-3</sup>**.
- PMT 2: **1.49 × 10<sup>-3</sup> to 1.97 × 10<sup>-3</sup>**.
- PMT 3: **3.49 × 10<sup>-3</sup> to 4.35 × 10<sup>-3</sup>**.

<div class="warning">
<p class="huge">The cross-method envelope is the more honest current statement of missing-area model uncertainty.</p>
</div>

---

# Completed Folded Charge

![Measured and imputed folded charge](presentation_assets/extinction_measurement_20260716/07_completed_folded_charge.png)

- Blue: valid measured charge.
- Orange: estimated charge from incomplete parents.
- Green: completed total.
- Yellow: ±125 ns in-time gate.

<p class="caption">The imputed population dominates much of the out-of-time structure and is especially important for PMTs 2 and 3.</p>

---

# A Separate Scheme: Three-PMT Coincidence

Coincidence asks a different question:

<p class="eq">Was compatible activity seen by all three PMTs in the same logical event?</p>

Important correction to the original notebook-style matching:

- Pooling event-relative timestamps allowed unrelated triggers to form apparent triplets.
- At 150 ns, **393,337 of 393,338** pooled nearest-anchor matches crossed event boundaries.
- Physical one-to-one, same-event height matching found about **15,000** triplets.
- Channel phase offsets slightly improved the same-event timing span.

Using only valid parent areas was much sparser:

- 108 in-time triplets and 0 observed out-of-time at an 80 ns span.
- Width-normalized 90% upper limit: approximately **3.73 × 10<sup>-3</sup>**.

![Three-PMT parent-area coincidence window scan](presentation_assets/extinction_measurement_20260716/08_threefold_window_scan.png)

<p class="caption">Coincidence is useful as a noise or topology cross-check, but it should not replace the per-PMT charge measurement in this dataset.</p>

---

# Recommended Current Reporting

Report several observables side by side:

1. **Peak-count extinction:** most direct record-level result.
2. **Height-weighted extinction:** robust amplitude-sensitive diagnostic.
3. **Hybrid completed-area extinction:** current central charge-like estimate.
4. **Height-width estimator envelope:** current missing-area systematic sensitivity.
5. **Three-PMT coincidence:** separate same-event cross-check.

For completed area, quote PMTs separately:

<p class="huge center">
PMT 1: 2.45 × 10<sup>-3</sup><br>
PMT 2: 1.93 × 10<sup>-3</sup><br>
PMT 3: 4.23 × 10<sup>-3</sup>
</p>

<p class="caption">Do not combine raw PMT ADC areas into one physical charge result until relative gain and acceptance calibration is available.</p>

---

# What Would Improve This Further?

Without changing the FPGA immediately:

- Validate short-pulse area using raw waveforms from a representative calibration run.
- Build a cycle-accurate firmware simulation sample with known waveform truth.
- Calibrate ADC-sample area to PMT charge or photoelectron count.
- Calibrate relative PMT gain before combining channels.
- Check stability across additional files, thresholds, rates, and source geometry.
- Keep in-domain interpolation and out-of-domain extrapolation visibly separate.
- Propagate event-level and model-form uncertainty together.

<div class="box">
<p class="big">The analysis now preserves the small out-of-time population instead of silently discarding it.</p>
<p class="big">The next major improvement is external calibration of the short-pulse area estimate.</p>
</div>

---

# What This Does Not Yet Prove

- The hybrid estimated area is not a measured FPGA integral.
- ADC-sample area is not yet converted to physical charge or primitive particle count.
- Tight held-out event-total agreement does not validate 4 ns and 8 ns extrapolation truth.
- The three PMTs do not yet share a common gain calibration.
- Coincidence extinction is a different selection, not automatically a better total extinction measurement.
- This is one 914-event dataset and needs cross-run stability checks.
- None of these numbers is a final beam extinction result.

---

# Takeaway

<p class="huge">Peak areas are the most charge-like observable, but valid-area-only analysis is badly phase biased.</p>

<p class="huge">Most incomplete areas retain enough height, width, and endpoint information to recover their timing and estimate their charge.</p>

<p class="huge">Height plus width performs much better than height alone on measured controls.</p>

<p class="huge">The hybrid completed-area result is the best current central charge proxy, with the estimator-family spread carried as the dominant uncertainty.</p>

---

# Backup: Key Record Counts

**Parent areas**

- Total: 7,278,446.
- Valid measured charge: 2,129,458.
- Incomplete zero-integral/invalid timing: 5,148,988.

**Incomplete-parent recovery**

- With exactly one contained orphan height: 5,093,108.
- Without a stored height due to readout cap: 55,880.
- Orphan heights outside both valid and incomplete area windows: 1.

**Valid-parent checks**

- Valid parents with linked heights: 2,117,201.
- Valid parents without linked heights: 12,257.
- Parent maximum agrees with deepest linked height: 99.9689%.
- Endpoint maximum-lag cases: 659.

---

# Backup: Direct Proxy Results

These use every classifiable parent but are not measured charge:

| Parent-object proxy | PMT 1 | PMT 2 | PMT 3 |
|---|---:|---:|---:|
| Object count | 7.68 × 10<sup>-3</sup> | 2.52 × 10<sup>-3</sup> | 6.02 × 10<sup>-3</sup> |
| Parent maximum height | 3.79 × 10<sup>-3</sup> | 1.83 × 10<sup>-3</sup> | 4.34 × 10<sup>-3</sup> |
| Parent maximum height × width | 1.70 × 10<sup>-3</sup> | 1.48 × 10<sup>-3</sup> | 3.44 × 10<sup>-3</sup> |

The progression illustrates the central behavior:

- Equal weighting gives small out-of-time pulses maximum relative importance.
- Height weighting reduces their contribution.
- Height-width weighting reduces it further.
- Full completed area lies between simple proxy choices and depends on pulse-shape calibration.
