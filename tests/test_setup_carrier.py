"""Replay post-programming setup through a fake v29.1 monitor."""

import contextlib
import io
import sys
import tempfile
import unittest
from itertools import count
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
import adc_trigger_settings
import setup_carrier
from fmc228_monitor import open_monitor


class Board:
    def __init__(self):
        self.commands = []
        self.registers = {}
        self.spi = {}
        self.arp_reads = 0
        self.seconds_reads = 0
        self.sampled_seconds = []
        self.dead_seconds = False
        self.streaming = False
        self.arp = True
        self.mux_message = "Clock MUX verified."
        self.locked = True
        self.carrier = True
        self.lane_sync = True
        self.jesd_ready = True
        self.corrupt_setting = False
        self.delayed_bad_rate = None
        self.reply_destination = "0.0.0.0 0-->0"
        self.raw_supported = False
        self.raw_pending = False
        self.version = None

    @property
    def seconds(self):
        return 30 + (0 if self.dead_seconds else self.seconds_reads // 4)

    def command(self, line, *, trace=True):
        self.commands.append(line)
        words = line.split()
        if line == "ver" and self.version is not None:
            return self.version
        if words[0] == "poke":
            address, value = (int(word, 16) for word in words[1:])
            self.registers[address] = value
            if address == adc_trigger_settings.RAW_CONTROL:
                self.raw_pending = True
            return ""
        if words[0] == "peek":
            address = int(words[1], 16)
            if address == setup_carrier.BOARD_SECONDS:
                self.seconds_reads += 1
                value = self.seconds
            elif address == 0xc0000000:
                value = 0x4c000000
            elif address in (0xcf000020, 0xcf000024):
                value = 0x80000000 | int(not self.jesd_ready)
            elif address == adc_trigger_settings.RAW_CONTROL and self.raw_supported:
                value = adc_trigger_settings.RAW_CONTROL_SIGNATURE | self.registers.get(address, 0)
                if self.raw_pending:
                    value |= adc_trigger_settings.RAW_CONTROL_BUSY
                    self.raw_pending = False
            else:
                value = self.registers.get(address, 0)
                if self.corrupt_setting and address == 0xcf000044:
                    value ^= 1
            return f"{address:08x} = {value:08x}"
        if words[0] == "wspi":
            self.spi[words[1], int(words[2], 16)] = int(words[3], 16)
            return ""
        if words[0] == "rspi":
            chip, address = words[1], int(words[2], 16)
            value = self.spi.get((chip, address), {
                ("lmk", 0x182): 0x02 if self.locked else 0x04,
                ("lmk", 0x183): 0x06, ("lmk", 0x188): 0x00, ("hmc", 0x12): 0x1f,
            }.get((chip, address), 0))
            label = {"adc0": "ADC0", "adc1": "ADC0", "lmk": "LMK04828", "hmc": "HMC835"}[chip]
            return f"{label} 0x{address:04x} = 0x{value:02x}  (17)$ "
        if line == "setup mux":
            return self.mux_message
        if line == "arp":
            self.arp_reads += 1
            if self.arp and self.arp_reads >= 3:
                return "7   192.168.40.2   68:05:ca:43:84:d2   0"
            return "arp csr = 01080807"
        if line == "stream":
            return f"{self.reply_destination} {'on' if self.streaming else 'off'}"
        if line.startswith("stream "):
            self.reply_destination = "192.168.40.2 49173-->48879"
            return ""
        if line.startswith("setup adc"):
            return "Lane sync: [17]" if self.lane_sync else "Check clock input: 0x00"
        if line == "freq":
            self.sampled_seconds.append(self.seconds)
            if self.carrier and len(self.sampled_seconds) != self.delayed_bad_rate:
                return "bcoclk* : 40.1616 MHz\ndclkout0 : 250.10101 MHz\ndclkout2 : 250.10102 MHz"
            return "bcoclk* : 40.1 MHz\ndclkout0 : 250.3 MHz\ndclkout2 : 250.3 MHz"
        if line == "ip":
            return "ip addr 192.168.40.245 netmask 255.255.255.0 gw 192.168.40.1"
        if line in ("setup lmk", "setup hmc", "arp 192.168.40.2"):
            return ""
        raise AssertionError(f"Unexpected command: {line}")


class SetupCarrierTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        self.header = Path(directory) / "current_adc_settings.txt"
        self.header.write_text("Prior settings\n")
        stack.enter_context(patch.object(adc_trigger_settings, "SETTINGS_FILE", self.header))
        ticks = count()
        stack.enter_context(patch("setup_carrier.time.monotonic", side_effect=lambda: next(ticks) / 32))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.board = Board()

    def run_setup(self):
        setup_carrier.configure(self.board.command, lambda: self.board.commands.append("load carrier PLL"))

    def test_one_pass_and_verified_header(self):
        self.run_setup()
        board = self.board
        self.assertEqual(
            [line for line in board.commands if line.startswith(("load ", "setup ", "arp ", "stream "))],
            ["setup mux", "arp 192.168.40.2", "load carrier PLL", "setup lmk", "setup hmc", "setup adc0", "setup adc1",
             "stream 192.168.40.2 48879 off"],
        )
        self.assertEqual(board.sampled_seconds, [32, 33, 34])
        setting_writes = [line.rsplit(" ", 1)[0] for line in board.commands
                          if line.startswith(("poke cf", "wspi ")) and " 008 " not in line]
        self.assertCountEqual(setting_writes, set(setting_writes))
        self.assertEqual(board.registers[0xcf00003c], 0xfe)
        self.assertEqual(board.registers[0xcf000044], 0x11e1a300)
        self.assertEqual(board.spi["adc0", 0x245], 1)
        self.assertEqual(board.spi["adc1", 0x245], 1)
        self.assertEqual(board.spi["adc1", 0x008], 3)
        self.assertEqual(board.spi["lmk", 0x150], 0x13)
        self.assertIn("Peakfinding Length: 300000000", self.header.read_text())
        self.assertNotIn("Raw ADC Enabled:", self.header.read_text())

    def test_raw_capable_setup_disarms_and_records_the_verified_window(self):
        self.board.raw_supported = True
        self.board.registers[adc_trigger_settings.RAW_CONTROL] = 7
        self.run_setup()
        self.assertEqual(adc_trigger_settings.read_raw_settings(self.board.command),
                         adc_trigger_settings.RawCaptureSettings(False, 0, 0, 1))
        self.assertIn("Raw Data Length: 0\n", self.header.read_text())
        self.assertIn("Raw ADC Enabled: 0\n", self.header.read_text())
        self.assertIn("Raw ADC Groups: 1\n", self.header.read_text())

    def test_asymmetric_quota_change_keeps_every_intermediate_packet_legal(self):
        p = adc_trigger_settings
        h, a = p.PEAK_HEIGHT_LIMIT, p.PEAK_AREA_LIMIT
        # Both profiles fit. With the previous area quota still in force,
        # increasing the height quota first would reject a legal transition.
        for old, new, order in (
            ((2, 492), (490, 6), [a, h]),
            ((490, 6), (2, 492), [h, a]),
            ((2, 396), (100, 300), [h, a]),  # exact boundary
            ((2, 402), (100, 300), [a, h]),
            ((100, 300), (50, 150), [h, a]),
        ):
            with self.subTest(old=old, new=new), patch.multiple(
                    p, peakhigh_count=new[0], peakarea_count=new[1]):
                board = Board()
                board.raw_supported = True
                board.registers.update({h: old[0] - 1, a: old[1] - 1})
                writes = []

                def checked(line, **kwargs):
                    if line.startswith("poke "):
                        _, addr, data = line.split()
                        addr = int(addr, 16)
                        if addr in (h, a):
                            other = board.registers[a if addr == h else h]
                            self.assertLessEqual(42 + 4*(int(data, 16) + other + 2) + 14, 2040)
                            writes.append(addr)
                    return board.command(line, **kwargs)

                p.apply_settings(checked)
                self.assertEqual(writes, order)
                self.assertEqual((board.registers[h]+1, board.registers[a]+1), new)

    def test_quota_preflight_failure_stops_before_raw_or_profile_writes(self):
        self.board.raw_supported = True
        self.board.registers[adc_trigger_settings.RAW_CONTROL] = 7

        def unavailable(line, **kwargs):
            if line == "peek cf000058":
                return "missing response"
            return self.board.command(line, **kwargs)

        with self.assertRaisesRegex(RuntimeError, "Missing readback"):
            adc_trigger_settings.apply_settings(unavailable)
        self.assertFalse(any(line.startswith(("poke ", "wspi ")) for line in self.board.commands))

    def test_raw_limit_checked_and_control_committed_after_window(self):
        self.board.raw_supported = True
        self.board.registers.update({adc_trigger_settings.PEAK_HEIGHT_LIMIT: 99,
                                     adc_trigger_settings.PEAK_AREA_LIMIT: 299})
        expected = adc_trigger_settings.RawCaptureSettings(True, 3, 17, 192)
        for groups, streaming, message in ((193, False, "exceed the packet budget"),
                                            (192, True, "stream must be off")):
            self.board.streaming = streaming
            with self.assertRaisesRegex((ValueError, RuntimeError), message):
                adc_trigger_settings.configure_raw(self.board.command, enabled=True, channel=3,
                                                   start_tick=17, groups=groups)
            self.assertFalse(any(line.startswith("poke ") for line in self.board.commands))
        self.board.streaming = False
        actual = adc_trigger_settings.configure_raw(self.board.command, enabled=True, channel=3,
                                                   start_tick=17, groups=192)
        self.assertEqual(actual, expected)
        self.assertEqual([line for line in self.board.commands if line.startswith("poke ")],
                         ["poke cf0000a0 11", "poke cf000048 c0", "poke cf00009c 7"])

    def test_bad_window_resets_streak(self):
        self.board.delayed_bad_rate = 2
        self.run_setup()
        self.assertEqual(self.board.sampled_seconds, [32, 33, 34, 35, 36])

    def test_wrong_or_frozen_clock_does_not_enable_holdover(self):
        for field in ("carrier", "dead_seconds"):
            with self.subTest(field=field):
                self.board = Board()
                setattr(self.board, field, not getattr(self.board, field))
                with self.assertRaisesRegex(RuntimeError, "did not settle at the carrier rate"):
                    self.run_setup()
                self.assertNotIn(("lmk", 0x150), self.board.spi)
                self.assertEqual(self.header.read_text(), adc_trigger_settings.SETTINGS_UNVERIFIED)

    def test_failed_prerequisites_stop_before_pll_load(self):
        for field, message in (("streaming", "stream must be off"), ("arp", "ARP table did not learn")):
            with self.subTest(field=field):
                self.board = Board()
                setattr(self.board, field, not getattr(self.board, field))
                with self.assertRaisesRegex(RuntimeError, message):
                    self.run_setup()
                self.assertNotIn("load carrier PLL", self.board.commands)

    def test_requires_verified_mux_before_arp_or_pll(self):
        for reply in ("", "MUX0 readback mismatch.", "Clock MUX I2C timeout."):
            with self.subTest(reply=reply):
                self.board = Board()
                self.board.mux_message = reply
                with self.assertRaisesRegex(RuntimeError, "MUX verification missing"):
                    self.run_setup()
                self.assertNotIn("arp 192.168.40.2", self.board.commands)
                self.assertNotIn("load carrier PLL", self.board.commands)

    def test_bad_lock_adc_or_settings_stops_before_ready(self):
        for field, message in (("locked", "did not lock"), ("lane_sync", "did not initialize"),
                               ("corrupt_setting", "setting did not verify"), ("jesd_ready", "not ready")):
            with self.subTest(field=field):
                self.board = Board()
                setattr(self.board, field, not getattr(self.board, field))
                with self.assertRaisesRegex(RuntimeError, message):
                    self.run_setup()
                self.assertEqual(self.header.read_text(), adc_trigger_settings.SETTINGS_UNVERIFIED)


class RawFourTest(unittest.TestCase):
    VERSION = ("Purdue debug monitor 1.05 - AMC502+XAUI+FMC228(1) version.\r\n"
               "UEM identity 55454d31 firmware 001d000b build 00123456 "
               "format 00000002 capabilities 000000ff\r\n$ ")

    def setUp(self):
        self.board = Board()
        self.board.raw_supported = True
        self.board.version = self.VERSION
        self.board.registers.update({0xcf000054: 49, 0xcf000058: 149, 0xcf000048: 1})

    def arm(self, **changes):
        args = dict(enabled=True, channel=0, start_tick=0, groups=128, raw4=True)
        return adc_trigger_settings.configure_raw(self.board.command, **{**args, **changes})

    def writes(self):
        return [line for line in self.board.commands if line.startswith(("poke ", "wspi "))]

    def test_profile_and_return_to_default(self):
        p = adc_trigger_settings
        self.board.registers[p.RAW_CONTROL] = 7
        with patch.multiple(p, raw_adc_all_channels=True, raw_adc_enabled=True, waveform_length=127,
                            peakhigh_count=50, peakarea_count=150, trigger_delay=25000, n_subevn=1):
            observed = p.apply_settings(self.board.command)
        self.assertEqual(observed.metadata(), {
            "Raw ADC Enabled": 1, "Raw ADC Channel": 0, "Raw ADC Channel Mask": 15,
            "Raw ADC First Tick": 0, "Raw ADC Groups": 128, "Raw Data Length": 127,
        })
        self.assertEqual(self.writes()[0], "poke cf00009c 6")
        self.assertEqual(self.writes()[-3:], ["poke cf0000a0 0", "poke cf000048 80", "poke cf00009c 11"])
        self.board.commands.clear()
        disabled = p.apply_settings(self.board.command)
        self.assertEqual(self.writes()[0], "poke cf00009c 0")
        self.assertEqual(disabled, p.RawCaptureSettings(False, 0, 0, 1))
        self.assertNotIn("Raw ADC Channel Mask", disabled.metadata())

    def test_replay_releases_require_known_identity_before_writing(self):
        reply = (self.VERSION.replace("001d000b", "001d000e").replace("00123456", "6b24379d")
                 .replace("000000ff", "000003ff"))
        for bad in (reply * 2, reply.replace("6b24379d", "6b24379e"), reply.replace("6b24379d", "6b248f8e"),
                    reply.replace("000003ff", "000000ff"), reply.replace("001d000e", "001d000b")):
            self.board.version = bad
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                self.arm()
        self.assertFalse(self.writes())
        for build in ("6b2472e0", "6b24379d", "6b24779d"):
            self.board.version = reply.replace("6b24379d", build)
            self.board.commands.clear()
            self.arm()
            self.assertEqual(self.writes()[-1], "poke cf00009c 11")

    def test_identity_and_idle_required_before_any_write(self):
        for bad in ("", self.VERSION * 2, self.VERSION.replace("1.05", "1.04"),
                    self.VERSION.replace("001d000b", "001d000a"), self.VERSION.replace("000000ff", "0000007f"),
                    self.VERSION.replace("00123456", "00000000"), self.VERSION.replace("00123456", "80000000"),
                    self.VERSION.replace("00000002", "00000001")):
            self.board.version = bad
            with self.subTest(bad=bad), self.assertRaisesRegex(RuntimeError, "verified v29.11"):
                self.arm()
            with patch.multiple(adc_trigger_settings, raw_adc_all_channels=True, raw_adc_enabled=True), \
                    self.assertRaisesRegex(RuntimeError, "verified v29.11"):
                adc_trigger_settings.apply_settings(self.board.command)
        self.board.version = self.VERSION
        self.board.streaming = True
        with self.assertRaisesRegex(RuntimeError, "stream must be off"):
            self.arm()
        self.assertFalse(self.writes())

    def test_raw4_range_and_word_budget(self):
        for invalid in (dict(groups=0), dict(groups=129), dict(groups=True), dict(start_tick=65536),
                        dict(channel=1), dict(enabled=False), dict(raw4=1)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.arm(**invalid)
        self.assertEqual(self.board.commands, [])
        self.board.registers.update({0xcf000054: 99, 0xcf000058: 299})
        with self.assertRaisesRegex(ValueError, "packet budget"):
            self.arm(groups=49)
        with patch.multiple(adc_trigger_settings, raw_adc_all_channels=True, raw_adc_enabled=True,
                            waveform_length=48), self.assertRaisesRegex(ValueError, "packet budget"):
            adc_trigger_settings.apply_settings(self.board.command)
        self.assertFalse(self.writes())
        exact = self.arm(groups=48, start_tick=65535)
        self.assertEqual(exact.packet_words(99, 299), 1976)
        self.assertEqual(exact.start_tick, 65535)
        self.board.commands.clear()
        one = self.arm(raw4=False, channel=3, groups=192)
        self.assertNotIn("Raw ADC Channel Mask", one.metadata())
        self.assertEqual(self.writes(), ["poke cf00009c 0", "poke cf0000a0 0", "poke cf000048 c0",
                                         "poke cf00009c 7"])

    def test_control_readback_is_exact(self):
        p = adc_trigger_settings
        for control in range(8):
            self.board.registers[p.RAW_CONTROL] = control
            self.assertEqual(p.read_raw_settings(self.board.command).control, control)
        self.assertNotIn("ver", self.board.commands)
        for control in (0x10, 0x12, 0x13, 0x17, 0x20, 0x1011):
            self.board.registers[p.RAW_CONTROL] = control
            with self.subTest(control=control), self.assertRaisesRegex(RuntimeError, "Invalid Raw ADC control"):
                self.arm()
        self.board.registers[p.RAW_CONTROL] = 0x19
        with patch.object(p.time, "monotonic", side_effect=(0, 2)), self.assertRaisesRegex(RuntimeError, "settle"):
            self.arm()
        self.assertFalse(self.writes())

    def test_rejected_same_value_and_missing_mode_bit_do_not_verify(self):
        def rejected(line, **kwargs):
            if line == "poke cf0000a0 0":  # Readback alone would match the old value.
                return "Setting rejected. Check range and retry at idle. Status 00000022"
            return self.board.command(line, **kwargs)

        def dropped_bit(line, **kwargs):
            if line == "poke cf00009c 11":
                line = "poke cf00009c 1"
            return self.board.command(line, **kwargs)

        for command, address in ((rejected, "cf0000a0"), (dropped_bit, "cf00009c")):
            with self.subTest(address=address), self.assertRaisesRegex(RuntimeError, address):
                adc_trigger_settings.configure_raw(command, enabled=True, channel=0, start_tick=0,
                                                   groups=128, raw4=True)


class MonitorTest(unittest.TestCase):
    def test_waits_for_the_echo_and_complete_prompt(self):
        from unittest.mock import MagicMock

        fake_serial = MagicMock()
        port = fake_serial.Serial.return_value.__enter__.return_value
        port.read.side_effect = [b"$ ", b"wspi adc1 245 1\r\n\r", b"ADC1 0x0245 <-- 0x01 (17)$", b" "]
        with patch.dict(sys.modules, serial=fake_serial), contextlib.redirect_stdout(io.StringIO()):
            with open_monitor() as monitor:
                self.assertTrue(monitor("wspi adc1 245 1").endswith("(17)$ "))
        port.write.assert_called_once_with(b"wspi adc1 245 1\r")
        self.assertEqual(port.read.call_count, 4)


if __name__ == "__main__":
    unittest.main()
