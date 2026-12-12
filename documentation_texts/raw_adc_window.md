# Versioned raw ADC window in v29.4 and v29.5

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
