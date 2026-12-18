# Event Chain Metadata

This document describes Mu2e firmware event words in the order used by the [frame parser](event_utils.py) and [decoder](hex_check_classes.py).

The parser reads the stream as a sequence of 32-bit words. Each word is shown below as an 8-hex-character regex pattern.

Conventions:

- `.` means any hex character
- each pair of hex characters is one byte
- `........` means one unconstrained 32-bit word
- names like `peak_area_data_1` match the symbolic event names from the parser

## Top-Level Event Chain

### `begin_event`

- Regex: `ffffffff`
- Meaning: start of one event
- Next: `begin_event`, `begin_sub_event`

### `begin_sub_event`

- Regex: `00ffffff`
- Meaning: start of one subevent inside the event
- Next: `byte_order`

### `byte_order`

- Regex: `f4f3f2f1`
- Meaning: byte-order marker
- Next: `fmc228_number`

### `fmc228_number`

- Regex: `..ccccfc`
- Meaning: FMC228 card identifier word
- Next: `sub_event_number_evn`

### `sub_event_number_evn`

- Regex: `........`
- Meaning: subevent number
- Next: `event_number_evn`

### `event_number_evn`

- Regex: `........`
- Meaning: packet serial on current firmware, incremented for every subevent
- Next: optional raw section, then `begin_peak_data`

## RAW1 and RAW4

The first section starts 20 bytes after `begin_sub_event`. Only subevent zero
can carry a window. An acquisition with raw disabled goes straight to peaks.

| Little-endian field | RAW1 | RAW4 |
| --- | --- | --- |
| Marker | `0x52415731` | `0x52415734` |
| Descriptor bits 31–16 | Actual groups, 0–512 | Actual groups per ADC, 0–128 |
| Descriptor bits 15–0 | Physical ADC index, 0–3 | Exactly `0x000f` |
| First tick | Requested unsigned tick | One common requested tick |
| Samples | One ADC block | Four contiguous blocks in ADC order 0, 1, 2, 3 |
| Trailer | `0xfefefefe` | One `0xfefefefe` after all four blocks |

Each block contains four signed 16-bit samples per group, oldest lane first.
Advance by the declared length even when samples resemble event markers.
An early gate end can shorten all four blocks to the same length, including
zero. The peak section retains its separate ADC order of 3, 2, 1, 0.

For closed files use [CaptureSettings](capture_file.py) and consume
`decoded_events` through the end of the file. RAW4 requires format 2,
an assigned build and a bitfile SHA-256. The accepted firmware and capability
pairs are v29.11 with `000000ff` and v29.14 with `000003ff`. The latter is
the identity reported by v30.0.0, v31.0.0 and v31.0.1. Use the build ID and
SHA-256 to distinguish them. The header must include `Raw ADC Enabled` 1, `Raw ADC Channel` 0, `Raw ADC Channel Mask` 15,
`Raw ADC First Tick`, requested `Raw ADC Groups` per ADC and `Raw Data Length`
equal to that request minus one. RAW1 omits the mask. The low-level
`Event(..., data_format=2)` decoder alone cannot establish file provenance.

`SubEvent.raw_windows` contains zero, one or four windows in physical ADC order.
`SubEvent.raw_window` is populated only for RAW1. Each `ChannelData.raw_window`
points to that channel's window. In the [ROOT export](export_hex_check_data.py)
RAW4 uses schema 4, adding `events.raw_adc_channel_mask`. The selector remains
zero and `raw_groups` is the actual count per ADC. Schema 3 remains in use for
other files. In `raw_samples`, `channel_number` is ADC index plus one and
`raw_transport` retains every signed bit. The sample index resets for each ADC.
Time in ns is `(4 * raw_first_tick + sample_index) * raw_sample_period_ns`.

## Legacy Raw Data Chain

### `begin_raw_data`

- Regex: `fdfdfdfd`
- Meaning: start of the raw-data section
- Next: `byte_order2`

### `byte_order2`

- Regex: `f4f3f2f1`
- Meaning: byte-order marker for raw data
- Next: `event_number_evn2`

