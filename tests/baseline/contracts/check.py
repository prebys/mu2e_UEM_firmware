"""Offline contracts for UEM's input project. Use UEM_XPR to inspect a generated project."""
import argparse
import hashlib
import os
import re
import struct
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(os.environ.get("UEM_ROOT", Path(__file__).resolve().parents[3]))
XPR = Path(os.environ.get("UEM_XPR", ROOT / "vivado_project/project_dir/mu2e_UEM_firmware.xpr")).resolve()
PART = "xc7k420tffg1156-2"
TOP = "top_fmc228_pcie"

# Ordered, whitespace-normalized executable lines in the four selected legacy XDCs.
XDC = {
    "pins_amc502.xdc": "9fec8a8da5d8ba2852c486bba3fc118b8a1f151b0805e2e4f99291451a2cf31c",
    "pins_fmc228_fmc0.xdc": "106074537b0bf15618196e7adbe6451b8eafa23c61987e005e064d13a829302f",
    "pins_fmc228_fmc1.xdc": "8da55c72f22002d30cd920c9e04c3d9a7c5b5a3e84497c919fcaccae4a2f6161",
    "timing_fmc228_pcie.xdc": "f053cd88d591c299d649444d4a88318df1f82c0414c25b2ba226f10284ca6afe",
}

# Match interface properties across IP revisions. Print VLNV for comparison.
IPS = {
    "gig_ethernet_pcs_pma_0": ("gig_ethernet_pcs_pma", dict(
        Standard="1000BASEX", Physical_Interface="Transceiver", NumOfLanes=1,
        RefClkRate=125, Auto_Negotiation="false", Management_Interface="false")),
    "microblaze_mcs_0": ("microblaze_mcs", dict(
        FREQ=100, MEMSIZE=131072, USE_IO_BUS=1, UART_BAUDRATE=115200,
        UART_DATA_BITS=8, UART_USE_PARITY=0, USE_UART_TX=1, USE_UART_RX=1)),
    "jesd204_phy_1": ("jesd204_phy", dict(
        C_LANES=4, GT_Line_Rate=10, RX_GT_Line_Rate=10, GT_REFCLK_FREQ=250,
        RX_GT_REFCLK_FREQ=250, DRPCLK_FREQ=100, Transceiver="GTXE2",
        C_PLL_SELECTION=3, RX_PLL_SELECTION=3)),
}
for name, width, depth, read_depth in (
    ("fifo_generator_0", 64, 1024, 2048),
    ("peakhigh_fifo", 64, 16384, 32768),
    ("sumarea_fifo", 32, 65536, 65536),
):
    IPS[name] = ("fifo_generator", dict(
        Fifo_Implementation="Independent_Clocks_Block_RAM", INTERFACE_TYPE="Native",
        Input_Data_Width=width, Input_Depth=depth, Output_Data_Width=32, Output_Depth=read_depth,
        Reset_Type="Asynchronous_Reset", Performance_Options="Standard_FIFO", Valid_Flag="true"))


def check(condition, message):
    if not condition:
        raise ValueError(message)


def values(element, name):
    return [e.get("Val") for e in element.findall(f"FileInfo/Attr[@Name='{name}']")]


def enabled(element, usage):
    stages = values(element, "UsedIn")
    return (not stages or usage in stages) and not any(
        value.lower() in ("1", "true")
        for name in ("AutoDisabled", "UserDisabled")
        for value in values(element, name))


def path_of(element):
    value = element.attrib["Path"].replace("$PPRDIR", str(XPR.parent))
    value = value.replace("$PSRCDIR", str(XPR.with_suffix(".srcs")))
    path = (XPR.parent / value).resolve()
    check(path.is_file(), f"Unresolved project input {path}")
    return path


def vhdl(path):
    return " ".join(re.sub(r"--[^\n]*", "", path.read_text()).lower().split())


def mapping(source, label, component, associations):
    # Source sentinel for the selected instance. Restrict checks to its port/generic map.
    match = re.search(rf"\b{label}\s*:\s*{component}\s+((?:generic|port) map .*?);", source)
    check(match, f"Missing instance {label} of {component}")
    for formal, actual in associations.items():
        expr = rf"(?<=[(,])\s*{formal}\s*=>\s*{re.escape(actual)}\s*(?=[,)])"
        check(re.search(expr, match[1]), f"{label}.{formal} must connect to {actual}")


