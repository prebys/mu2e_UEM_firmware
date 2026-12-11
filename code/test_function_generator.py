"""Offline tests for the DG832 helper. Run with python3 -m unittest discover -s code."""

import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import function_generator as rigol


class FakeInstrument:
    def __init__(self, fail_on=None, local_status=1):
        self.iface = SimpleNamespace(bInterfaceNumber=3)
        self.device = self
        self.events = []
        self.fail_on = fail_on
        self.local_status = local_status

    def ask(self, command):
        self.events.append(command)
        if command == self.fail_on:
            raise TimeoutError(command)
        return {
            "*IDN?": "Rigol Technologies,DG832,synthetic,0",
            "SYST:ERR?": '+0,"No error"',
            "SOUR1:FUNC?": "SIN",
            "SOUR2:FUNC?": "PULSE",
            "OUTP1?": "ON",
            "OUTP2?": "OFF",
            "OUTP2:LOAD?": "9.900000E+37",
            "SOUR2:PULS:WIDT?": "3.000000E-05",
        }.get(command, "0")

    def write(self, command):
        self.events.append(command)
        if command == self.fail_on:
            raise TimeoutError(command)

    def ctrl_transfer(self, *args):
        self.events.append(args)
        return [self.local_status]

    def close(self):
        self.events.append("close")


class FunctionGeneratorTest(unittest.TestCase):
    def invoke(self, instrument, argv=(), preset=None):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            if preset is not None:
                path = Path(directory) / "test.json"
                path.write_text(json.dumps(preset))
                argv = (*argv, str(path))
            with patch.object(rigol, "connect", return_value=instrument), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                status = rigol.main(argv)
        return status, stdout.getvalue(), stderr.getvalue()

    def assert_released(self, instrument):
        self.assertEqual(instrument.events[-2:], [(0xA1, 161, 0, 3, 1), "close"])

    def test_read_both_then_release(self):
        instrument = FakeInstrument()
        status, output, _ = self.invoke(instrument)
        self.assertEqual(status, 0)
        info = json.loads(output)
        self.assertEqual(info["CH1"]["OUTP"], "ON")
        self.assertEqual(info["CH2"]["PULSE:WIDT"], "3.000000E-05")
        self.assertNotIn("SOUR1:PULS:DCYC?", instrument.events)
        self.assert_released(instrument)

    def test_single_channel_preset_then_read_and_release(self):
        instrument = FakeInstrument()
        preset = {
            "CH1": {"OUTP": "ON"},
            "CH2": {"OUTP": "OFF", "OUTP:LOAD": "9.900000E+37", "FUNC": "PULS", "FREQ": 1/3,
                    "VOLT:LOW": 0, "VOLT:HIGH": 2.5, "PULSE:WIDT": 30e-6, "PULSE:DCYC": 0.001},
        }
        status, output, _ = self.invoke(instrument, ["--channel", "2"], preset)
        self.assertEqual(status, 0)
        self.assertEqual(list(json.loads(output)), ["*IDN?", "CH2"])
        self.assertEqual(
            instrument.events[:5],
            ["*IDN?", "OUTP2 OFF", "OUTP2?", "OUTP2:LOAD INF", "SOUR2:FUNC PULS"],
        )
        self.assertIn("SOUR2:PULS:WIDT 3e-05", instrument.events)
        self.assertNotIn("SOUR2:PULS:DCYC 0.001", instrument.events)
        self.assertFalse(any(isinstance(event, str) and event.startswith(("OUTP1", "SOUR1")) for event in instrument.events))
        self.assert_released(instrument)

    def test_failures_still_release(self):
        for command in ("*IDN?", "SOUR2:VOLT:HIGH 2.5", "SYST:ERR?"):
            with self.subTest(command=command):
                instrument = FakeInstrument(fail_on=command)
                status, _, stderr = self.invoke(instrument, ["--channel", "2"], {"CH2": {"VOLT:HIGH": 2.5, "OUTP": "ON"}})
                self.assertEqual(status, 1)
                self.assertIn(command, stderr)
                self.assertNotIn("OUTP2 ON", instrument.events)
                self.assert_released(instrument)

    def test_failed_local_acknowledgment_reports_error_and_closes(self):
        instrument = FakeInstrument(local_status=0x80)
        status, _, stderr = self.invoke(instrument)
        self.assertEqual(status, 1)
        self.assertIn("GO_TO_LOCAL", stderr)
        self.assert_released(instrument)

    def test_off_readback_required_before_changing_waveform(self):
        instrument = FakeInstrument()
        status, _, stderr = self.invoke(instrument, ["--channel", "1"], {"CH1": {"OUTP": "OFF", "FUNC": "PULS"}})
        self.assertEqual(status, 1)
        self.assertIn("output did not turn off", stderr)
        self.assertNotIn("SOUR1:FUNC PULS", instrument.events)
        self.assert_released(instrument)

    def test_missing_selected_channel_does_not_open_usb(self):
        with patch.object(rigol, "connect") as connect:
            with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()):
                path = Path(directory) / "preset.json"
                path.write_text('{"CH1": {"OUTP": "ON"}}')
                self.assertEqual(rigol.main(["--channel", "2", str(path)]), 1)
            connect.assert_not_called()