### `event_number_evn2`

- Regex: `........`
- Meaning: repeated event number in the raw-data block
- Next: `channel_header`

### `channel_header`

- Regex: `fafa..fa`
- Meaning: start of one raw-data channel block
- Next: `waveform`

### `waveform`

- Regex: `ffff....`
- Meaning: waveform-related header word
- Next: `fragment_trig_mask`

### `fragment_trig_mask`

- Regex: `0000....`
- Meaning: fragment trigger mask
- Next: `stat`

### `stat`

- Regex: `........`
- Meaning: status/statistics word
- Next: `status_word`

### `status_word`

- Regex: `........`
- Meaning: status word
- Next: `bco_low`

### `bco_low`

- Regex: `........`
- Meaning: low bits of the BCO counter
- Next: `bco_high`

### `bco_high`

- Regex: `........`
- Meaning: high bits of the BCO counter
- Next: `data_length`, `end_of_channel`, `raw_data`

### `data_length`

- Regex: `....aaff`
- Meaning: raw-data length word
- Next: `end_of_channel`, `raw_data`

### `raw_data`

- Regex: `........`
- Meaning: raw ADC data word
- Next: `end_of_channel`, `raw_data`

The current parser comments describe three decoding modes for raw ADC words:

- `s12`: two signed 12-bit ADC values plus count bits packed into one 32-bit word
- `s16`: two signed 16-bit values packed into one 32-bit word
- `s32`: one signed 32-bit value per word

### `end_of_channel`

- Regex: `fbfbfbfb`
- Meaning: end of one raw-data channel
- Next: `end_raw_data`, `channel_header`

### `end_raw_data`

- Regex: `fefefefe`
- Meaning: end of the raw-data section
- Next: `begin_peak_data`

## Peak Data Chain

### `begin_peak_data`

- Regex: `efefefef`
- Meaning: start of the peak-data stream
- Next: `channel_number`

### `channel_number`

- Regex: `eeee..ee`
- Meaning: identifies which channel the following peak block belongs to
- Next: `peak_finding_header`

### `peak_finding_header`

- Regex: `aaaaaaaa`
- Meaning: peak-finding header word
- Next: `peak_height_header`

## Peak Height Chain

### `peak_height_header`

- Regex: `cccccccc`
- Meaning: start of peak-height records
- Next: `peak_height_end`, `peak_height_data_1`

### `peak_height_data_1`

- Regex: `......[4567].`
- Meaning: first 32-bit word of one peak-height record
- Next: `peak_height_data_2`

The parser comments describe this word as:

- a leading `01` marker in the top bits
- a 2-bit peak position code
- the low 28 bits of the coarse tick counter

Untagged historical captures and UEM data format 1 have 28-bit ticks.
For UEM data format 2 the upper four bits come from the following value
word. Use the `UEM Data Format` capture header and check it against the
firmware identity before selecting the decoder. A short capture can have
identical bytes under both layouts.

Multiply the complete unsigned counter by 4 for the nominal coarse time in
ns. Add the lane number for the nominal sample time in ns. The ROOT branches
`peak_time_ns` and `peak_sample_time_ns` use signed 64-bit integers. The
300,000,000-tick gate setting limit does not truncate the timestamp field.

### `peak_height_data_2`

- Regex: `....0000` in format 1 and `....0.00` in format 2
- Meaning: second 32-bit word of one peak-height record
- Next: `peak_height_end`, `peak_height_data_1`

The parser comments describe this word as:

- bits 31:20 reserved and zero
- bits 19:16 reserved and zero for format 1, or tick bits 31:28 in format 2
- bits 15:0 holding the signed transport height

### `peak_height_end`

- Regex: `cececece`
- Meaning: end of the peak-height section
- Next: `peak_area_header`

## Peak Area Chain

### `peak_area_header`

- Regex: `dddddddd`
- Meaning: start of peak-area records
- Next: `peak_area_end`, `peak_area_data_1`

### `peak_area_data_1`

