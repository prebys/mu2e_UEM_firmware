See [verified bitfile checksums](checksums.json) for the archived images and observed rebuilds. `file_sha256` hashes the whole .bit file, including its header. `payload_sha256` hashes the configuration bytes carried by the .bit file. The rebuild records give the source commit, machine, operating system, Vivado version, and build configuration.

top_fmc228_pcie_newAlgPeak_v7.bit:
	Renamed from "top_fmc228_pcie_newAlgPeak_v7.bit"
	Minh's original bitfile.
	top_fmc228_pcie;UserID=0XFFFFFFFF;COMPRESS=TRUE;Version=2016.2 b 7k420tffg1156 c 2021/04/15 d 	21:21:38

------------------------------

top_fmc228_pcie_v1.bit: 
Should be default file with no modifications
top_fmc228_pcie;COMPRESS=TRUE;UserID=0XFFFFFFFF;Version=2016.2 b 7k420tffg1156 c 2024/07/03 d 	14:08:51

top_fmc228_pcie_v2.bit:
Only has modification in ignoring fifo_ready signal when tm_r = "0001" to send ADC data
top_fmc228_pcie;COMPRESS=TRUE;UserID=0XFFFFFFFF;Version=2016.2 b 7k420tffg1156 c 2024/07/10 d 	11:03:08

top_fmc228_pcie_v3.bit:
Should be same as v1
top_fmc228_pcie;COMPRESS=TRUE;UserID=0XFFFFFFFF;Version=2016.2 b 7k420tffg1156 c 2025/02/10 d 	12:29:21

top_fmc228_pcie_v4.bit:
Not sure why this was regenerated, but it was probably from the "minimal" branch of the project
top_fmc228_pcie;COMPRESS=TRUE;UserID=0XFFFFFFFF;Version=2016.2 b 7k420tffg1156 c 2025/02/12 d 	16:09:05

# ##############
Other than the date strings in the beginning (shown), the rest of the bitfiles for v1, v3, v4 are 100% identical, as well as to Minh's original file
# ##############

v5:
Removed peakfinding module

v6:
Peakfinding still gone
Added "DataLength" event to show how many ADC will be sent
Added lower two bytes of remaining ADC count into the two unused bytes of f1f2f3f4

v7: 
Same as v6, + changed format of SendDataLength to start with "ffaa"
Also, "count" variable is changed from adc_data_length to adc_data_length + 1

v8:
Trying to fix problem with some subevents reading like 1.244 for first subevent
Set "sumarea_rden" to 0 in SendDataSum_wait

v9:
v7 + Redid the way I removed peakfinding to hopefully avoid error with FF FF FF FF duplication at start of UDP packets

v10:
v7 + Reverted peakfinding to v1

v11:
I *think* it's the original bit file, normal peakfinding, normal adc event buffer, but just with the adc trigger bug fixed with second counter. Something is wrong with this bitfile, for some reason ./setup never works with this bitfile.

v12:
Bitwise exactly same as v1.

v13:
v1/v12 + Readd negative overflow fix. Lots of duplicate FF FF FF FF errors with trigger_offset at 7fcad80 or 0

v14:
v1 + if (delay_count > x"00000000") then delay_count <= delay_count - 1; end if;

v15: 
4/26/2025  Simplified peakfinding files a bit by removing comments and also converting data latches to sample arrays (completely failed! programmign fpga worked but couldn't run ./setup)

v16:
4/28/2025  Undid changes above to peakfinding modules. 
Seems I've accidentally recreated v13. I didn't mean to include the overflow fix.

v17:
4/29/2025  Removed overflow fix, and removed all comments and old code from peakfinding. Result is v01.

v18: 
5/17/2025: Converted sumarea_module.vhd to use new functions for all logic and a convenient loop. However, inserted improper threshold setting.  

v19: 
5/17/2025: Fixed threshold bug from previous version.

v20:
5/19/2025: Changed .elf file for minicom window to fix rspi/wspi spacing bug

v21:
5/21/2025: Added triangle wave test mode to adc_buffer file for testing peakfinding

v23:
7/08/2025: Updated to new peakfinding algorithm with fixed timing
Maybe failed to be programmed to FPGA? 

v24:
7/09/2025: Arbitrarily refactored some parts of sumarea_module, now trying again

v25: 
12/01/2025 (approximately)
Tried to change adc_trigger.vhd to require sequential high samples to avoid the single-bit error ADC samples, but it gave weird results, undone in next version

v26: 
12/15/2025: Undid v25, added trigger counter to count the number of triggers detected and it gets sent to cf00_0070, you can use peek cf000070 to read it (hopefully?)

v27.0
12/22/2025: Redo timing logic with sumarea peak counts so it only counts down when there is valid FIFO data

v27.1
12/22/2025: Revert 27.0 (data would not send), increase RAM sizes of peakhigh and sumarea FIFOs to allow 50 peaks per subevent for 100 subevents

v27.2
02/16/2026: Further increase RAM size of sumarea_fifo from 32768 x 32 bits to 65536 x 32 bits. Max number of peakarea events increases from 5,461 to 10,922 peaks. Max amount of peak height events is unchanged from 27.1 at 16,384 peaks allowed.

v27.3
02/24/2026: *Disable* seemingly unused files in Vivado project, compile and check to see if code still works. (bitfile programming and minicom worked)

v27.4
02/24/2026: *Disable* unused IPs

v27.5
02/26/2026: *FULLY REMOVE* unused IPs and HDL files all from project
* Note, v27.2, 27.3, 27.4, 27.5 are all bitwise identical

v28.0
02/26/2026: Remove raw data events from FPGA event chain to reduce UDP packet size
This version also finally fixes the timing issues in the FPGA design coincidentally
** This bitfile seems to fail sending events. It programs but my solution for taking the events out was naive I think.

v28.1
02/27/2026: Maybe fix one of the problems from v28.0, but I think I forgot to fix one problem.
Also: remove card1 from the file. I suspect this will have problems too but we'll see.
** Didn't work

v28.2
02/27/2026: Continue trying to fix the project with the removal of raw data and card1 modules.

v28.4
02/27/2026: Removed raw ADC waveforms from the UDP packets and removed support for the second FMC228 card. UDP readout now sends peak heights and areas from card 0 only. Confirmed working on the FPGA.

v29
12/11/2026 — `top_fmc228_pcie_v29.bit` adds the external trigger jack selector from firmware commit `ff01336`. With acquisition idle, `poke cf000078 0` selects the accelerator on FMC 0, the power-up default. `poke cf000078 1` selects the test generator on FMC 1. Use `peek cf000078` to verify the selection and mask `cf00003c = 7f` to enable external triggering. FMC 0 records the data for either selection.
Vivado 2016.2 completed synthesis, routing and bitstream generation on `mu2euem`. Routed timing for constrained paths passed with +0.047 ns setup slack and +0.043 ns hold slack. Bench qualification is pending.
