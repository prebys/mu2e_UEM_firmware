In [src/sdk](../vivado_project/src/sdk) you can find the following files:

```
monitor_fmc228_pcie.c
monitor_amc502_fmc228.c
monitor_fmc228_pcie_orginal.c
monitor_amc502_fmc228_original.c             
monitor_amc502_fmc228_original_Nov11_2019.c  -- 1420 lines, all four files up top here are the same

monitor_fmc228_pcie_v2.c                     -- 1514 lines, add adc2/adc3 to rspi/wspi function compared to Nov11
monitor_amc502_fmc228_Nov24.c                -- 1845 lines, add adc2/adc3 compared to above
monitor_amc502_fmc228_new.c                  -- 1833 lines, add lmk/hmc cards to setup/rspi/wspi compared to above
```
The first five are all the same. The Vivado project uses `monitor_amc502_fmc228.c` and the generated 
`monitor_amc502_fmc228.elf` file. This document is how to make that file. 

1. Open Xilinx SDK (it's possible your installation of Vivado does not come with this)
2. Open Xilinx Tools > XMD Console
3. Navigate to [`src/sdk/monitor_amc502/Debug`](../vivado_project/src/sdk/monitor_amc502/Debug)
4. Run `make -f makefile clean all`
5. It should re-generate you a `monitor_amc502_fmc228.elf` file

If you want to try loading the project into the SDK program, it's important to disable "auto-build makefile" in the 
project settings, because otherwise it will try to build the project using the wrong makefile. I had to import the 
project, then change the setting, then use PyCharm to revert the project to the original state since importing the 
project to access the project settings changed the project files.

Then load that generated `monitor_amc502_fmc228.elf` file into the Vivado project and reassociate it with the 
microblaze IP instance.

## Build the selected monitor from a terminal

Use SDK 2016.2 with its MicroBlaze tools on `PATH` and an isolated checkout.
The Makefile links the repository's standalone 5.5 BSP libraries. If the
generated `microblaze_I/include` directory is missing, recover it from
`9914dbef7054b395e90a8649eb0d3a52024a566d`. That archive uses the same hardware
definition and BSP settings.

```bash
git archive 9914dbef7054b395e90a8649eb0d3a52024a566d \
    mu2e_UEM_firmware.sdk/standalone_bsp_0/microblaze_I/include |
    tar -x --strip-components=2 -C vivado_project/src/sdk/standalone_bsp_0
cd vivado_project/src/sdk/monitor_amc502/Debug
make -B -f makefile monitor_amc502_fmc228.elf
cp monitor_amc502_fmc228.elf ../monitor_amc502_fmc228.elf
```

The copy goes to the ELF path selected by the Vivado project. For a
monitor-only image, Vivado 2016.2 UpdateMEM takes the matching routed bitfile
and its `.mmi`, the new ELF, and processor path `mcs_imp/U0/microblaze_I`.
Verify the baseline by applying its original ELF and comparing configuration
payload bytes. After inserting the new ELF, applying the original ELF to a
scratch copy should reproduce the baseline payload again.
