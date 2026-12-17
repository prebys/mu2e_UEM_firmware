"""Elaborate the active top's external trigger register without the vendor primitives."""
import re
import sys
from pathlib import Path

hdl = Path(sys.argv[1])


def source(name):
    return re.sub(r"--[^\n]*", "", (hdl / name).read_text()).lower()


top = source("top_fmc228_pcie.vhd")
fmc = source("fmc228_interface.vhd")
# The two benches connect only this slice. Require review if the DUT has
# changed where clocks/data originate or how the two slices are wired.
for contents, instance, entity, connections in [
    (top, "fmc228_card0_imp", "fmc228_interface", {
        "trig_in": "adc_trig", "oself_trig": "self_trig_card0", "gbe_stream_clk": "gbe_stream_clka",
    }),
    (fmc, "trig_imp", "adc_trigger", {
        "clk": "jesd204_core_clk", "adc_fd": "adc_fd", "ext_trig": "trig_in",
        "trig": "trigger_output", "ibusy": "evn_busy", "outevn_number": "evn_number",
    }),
    (fmc, "ev_imp", "event_module", {
        "clk": "gbe_stream_clk", "intrig": "trigger_output", "inevntrig": "evn_number", "obusy": "evn_busy",
    }),
]:
    mapped = re.search(rf"\b{instance}\s*:\s*{entity}\s+port\s+map\s*\(([^;]+)\)\s*;", contents)
    if not mapped:
        sys.exit(f"CDC harness requires review of {instance} ({entity})")
    for port, net in connections.items():
        if not re.search(rf"\b{port}\s*=>\s*{net}\s*(?:,|$)", mapped[1]):
            sys.exit(f"CDC harness requires review of {instance}.{port} => {net}")

if not re.search(r"\boself_trig\s*<=\s*trigger_output\s*;", fmc):
    sys.exit("CDC harness requires review of card-0 self-trigger feedback")

processes = re.findall(r"\bprocess\s*\([^)]*\).*?\bend\s+process\s*;", top, re.S)
stages = [p for p in processes if re.search(r"\badc_trig\s*<=", p)]
if len(stages) != 1:
    sys.exit("CDC harness requires review of the external trigger sampling stage")

print("""library ieee;
use ieee.std_logic_1164.all;
entity trigger_sample_stage is port (
  gbe_stream_clka, fmc_trig_in, self_trig_card0 : in std_logic;
  adc_trig : out std_logic);
end entity;
architecture extracted of trigger_sample_stage is begin""")
print(stages[0])
print("end architecture;")
