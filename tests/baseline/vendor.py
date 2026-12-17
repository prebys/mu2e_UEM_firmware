"""Run a single build check in the new results directory supplied by run.py."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from archive import timing_metrics

ROOT = Path(os.environ["UEM_ROOT"])
OUT = Path.cwd()
HERE = Path(__file__).resolve().parent
MONITOR = "monitor_amc502_fmc228.elf"


def gap(reason):
    print(reason)
    sys.exit(77)


def require(condition, message):
    if not condition:
        sys.exit(message)


def monitor(plan):
    if not shutil.which("make"):
        gap("GNU make unavailable")
    sdk = ROOT / "vivado_project/src/sdk"
    if not plan:
        missing = []
        if not shutil.which("mb-gcc"):
            missing.append("mb-gcc")
        if not (sdk / "standalone_bsp_0/microblaze_I/include/xparameters.h").is_file():
            missing.append("generated BSP include/xparameters.h")
        if missing:
            gap("Monitor rebuild requires " + " and ".join(missing))
    target = OUT / "sdk"
    shutil.copytree(sdk, target)
    debug = target / "monitor_amc502/Debug"
    for pattern in ("*.o", "*.d", "*.elf"):
        for path in debug.rglob(pattern):
            path.unlink()
    cmd = ["make", "-B", "-f", "makefile", MONITOR]
    if plan:
        result = subprocess.check_output([*cmd, "-n"], cwd=debug, text=True)
        print(result)
        for arg in ("monitor_amc502_fmc228.c", "kernel.c", "platform.c", "-mlittle-endian",
                    "-mcpu=v9.6", "-lxil", "lscript.ld"):
            require(arg in result, f"SDK recipe lost {arg}")
        return
    subprocess.run(cmd, cwd=debug, check=True)
    elf = (debug / MONITOR).read_bytes()
    require(elf[:6] == b"\x7fELF\x01\x01" and int.from_bytes(elf[18:20], "little") == 189,
            "expected an ELF32 little-endian MicroBlaze executable")
    print("Rebuilt", debug / MONITOR, hashlib.sha256(elf).hexdigest())
    print("Matches archived scoped executable:", elf == (target / "monitor_amc502" / MONITOR).read_bytes())


def vivado(release):
    executable = os.environ.get("VIVADO", "vivado")
    if not shutil.which(executable):
        gap(f"Vivado {release} executable unavailable")
    info = subprocess.check_output([executable, "-version"], text=True)
    print(info, flush=True)
    if not re.search(rf"\bVivado v{re.escape(release)}\b", info):
        gap(f"Requested Vivado {release}, found {info.splitlines()[0]}")
    # Start with a new project directory. Exclude any previous top-level run products.
    target = OUT / "vivado_project"
    shutil.copytree(ROOT / "vivado_project/src", target / "src")
    project = target / "project_dir"
    project.mkdir()
    shutil.copy2(ROOT / "vivado_project/project_dir/mu2e_UEM_firmware.xpr", project)
    hook = Path("mu2e_UEM_firmware.runs/single_thread_param.tcl")
    if (ROOT / "vivado_project/project_dir" / hook).exists():
        (project / hook.parent).mkdir()
        shutil.copy2(ROOT / "vivado_project/project_dir" / hook, project / hook)
    shutil.copy2(ROOT / "adc_trigger_tb_behav.wcfg", OUT)
    subprocess.run([executable, "-mode", "batch", "-source", HERE / "build.tcl",
                    "-tclargs", OUT], cwd=project, check=True)
    require((OUT / "build_complete").is_file(), "Vivado did not finish the report checks")
    image = project / "mu2e_UEM_firmware.runs/impl_1/top_fmc228_pcie.bit"
    require(image.is_file() and image.stat().st_size > 0, "missing fresh bitstream")
    print("Bitstream", image, hashlib.sha256(image.read_bytes()).hexdigest())
    for name in ("ip_status", "route_status", "timing", "utilization", "clock_interaction", "cdc", "drc"):
        require((OUT / f"{name}.rpt").stat().st_size > 0, f"empty {name} report")
    metrics = timing_metrics((OUT / "timing.rpt").read_text())
    print(metrics)
    require(min(metrics.values()) >= 0, "routed design violates timing constraints")


if __name__ == "__main__":
    if sys.argv[1] == "vivado":
        vivado(sys.argv[2])
    else:
        monitor(plan=sys.argv[1] == "monitor-plan")
