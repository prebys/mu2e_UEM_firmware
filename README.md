This repository documents the Xilinx Vivado project required to run the FPGA in the Vadatech microTCA crate. Historical firmware notes: https://eprebys.faculty.ucdavis.edu/mu2e-uem-microtca-firmware-notes/

For the March 2026 ghost-bunch results and downloadable paper figures, see [Mu2e ghost bunches at IPAC 2026](documentation_texts/ipac2026/README.md).

## Vivado 2025.2 migration

[Download v31.0.0](https://github.com/prebys/mu2e_UEM_firmware/releases/tag/v31.0.0) · [Compare v30.0.0 with v31.0.0](https://github.com/prebys/mu2e_UEM_firmware/compare/v30.0.0...v31.0.0) · [Build and test instructions](migration/vivado-2025.2/README.md)

The GTX build on `main` is [v31.0.1](migration/vivado-2025.2/README.md). It keeps the v31.0.0 HDL and changes the build ID and post-route optimization. Build `6b24779d` passed constrained setup by 152 ps and was used for RF-triggered data taking. The downloadable v31.0.0 build `6b24379d` passed by 2 ps and completed 36 signal-generator acquisitions. Both use a native eight-lane GTX receiver. On-board replay remains unverified.

To run the full offline migration checks, choose an unused output directory outside the checkout and run `python3 -B migration/vivado-2025.2/regression.py offline /var/tmp/uem-regression`.

## Vivado 2016.2 firmware baseline

[Download v30.0.0 and its checksums](https://github.com/prebys/mu2e_UEM_firmware/releases/tag/v30.0.0). This build combines the pipelined peak detector, FIFO recovery, RAW4 and input 4 replay using the original JESD PHY. Replay is disabled by default. This prerelease met constrained timing with 132 ps of setup margin. Live testing of this bitfile remains open. Review the asynchronous FIFO reset and clock crossing warnings in the release notes before hardware qualification.

**Check older downloads by hash.** The initial v30.0.0 download was a Vivado 2025.2 image. That image is now [v31.0.0](https://github.com/prebys/mu2e_UEM_firmware/releases/tag/v31.0.0). All three images report v29.14, monitor 1.05, data format 2 and capabilities `000003ff`. Distinguish the files by the build ID and SHA-256, even if the name looks correct.

| Image | Vivado | Build ID | Whole-file SHA-256 |
| --- | --- | --- | --- |
| v30.0.0 | 2016.2 | `6b2472e0` | `5016c6184e43779e392a3adb1305e63c7f991aa2cafe5a2db88229d1e25c47f3` |
| v31.0.0 | 2025.2 | `6b24379d` | `655e4c6fa2096d9fca0ba85b0e22d4ca925e67868711d4b37fc28c0b5664d385` |
| v31.0.1 | 2025.2 | `6b24779d` | `360d62f65482c8af0c5d97a1f436c75424e910afec275c2e389e024944ff73ea` |

Use the file and `SHA256SUMS` from the same release. In a deployment manifest set `uem_firmware` to `v29.14`, use the published filename, build ID and source commit from that release, and pin the installed receiver hash. For an older download with build `6b24379d`, use the v31.0.0 release bundle for future deployments. The programming receipt must match the actual image and filename. Preserve existing records of earlier deployments. Captures preserve the identity from the board.

### Reproduce the 2016.2 configuration

Use the v30.0.0 tag in a fresh export of `vivado_project/`. In the temporary XPR only, omit the three `PreStepTclHook` attributes referencing the absent `single_thread_param.tcl`. Leave the scoped monitor ELF, constraints and IP versions intact. With Vivado 2016.2 and a Kintex-7 license, open `project_dir/mu2e_UEM_firmware.xpr`. Before resetting synthesis, set the following generics. The legacy batch script alone uses the defaults.

```tcl
set build_id [clock seconds]
set_property generic [list experimental_gate_ack=true uem_build_id=$build_id use_recycled_v2=true use_sample_replay=true] [get_filesets sources_1]
update_compile_order -fileset sources_1
```

Use a unique positive 31-bit build ID. Check the routed nets, constrained setup, hold and pulse width, CDC report, 16 replay RAM blocks and scoped monitor before writing the bitstream. A rebuild has its own identity and needs separate verification.

## Offline firmware checks

From the repository root with Python 3, Bash, GHDL and a C compiler, run the project checks and focused simulations below. The [historical reference suite](tests/baseline/README.md) uses an older firmware revision.

```sh
bash tests/baseline/contracts/run.sh --current
python3 -B -m unittest discover -s tests
bash tests/sim_replay/run.sh --rtl-only
python3 -B tests/sim_replay/depth.py
python3 -B tests/sim_recycled/run.py --pipelined-v2
```

For help installing ROOT and Vivado on AlmaLinux, see [this page](documentation_texts/software_installation_tips.md).

The original state of this repository as it was left by Minh on the UEM computer before the recompiling and reformatting can be found in the [original-minh branch](https://github.com/prebys/mu2e_UEM_firmware/tree/original-minh). 

Minh's original instructions for operation of the Vadatech crate are found in [Mu2e-doc-40514](https://mu2e-docdb.fnal.gov/cgi-bin/sso/ShowDocument?docid=40514).

For a list of ways to contribute / a to-do list, see the [to_contribute](documentation_texts/to_contribute.md) page.


## Programming the FPGA
Two methods. First, using SSH to upload the bit file directly. This can be done in a typical SSH session without VNC:
1. Navigate to [`/disk2/mu2e/mu2e_UEM_firmware/socketudp/`](socketudp)
2. The [uploader](socketudp/fpga_upgrade) accepts a bitfile path. With no argument it uses the station build at `/disk2/mu2e/mu2e_UEM_firmware/mu2e_UEM_firmware.runs/impl_1/top_fmc228_pcie.bit`.

Second method, the old method, using VNC to open Vivado and program the bit file through the Vivado hardware manager:
1. Connect to `mu2euem@mu2euem.dhcp.fnal.gov` via [VNC](documentation_texts/vnc_instructions.md) (ask someone for device password).
2. In one terminal window, type the command `minicomA` to open a minicom terminal window.
3. In a new terminal window, navigate to `/disk2/mu2e/mu2e_UEM_firmware/` (this is the location of the base directory of this GitHub repository on the mu2euem device).
4. Run the command `vivado mu2e_UEM_firmware.xpr`. A Vivado window should open up. (Trying to open Vivado through SSH is unusably slow, which is why we need to use VNC).
5. Go to `Hardware Manager` ⇨ `Open Target` ⇨ `Auto Connect` ⇨ `Program Device` ⇨ Choose the approved image for the target. See the [bitfile history](bitfiles/bitfile_notes.md).
6. In the `minicomA` window, once the programming is finished, a message should pop saying "Purdue debug monitor 1.00 - AMC502+XAUI+FMC228(1) version.", and you should be able to start typing into the minicom window.

As a potential third method, one can run Vivado in TCL command line mode and program it remotely through that. Here is someone's GitHub project of [them doing this](https://github.com/HackerFoo/nitefury-popr/blob/master/scripts/program.tcl).

## Configuring FPGA registers for data taking

The established [setup script](code/setup.sh) retains the interactive MUX loop and calls [the original ADC profile](code/adc_trigger_settings_original.py) through [setup_fmc228.sh](code/setup_fmc228.sh). Keep using the installed procedure and settings for routine runs.

The following steps apply only to the separate v29.3 carrier-clock procedure.

1. On `mu2euem`, start with the matching v29.3 FPGA image already loaded. Stop acquisition and close Minicom before setup so the script can read the serial monitor.
2. From the checkout, run [`./code/setup_carrier.sh`](code/setup_carrier.sh). It selects the carrier's 10 MHz reference for FMC0, then applies and verifies the capture profile.
3. Wait for `FMC0 carrier reference, holdover and capture settings verified` and a successful exit before starting the receiver. See the [carrier setup procedure](documentation_texts/carrier_clock_setup.md) for requirements and recovery.

## Taking data
Assuming you've properly [programmed the FPGA](#programming-the-fpga) and [set up the configuration registers](#configuring-fpga-registers-for-data-taking), you can take data using the [`./udp-recv`](socketudp/udp-recv.c) program.

1. In the `/socketudp/` directory, run [`./udp-recv`](socketudp/udp-recv.c).
2. In the `minicomA` window, an important configuration is `stream off` or `stream on`. This determines whether the uTCA crate will be sending data over UDP. By default, it is off. Once the `udp-recv` file is open and waiting for data, type `stream on` in the minicomA window. After a second or two, data events should start filling the screen. If nothing comes in, check the [debugging help file](documentation_texts/debugging.md) for potential debugging steps.
3. Once you're done taking data, FIRST type `stream off` then `Ctrl+C` to stop data taking in the `/socketudp/` window. Ending the data-taking while stream is still on could result in a final corrupted data event.

## Plotting data

### Using ROOT files
- Run `make clean` and `make` in the directory: [`/FMC228_v4/`](old_files/FMC228_v4)
- Inside [`FMC228_v4/convertFMC228`](old_files/FMC228_v4/convertFMC228): [`./read_binary_FMC228_longpeakfinding_v6 <path to input root file> <path to output> <no. of events>`](old_files/FMC228_v4/convertFMC228/read_binary_FMC228_longpeakfinding_v6)
- To read this tree and plot several things : [`ShowProf_rawevent1.C`](old_files/FMC228_v4/macros/ShowProf_rawevent1.C) inside [`/FMC228_v4/macros/`](old_files/FMC228_v4/macros).

### Using `hex_check.py`
From the repository root, run `python3 -m python_analysis.hex_check` to decode the capture selected in [hex_check_config.py](python_analysis/hex_check_config.py). The default expects the March 2026 file in `socketudp/data/`. To select another capture, pass its absolute path as the first argument. The command prints the acquisition and warning counts.

## Other misc. info
#### IP addresses:  
- `192.160.40.02`: network box utc-002 / mu2euem computer ip
- `192.168.40.245`: fmc-228 utc-002
- `192.168.16.1` / `192.168.40.250`: vtipmi
- `192.168.40.252`: amc502A (currently on the right)
- `192.168.40.253`: amc502B (currently on the left)

#### Current signal generator settings:  
- TTL pulse: 3.3 Vrms, 40ms period, negative pulse, 0.001% duty cycle
- DC ramp, -2.5V to +2.5V, 500μs period

#### Current physical crate port setup:
- PMT 1 → μTCA 1
- PMT 2 → μTCA 2
- PMT 3 → μTCA 3 / Scope 3
- DC Ramp → μTCA 4
- RF Pulse → μTCA Trig
- RF6 Trigger → Scope 4

#### Configurable bit options and their current settings:
For the carrier procedure, use [code/adc_trigger_settings.py](code/adc_trigger_settings.py) to configure the FPGA and ADC settings. The register values below are examples from earlier runs. Running [code/setup_carrier.sh](code/setup_carrier.sh) applies and reads back that profile after the clock and ADCs are initialized. See [carrier clock setup](documentation_texts/carrier_clock_setup.md) for the full procedure.
- `cf00003c` = `0x7f` (accelerator trigger, using “trigger in” input)
- `cf000044` = `0x7fcad80` (trigger time offset)
  - How long to wait after trigger to start taking data; shorter time means more events happen more quickly
- `cf000048` = `0x64` = 100 (raw waveform length in number of packets)
  - Minh had defaulted this setting to `0x01` which resulted in *zero* raw data sent. 
  - Each network packet sent contains two raw data events, so a setting of 100 means 100 network packets which means 200 samples (200ns). Also with a setting of 100, only 198 data points come through, so looks like it's `2(n-1)`.
- `cf00004c` = `0x13` = 19 (max subevn)
  - How many subevents to record per event
  - Minh's setting of 0x1d (29) had subevents being cut off by new events before they could finish around 24~26 subevents
- `cf000038` = `0x00000001` (ADC CSR buffer)
  - Setting the second-highest byte here is what controls testmode settings. For example, setting it to `0x01000001` would output a "checkerboard" pattern through the ADC. See [testmode settings](#testmode-settings) for more info on testmode possibilities.

#### Testmode settings
Testmode settings are defined in the [adc_buffer_streamer.vhd](https://github.com/prebys/mu2e_UEM_firmware/blob/ada1936a3941501a399a5fa5aaa5d0d2bbe46b55/mu2e_UEM_firmware.srcs/sources_1/adc_buffer_streamer.vhd#L330-L347) file. They can be set by setting the second-highest bit of the ADC CSR buffer setting. For example, `poke cf000038 01000001` (`01000001` is an 8-byte hex value, not 8-bit binary).

To summarize,
- `0000`: Sends actual ADC data (testmode off, standard operation).
- `0001` (`0x1`): "checkerboard" pattern: alternates between `0xAAAA5555` and `0x5555AAAA` every clock cycle.
- `0010` (`0x2`): Permanently sends `0xFFFF0000`.
- `0011` (`0x3`): Sends one `0` bit and then 31 bits of random data every clock cycle.
- `0101` (`0x5`): Sends 17 bits of `0` and 15 bits of random data every clock cycle.
- `1001` (`0x9`): Sends the value of the variable `count`, which is defined as the value of `data_adc_length`, which shows the amount of raw_data packets that are left to be sent.
- All other testmode options will send `0xF8F8F8F8`.

Input the desired hex value into the second-highest bit in `cf000038`, so for example, `05000001` or `09000001`.

#### Trigger settings
Set the trigger mask by doing in the `minicomA` window: `poke cf00003c <mask setting`. The current default is `poke cf00003c 7f` to take input from the external trigger only. 

See more info about the trigger system in [`trigger_settings.md`](documentation_texts/trigger_settings.md).

#### ScorpionWare System
With ScorpionWare, you can power-cycle the FMC card remotely. 

1. On the mu2euem computer, type `sysmanager` in any directory. A new window should open.
2. One of the options should be for a "carrier" called uTCA. If it's not there, add a new carrier with ip address 192.168.16.1.
3. When logging in, leave username/password boxes *blank*.
4. To power-cycle the FMC card, click on it in the program and click "deactivate" then "activate". There are other options for restarting, but I'm not sure what they do.

After power-cycling the card in ScorpionWare, you'll have to [reprogram the FPGA firmware](#programming-the-fpga) and re-do [setup](#configuring-fpga-registers-for-data-taking).
