"""Exercise monitor formatting, firmware ID, manifest, image and receiver together."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from python_analysis.firmware_identity import Firmware, LEGACY, REPLAY_RELEASES, SUPPORTED, sha256, verify_deployment


ROOT = Path(__file__).resolve().parents[1]
BANNER = "Purdue debug monitor 1.03 - AMC502+XAUI+FMC228(1) version."
CURRENT = max(SUPPORTED, key=lambda version: int(version.split(".")[1]))
MONITOR, FORMAT, FEATURES = SUPPORTED[CURRENT]
WORDS = [0x55454D31, 0x001D0000 + int(CURRENT.split(".")[1]), 0x20601B7C, FORMAT, FEATURES]
RESPONSE = (BANNER + "\nUEM identity 55454d31 firmware 001d0006 build 20601b7c "
            "format 00000001 capabilities 00000007\n$ ")


class IdentityTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.image = root / "top_fmc228_pcie_v29.6.bit"
        self.image.write_bytes(b"fixture")
        self.receiver = root / "udp-recv"
        self.receiver.write_bytes(b"receiver")
        self.path = root / "manifest.json"
        self.info = dict(bitfile=self.image.name, bitfile_sha256=sha256(self.image),
                         receiver_sha256=sha256(self.receiver), uem_firmware="v29.6",
                         uem_monitor="1.03", uem_build_id="20601b7c", uem_data_format=1,
                         uem_capabilities="00000007", source_commit="d" * 40)
        self.receipt = f"{self.image.name}\nBitfile SHA-256: {sha256(self.image)}\n"

    def verify(self, response=RESPONSE, **changes):
        self.path.write_text(json.dumps({**self.info, **changes}))
        return verify_deployment(self.path, self.receiver, self.receipt, response)

    def test_real_monitor_command(self):
        source = (ROOT / "vivado_project/src/sdk/monitor_amc502/src/monitor_amc502_fmc228.c").read_text()
        functions = source[source.index("void print_version()"):source.index("int cmd_help(int,const char **);")]
        fixture = """
