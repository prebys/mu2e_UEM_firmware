#!/usr/bin python3
import cProfile
import io
import os
import pstats
from time import perf_counter

from python_analysis.dat_io import read_closed_data_file
from python_analysis.event_utils import CaptureFraming, has_raw4, iter_event_bytes, split_logical_events_on_subevent_reset
from python_analysis.hex_check_classes import Event


TARGET_FILE = "data_20260303_134443_2026.03.04_16.53.41.dat"
NUM_EVENTS = 20
TOP_N = 40


def load_logical_events(file_name: str, limit: int) -> tuple[int | None, list[bytes]]:
    dir_name = os.path.dirname(os.path.realpath(__file__))
    capture = read_closed_data_file(dir_name, file_name)
    data, settings = capture.payload, capture.settings
    if settings.raw4 or has_raw4(data):
        frames = [frame for frame, _, _ in settings.decoded_events(data, 0, CaptureFraming(), stop=limit + 1)]
        return settings.identity["uem_data_format"], frames

    logical_events: list[bytes] = []
    for raw_event in iter_event_bytes(data):
        if has_raw4(raw_event):
            raise ValueError("Unexpected RAW4 acquisition without matching capture settings")
        logical_events.extend(split_logical_events_on_subevent_reset(raw_event))
        if len(logical_events) >= limit:
            break
    return settings.identity["uem_data_format"], logical_events[:limit]


def main() -> None:
    data_format, events = load_logical_events(TARGET_FILE, NUM_EVENTS)
    if len(events) < NUM_EVENTS:
        raise ValueError(f"Only found {len(events)} logical events in {TARGET_FILE}.")

    profiler = cProfile.Profile()
    t1 = perf_counter()
    profiler.enable()
    parsed_events = [Event(i + 1, event_bytes, data_format=data_format) for i, event_bytes in enumerate(events)]
    profiler.disable()
    t2 = perf_counter()

    print(f"Profiled {len(parsed_events)} Event() initializations from {TARGET_FILE}")
    print(f"Elapsed wall time: {t2 - t1:.2f} seconds")

    stats_buffer = io.StringIO()
    stats = pstats.Stats(profiler, stream=stats_buffer).sort_stats("cumtime")
    stats.print_stats(TOP_N)
    print(stats_buffer.getvalue())


if __name__ == "__main__":
    main()
