# v29.2 carrier clock setup

v29.2 is a host setup release for the existing v29.1 FPGA image. The bench
image SHA-256 was
`614973a9f54f3e589674daed842b676c4c631234f937775f683f0373d410ccdd`.
Use the DAQ host `mu2euem` with the crate at `192.168.40.245`, receiver at
`192.168.40.2`, and serial console at `/dev/ttyUSB_FMC228`. Setup uses the
station's existing Conda base Python with pySerial and its network
permissions. A checkout without the `amc502_pll` host utility builds it with
`make` and `g++`.

1. Stop the run, close the receiver and release Minicom. Set the run's
   parameters in [`code/adc_trigger_settings.py`](../code/adc_trigger_settings.py)
   or use the station's existing settings in that file.
2. From the v29.2 checkout root, run `./code/setup.sh`. It writes the final MUX
   rows once over serial and reads them back. It loads the carrier PLL and
   calls `setup lmk`, `setup hmc`, `setup adc0` and `setup adc1` individually,
   keeping the carrier route in place.
3. Wait for `FMC0 carrier reference and loss-of-lock holdover verified` and
   a successful script exit after the ADC settings have been applied. The
   carrier route uses MUX1 port 4 value `40` and port 10 value `84`. Both LMK
   loops should report locked and both FMC0 JESD links should be ready. On the
   tested crate, `dclkout0` and `dclkout2` settled near 250,010,101
   board-relative counts. `rspi lmk 150` should read `13`, enabling automatic
   holdover if PLL1 loses lock. Confirm `stream` is off before starting the
   receiver.
4. If setup fails, save its output and keep acquisition stopped. Run
   `./code/setup.sh original` on the idle crate to restore the previous setup.
   This path uses the installed `amc502_mux` and `amc502_pll` binaries, which
   can be built with `make -C code amc502_mux amc502_pll`. Check for stream
   off, PLL2 lock and PLL1 holdover before using that setup.

The original UDP MUX utility prints the switch state before writing it. The
second invocation's readback was therefore the check on the first
invocation's write. The [archived timeout](improper_mux_config.md) shows missing
UDP replies and invalid `ff` readbacks. It leaves open why the replies timed out
and whether the write took effect during that exchange. The v29.2 default
checks the serial readback after each write and exits on a mismatch.

The carrier route and automatic holdover were bench-tested on v29.1.
The one-pass sequence in this release was verified offline and still needs
an idle-crate check before beam use.
