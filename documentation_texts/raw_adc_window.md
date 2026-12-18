# Versioned raw ADC windows

## RAW1 from v29.4 onward

A raw-enabled gate inserts one RAW1 section in subevent 0, between its common
header and the existing peak block. With raw disabled, the peak block begins
immediately after the common header. Later subevents retain the peak-only
layout in both modes.

The following fields are little-endian. The first word is at byte 20 from the
subevent marker, after the acquisition event header if present.

| Field | Encoding |
| --- | --- |
| Marker | `0x52415731` |
| Descriptor | Actual group count in bits 31:16, physical ADC channel 0–3 in bits 1:0, zeros in bits 15:2 |
| First tick | Unsigned gate tick of the requested first group. Tick zero is the first edge with peak-finder input write enabled. |
| Samples | Four signed 16-bit transport words per group, in chronological lane order. The nominal group period is 4 ns. |
| Trailer | `0xfefefefe` |

Use the group count to find the trailer. Transport words may contain framing
patterns. The count ranges from zero to 512. A gate that ends before the
requested interval has a shorter or empty section. The host decoder's
`SubEvent.raw_window` holds the physical ADC index, first tick and full signed
transport samples. Its ordinary channel lists use the configured ADC scaling.

While the crate is idle, set the first tick at `cf0000a0` and requested group
count at `cf000048`. The legacy metadata field `Raw Data Length` stores the
requested group count minus one. At `cf00009c`, enable is bit 0 and the selected
ADC channel is in bits 2:1. Wait for busy bit 3 to clear and verify the control
readback, including capability signature `0x52410000`. Disable raw capture
before adjusting the window or peak quotas. The image rejects enabling when
`4 * (height_limit_register + area_limit_register) + 2 * groups > 1976`.
This leaves 64 words for framing and reader latency under the 8,160-byte UDP
payload limit.

## Simultaneous RAW4 on v29.11, v30.0.0, v31.0.0 and v31.0.1

This opt-in mode takes one common window from ADCs 0, 1, 2 and 3 on the
same accepted gate. All four banks advance on the same valid write edge.
There is no pretrigger buffer. The input causing fast detect can be any
enabled channel. Trigger selection does not change the four recorded channels.

All four images use monitor 1.05 and format 2. Verify the board response
before enabling all four channels.

| Release | Firmware register | Build ID | Capabilities |
| --- | --- | --- | --- |
| v29.11 | `001d000b` | Assigned, nonzero | `000000ff` |
| v30.0.0 | `001d000e` (v29.14) | `6b2472e0` | `000003ff` |
| v31.0.0 | `001d000e` (v29.14) | `6b24379d` | `000003ff` |
| v31.0.1 | `001d000e` (v29.14) | `6b24779d` | `000003ff` |

The RAW1 register signature alone cannot identify this feature.
While idle with the receiver closed, disarm raw capture and choose the
window, subevents and quotas.
Use 1–128 groups per channel. One group is four samples covering 4 ns.
The following bound uses the two register values, each one less than the
corresponding word count in the file header.

```text
4 * (height_limit_register + area_limit_register) + 8 * groups <= 1976
```

The private capture helper accepts `enabled=True, channel=0, start_tick=0,
groups=128, raw4=True`. The exact enable command is `0x11` at `cf00009c`.
Verify settled readback `0x52410011`, group count and first tick before
acquisition. Record `Raw ADC Channel Mask: 15`. The zero channel field
reflects the selector bits. `Raw ADC Groups` gives the requested count
per channel. Keep `Raw Data Length` equal to that count minus one.
A rejected write requires inspection of the reason and idle state.
Do not start with stale metadata. After a managed stop and drain, disarm
with control zero before changing the quotas. Remove the mask when returning
to RAW1 or disabling raw capture.

| Subevent 0, after the common header | Encoding, little-endian |
| --- | --- |
| Marker | `0x52415734` |
| Descriptor | Actual groups per ADC in bits 31:16, `0x000f` in bits 15:0 |
| First tick | Common requested first tick |
| Samples | ADC 0, then 1, then 2, then 3. Each block has the same number of quartets, signed 16-bit transport values in chronological order. |
| Trailer | One `0xfefefefe` followed by the peak section |

Parse by count because waveform samples can contain any marker pattern.
A short gate may yield fewer quartets, including zero, on all four channels.
Later subevents carry peak data only. The decoder exposes four ordered
`SubEvent.raw_windows` and the associated per-channel records. For RAW1,
the original single `raw_window` accessor still works. The
[analysis schema](../python_analysis/event_types_metadata.md) describes
the ROOT output and sample coordinates.