def wiring(sources):
    top = vhdl(sources[TOP + ".vhd"])
    fmc = vhdl(sources["fmc228_interface.vhd"])
    jesd = vhdl(sources["jesd204_adc.vhd"])
    mapping(top, "mcs_imp", "microblaze_mcs_0", dict(clk="clk100mhz", reset="core_reset",
            uart_rxd="uart_rxd", uart_txd="uart_txd"))
    mapping(top, "pcs_pma", "gig_ethernet_pcs_pma_0", dict(gtrefclk_p="clk125mhz2_p",
            gtrefclk_n="clk125mhz2_n", rxp="amc_rx0_p", rxn="amc_rx0_n", txp="amc_tx0_p",
            txn="amc_tx0_n", reset="pcs_pma_reset", resetdone="pcs_pma_reset_done",
            userclk2_out="gmii_rxclk", independent_clock_bufg="clk200mhz"))
    mapping(top, "gbe_imp", "gbe_interface", dict(gmii_clk="gmii_rxclk",
            reset_out="pcs_pma_reset", reset_done="pcs_pma_reset_done",
            mmcm_locked="pcs_pma_mmcm_locked", gbe_stream_data="gbe_stream_data"))
    mapping(top, "fmc228_card0_imp", "fmc228_interface", dict(gte_refclk="fmc_refclk",
            rx_p="fmc228_rx_p", rx_n="fmc228_rx_n", gbe_stream_dout="gbe_stream_data(0)"))
    check("fmc_refclk <= fmc_dclkout0;" in top, "FMC reference clock source changed")
    mapping(fmc, "jesd204_core_clk_bufg", "bufg", dict(i="gte_refclk", o="jesd204_core_clk"))
    for adc, lanes in enumerate(("3 downto 0", "7 downto 4")):
        mapping(fmc, f"jesd204_adc{adc}_imp", "jesd204_adc", dict(
            rxp_in=f"rx_p({lanes})", rxn_in=f"rx_n({lanes})", clk="busclk",
            core_clk="jesd204_core_clk", refclk="gte_refclk", reset="jesd204_sys_reset",
            qpll_lock=f"jesd204_phy_qpll_lock({adc})", sync=f"adc_sync({adc})"))
    check("jesd204_sys_reset <= fmc228_csr(30);" in fmc, "JESD software reset bit changed")
    mapping(jesd, "jesd204_phy_imp", "jesd204_phy_1", dict(rx_core_clk="core_clk",
            drpclk="clk", qpll_refclk="refclk", rx_sys_reset="rx_sys_reset", rx_reset_gt="rx_reset_gt"))
    for line in ("rx_sys_reset <= reset_pipe(0);", "rx_reset_gt <= reset_pipe(7);"):
        check(line in jesd, f"JESD reset sequence changed at {line}")
    print("PASS GbE lane 0, MCS clock/reset/UART, dual JESD RX lane groups and reset wiring")


def check_xci(path):
    # The source project's 2016.2 XCI format is IP-XACT XML.
    doc = ET.parse(path)
    ns = "{http://www.spiritconsortium.org/XMLSchema/SPIRIT/1685-2009}"
    ref = doc.find(f".//{ns}componentRef")
    params = {e.get(ns + "referenceId"): e.text for e in doc.iter(ns + "configurableElementValue")}
    ip, fields = IPS[path.stem]
    check(ref is not None, f"{path.name} has no componentRef")
    vlnv = [ref.attrib[ns + k] for k in ("vendor", "library", "name", "version")]
    check(vlnv[:3] == ["xilinx.com", "ip", ip], f"Unexpected component {vlnv}")
    for key, expected in fields.items():
        actual = params.get("PARAM_VALUE." + key)
        if isinstance(expected, int) and actual is not None:
            actual = float(actual)
        check(actual == expected, f"{path.stem}.{key} expected {expected}, found {actual}")
    print(f"PASS {path.stem} {':'.join(vlnv)} ({len(fields)} interface parameters)")


