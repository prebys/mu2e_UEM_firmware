# Take data with v29.2

1. SSH to `mu2euem@mu2euem.dhcp.fnal.gov` and open the v29.2 checkout.
2. With the v29.1 FPGA image already loaded, follow the [carrier clock setup](carrier_clock_setup.md). Run `./code/setup.sh` before opening Minicom or the receiver.
3. After setup verifies the carrier reference and finishes, open `minicomA` in a separate terminal and run `./udp-recv` from the `socketudp` directory.
4. Once the receiver is listening, enter `stream on` in Minicom. At the end of the run enter `stream off`, then press Ctrl+C to stop the receiver.
5. The file is saved under `socketudp/data/`. Use `python_analysis/hex_check.py` to inspect it.

To change ADC and trigger settings easily, find the `../code/adc_trigger_settings.py` file and open it and modify the settings at the top of the file. Once you have the settings you want, run the file with `python3 adc_trigger_settings.py`.
