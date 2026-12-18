"""Verify a UEM image, receiver and live 'ver' response before acquisition.

The deployment manifest lives beside the named bitfile. A build ID is a
lookup key, never a checksum. The same manifest pins the bitfile SHA-256,
the exact receiver and the expected on-board capabilities.
"""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re


# (monitor, wire format, mandatory and allowed capability bits).
# Bit 0 acknowledged handoff, bit 1 RAW1, bit 2 common trigger accounting.
# Bit 3 atomic UDP packets with descriptor and payload admission guards.
# Bit 4 short gates, checked 300M-tick limit and full 32-bit peak timestamps.
# Bit 5 coherent settings, rejection readback and drain-before-close.
# Bit 6 coordinated peak recovery and cancellation of unpublished packets.
# Bit 7 simultaneous channel-major RAW4 with the same format 2 peaks.
# Bits 8 and 9 input-4 replay and continuous addressing across 64 slots.
SUPPORTED = {
    "v29.6": ("1.03", 1, 0x07),
    "v29.7": ("1.03", 1, 0x0f),
    "v29.8": ("1.04", 2, 0x1f),
    "v29.9": ("1.05", 2, 0x3f),
    "v29.10": ("1.05", 2, 0x7f),
    "v29.11": ("1.05", 2, 0xff),
    "v29.14": ("1.05", 2, 0x3ff),
}
# These images report v29.14 on the wire. Bind each one to its exact
# build and digest, even when a manifest uses the board's version string.
REPLAY_RELEASES = {
    "v30.0.0": ("6b2472e0", "5016c6184e43779e392a3adb1305e63c7f991aa2cafe5a2db88229d1e25c47f3"),
    "v31.0.0": ("6b24379d", "655e4c6fa2096d9fca0ba85b0e22d4ca925e67868711d4b37fc28c0b5664d385"),
    "v31.0.1": ("6b24779d", "360d62f65482c8af0c5d97a1f436c75424e910afec275c2e389e024944ff73ea"),
}
LEGACY = {
    "v29.4": "495104bc2084940561b9619c0d315014ce5f44f4fc2ae98f953cbd63d1d01818",
    "v29.5": "ba1aeafa29283a43b4023c85a2994cb3f33ff8873d1ae410e24c3d84051e94d8",
}
BANNER = re.compile(r"^Purdue debug monitor ([0-9]+\.[0-9]+) - AMC502\+XAUI\+FMC228\(1\) version\.$", re.M)
IDENTITY = re.compile(
    r"^UEM identity 55454d31 firmware ([0-9a-f]{8}) build ([0-9a-f]{8}) "
    r"format ([0-9a-f]{8}) capabilities ([0-9a-f]{8})$", re.M
)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class Firmware:
    version: str
    build: str
    data_format: int
    capabilities: str
    monitor: str

    @classmethod
    def from_monitor(cls, response):
        text = response.replace("\r", "")
        banners = BANNER.findall(text)
        identities = IDENTITY.findall(text)
        if len(banners) != 1 or len(identities) != 1 or text.count("UEM identity ") != 1:
            raise ValueError("Missing or ambiguous UEM hardware identity")
        version, build, data_format, flags = identities[0]
        version = f"v{int(version[:4], 16)}.{int(version[4:], 16)}"
        if not 0 < int(build, 16) <= 0x7fffffff:
            raise ValueError("An unassigned or invalid UEM build ID cannot acquire data")
        if SUPPORTED.get(version) != (banners[0], int(data_format, 16), int(flags, 16)):
            raise ValueError("Unsupported firmware, monitor, wire format or capabilities")
        return cls(version, build, int(data_format, 16), flags, banners[0])

    def run_fields(self):
        return {"uem_firmware": self.version, "uem_build_id": self.build,
                "uem_data_format": self.data_format, "uem_capabilities": self.capabilities,
                "uem_monitor": self.monitor}

    def header(self):
        return (f"UEM Firmware: {self.version}\nUEM Build ID: {self.build}\n"
                f"UEM Data Format: {self.data_format}\nUEM Capabilities: {self.capabilities}\n")


def verify_deployment(manifest, receiver, receipt, response):
    """Require agreement of a pinned local image, hardware and deployment receipt.

    A legacy manifest is an explicit choice backed by a verified programming
    record. Monitor 1.02 cannot identify a particular legacy bitstream.
    """
    manifest = Path(manifest)
    info = json.loads(manifest.read_text())
    if not isinstance(info, dict) or not isinstance(info.get("uem_firmware"), str):
        raise ValueError("Invalid firmware manifest")
    image = info.get("bitfile", "")
    version = info["uem_firmware"]
    release = next((v for v in REPLAY_RELEASES if image == f"top_fmc228_pcie_{v}.bit"), None)
    if release and version == release:
        version = info["uem_firmware"] = "v29.14"
    if version not in SUPPORTED and version not in LEGACY:
        raise ValueError("Unknown firmware version")
    if not (release and version == "v29.14") and (not isinstance(image, str) or not re.fullmatch(
            rf"top_fmc228_pcie_{re.escape(version)}(?:_[0-9a-f]{{8}})?\.bit", image)):
        raise ValueError("Unexpected version or bitfile name")
    digest = sha256(manifest.parent / image)
    if version == "v29.14":
        identity = (info.get("uem_build_id"), digest)
        # Preserve the original v29.14 bench filename for archived deployments.
        allowed = [REPLAY_RELEASES[release]] if release else REPLAY_RELEASES.values()
        if identity not in allowed:
            raise ValueError("Bitfile name, build ID and SHA-256 must match one v29.14 deployment")
    if info.get("bitfile_sha256") != digest or receipt.splitlines() != [image, f"Bitfile SHA-256: {digest}"]:
        raise ValueError("Bitfile checksum or deployment receipt differs from manifest")
    if info.get("receiver_sha256") != sha256(receiver):
        raise ValueError("Receiver checksum differs from manifest")
    if version in LEGACY:
        if (info.get("legacy") is not True or digest != LEGACY[version]
                or BANNER.findall(response.replace("\r", "")) != ["1.02"] or "UEM identity" in response):
            raise ValueError("Explicit legacy provenance and matching monitor required")
        return None
    if info.get("legacy", False) is not False or not re.fullmatch("[0-9a-f]{40}", str(info.get("source_commit"))):
        raise ValueError("Missing source commit or invalid legacy flag")
    actual = Firmware.from_monitor(response)
    for key, observed in actual.run_fields().items():
        if type(info.get(key)) is not type(observed) or info[key] != observed:
            raise ValueError(f"Live {key} differs from manifest")
    return actual