#include <stdio.h>
static void _print_hex_long(unsigned int word) {printf("%%08x", word);}
#define __puts(s) fputs(s, stdout)
#define _puts(s) fputs(s, stdout)
static unsigned int UEM_IDENTITY[] = {%s};
%s
int main(void) { return cmd_ver(1, NULL); }
""" % (", ".join(map(str, WORDS)), functions)
        executable = self.path.parent / "cmd-ver"
        subprocess.run(["cc", "-x", "c", "-Wall", "-Werror", "-o", executable, "-"],
                       input=fixture, text=True, check=True)
        actual = subprocess.check_output([executable]).decode("ascii")
        self.assertEqual(Firmware.from_monitor(actual),
                         Firmware(CURRENT, "20601b7c", FORMAT, f"{FEATURES:08x}", MONITOR))

    def test_udp_guard(self):
        current = RESPONSE.replace("001d0006", "001d0007").replace("00000007", "0000000f")
        firmware = Firmware.from_monitor(current)
        self.assertEqual((firmware.version, firmware.capabilities, firmware.data_format), ("v29.7", "0000000f", 1))
        with self.assertRaises(ValueError):
            Firmware.from_monitor(current.replace("0000000f", "00000007"))
        with self.assertRaises(ValueError):
            self.verify(current)

    def test_header(self):
        self.assertEqual(self.verify().header(), "UEM Firmware: v29.6\nUEM Build ID: 20601b7c\n"
                         "UEM Data Format: 1\nUEM Capabilities: 00000007\n")

    def test_replay_releases_keep_the_board_identity_and_reject_swapped_images(self):
        self.info.update(uem_firmware="v29.14", uem_data_format=2,
                         uem_capabilities="000003ff", uem_monitor="1.05")
        for label, build, other in (("v30.0.0", "6b2472e0", "v31.0.0"),
                                    ("v31.0.0", "6b24379d", "v31.0.1"),
                                    ("v31.0.1", "6b24779d", "v31.0.0")):
            reply = (BANNER.replace("1.03", "1.05") + "\nUEM identity 55454d31 firmware 001d000e "
                     f"build {build} format 00000002 capabilities 000003ff\n$ ")
            self.image = self.image.rename(self.path.parent / f"top_fmc228_pcie_{label}.bit")
            self.receipt = f"{self.image.name}\nBitfile SHA-256: {sha256(self.image)}\n"
            self.info.update(bitfile=self.image.name, uem_build_id=build)
            self.assertEqual(REPLAY_RELEASES[label][0], build)
            with self.assertRaisesRegex(ValueError, "match one v29.14"):
                self.verify(reply)
            with patch.dict(REPLAY_RELEASES, {label: (build, sha256(self.image))}):
                for version in ("v29.14", label):
                    self.assertEqual(self.verify(reply, uem_firmware=version).version, "v29.14")
                for old, new in ((build, REPLAY_RELEASES[other][0]), ("000003ff", "000000ff"),
                                 ("001d000e", "001e0000")):
                    with self.subTest(label=label, old=old), self.assertRaises(ValueError):
                        self.verify(reply.replace(old, new))
                with self.assertRaises(ValueError):
                    self.verify(reply, uem_firmware=other)
                self.image = self.image.rename(self.path.parent / f"top_fmc228_pcie_{other}.bit")
                self.receipt = f"{self.image.name}\nBitfile SHA-256: {sha256(self.image)}\n"
                with self.assertRaisesRegex(ValueError, "match one v29.14"):
                    self.verify(reply, bitfile=self.image.name)

    def test_bad_manifest(self):
        for key, value in (("uem_firmware", "v29.4"), ("uem_build_id", "00003456"),
                           ("uem_capabilities", "00000003"), ("uem_data_format", 2),
                           ("uem_data_format", True), ("uem_monitor", "1.02"),
                           ("source_commit", ""), ("bitfile", "../unexpected.bit"),
                           ("receiver_sha256", "a"*64), ("bitfile_sha256", "a"*64), ("legacy", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(**{key: value})

    def test_bad_board(self):
        for old, new in (("1.03", "1.02"), ("20601b7c", "00000000"), ("20601b7c", "80000000"),
                         ("20601b7c", "20601b7d"), ("55454d31", "52410000"), ("001d0006", "001d0005"),
                         ("00000007", "00000000"), ("00000001", "00000002")):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                self.verify(RESPONSE.replace(old, new))
        for reply in ("", BANNER, RESPONSE + "\n" + RESPONSE):
            with self.assertRaises(ValueError):
                self.verify(reply)

    def test_wrong_files(self):
        self.image.write_bytes(b"stale")
        with self.assertRaises(ValueError):
            self.verify()
        self.image.write_bytes(b"fixture")
        self.receiver.write_bytes(b"stale")
        with self.assertRaises(ValueError):
            self.verify()
        self.receiver.write_bytes(b"receiver")
        self.receipt += "Bitfile SHA-256: " + sha256(self.image) + "\n"
        with self.assertRaises(ValueError):
            self.verify()

    def test_legacy_requires_explicit_provenance(self):
        old = BANNER.replace("1.03", "1.02")
        for version, digest in LEGACY.items():
            name = f"top_fmc228_pcie_{version}.bit"
            self.receipt = f"{name}\nBitfile SHA-256: {digest}\n"
            self.info.update(uem_firmware=version, bitfile=name, bitfile_sha256=digest)
            with patch("python_analysis.firmware_identity.sha256", side_effect=lambda p:
                       sha256(p) if p == self.receiver else digest):
                with self.assertRaises(ValueError):
                    self.verify(old)
                self.assertIsNone(self.verify(old, legacy=True))
                with self.assertRaises(ValueError):
                    self.verify(RESPONSE, legacy=True)


if __name__ == "__main__":
    unittest.main()
