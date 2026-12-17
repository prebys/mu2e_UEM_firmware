"""Run the monitor commands against fake registers. No serial or network I/O."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
import adc_trigger_settings as profile


class ProfileTest(unittest.TestCase):
    def test_legal_profiles(self):
        for count, groups in ((25, 512), (50, 192), (50, 1), (1, 512)):
            for subevents in (1, 100):
                with patch.multiple(profile, n_subevn=subevents, peakhigh_count=2*count,
                                    peakarea_count=6*count, raw_adc_enabled=True, waveform_length=groups-1):
                    profile.validate_profile()
        with patch.multiple(profile, peakhigh_count=124, peakarea_count=372, raw_adc_enabled=False):
            profile.validate_profile()

    def test_precheck_before_changes(self):
        for fields in (
            dict(n_subevn=0), dict(n_subevn=101), dict(n_subevn=True), dict(peakfinding_thr=-32769),
            dict(peakfinding_thr=32768), dict(peakhigh_count=99), dict(peakarea_count=301),
            dict(raw_adc_first_tick=65536), dict(raw_adc_channel=4), dict(waveform_length=512),
            dict(trigger_setting="100"), dict(lower_threshold=8192), dict(upper_threshold=100),
            dict(dwell_time=65536), dict(fpga_test_mode=16), dict(raw_adc_enabled=1),
            dict(peakhigh_count=126, peakarea_count=378),
            dict(peakhigh_count=100, peakarea_count=300, raw_adc_enabled=True, waveform_length=192),
        ):
            with self.subTest(fields=fields), patch.multiple(profile, **fields), self.assertRaises(ValueError):
                profile.apply_settings(lambda *args, **kwargs: self.fail(f"Unexpected I/O {args}"))


class MonitorTest(unittest.TestCase):
    def test_console(self):
        path = ROOT / "vivado_project/src/sdk/monitor_amc502/src/monitor_amc502_fmc228.c"
        source = path.read_text()
        poke = source[source.index("static int parse_gate"):source.index("int cmd_dump(")]
        poke = poke.replace("*((volatile unsigned int *)addr) = data;", "write_reg(addr, data);")
        poke = poke.replace("*((volatile unsigned int *)addr)", "read_reg(addr)")
        poke = poke.replace("UEM_IDENTITY[5]", "status_read()")
        stream = source[source.index("int cmd_stream("):source.index("int cmd_rspi(")]
        fixture = r"""
#include <assert.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define _puts(s) fputs(s,stdout)
#define _ishexdigit(c) isxdigit(c)
#define _atoh(s) ((unsigned int) strtoul((s), NULL, 16))
#define _printf printf
#define _atoi atoi
#define _strcmp strcmp
static void _print_hex_long(unsigned int value) {printf("%08x", value);}
static unsigned int UEM_IDENTITY[] = {0x55454d31, 0x001d0009, 1, 2, 63, 0};
static unsigned int reg, error, pending, probes, writes;
static void write_reg(unsigned int addr, unsigned int value) {
  ++writes;
  if (!error) reg=value | (addr==0xcf00009c ? 0x52410000 : 0);
}
static unsigned int read_reg(unsigned int addr) {return reg;}
static unsigned int status_read(void) {
  ++probes;
  return probes <= pending ? 8 : error;
}
static unsigned int IOBUS_GBE_STREAMPKT_CSR, IOBUS_GBE_STREAMPKT_PORTS, IOBUS_GBE_STREAMPKT_DADDR;
static unsigned int allocs;
static unsigned short _nextport(void) {return 49152 + allocs++;}
static unsigned int _parse_ip(const char *p) {return strcmp(p, "192.168.40.2") ? 3 : 2;}
static void _print_ip_addr(unsigned int v) {printf("192.168.40.%u", v);}
""" + poke + stream + r"""
int main(void) {
  const char *cmd[] = {"poke", "cf00004c", "63"};
  pending=5;
  assert(cmd_poke(3,cmd)==0 && probes==6 && reg==99);
  cmd[2]="100000063";
  assert(cmd_poke(3,cmd)!=0 && writes==1);
  cmd[2]="63";
  error=0x32;
  assert(cmd_poke(3,cmd)!=0 && writes==2 && reg==99); /* same-value busy rejection */
  probes=0; pending=5000;
  assert(cmd_poke(3,cmd)!=0 && probes==4096);
  probes=0; pending=1; error=0;
  cmd[1]="cf00009c"; cmd[2]="7";
  assert(cmd_poke(3,cmd)==0 && reg==0x52410007);
  /* Monitor 1.05 must preserve bit 4 in its expected readback on v29.11.
     The simulated bus only supplies the signature. Hardware validates the mode. */
  UEM_IDENTITY[1]=0x001d000b;
  UEM_IDENTITY[4]=0xff;
  cmd[2]="11";
  assert(cmd_poke(3,cmd)==0 && reg==0x52410011);
  cmd[2]="0";
  assert(cmd_poke(3,cmd)==0 && reg==0x52410000);
  cmd[1]="cf000044"; cmd[2]="11E1A300";
  assert(cmd_poke(3,cmd)==0 && reg==300000000);
  const char *configure[] = {"stream", "192.168.40.2", "48879", "off"};
  assert(cmd_stream(4,configure)==0 && allocs==1);
  assert(IOBUS_GBE_STREAMPKT_CSR==0 && IOBUS_GBE_STREAMPKT_DADDR==2);
  assert(IOBUS_GBE_STREAMPKT_PORTS==0xc000beef);
  const char *on[] = {"stream", "on"};
  assert(cmd_stream(2,on)==0 && IOBUS_GBE_STREAMPKT_CSR==0x10000);
  IOBUS_GBE_STREAMPKT_CSR=0x410000;
  assert(cmd_stream(1,on)==0);
  configure[1]="192.168.40.3";
  assert(cmd_stream(4,configure)!=0 && IOBUS_GBE_STREAMPKT_CSR==0x410000);
  configure[1]="192.168.40.2";
  assert(cmd_stream(4,configure)==0 && IOBUS_GBE_STREAMPKT_CSR==0);
  IOBUS_GBE_STREAMPKT_CSR=0x810000;
  assert(cmd_stream(1,on)==0);
  assert(cmd_stream(2,on)!=0 && IOBUS_GBE_STREAMPKT_CSR==0x810000);
  assert(cmd_stream(4,configure)==0 && IOBUS_GBE_STREAMPKT_CSR==0);
  assert(allocs==1 && IOBUS_GBE_STREAMPKT_PORTS==0xc000beef && IOBUS_GBE_STREAMPKT_DADDR==2);
  return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "settings"
            subprocess.run(["cc", "-Wall", "-Werror", "-x", "c", "-o", binary, "-"],
                           input=fixture, text=True, check=True)
            output = subprocess.check_output([binary]).decode().replace("\r", "")
            self.assertIn("cf00004c = 00000000 <-- 00000063\n", output)
            self.assertIn("Setting rejected.", output)
            self.assertIn("acknowledgement timeout", output)
            self.assertIn("192.168.40.2 49152-->48879 on\nStream start pending.", output)
            self.assertIn("192.168.40.2 49152-->48879 on\nStream stop pending.", output)


if __name__ == "__main__":
    unittest.main()