def check_monitor(item, current):
    path = path_of(item)
    check(path.name == "monitor_amc502_fmc228.elf", f"Unexpected scoped ELF {path}")
    check(values(item, "ScopedToRef") == ["microblaze_mcs_0"] and
          values(item, "ScopedToCell") == ["U0/microblaze_I"], "Monitor processor association changed")
    data = path.read_bytes()
    check(data[:7] == b"\x7fELF\x01\x01\x01", "Expected 32-bit little-endian ELF")
    etype, machine, version, entry, offset = struct.unpack_from("<HHIII", data, 16)
    check((etype, machine, version, entry) == (2, 189, 1, 0), "Expected MicroBlaze executable at reset vector 0")
    size, count = struct.unpack_from("<HH", data, 42)
    loads = [struct.unpack_from("<8I", data, offset + i * size) for i in range(count)]
    loads = [p for p in loads if p[0] == 1]
    check(size == 32 and any(p[3] == 0 and p[4] > 0 and p[6] & 1 for p in loads), "No executable reset segment")
    for _, off, vaddr, paddr, filesz, memsz, _, _ in loads:
        check(vaddr == paddr and filesz <= memsz and off + filesz <= len(data)
              and paddr + memsz <= 131072, "ELF segment exceeds image or 128 KiB local memory")
    version = b"1.05" if current else b"1.01"
    banner = b"Purdue debug monitor " + version + b" - AMC502+XAUI+FMC228(1) version."
    check(any(banner in data[p[1]:p[1]+p[4]] for p in loads), "Expected FMC228 monitor banner in load image")
    print(f"PASS scoped MCS ELF, {len(loads)} load segments, SHA-256 {hashlib.sha256(data).hexdigest()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current", action="store_true", help="check the common v30/v31 XPR and monitor 1.05")
    current = parser.parse_args().current
    if not current:
        XDC["timing_fmc228_pcie.xdc"] = "e235b8572382a1584bd2412ec1e33d7f108bb2edc9514a32e081fbd66ee16301"
    doc = ET.parse(XPR)
    config = doc.find("./Configuration/Option[@Name='Part']")
    runs = [doc.find(f".//Run[@Id='{name}']") for name in ("synth_1", "impl_1")]
    check(config is not None and config.get("Val") == PART, f"Expected project part {PART}")
    check(all(r is not None and r.get("Part", PART) == PART for r in runs), "Missing run or wrong run part")
    synth, impl = runs
    check(impl.get("SynthRun") == synth.get("Id"), "Implementation source run changed")
    filesets = {e.attrib["Name"]: e for e in doc.findall(".//FileSet")}
    design = filesets[synth.attrib["SrcSet"]]
    top = design.find("Config/Option[@Name='TopModule']")
    check(top is not None and top.get("Val") == TOP, f"Expected top {TOP}")
    print(f"PASS project {XPR} part {PART} top {TOP}")
    rtl = {}
    for f in design.findall("File"):
        if enabled(f, "synthesis") and f.attrib["Path"].lower().endswith((".vhd", ".v", ".sv", ".coe")):
            p = path_of(f)
            rtl[p.name] = p
    for name in ("adc_trigger", "peakfinding", "peakdata_stream", "sumarea_module",
                 "fmc228_interface", "event_module", "jesd204_adc", "gbe_interface"):
        check(name + ".vhd" in rtl, f"{name} absent from synthesis inputs")
    for run, usage in zip(runs, ("synthesis", "implementation")):
        xdc = [path_of(f) for f in filesets[run.attrib["ConstrsSet"]].findall("File") if enabled(f, usage)]
        check(sorted(p.name for p in xdc) == sorted(XDC), f"Unexpected {usage} constraint set")
        for p in xdc:
            commands = [" ".join(line.split()) for line in p.read_text().splitlines()
                        if line.strip() and not line.lstrip().startswith("#")]
            check(hashlib.sha256("\n".join(commands).encode()).hexdigest() == XDC[p.name],
                  f"{usage}: compare changed XDC commands in {p}")
    print("PASS four active XDCs in both stages (190 pin assignments, 108 I/O standards, 13 primary and 4 generated clocks)")
    ips = set()
    for fs in filesets.values():
        if fs is design or fs.get("Type") == "BlockSrcs":
            for f in fs.findall("File"):
                if f.attrib["Path"].endswith(".xci") and enabled(f, "synthesis"):
                    ips.add(path_of(f))
    check(sorted(p.stem for p in ips) == sorted(IPS), f"Direct IP files changed: {sorted(p.name for p in ips)}")
    for p in sorted(ips):
        check_xci(p)
    wiring(rtl)
    scoped = [f for f in design.findall("File") if f.attrib["Path"].endswith(".elf") and
              enabled(f, "implementation") and (values(f, "ScopedToRef") or values(f, "ScopedToCell"))]
    check(len(scoped) == 1, f"Expected one scoped implementation ELF, found {len(scoped)}")
    check_monitor(scoped[0], current)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ET.ParseError, ValueError, KeyError, struct.error) as error:
        raise SystemExit(f"FAIL project contract: {error}")
