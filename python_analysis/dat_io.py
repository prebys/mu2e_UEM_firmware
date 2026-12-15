import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from python_analysis.capture_file import CaptureSettings, closed_capture
from python_analysis.event_utils import EVENT_HEADER, TIMESTAMP_MARKER, has_raw4, iter_event_matches, read_capture_header
from python_analysis.hex_check_config import config


def find_data_file(desired_file_path, to_use_index_increment: int = 0) -> str:
    """Honor an exact absolute capture path, or search by legacy basename."""
    desired_file_path = os.fspath(desired_file_path) if desired_file_path is not None else ""
    if os.path.isabs(desired_file_path):
        if not os.path.isfile(desired_file_path):
            raise FileNotFoundError(desired_file_path)
        return desired_file_path
    if desired_file_path.startswith("./"):
        desired_file_path = desired_file_path[2:]

    dir_name: str = os.path.dirname(os.path.realpath(__file__)).replace("\\", "/")
    data_dir = os.path.join(dir_name, "../socketudp/data").replace("\\", "/")
    files = os.listdir(data_dir)
    dat_files = sorted(
        [file for file in files if file.endswith(".dat") and desired_file_path in file],
        key=lambda x: os.path.getctime(f"{data_dir}/{x}"))
    if len(dat_files) == 0:
        raise ValueError("No .dat files found in the current directory matching search")
    elif len(dat_files) > 1:
        input_file_name = dat_files[-config.to_use_file_index - to_use_index_increment]
        print(f"⚠️⚠️ Info: Multiple .dat files found in the current directory. "
              f"Picking this one ({input_file_name}) ⚠️⚠️")
    else:
        input_file_name = dat_files[0]
    return input_file_name


def _read_payload(data_file_path):
    if not os.path.isfile(data_file_path):
        raise FileNotFoundError(data_file_path)

    if os.path.getsize(data_file_path) == 0:
        raise ValueError(f"File at {data_file_path} is empty.")

    with open(data_file_path, "rb") as file:
        data = file.read()
        headers, cursor = read_capture_header(data)
        binary_data = data[cursor:]
        file_creation_date = datetime.fromtimestamp(os.path.getctime(file.name))
    return binary_data, file_creation_date, headers, data[:cursor]


def read_data_file(dir_name, file_name, *, trim_partial=True) -> tuple[bytes, datetime, list[str]]:
    path = os.path.join(dir_name, "..", "socketudp", "data", file_name)
    binary_data, file_creation_date, headers, _ = _read_payload(path)

    if (trim_partial and len(binary_data) % 4 != 0 and not has_raw4(binary_data)
            and not any(line.lstrip("# ").startswith("Raw ADC Channel Mask:") for line in headers)):
        last_end = 0
        for _, end in iter_event_matches(binary_data):
            last_end = end
        if last_end and binary_data.startswith((EVENT_HEADER, TIMESTAMP_MARKER), last_end):
            cut_len = len(binary_data) - last_end
            full_len = len(binary_data)
            binary_data = binary_data[:last_end]
            print(
                f"⚠️⚠️ Truncated binary data after the last complete event at index {last_end}. "
                f"Cut last {cut_len / full_len * 100:.2f}% of data. ⚠️⚠️")

    return binary_data, file_creation_date, headers


@dataclass(frozen=True)
class CaptureData:
    payload: bytes
    created: datetime
    headers: list[str]
    header_bytes: bytes
    settings: CaptureSettings
    provenance: dict | None


def read_closed_data_file(dir_name, file_name) -> CaptureData:
    """Read the full payload, retaining even a partial tail for framing checks."""
    source, provenance = closed_capture(Path(dir_name).parent / "socketudp" / "data" / file_name)
    data, created, headers, header_bytes = _read_payload(source)
    return CaptureData(data, created, headers, header_bytes, CaptureSettings.from_headers(headers, provenance), provenance)
