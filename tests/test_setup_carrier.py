"""Exercise the carrier sequence with monitor replies and no hardware."""

import sys
import unittest
from itertools import count
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from setup_carrier import configure


class SetupCarrierTest(unittest.TestCase):
    def run_setup(self, *, locked=2, carrier=True, mismatch=False, streaming=False, arp=True):
        commands = []
        table = {}
        observed = {}
        phase = None
        self.commands = commands
        self.mux_written = observed

        def command(line):
            nonlocal phase
            commands.append(line)
            if line.startswith("poke c000010"):
                _, address, value = line.split()
                table[int(address, 16) - 0xc0000100] = int(value, 16)
                return ""
            if line.startswith("poke c0000004 "):
                operation = int(line.split()[-1], 16)
                index = (operation - 0x10b0) // 2
                if operation % 2 == 0:
                    observed[index] = b"".join(table[offset].to_bytes(4, "little")
                                               for offset in range(0, 16, 4))
                else:
                    phase = index
                return ""
            if line.startswith("peek c000020"):
                address = int(line.split()[1], 16)
                offset = address - 0xc0000200
                value = int.from_bytes(observed[phase][offset:offset + 4], "little")
                return f"{address:x} = {value ^ int(mismatch):08x}"
            replies = {
                "ip": "ip addr 192.168.40.245 netmask 255.255.255.0 gw 192.168.40.1",
                "stream": f"192.168.40.2 49173-->48879 {'on' if streaming else 'off'}",
                "arp": "7   192.168.40.2   68:05:ca:43:84:d2   0" if arp else "arp csr = 01080807",
                "peek c0000000": "c0000000 = 4c000000",
                "peek c0000004": "c0000004 = 00000000",
                "peek cf000020": "cf000020 = 80000000",
                "peek cf000024": "cf000024 = 80000000",
                "rspi hmc 12": "HMC835 0x12 = 0x0000001f",
                "rspi lmk 182": f"LMK04828 0x0182 = 0x{locked:02x}",
                "rspi lmk 183": "LMK04828 0x0183 = 0x06",
                "rspi lmk 188": "LMK04828 0x0188 = 0x00",
                "rspi lmk 150": "LMK04828 0x0150 = 0x13",
                "freq": ("bcoclk* : 40.1616 MHz\ndclkout0 : 250.10101 MHz\ndclkout2 : 250.10102 MHz"
                         if carrier else "bcoclk* : 40.1 MHz\ndclkout0 : 250.3 MHz\ndclkout2 : 250.3 MHz"),
            }
            if line.startswith(("setup ", "arp ", "wspi ")):
                return ""
            return replies[line]

        with patch("setup_carrier.time.sleep"), patch("setup_carrier.time.monotonic", side_effect=count()):
            configure(command, lambda: commands.append("load carrier PLL"))

    def test_one_pass_and_holdover(self):
        self.run_setup()
        self.assertEqual(self.mux_written[0], bytes.fromhex("8b 40 00 00 00 00 00 00 40 88 81 40 88 40 40 40"))
        self.assertEqual(self.mux_written[1], bytes.fromhex("40 00 8c 8d 40 00 00 00 00 00 84 00 40 40 80 00"))
        self.assertEqual(
            [line for line in self.commands if line.startswith(("poke c0000004", "load ", "setup ", "wspi "))],
            ["poke c0000004 10b0", "poke c0000004 10b1", "poke c0000004 10b2", "poke c0000004 10b3",
             "load carrier PLL", "setup lmk", "setup hmc", "setup adc0", "setup adc1", "wspi lmk 150 13"],
        )
        self.assertEqual(self.commands.count("freq"), 4)

    def test_failed_prerequisites_stop_before_pll_load(self):
        for options, message in (({"mismatch": True}, "MUX0 expected"),
                                 ({"streaming": True}, "UDP streaming must be off"),
                                 ({"arp": False}, "ARP table did not learn")):
            with self.subTest(options=options):
                with self.assertRaisesRegex(RuntimeError, message):
                    self.run_setup(**options)
                self.assertNotIn("load carrier PLL", self.commands)

    def test_loss_of_lock_or_local_fallback_stops_before_holdover_write(self):
        for options in ({"locked": 0}, {"carrier": False}):
            with self.subTest(options=options):
                with self.assertRaisesRegex(RuntimeError, "did not settle at the carrier rate"):
                    self.run_setup(**options)
                self.assertNotIn("wspi lmk 150 13", self.commands)


if __name__ == "__main__":
    unittest.main()
