import os
import sys
from datetime import datetime

from python_analysis.event_utils import iter_event_matches
from python_analysis.hex_check_config import config


def find_data_file(desired_file_path, to_use_index_increment: int = 0) -> str:
    if 'ipykernel' in sys.argv[0]:
        args = sys.argv[3:]
    else:
        args = sys.argv
    if len(args) > 1:
        desired_file_path = args[1]

    if desired_file_path is None:
        desired_file_path = ""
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


def read_data_file(dir_name, file_name) -> tuple[bytes, datetime, list[str]]:
    headers = []
    data_file_path = os.path.join(dir_name, "..", "socketudp", "data", file_name)
    assert os.path.exists(data_file_path), f"File at {data_file_path} does not exist."

    if os.path.getsize(data_file_path) == 0:
        raise ValueError(f"File at {data_file_path} is empty.")

    with open(data_file_path, "rb") as file:
        for line in file:
            if line.startswith(b"#"):
                headers.append(line.decode().strip())
            else:
                break
        binary_data = line + file.read()
        file_creation_date = datetime.fromtimestamp(os.path.getctime(file.name))

    if len(binary_data) % 4 != 0:
        last_end = 0
        for _, end in iter_event_matches(binary_data):
            last_end = end
        if 0 < last_end < len(binary_data):
            cut_len = len(binary_data) - last_end
            full_len = len(binary_data)
            binary_data = binary_data[:last_end]
            print(
                f"⚠️⚠️ Truncated binary data after the last complete event at index {last_end}. "
                f"Cut last {cut_len / full_len * 100:.2f}% of data. ⚠️⚠️")

    return binary_data, file_creation_date, headers
