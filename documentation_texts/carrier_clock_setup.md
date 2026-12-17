# Carrier clock setup

Use the v29.3 image with monitor 1.02. This image uses the v29.1 routed FPGA
design and adds the monitor's `setup mux` command. Check `ver` in Minicom if
the loaded monitor is uncertain.
Use the DAQ host `mu2euem` with the crate at `192.168.40.245`, receiver at
`192.168.40.2`, and serial console at `/dev/ttyUSB_FMC228`. Setup uses the
station's existing Conda base Python with pySerial and its network permissions.
A checkout without the `amc502_pll` host utility builds it with `make` and `g++`.

1. Stop the run, close the receiver and release Minicom. Set the run's parameters
   in [`code/adc_trigger_settings.py`](../code/adc_trigger_settings.py) or carry
   over the station's existing profile values.
2. From the checkout root, run `./code/setup_carrier.sh`. It sends `setup mux` over
   serial. The monitor writes and reads back both rows and reports
   `Clock MUX verified.`. The route uses MUX1 port 4 value `40` and port 10
   value `84`. Setup then checks ARP, loads the carrier PLL, and initializes
   the LMK and HMC before the ADCs.
3. The same serial session applies and reads back the final capture settings.
   The monitor prompt gates each command. Setup polls the FPGA seconds counter
   and requires three complete, consecutive frequency measurement windows after
   discarding the first window. On the tested crate both `dclkout0` and
   `dclkout2` settled near 250,010,101 board-relative counts. Setup then verifies
   automatic holdover (`rspi lmk 150` reads `13`), both JESD links, and the UDP
   destination with streaming off.
4. Wait for `FMC0 carrier reference, holdover and capture settings verified`
   and a successful exit. The script records the receiver's settings file
   after all readbacks pass. Start the receiver before enabling streaming.
5. On failure, save the output and leave acquisition stopped. Correct the
   failing stage and rerun setup from the idle state. To restore the prior
   behavior after an approved hardware test, restore the v29.1 image and use
   the established setup from its matching checkout. The [v29.2 procedure](https://github.com/prebys/mu2e_UEM_firmware/blob/v29.2/documentation_texts/carrier_clock_setup.md)
   documents the older setup path.

On the idle crate, the first full v29.3 setup after programming took 6.58 s.
Two warm repeats took 6.97 s and 7.11 s. All three passed the same readbacks.
A short ADC 3 sine capture with an external trigger decoded six complete
acquisitions and 30 subevents with zero warnings. The test used temporary
capture settings and restored the candidate defaults afterward. Confirm the
trigger source, mask and gate for your run. The checked-in defaults select
ADC fast detect (`fe`) and a 300,000,000-tick gate.
