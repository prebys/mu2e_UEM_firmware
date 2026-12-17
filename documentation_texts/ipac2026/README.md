# Diagnosing Ghost Bunches with the Upstream Extinction Monitor in the Mu2e Experiment

R. Hensley, E. Prebys, and A. Gaponenko, *Diagnosing Ghost Bunches with the Upstream Extinction Monitor in the Mu2e Experiment*, IPAC 2026, Deauville, France, paper MOP6370, pp. 508–510, JACoW Publishing. [Proceedings and DOI](https://doi.org/10.18429/JACoW-IPAC2026-MOP6370) · [arXiv manuscript](https://arxiv.org/abs/2606.28001) · [TeX and figure source archive](https://arxiv.org/src/2606.28001v1) · [Conference contribution](https://indico.jacow.org/event/95/contributions/13171/)

## Download the figures

Each link opens the original PNG included in the public TeX source archive at its submitted resolution. Figure numbers follow the paper.

| Figure | Original file |
| --- | --- |
| 1 · Proton pulse timing and search window | [PNG](figures/MOP6370_f1.png?raw=true) |
| 2 · Quartz Cherenkov radiator and photomultiplier assembly | [PNG](figures/MOP6370_f2.png?raw=true) |
| 3 · Peak times across successive Delivery Ring turns | [PNG](figures/MOP6370_f3.png?raw=true) |
| 4 · Folded timing histogram showing the ghost bunch | [PNG](figures/MOP6370_f4.png?raw=true) |
| 5 · Threefold coincidences versus spill time and folded time | [PNG](figures/MOP6370_f5.png?raw=true) |
| 6 · Recycler Ring rebunching study | [Upper panel PNG](figures/MOP6370_f6.png?raw=true) · [Lower panel PNG](figures/MOP6370_f7.png?raw=true) |

The paper text and figures below come from the arXiv submission, with formatting adapted for GitHub. The figure files are unchanged. For reuse, credit the authors, paper title, JACoW Publishing, and DOI above under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). For the Recycler measurement and simulation in Figure 6, also cite [Keegan Harrig’s 2024 dissertation](https://escholarship.org/uc/item/0qt0390p).

## Poster figure downloads

These are the source PNGs used in the MOP6370 poster. Figures 3–5 above are also used in the poster. See the [poster figures and technical notes](#poster-figures-and-technical-notes) below for captions and analysis details.

| Poster panel | Original file |
| --- | --- |
| Delivery Ring and the M3 and M4 beamlines | [PNG](figures/delivery_ring_m3_m4.png?raw=true) |
| Quartz Cherenkov radiator | [PNG](figures/quartz_radiator.png?raw=true) |
| Three-detector mounting stand | [PNG](figures/three_pmt_mount.png?raw=true) |
| Full-spill peak-time histogram | [PNG](figures/full_histogram_log.png?raw=true) |
| Recycler RF voltage ramps | [PNG](figures/recycler_rf_voltage_ramps.png?raw=true) |
| Recycler rebunching | [2019 measurement PNG](figures/recycler_rebunching_measurement.png?raw=true) · [BLonD simulation PNG](figures/recycler_blond_rebunching.png?raw=true) |

## Abstract

The Mu2e experiment has a stringent requirement for extinction of the pulsed proton beam, referring to the elimination of particles between proton bunches to a relative level of $10^{-10}$, which means a single out-of-time particle in the inter-pulse gaps for every 250 complete proton pulses.
As the construction of the Mu2e experiment nears completion, it is crucially important to make an early measurement of the beam extinction in its current condition.
Hence the upstream extinction monitor was constructed and operated to probe for problems in the proton pulse structure or a higher than expected incidence rate of out-of-time particles.

The analysis in this work comes from data taken in March 2026.
The long data run showed a significant presence of out-of-time particles from ghost bunches in the Delivery Ring approximately 388 ns after the centers of the main proton pulses.
These are hypothesized to be the result of a combination of a RF frequency mismatch, particle space charge, and machine impedance during the rebunching sequence in the Recycler Ring, which can lead to particles leaking into adjacent buckets, but further studies and simulations are needed to confirm this.

## Introduction and Monitor

The Muon-to-Electron Conversion Experiment (Mu2e) at Fermilab  [\[1\]](#reference-1) searches for the neutrinoless conversion of a muon into an electron in the field of a nucleus, which would be a clear sign of physics beyond the Standard Model.
The experiment uses a pulsed proton beam to produce muons, and has a stringent requirement for beam extinction, which refers to the elimination of out-of-time particles between the proton bunches.
Basic extinction is defined as the ratio of out-of-time particles to in-time particles, and must be at a level of $10^{-10}$, which means a single out-of-time particle in the inter-pulse gaps for every 250 complete proton pulses.

The beam extinction is crucial for the experiment, as out-of-time particles can produce background events that mimic the signal of muon-to-electron conversion, and therefore must be minimized to achieve the desired sensitivity.
The Mu2e proton-pulse timing and a representative Upstream Extinction Monitor detector element are shown in Figs. 1 and 2.

![Figure 1](figures/MOP6370_f1.png)

**Figure 1.** Mu2e proton-pulse timing and the live search window between pulses.

![Figure 2](figures/MOP6370_f2.png)

**Figure 2.** A quartz Cherenkov radiator with PMT assembly used in the Upstream Extinction Monitor.

### Beam Extinction

Proton delivery to the Delivery Ring starts with RF manipulations in the Recycler Ring.
The 53 MHz RF system quickly turns off, after which the 2.5 MHz RF system adiabatically ramps up, reshaping batches from the Booster Ring in preparation for transfers of individual bunches of protons into the Delivery Ring (note the frequency mismatch between the 53 MHz buckets and the 2.5 MHz buckets).
Once one bunch is orbiting the Delivery Ring, resonant extraction starts wherein one small pulse of protons is transferred into the M4 Beamline each time the proton bunch completes a revolution.
Resonant extraction completes after approximately 25,440 revolutions of the bunch around the Delivery Ring.
Given the 1695 ns Delivery Ring revolution period, this establishes the basic time structure for the pulsed proton beam at an estimated preliminary extinction level of $10^{-4}$.

The remaining portion of the $10^{-10}$ extinction requirement is achieved via the operation of a system known collectively as the AC Dipole, a series of collimators and dipole magnets synchronized in phase to the transfers of the proton pulses.
The dipole magnets give transverse kicks to any out-of-time beam while allowing in-time particles to pass through unaffected.

![Figure 3](figures/MOP6370_f3.png)

**Figure 3.** Zoomed time histogram of UEM peak data. The red dashed lines are manually overlaid to show the expected periodicity using the measured Delivery Ring revolution period.

### Upstream Extinction Monitor Setup

Previous work has been done to install and commission an Upstream Extinction Monitor [\[2\]](#reference-2), [\[3\]](#reference-3) in the M4 beamline.
It consists of a series of three photomultiplier tubes (PMTs) fixed to quartz Cherenkov radiators, and arranged in a line pointing at a vacuum window in the beam that serves as a scattering source.
With this, a parasitic measurement of the beam time profile can be made.
The goal is to obtain an early measurement of the longitudinal beam structure of the pulsed proton beam and provide an estimate to the extinction so problems with the beam can be remedied before the scheduled start of data taking in Spring 2028.

## Data and Timing Reconstruction

### Run Sample

In March 2026, data was accumulated from 914 Delivery Ring injections ($23.3 \times 10^6$ resonantly extracted proton pulses).
Data from the PMTs is sent to an ADC (AD9234) and FPGA (Kintex-7) housed in a Vadatech μTCA crate (AMC502, FMC228), where full peakfinding analysis occurs inside the FPGA, after which peak data is sent to a local computer for offline analysis.

Once offline, a fast Fourier transform (FFT) of the data is taken to estimate the revolution period of the Delivery Ring and spacing between proton pulses.
Fine adjustments to the period are necessary in order to be able to align ≈43.1 ms of data per event into a single 1695 ns window [\[3\]](#reference-3).
A representative zoomed time window is shown in Fig. 3.

## Ghost-Bunch Observation

### Spill-Time Structure

After folding all individual proton bunches over a spill (nominally 43.1 ms in length) on top of each other (modulating the detected time by the FFT-derived Delivery Ring period), the expected shape of a nominal proton bunch can be seen with an approximate width of ±250 ns in the center of the window, as shown in Fig. 4.
Combining the three data channels into a three-fold coincidence mode gives Fig. 5.
If all were ideal, the ratio of the number of particles outside this center pulse to the number of particles in the center would be $10^{-10}$.
However, it can be seen that there is a very noticeable bump to the right of the main proton pulse.

These are approximately 388 ns after the main proton pulse is resonantly extracted, and are thought to be additional particles extracted from the (should-be-empty) adjacent RF bucket in the Delivery Ring.
This was an unexpected discovery, and it was not visible before without a long data run.
It has come to be referred to as a “ghost bunch” in the Delivery Ring.

![Figure 4](figures/MOP6370_f4.png)

**Figure 4.** Period-modulated histogram of detected peaks. The main proton bunch is centered near zero, while the side peak appears in the adjacent timing bucket.

### Possible Origins and Checks

The direct cause of this ghost bunch is not clear.
However, a hypothesis can be made based on prior modeling and measurements made in the Recycler Ring.
These showed the generation of ghost bunches from two of the eight Recycler Ring bunches as a combined result of RF frequency mismatches, particle space charge effects, and machine impedance [\[4\]](#reference-4).

In the Mu2e configuration, two adjacent Booster batches are transferred into the Recycler Ring, each containing 81 bunches of protons that fill 1/7 of the Recycler Ring.
Upon the arrival of the second Booster batch, the 53 MHz RF system in the Recycler Ring is quickly turned off (5 ms) and then a different 2.5 MHz RF system is adiabatically ramped in (85 ms).
Given that 53 and 2.5 are not harmonically related, this frequency mismatch in the RF systems can cause some particles to leak into adjacent buckets, which could be the source of the ghost bunches observed in the Delivery Ring, along with the fundamental effects of the space charge and the machine impedance.

![Figure 5](figures/MOP6370_f5.png)

**Figure 5.** Three-fold coincidence events plotted as spill time versus modulo time. The main proton bunch appears near zero modulo time, while the ghost-bunch population appears in the adjacent bucket.

![Figure 6 panel 1](figures/MOP6370_f6.png)

![Figure 6 panel 2](figures/MOP6370_f7.png)

**Figure 6.** Recycler Ring measurements from previous rebunching studies and Beam Longitudinal Dynamics (BLonD) simulation framework output showing side populations adjacent to the primary bunch structure.

This hypothesis is supported by modeling done in a simulation framework called Beam Longitudinal Dynamics (BLonD) of the rebunching sequence (shown in Fig. 6), along with direct Recycler measurements, which show the rebunching of two Booster Ring batches into eight Recycler Ring bunches with ghost bunches appearing around Batch 2.
However, the Recycler extraction kicker could be eliminating these Recycler Ring ghost bunches, and other explanations are also possible, such as issues with the Recycler-to-Delivery Ring transfer given the 2.5 MHz to 2.36 MHz frequency mismatch there as well, and further studies and simulations are needed to confirm the true origin of the ghost bunches.
Potential solutions will be tested in the next beam testing period, starting with potentially extending the length of the Recycler Ring extraction kicker, or pre-firing an extra kicker.
Furthermore, simulation work is currently underway to extend BLonD simulations from the Recycler Ring into the Delivery Ring.

## Conclusion

A March 2026 data run with the Upstream Extinction Monitor has revealed the presence of ghost bunches in the Delivery Ring, which are out-of-time particles that occur approximately 388 ns after the centers of the main proton pulses.
The background caused by the insufficiency in beam extinction from these ghost bunches would present a critical failure to the running of the Mu2e experiment.
Therefore, they must be understood and mitigated before the start of data taking in Spring 2028.

A leading hypothesis for the origin of these ghost bunches is a combination of a RF frequency mismatch during the rebunching sequence in the Recycler Ring, as well as fundamental particle space charge and machine impedance. Together, these effects can lead to particles leaking into adjacent buckets.
However, further studies and simulations are needed to confirm this hypothesis and rule out other potential explanations, such as issues with the Recycler-to-Delivery Ring transfer.
Follow-up beam studies will be conducted in the next beam testing period, starting with potentially extending the length of the Recycler Ring extraction kicker, and simulation work is currently underway to extend BLonD simulations from the Recycler Ring into the Delivery Ring.

## Acknowledgments

This work was supported by the U.S. Department of Energy, Office of Science, Office of High Energy Physics under Award Number DE-SC0009999. Fermilab Report Number: FERMILAB-CONF-26-0327-PPD.

## References

1. <a id="reference-1"></a>L. Bartoszek et al., *Mu2e Technical Design Report*, Fermilab, 2014. [arXiv:1501.05241](https://arxiv.org/abs/1501.05241)
2. <a id="reference-2"></a>R. Hensley et al., *Extinction Monitoring of Pulsed Proton Beams Using FPGA-Based Peak Detection*, Proc. IPAC’25, pp. 2878–2881. [DOI](https://doi.org/10.18429/JACoW-IPAC25-THPM091)
3. <a id="reference-3"></a>R. Hensley, E. Prebys, and A. Gaponenko, *Calculating Beam Extinction in a Pulsed Proton Beam Using FPGA-Based Peak Detection*, Proc. NAPAC’25, pp. 127–130. [Paper PDF](https://proceedings.jacow.org/napac2025/pdf/MOP037.pdf)
4. <a id="reference-4"></a>K. Harrig, *Longitudinal Beam Structure Simulations with Impedance Studies and Ferrite Characterization for the Mu2e Experiment*, Ph.D. thesis, University of California, Davis, 2024. [Dissertation](https://escholarship.org/uc/item/0qt0390p)

## Poster figures and technical notes

### Beam delivery and detector hardware

Protons enter the Delivery Ring from the Recycler through M3. Resonant extraction sends a small part of the circulating bunch down M4 on each turn. The upstream measurement samples scattered particles in the M4 beamline. The AC dipole and collimators provide additional suppression of out-of-time beam on the way to the production target, where the extinction requirement is $10^{-10}$. [Mu2e Technical Design Report](https://arxiv.org/abs/1501.05241) · [Out-of-Time Beam Extinction in the Mu2e Experiment](https://doi.org/10.18429/JACoW-IPAC2015-THPF121)

![The Delivery Ring between the incoming M3 line and the outgoing M4 line, with the AC dipoles and collimators marked](figures/delivery_ring_m3_m4.png)

The monitor uses three 25 mm quartz radiators coupled to Hamamatsu R7056 photomultiplier tubes. The AD9234 digitizes each PMT signal at 1 GSPS with 12-bit resolution. The FPGA finds peaks in real time and sends timing, height, and area records over Ethernet for offline analysis. [IPAC 2025 detector and FPGA paper](https://proceedings.jacow.org/ipac2025/pdf/THPM091.pdf) · [FPGA peak finder](../../vivado_project/src/hdl/peakfinding.vhd) · [Event format](../../python_analysis/event_types_metadata.md)

<img src="figures/quartz_radiator.png" width="190" alt="25 mm quartz Cherenkov radiator">
<img src="figures/three_pmt_mount.png" width="190" alt="Stand holding the three photomultiplier assemblies in a row">

### From the spill histogram to the folded profile

The full-spill histogram counts FPGA peaks by time within the spill. The zoomed view in Figure 3 resolves individual pulses. To make Figure 4, we estimate the turn period from the FFT, use the slope of the bunch center versus spill time to refine that period, and shift the folded times so the main bunch sits near zero. Across 25,440 turns, a period error of just 0.005 ns would accumulate to about 127 ns. [NAPAC 2025 timing method](https://proceedings.jacow.org/napac2025/pdf/MOP037.pdf) · [Python timing analysis](../../python_analysis/extinction_functions.py)

![Log-scale full-spill histogram of detected peaks for the three UEM channels](figures/full_histogram_log.png)

In Figure 5 each entry requires coincident peaks in all three detectors. The horizontal coordinate is the folded time relative to the main pulse. The vertical coordinate is the time within the spill. This view shows when in the spill the late population contributes. The poster marks a ±125 ns in-time counting window. The side peak near +388 ns falls outside that window, and the upstream counts describe the sampled beam in M4 before the full extinction system. [MOP6370 conference contribution](https://indico.jacow.org/event/95/contributions/13171/)

### Recycler rebunching

The ramp plot shows the 53 MHz voltage falling over about 5 ms before the 2.5 MHz voltage rises over about 85 ms. A 2.5 MHz bucket is 400 ns long. During the change in RF, particles can move toward the edge of the new bucket, and longitudinal space charge and machine impedance can change how much beam leaks into neighboring buckets. [K. Harrig et al., *Simulation of Bunch Formation for the Mu2e Experiment*, Fig. 5, JACoW Publishing](https://doi.org/10.18429/JACoW-IPAC2022-WEPOTK053)

![Recycler RF voltage ramp with the 53 MHz system falling and the 2.5 MHz system rising](figures/recycler_rf_voltage_ramps.png)

The first plot below shows the 2019 Recycler measurement. The faint traces on either side of Batch 2 are the side populations discussed in Harrig’s thesis. The second plot shows the BLonD simulation used on the poster, with the longitudinal distribution plotted turn by turn. These plots describe the beam in the Recycler. To connect them to the March 2026 UEM signal, we would need to establish which particles pass the Recycler extraction kicker and how they are captured in the Delivery Ring. [Keegan Harrig’s dissertation, Chapter 9](https://escholarship.org/uc/item/0qt0390p)

![Recycler beam-study traces showing four main bunches per batch and side populations near Batch 2](figures/recycler_rebunching_measurement.png)

![BLonD simulation of the longitudinal proton distribution throughout Recycler rebunching](figures/recycler_blond_rebunching.png)
