"""Measure the host-side decoder on a bounded, repeatable captured workload."""
import gc
import hashlib
import logging
import statistics
from pathlib import Path
import time

from python_analysis.hex_check_classes import Event

payload = Path(__file__).with_name("framing").joinpath("v28_4_subevent.bin").read_bytes()
if hashlib.sha256(payload).hexdigest() != "e7eaf2f0c4f71e878041db9baf657e645d0809c38bc26a577ac47cbf71b94004":
    raise ValueError("unexpected benchmark input")
logging.getLogger("Event").setLevel(logging.ERROR)
frame = b"\xff" * 4 + payload + b"\xfc" * 4
durations = []
for batch in range(6):
    gc.collect()
    start = time.perf_counter()
    for i in range(20):
        event = Event(i, frame)
        channels = event.sub_events[0].channels
        if sum(len(c.peak_height_list) for c in channels) != 240 or sum(
                len(c.peak_area_list) for c in channels) != 240:
            raise ValueError("incomplete decode")
    if batch:
        durations.append(time.perf_counter() - start)
median = statistics.median(durations)
print(f"20 frames/batch, {len(frame)} bytes/frame, 240 heights + 240 areas/frame")
print("5 timed batches (seconds):", durations)
print(f"Median {20/median:.2f} frames/s, {20*len(frame)/median/2**20:.2f} MiB/s")
