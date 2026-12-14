"""Prove that importing the isolated settings and decoder paths never opens the bench."""

import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


class HostImports(unittest.TestCase):
    def test_import_without_station_or_analysis_dependencies(self):
        root = Path(__file__).resolve().parents[2]
        script = r"""
import logging, os, pathlib, sys, types
root = pathlib.Path(sys.argv[1])
sys.path[:0] = [str(root), str(root / "code")]

def forbidden(*args, **kwargs):
    raise AssertionError(f"Unexpected I/O at import: {args!r}")

def audit(event, args):
    if event in {"os.chdir", "os.mkdir", "os.rename", "os.remove", "os.system", "subprocess.Popen",
                 "socket.connect", "socket.bind", "socket.sendto"}:
        forbidden(event, args)
    if event == "open":
        path, mode, flags = args
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC) or str(path).startswith("/dev/tty"):
            forbidden(event, args)

sys.modules["serial"] = types.SimpleNamespace(Serial=forbidden)
sys.modules["ROOT"] = sys.modules["pandas"] = None
before = (os.getcwd(), tuple(logging.root.handlers), logging.root.level)
sys.addaudithook(audit)
import adc_trigger_settings, fmc228_monitor, setup_carrier
from python_analysis import capture_file, hex_check_classes, hex_check, export_hex_check_data
for module in (adc_trigger_settings, fmc228_monitor, setup_carrier):
    assert pathlib.Path(module.__file__).resolve() == root / "code" / (module.__name__ + ".py")
for module in (capture_file, hex_check_classes, hex_check, export_hex_check_data):
    assert pathlib.Path(module.__file__).resolve().parent == root / "python_analysis"
assert (os.getcwd(), tuple(logging.root.handlers), logging.root.level) == before
"""
        with TemporaryDirectory() as cwd:
            subprocess.run([sys.executable, "-I", "-B", "-c", script, str(root)], cwd=cwd, check=True)
