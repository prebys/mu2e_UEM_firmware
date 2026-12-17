![this image](utca_crate_setup.png)

The diagram shows the original workstation. For the MC-1 bench, use the connections below.

1) On the Dell `mu2euem02`, connect UTC002 `GbE0` and the motherboard Ethernet jack (`enp0s25`) to the private UEM switch. The original workstation used the lower add-in Ethernet port.
2) On the AMC502 card on the right, connect the RS-232 mini-USB cable to the "FPGA RS-232" port, and connect that to the computer.
3) For the MC-1 UEM bench, use the permanent Rigol DG832 connections below. The trigger and analog signal go to different FMC228 modules.

### Permanent MC-1 bench wiring

Confirmed December 17, 2026. Leave the cables in these positions between runs.

| Rigol output | Destination | Purpose |
| --- | --- | --- |
| CH1 | FMC 1 `TRIG IN` | External trigger pulse |
| CH2 | FMC 0 analog input 4 (ADC index 3) | Analog waveform for peak and area tests |

For the v29.12 and v29.14 external-trigger tests, verify mask `0x7f` at `cf00003c` and selector `1` at `cf000078`. On v29.14, also verify `cf0000c0` reads zero so input 4 uses the physical ADC. The normal ADC fast-detect setup uses mask `0xfe`.

**Keep the trigger pulse off CH2.** Older presets and photos may show the cables reversed. With both outputs off, read back the waveform, voltage and load for each channel before enabling either one. The December 16–17 bench tests used a 50 Ω load setting on both Rigol channels. The generator can show HighZ at idle. Its load setting controls the displayed voltage and does not measure or switch the physical termination on the FMC228.

### Other checks

Even if there are no data inputs, just connecting the trigger and turning on the crate can allow for diagnostic tests using the ADC test modes. 

Similarly, even without a trigger input, the ADC can be setup to run on a self-trigger mode. 

An optional final cable can be connected from the "SER" output of the UTC002 control module to a USB port on the PC, which should allow for remote power management of the uTCA cards should the ethernet connection to the crate be lost.
