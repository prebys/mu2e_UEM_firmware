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

## Same-board comparison of Vivado 2016.2 and 2025.2 images

Both checks are open. Run the 2016.2 reference twice from the same reset and setup sequence to establish repeatability, then apply that sequence to the 2025.2 candidate on the same board. Keep the full transcripts and raw captures from all runs.

### FPGA snapshots at four state transitions (proposed)

Reserve a new, read-only region of the monitor's address space. Give each checkpoint a fixed slot. The FPGA captures internal buffer and control values once when it reaches that checkpoint and retains them through the rest of the run. An operator can then read all four with one `dump`, even if transmission lasted only a few clocks. Both test images need the same recorder RTL, address map and field definitions.

| Slot | Capture point in a one-event test | Examples of values to compare |
| --- | --- | --- |
| 0 · Idle after loading | First defined idle cycle after FPGA startup, before the monitor writes acquisition settings. Capture automatically at startup. | Documented power-up values of buffer controls and idle flags in domains already clocked. |
| 1 · Configured, waiting for stream on | On a setup-complete marker after the last profile write, while stream 0 is disabled and acquisition is idle. | Latched trigger mask, delay, subevent limit, peak threshold, readout lengths and stream-enable bit. |
| 2 · Sending data | While stream 0 owns Ethernet TX, when its UDP transmitter takes the first event payload byte from the packet buffer. | Actual payload byte, latched packet length and a payload-valid indication. The first byte of the event header is `0xff`. |
| 3 · Idle after sending | After GMII TX enable falls at the end of the test event's final Ethernet frame, the stream queue has drained and the event builder and transmitter have returned to idle. | Latched last event word (expected trailer `0xfcfcfcfc`), idle/queue flags and packet-loss delta. |

Define the word offsets, field meanings and expected bits for each slot. Include a layout version and a valid bit per slot. Publish each valid bit only after its data are stable, and preserve the boot slot across routine setup resets. Capture multi-bit fields in their own clock domain and transfer the frozen record with a handshake. For slot 3, remember that the final frame was actually sent. An empty queue can also occur before the trigger or between packets.

Use the same fixed stimulus and setup on every run. Compare each valid slot against its expected values, then compare the repeated 2016.2 dumps and the 2025.2 dump. A missing slot fails the checkpoint. Only assert bits with a defined value at that phase. An unwritten FIFO location has no meaningful expected sample. Verify the recorder with the same one-event simulation in both builds and cross-check the captured payload and trailer against the host capture.

### ADC pattern through the DAQ

Select a repeatable AD9234 pattern that should produce a known, nonempty peak record under the chosen threshold and gate. Use a fixed number of externally supplied bench triggers and establish the pattern phase relative to the trigger. Record the ADC test register, channel selection, trigger count and expected event/subevent counts. The converter test selector is at SPI register `0x0550`. The JESD selector at `0x0573` controls a separate injection point. Run one source at a time.

Capture the UDP payloads on `mu2euem`, preserve datagram boundaries, and check for loss, duplication and truncation. Compare the complete FPGA event stream byte for byte for repeatable inputs, including framing, channel order, peak heights, areas and relative sample times. Report the first differing event, word and bit. Compare host metadata separately. If a field demonstrably varies between reference repeats, retain its original value and give it an explicit check (e.g., event IDs advance by one from each run's starting ID). An unrepeatable payload leaves exact equality unverified.

### FPGA-generated patterns

In the baseline's active card-0 [FMC interface](../../vivado_project/src/hdl/fmc228_interface.vhd), the `adc_buffer_streamer` instance and its checkerboard/ramp selector are commented out. The CSR still stores and returns the selector. On an image with that streamer enabled, compare its expected raw pattern at the receiver as a separate output-path check. Use the upstream ADC pattern to exercise peak finding on this baseline.

The [embedded monitor](../../vivado_project/src/sdk/monitor_amc502/src/monitor_amc502_fmc228.c) also provides a link-only control. Its first `send` after monitor startup writes a 64-byte UDP payload containing `A` through `Z` twice, followed by `A` through `L`. Check those bytes on the host independently of the acquisition stream.
