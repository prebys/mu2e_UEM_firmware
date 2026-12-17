# Take data with the carrier clock

1. SSH to `mu2euem@mu2euem.dhcp.fnal.gov` and open the experiment checkout.
2. With the v29.3 FPGA image already loaded, follow the [carrier clock setup](carrier_clock_setup.md). Run `./code/setup_carrier.sh` before opening Minicom or the receiver.
3. After setup verifies the carrier reference and finishes, open `minicomA` in a separate terminal and run `./udp-recv` from the `socketudp` directory.
4. Once the receiver is listening, enter `stream on` in Minicom. At the end of the run enter `stream off`, then press Ctrl+C to stop the receiver.
5. The file is saved under `socketudp/data/`. From the repository root, run `python3 -m python_analysis.hex_check /absolute/path/to/capture.dat` to inspect it.

Edit [`code/adc_trigger_settings.py`](../code/adc_trigger_settings.py) to change the capture profile. For settings-only updates after setup, stop the run and release Minicom, then run `python3 code/adc_trigger_settings.py` from the checkout root.
