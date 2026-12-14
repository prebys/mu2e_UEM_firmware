"""Replay checked gate writes against legacy and new monitor responses."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
import adc_trigger_settings as settings

VERSION = "UEM identity 55454d31 firmware 001d0008 build 12345678 format 00000002 capabilities 0000001f\n"


class Monitor:
    def __init__(self, banner=VERSION):
        self.banner = banner
        self.commands = []
        self.gate = 25000
        self.ignore = False

    def __call__(self, line, **kwargs):
        self.commands.append(line)
        if line == "ver":
            return self.banner
        if line == "peek cf000044":
            return f"cf000044 = {self.gate:08x}\n"
        if line.startswith("poke cf000044 "):
            if not self.ignore:
                self.gate = int(line.split()[-1], 16)
            return ""
        raise AssertionError(f"Unexpected register access {line}")


class GateLimitTest(unittest.TestCase):
    def test_reject_before_any_writes(self):
        for value in (-1, 300000001, 0xffffffff, 1 << 32, 1.1, True):
            board = Monitor()
            with patch.object(settings, "trigger_delay", value), self.assertRaises(ValueError):
                settings.apply_settings(board)
            self.assertEqual(board.commands, [])

    def test_legacy(self):
        for banner in ("monitor 1.02", VERSION.replace("0000001f", "00000007"),
                       VERSION.replace("12345678", "00000000"), VERSION * 2):
            board = Monitor(banner)
            for ticks in (0, 1023, 1024, 299999999, 300000000):
                settings.write_gate(board, ticks)
                self.assertEqual(board.commands[-2:], [f"poke cf000044 {ticks:x}", "peek cf000044"])
            for ticks in (1, 1022):
                with self.assertRaises(ValueError):
                    settings.write_gate(board, ticks)
                self.assertEqual(board.commands[-1], "ver")
            with self.assertRaises(ValueError):
                settings.write_gate(board, 300000001)
            self.assertEqual(board.gate, 300000000)

    def test_full_range_and_readback(self):
        board = Monitor()
        for ticks in (*range(1026), 25000, 299999999, 300000000):
            settings.write_gate(board, ticks)
            self.assertEqual(board.gate, ticks)
            self.assertEqual(board.commands[-1], "peek cf000044")
        board.ignore = True
        with self.assertRaisesRegex(RuntimeError, "did not verify"):
            settings.write_gate(board, 1)

    def test_console_command(self):
        text = (ROOT / "vivado_project/src/sdk/monitor_amc502/src/monitor_amc502_fmc228.c").read_text()
        body = text[text.index("static int parse_gate"):text.index("int cmd_dump(")]
        # Intercept only the volatile bus access. The parser and response
        # generation are taken verbatim from the MicroBlaze command.
        body = body.replace("*((volatile unsigned int *)addr) = data;", "write_reg(addr, data);")
        body = body.replace("*((volatile unsigned int *)addr)", "read_reg(addr)")
        fixture = r"""
#include <stdio.h>
#include <stdlib.h>
#include <ctype.h>
#define _puts(s) fputs(s,stdout)
#define _ishexdigit(c) isxdigit(c)
#define _atoh(s) ((unsigned int) strtoul((s), NULL, 16))
static void _print_hex_long(unsigned int value) {printf("%08x", value);}
static unsigned int UEM_IDENTITY[] = {0x55454d31, 0x001d0008, 1, 2, 31, 0};
static unsigned int gate=25000, writes, ignore;
static void write_reg(unsigned int addr, unsigned int value) {
  if (addr!=0xcf000044) abort();
  ++writes;
  if (!ignore && (value<=300000000 || UEM_IDENTITY[0]!=0x55454d31)) gate=value;
}
static unsigned int read_reg(unsigned int addr) {
  if (addr!=0xcf000044) abort();
  return gate;
}
""" + body + r"""
int main(int argc, const char **argv) {
  ignore = atoi(argv[1]);
  if (atoi(argv[2])) UEM_IDENTITY[0] = 0;
  const char *args[] = {"poke", "cf000044", argv[3]};
  int rc=cmd_poke(3,args);
  printf("%d %u %u\n",rc,writes,gate);
  return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "poke"
            subprocess.run(["cc", "-Werror", "-Wall", "-x", "c", "-o", binary, "-"],
                           input=fixture, text=True, check=True)
            def run(word, legacy=0, ignore=0):
                return subprocess.check_output([binary, str(ignore), str(legacy), word]).decode().replace("\r", "")
            for old in (0, 1):
                self.assertEqual(run("11e1a300", old), "cf000044 = 000061a8 <-- 11e1a300\n0 1 300000000\n")
                self.assertEqual(run("0", old), "cf000044 = 000061a8 <-- 00000000\n0 1 0\n")
                for word in ("11e1a301", "ffffffff"):
                    self.assertEqual(run(word, old), f"Gate exceeds 300000000 ticks. Readback 000061a8\n1 {1-old} 25000\n")
                for word in ("100000001", "-1", "g", "", "0123456xx"):
                    self.assertTrue(run(word, old).endswith("unchanged.\n1 0 25000\n"))
                self.assertTrue(run("1", old, ignore=1).startswith("Gate write rejected. Readback 000061a8\n"))


if __name__ == "__main__":
    unittest.main()
