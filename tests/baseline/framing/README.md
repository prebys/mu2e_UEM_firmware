# Framing and peak regressions

Run through the baseline entry point, or set `GHDL` to a GHDL executable and invoke `run.sh` here. `UEM_ROOT` selects an absolute source checkout. The decoder needs Python 3 and uses the same Event and boundary APIs as HexCheck. The HDL uses GHDL with VHDL-2008. Simulations and output words live in a temporary directory.

## Capture reference

`v28_4_subevent.bin` is the 7,840 original bytes at zero-based offset 283 in the archived `data_20260303_134443_2026.03.04_18.40.55.dat` (249,016,575 bytes, SHA-256 `07683b33c59ce61095926d8a303636db922ea4e6e21e6ff2a9f2e1fbc4b55122`). Its host header names `top_fmc228_pcie_v28.4.bit`, 100 subevents, 160 height words, 480 area words, raw length zero and ADC inputs 0–2 enabled. The excerpt starts at the first subevent marker and includes its trailer. The test supplies the outer event delimiters. The excerpt SHA-256 is `e7eaf2f0c4f71e878041db9baf657e645d0809c38bc26a577ac47cbf71b94004`.

This subevent has ID zero and event number 137103. Decoder channels 1–3 each hold 80 heights and 80 areas. Channel 4 is empty. The reference digest covers every height position, nanosecond timestamp and signed height, followed by all six area fields in decoder order, per channel. It was cross-checked independently with little-endian 32-bit record unpacking. The digest uses the unsigned wire words for the two area integrals. The check also verifies that signed aliases preserve those same 32 bits. The suite exercises a synthesized empty second subevent, missing event delimiters and a truncated tail.

## RTL coverage at the original revision

| DUT | Stimulus and result |
| --- | --- |
| sumarea_module | A 25-sample triangular pulse at tick 40, followed by a subthreshold pulse and an out-of-gate pulse. The test locks the baseline output word and cycle of the single height and all six area writes. These values preserve the observed algorithm. |
| event_module | Replay the captured peak stream and then a four-channel empty stream with gaps in the write strobe. Compare every output word, acquisition/subevent numbering and the production decoder result. Strict GHDL 5.0.1 rejects the constant initialized from `inevn_submax`. Relaxed elaboration assigns zero. The fallback therefore tests two independent single-subevent acquisitions (2,004 words). A DUT supporting strict elaboration must also pass a two-subevent acquisition (2,002 words). |
| peakdata_stream | Self-checking short responses cover descending request order 3 to 0, channel labels, selected data, valid, trailers and done. A legal six-word response hits the existing `count` range check before completion. |
| peakfinding | One preloaded height and area record exercise headers, valid gating, payload order and trailers with one-cycle FIFO read-response models. A nonzero height read count hits the existing `count` range check. The FIFO models isolate readout and do not qualify the generated FIFO IP or its clock crossings. |

`XFAIL` identifies each exact known failure. The harness inspects the diagnostic and source for the failing decrement or elaboration issue. Once a DUT runs beyond that point, its complete scoreboard must pass. Full digitizer-to-UDP operation, multi-subevent control on hardware, FPGA FIFO implementation and calibration require separate evidence.
