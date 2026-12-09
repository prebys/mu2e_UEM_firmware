# Bench qualification record

All items are open. Use these checks in a separately authorized lab session with a pulse source and an idle UEM crate. Record operator, date, AMC/FMC serials and slot, image and monitor digests, source revision, clock routing, trigger settings, receiver/decoder revision and capture hashes for each image. Retain the same stimulus, wiring and settings for the comparison.

| Check | Evidence required to close |
| --- | --- |
| Build and board identity | Fresh synthesis and bitstream for xc7k420tffg1156-2, selected XDCs, IP licenses, embedded ELF and BRAM mapping. Review setup/hold and pulse width, unconstrained endpoints, exceptions and clock crossings. Compare resource use and disposition each critical warning and new DRC. Associate the installed image with an operator's programming receipt. |
| Monitor and reset | Save the 115200-baud startup transcript and version, identity and register readbacks. Verify repeatable startup across cold and warm resets, including idle stream state. |
| Clock tree and JESD | Compare both MUX readbacks, LMK/HMC lock and measured GMII and fabric clocks against the station profile (nominal 125 and 250 MHz). After each restart check both four-lane ADC groups, lane order, alignment, test-pattern samples and per-lane errors through the capture. Record SYSREF and reset timing where observable. |
| Backplane Ethernet | Verify the UEM lane-0 1000BASE-X PCS/PMA link, interface and error/drop counters before and after a test packet. Record link recovery after reset. |
| Trigger/rearm/CDC | Record scoped input widths, phases and injected pulse count. Exercise masked, external-only, fast-detect-only, coincident, held-high and busy/rearm cases. Compare recognition counter deltas, completed gates and decoded readouts separately. Sweep phase and gate spacing. Investigate missing or duplicate acquisitions using probes at both clocks. |
| Framing and peak arithmetic | Capture a calibrated pulse on each enabled channel with known sample phase, height and integrated area. Include an empty channel, threshold edge, adjacent pulses and gate boundaries. Check sign, time units, channel order, six-word areas, event and subevent numbering, and peak-only format with the frozen decoder. Compare counts and values across images. |
| Capacity and recovery | Exercise operating subevent count and gate length, then bounded bursts near FIFO capacity with backpressure. Record overflow where observable, receiver packet gaps, matched heights/areas and final complete trailer. Repeat after idle and reset. Keep raw capture and settings. |

Register references include trigger mask `cf00003c` and recognition counter `cf000070`. The archived 1.01 banner contains XAUI. Use the actual PCS/PMA and the AMC lane to identify the active link.
