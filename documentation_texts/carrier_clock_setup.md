# Carrier clock setup

This host setup uses the v29.1 FPGA image. The bench image SHA-256 was
`614973a9f54f3e589674daed842b676c4c631234f937775f683f0373d410ccdd`.
Use the DAQ host `mu2euem` with the crate at `192.168.40.245`, receiver at
`192.168.40.2`, and serial console at `/dev/ttyUSB_FMC228`. Setup uses the
station's existing Conda base Python with pySerial and its network permissions.
A checkout without the `amc502_pll` host utility builds it with `make` and `g++`.

1. Stop the run, close the receiver and release Minicom. Set the run's parameters
   in [`code/adc_trigger_settings.py`](../code/adc_trigger_settings.py) or carry
   over the station's existing profile values.
2. From the checkout root, run `./code/setup.sh`. It writes and reads back each
   MUX row over serial, checks ARP before loading the carrier PLL, and initializes
   the LMK and HMC before the ADCs. The carrier route uses MUX1 port 4 value
   `40` and port 10 value `84`.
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
   failing stage and rerun setup from the idle state, or use the established
   setup from its separate checkout. The [v29.2 procedure](https://github.com/prebys/mu2e_UEM_firmware/blob/v29.2/documentation_texts/carrier_clock_setup.md)
   documents its own rollback command.

The carrier route and automatic holdover were bench-tested on v29.1.
This combined setup sequence has been verified offline and still needs a
post-programming checkout on the idle crate before beam use.
