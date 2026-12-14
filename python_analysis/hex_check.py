"""Notebook interface for UEM captures. Imports do not open a capture or change cwd."""

import logging
import os
import sys
from collections import Counter
from pathlib import Path

from python_analysis.capture_file import CaptureSettings, closed_capture
from python_analysis.dat_io import find_data_file, read_data_file
from python_analysis.event_utils import CaptureFraming
from python_analysis.hex_check_classes import Event, hex_check_state, record_decoder_warnings
from python_analysis.hex_check_config import config


class HexCheck:
    def __init__(self, to_use_index_increment: int = 0, desired_file_path: str = None):
        self.event_counts = Counter()
        self.events: list[Event] = []
        self.raw_data_dataframe = None
        self.peak_height_dataframe = None
        self.dir_name = str(Path(__file__).resolve().parent)
        selection = config.desired_file_path if desired_file_path is None else desired_file_path
        self.file_name = find_data_file(selection, to_use_index_increment)
        source = Path(self.dir_name).parent / "socketudp" / "data" / self.file_name
        source, self.provenance = closed_capture(source)
        self.full_hex_data, self.file_creation_date, self.headers = read_data_file(
            self.dir_name, source, trim_partial=False)
        self.settings = CaptureSettings.from_headers(self.headers, self.provenance)
        self.date_str = self.file_creation_date.strftime('%Y.%m.%d_%H.%M.%S')
        self.folder_name = f"{self.date_str}_{os.path.basename(self.file_name)}"
        if config.integer_mode != 's12':
            self.folder_name += f"_{config.integer_mode}"
        self.raw_data_remaining = None
        self.adc_length = None
        for header in self.headers:
            if header.startswith("# Peakfinding Length: "):
                self.adc_length_header = int(header.split(": ")[1])
            elif header.startswith("# Number of subevents: "):
                self.n_subevents_header = int(header.split(": ")[1])
            elif header.startswith("# Peak height event count: "):
                self.peak_height_event_count_header = int(header.split(": ")[1]) // 2

    def main(self):
        import pandas as pd

        self.events = []
        self.framing = CaptureFraming()
        settings_warnings = set()
        with record_decoder_warnings() as decoder_warnings:
            for index, frame in enumerate(self.framing.acquisitions(self.full_hex_data, 0), 1):
                if not config.event_range[0] <= index < config.event_range[1]:
                    continue
                event = Event(index, frame, data_format=self.settings.identity["uem_data_format"])
                settings_warnings.update(self.settings.check_event(event))
                # Keep empty acquisitions so event identities match verification and ROOT.
                self.events.append(event)
        self.warnings = self.framing.warnings() + sorted(settings_warnings)
        if decoder_warnings:
            self.warnings.append("The decoder logged warnings")
        for warning in self.warnings:
            logging.getLogger("HexCheck").warning("%s", warning)

        raw_rows = []
        height_rows = []
        for event in self.events:
            for sub in event.sub_events[:config.n_subevents]:
                for channel in sub.channels:
                    key = (event.internal_event_number, sub.sub_event_number, channel.channel_number)
                    for index, sample in enumerate(channel.raw_data_list):
                        window = sub.raw_window
                        transport = window.transport_samples[index] if window and config.integer_mode != "s32" else None
                        raw_rows.append((*key, sample, index, window.first_tick if window else None, transport))
                    for peak in channel.peak_height_list:
                        height_rows.append((event.internal_event_number, channel.channel_number, sub.sub_event_number,
                                            peak.time_ns, peak.height, peak.position, peak.height_transport,
                                            peak.sample_time_ns))
        self.raw_data_dataframe = pd.DataFrame(
            raw_rows, columns=["internal_event_number", "sub_event_number", "channel_number", "data",
                               "sample_index", "first_tick", "transport"])
        self.peak_height_dataframe = pd.DataFrame(
            height_rows, columns=["internal_event_number", "channel_number", "sub_event_number", "time_ns",
                                  "height", "position", "height_transport", "sample_time_ns"])


def build_hex_check(desired_file_path=None) -> HexCheck:
    """Build the notebook state only after the selected capture decodes."""
    result = HexCheck(desired_file_path=desired_file_path)
    result.main()
    hex_check_state["hex_check"] = result
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    capture = build_hex_check(sys.argv[1] if len(sys.argv) > 1 else None)
    print(f"{capture.file_name}: {len(capture.events)} acquisitions, {len(capture.warnings)} warnings")
