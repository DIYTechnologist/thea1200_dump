"""Identify one removable U-Boot disk and bind it to a backup session."""

import json
import os
import re
from dataclasses import asdict, dataclass

from diagnostic import require

SECTOR_SIZE = 512
TOTAL_SIZE = 0x1CE00000

# Use the exact sector count. The human-readable MB/GB figures are rounded.
LISTING = re.compile(
    r"0:[ \t]+Vendor:[ \t]*(?P<vendor>[^\r\n]*?)[ \t]+Rev:[ \t]*(?P<revision>[^\r\n]*?)"
    r"[ \t]+Prod:[ \t]*(?P<product>[^\r\n]*)\r?\n"
    r"[ \t]*Type:[ \t]+Removable Hard Disk[ \t]*\r?\n"
    r"[ \t]*Capacity:[ \t]+[\d.]+ [KMGT]B = [\d.]+ [KMGT]B "
    r"\((?P<sectors>\d+) x (?P<sector_size>\d+)\)"
)


@dataclass(frozen=True)
class Drive:
    vendor: str
    product: str
    revision: str
    sectors: int
    sector_size: int

    def __post_init__(self):
        require(
            all(
                isinstance(v, str) and v.isascii() and (not v or v.isprintable())
                for v in (self.vendor, self.product, self.revision)
            ),
            "Invalid USB identity",
        )
        require(bool(self.vendor.strip() or self.product.strip()), "Unnamed USB device")
        require(
            type(self.sectors) is int
            and type(self.sector_size) is int
            and self.sector_size == SECTOR_SIZE
            and self.capacity >= TOTAL_SIZE,
            f"Need at least {TOTAL_SIZE} bytes and {SECTOR_SIZE}-byte sectors",
        )

    @property
    def capacity(self):
        return self.sectors * self.sector_size

    @property
    def phrase(self):
        return "ERASE " + (self.vendor or self.product).upper()

    def __str__(self):
        return (
            f"USB 0 {self.vendor} {self.product} (rev {self.revision}), "
            f"{self.sectors} x {self.sector_size} = {self.capacity} bytes"
        )

    @classmethod
    def parse(cls, body, prefix):
        match = LISTING.fullmatch(body.removeprefix(prefix))
        require(body.startswith(prefix) and match, f"Unexpected USB listing {body!r}")
        return cls(
            match["vendor"].strip(),
            match["product"].strip(),
            match["revision"].strip(),
            int(match["sectors"]),
            int(match["sector_size"]),
        )


def destination(c, expected=None):
    storage = Drive.parse(c.command("usb storage"), "Device ")
    current = Drive.parse(c.command("usb dev"), "USB device ")
    require(current == storage, f"Selected device differs from storage listing: {current}")
    require(
        expected is None or storage == expected, f"USB changed. Expected {expected}, got {storage}"
    )
    return storage


def identity_path(manifest):
    return manifest.with_name(manifest.name + ".usb.json")


def load_drive(manifest):
    path = identity_path(manifest)
    require(path.is_file(), f"Missing {path}. Run the read-only probe first.")
    try:
        return Drive(**json.loads(path.read_text(encoding="ascii")))
    except TypeError as exc:
        raise ValueError(f"Malformed USB identity in {path}") from exc


def bind_drive(manifest, drive):
    path = identity_path(manifest)
    if path.exists():
        require(load_drive(manifest) == drive, f"Different USB device recorded in {path}")
        return
    require(
        not manifest.exists() and not manifest.with_name(manifest.name + ".pending").exists(),
        "Cannot bind a new device to an existing transfer",
    )
    with path.open("x", encoding="ascii") as f:
        json.dump(asdict(drive), f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())


def confirm(drive):
    print(
        f"\n{drive}\nRaw writes destroy existing data, including the partition table.\n"
        f"Type {drive.phrase} to authorize this run: ",
        end="",
        flush=True,
    )
    with open("/dev/tty", encoding="utf8") as tty:
        require(tty.readline() == drive.phrase + "\n", "Cancelled")