- Regex: `....1111`
- Meaning: first 32-bit word of one peak-area record
- Next: `peak_area_data_2`

The parser comments and the PDF describe this word as:

- upper 16 bits fixed at `0x1111`
- lower 16 bits holding the maximum peak value in the pulse

### `peak_area_data_2`

- Regex: `........`
- Meaning: signed 32-bit full integral in transport-word units
- Next: `peak_area_data_3`

### `peak_area_data_3`

- Regex: `........`
- Meaning: signed 32-bit partial integral in transport-word units
- Next: `peak_area_data_4`

On v29.5 the partial includes the quartet of the selected height, stopping
at the last included quartet if the height occurs on the release edge.
Python exposes the signed sums as `area_total` and `area_begin_to_max`,
also called `full_integral` and `partial_integral`. The corresponding unsigned
bit patterns are `full_integral_raw` and `partial_integral_raw`. Keep the low
transport nibble when checking a sum against a RAW1 waveform.

### `peak_area_data_4`

- Regex: `......0.` in format 1 and `........` in format 2
- Meaning: time from trigger to the maximum peak
- Next: `peak_area_data_5`

In format 1 and untagged historical files, bits 31:28 of each of words 4–6
are zero. In format 2 each word holds a complete unsigned 32-bit tick.
Multiply by 4 for nominal ns. The ROOT time and width branches use signed
64-bit integers. Identify headers and trailers only at record boundaries.
Signed sums and timestamp words can contain marker values.

### `peak_area_data_5`

- Regex: `......0.` in format 1 and `........` in format 2
- Meaning: time from trigger to the beginning of the pulse
- Next: `peak_area_data_6`

### `peak_area_data_6`

- Regex: `......0.` in format 1 and `........` in format 2
- Meaning: time from trigger to the end of the pulse
- Next: `peak_area_end`, `peak_area_data_1`

### `peak_area_end`

- Regex: `dededede`
- Meaning: end of the peak-area section
- Next: `end_peak_data`

## Peak Stream Closing Words

### `end_peak_data`

- Regex: `bbbbbbbb`
- Meaning: end of peak data for one channel
- Next: `end_peak_channel`

### `end_peak_channel`

- Regex: `ecececec`
- Meaning: end marker for one peak-data channel block
- Next: `end_peak_stream_data`, `channel_number`

### `end_peak_stream_data`

- Regex: `edededed`
- Meaning: end of the peak-data stream for the subevent
- Next: `end_sub_event`

## Subevent and Event Closure

### `end_sub_event`

- Regex: `00fcfcfc`
- Meaning: end of one subevent
- Next: `end_event`, `begin_sub_event`, `begin_event`

### `end_event`

- Regex: `fcfcfcfc`
- Meaning: end of one event
- Next: `begin_event`

## Compact Event Order

One full event is therefore read in this order:

1. `begin_event`
2. one or more repetitions of:
   `begin_sub_event`
   `byte_order`
   `fmc228_number`
   `sub_event_number_evn`
   `event_number_evn`
   optional RAW1, RAW4 or legacy raw-data chain
   peak-data chain
   `end_sub_event`
3. `end_event`

Within each legacy raw-data chain:

1. `begin_raw_data`
2. `byte_order2`
3. `event_number_evn2`
4. one or more channel blocks
5. `end_raw_data`

Within each peak-data chain:

1. `begin_peak_data`
2. one or more channel blocks
3. `end_peak_stream_data`

Within each peak-data channel:

1. `channel_number`
2. `peak_finding_header`
3. zero or more peak-height records
4. zero or more peak-area records
5. `end_peak_data`
6. `end_peak_channel`

## Notes From Current Parser Behavior

- Historical recovery can split an event on subevent number resets. RAW4 requires contiguous event boundaries, subevent numbers and packet serials. It rejects synthesized framing.
- Historical recovery can skip an invalid peak-area marker. A versioned capture requires complete structured peak blocks.
- An event is considered empty if it contains no raw samples, no peak-height entries, and no peak-area entries.
