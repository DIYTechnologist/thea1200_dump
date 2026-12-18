"""Read the selected USB disk on Linux and verify the stored image independently."""

import argparse
import hashlib
import json
import os
import stat
import subprocess
import tempfile
import zlib
from pathlib import Path

from diagnostic import require, run
from thea1200_dump import (
    CHUNKS,
    MANIFEST,
    PREFIX_CHUNKS,
    TOTAL_SIZE,
    load_manifest,
    prefix_values,
)
from usb_target import load_drive

IMAGE = "thea1200-logical.bin"
PARTS = [
    ("reserved.bin", 0, 0x1000000),
    ("boot.img", 0x1000000, 0x2000000),
    ("rootfs.img", 0x2000000, TOTAL_SIZE),
]


def normalize(text):
    return " ".join((text or "").split()).casefold()


def disk_info(path, expected):
    fields = "PATH,VENDOR,MODEL,SERIAL,TRAN,RM,SIZE,LOG-SEC,TYPE,MAJ:MIN,RO"
    disks = json.loads(subprocess.check_output(["lsblk", "-bdJ", "-o", fields, str(path)]))[
        "blockdevices"
    ]
    require(len(disks) == 1, "Ambiguous disk")
    d = disks[0]
    print(d)
    require(
        d["path"] == str(path)
        and d["type"] == "disk"
        and d["rm"]
        and d["tran"] == "usb"
        and normalize(d["vendor"]) == normalize(expected.vendor)
        and normalize(d["model"]) == normalize(expected.product)
        and d["size"] == expected.capacity
        and d["log-sec"] == expected.sector_size,
        f"Expected a removable whole USB disk matching {expected}",
    )
    return d


def check(data, size, value, offset):
    require(len(data) == size, f"Short read at {offset:#x}")
    actual = f"{zlib.crc32(data):08x}"
    require(actual == value, f"CRC at {offset:#x}: {actual} != {value}")


def layout(values, prefix):
    if not prefix:
        return CHUNKS
    return PREFIX_CHUNKS if len(values) == 58 else CHUNKS[:-1]


def verify_image(image, values, prefix=False):
    chunks = layout(values, prefix)
    length = sum(size for _, size in chunks)
    require(image.stat().st_size == length, "Unexpected image length")
    require(len(values) == len(chunks), "Wrong checksum count")
    sha = hashlib.sha256()
    with image.open("rb") as f:
        for (offset, size), value in zip(chunks, values):
            data = f.read(size)
            check(data, size, value, offset)
            sha.update(data)
        for pos, magic in [(8, b"softw411"), (0x1000000, b"ANDROID!"), (0x2000438, b"\x53\xef")]:
            f.seek(pos)
            require(f.read(len(magic)) == magic, f"Missing signature at {pos:#x}")
        if prefix:
            f.seek(0x2000400)
            sb = f.read(1024)
            require(
                int.from_bytes(sb[4:8], "little") == 98304
                and int.from_bytes(sb[24:28], "little") == 2
                and not (sb[96] & 0x80 and any(sb[336:340])),
                "Unexpected rootfs geometry for 384 MiB filesystem",
            )
    return sha.hexdigest()


def files(chunks, prefix):
    parts = PARTS
    name_out = IMAGE
    if prefix:
        length = sum(size for _, size in chunks)
        name_out = f"thea1200-prefix-{length / 2**20:g}MiB.bin"
        parts = PARTS[:2] + [("rootfs-filesystem.img", 0x2000000, 0x1A000000)]
    return name_out, parts


def extract(source, directory, values, prefix=False):
    chunks = layout(values, prefix)
    name_out, parts = files(chunks, prefix)
    if prefix:
        print(f"Partial backup. {TOTAL_SIZE - sum(n for _, n in chunks)} bytes excluded.")
    require(len(values) == len(chunks), "Wrong checksum count")
    directory.mkdir(mode=0o700)
    image = directory / name_out
    with tempfile.NamedTemporaryFile(dir=directory) as tmp:
        for (offset, size), value in zip(chunks, values, strict=True):
            data = source.read(size)
            check(data, size, value, offset)
            tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        digest = verify_image(Path(tmp.name), values, prefix)
        os.link(tmp.name, image)
    with (directory / (name_out + ".sha256")).open("x") as f:
        print(digest, " " + name_out, file=f)
    print("SHA256", digest, flush=True)
    with image.open("rb") as f:
        for name, start, end in parts:
            target = directory / name
            with target.open("xb") as out:
                for pos in range(start, end, 2**20):
                    data = f.read(2**20)
                    require(len(data) == 2**20, "Truncated image")
                    out.write(data)
            subprocess.run(["file", "--", target], check=True)
    subprocess.run(["dumpe2fs", "-h", directory / parts[-1][0]], check=True)
    return digest


def verify_files(directory, values, prefix):
    chunks = layout(values, prefix)
    image_name, parts = files(chunks, prefix)
    image = directory / image_name
    digest = verify_image(image, values, prefix)
    require(
        (directory / (image_name + ".sha256")).read_text() == f"{digest}  {image_name}\n",
        "SHA256 mismatch",
    )
    with image.open("rb") as source:
        for name, start, end in parts:
            path = directory / name
            require(path.stat().st_size == end - start, f"Unexpected size of {name}")
            source.seek(start)
            with path.open("rb") as part:
                while data := part.read(2**20):
                    require(data == source.read(len(data)), f"Image mismatch in {name}")
            subprocess.run(["file", "--", path], check=True)
    subprocess.run(["e2fsck", "-fn", directory / parts[-1][0]], check=True)
    print(f"Verified {len(values)} ranges, all extracted files and SHA256 {digest}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "disk", nargs="?", type=Path, help="whole USB disk, preferably /dev/disk/by-id/..."
    )
    p.add_argument("--manifest", type=Path, default=MANIFEST)
    p.add_argument("--output", type=Path)
    p.add_argument(
        "--prefix",
        action="store_true",
        help="extract the verified 456 or 458.75 MiB prefix and 384 MiB filesystem",
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--from-image", type=Path, help="extract fresh copies from an existing image")
    mode.add_argument("--verify", action="store_true", help="check saved files without a disk")
    mode.add_argument(
        "--protect", action="store_true", help="set the matching Linux disk read-only"
    )
    args = p.parse_args()
    values = (
        prefix_values(args.manifest) if args.prefix else load_manifest(args.manifest, complete=True)
    )
    length = sum(size for _, size in layout(values, args.prefix))
    output = args.output or Path(f"partial-{length / 2**20:g}MiB" if args.prefix else "verified")
    if args.from_image:
        require(not args.disk and args.from_image.is_file(), "Provide one saved image only")
        verify_image(args.from_image, values, args.prefix)
        with args.from_image.open("rb") as source:
            extract(source, output, values, args.prefix)
        return
    if args.verify:
        require(not args.disk, "Offline verification needs no disk")
        verify_files(output, values, args.prefix)
        return
    require(args.disk, "Specify a whole disk")
    expected = load_drive(args.manifest)
    path = args.disk.resolve(strict=True)
    require(path.is_block_device(), "Expected a Linux block device")
    before = disk_info(path, expected)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_EXCL), "rb", buffering=0) as source:
        info = os.fstat(source.fileno())
        dev = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        require(
            stat.S_ISBLK(info.st_mode)
            and dev == before["maj:min"]
            and before == disk_info(path, expected),
            "Disk changed",
        )
        if args.protect:
            # Use the already verified, exclusively opened device descriptor.
            import fcntl
            import struct

            fcntl.ioctl(source.fileno(), 0x125D, struct.pack("i", 1))  # Linux BLKROSET
            require(disk_info(path, expected)["ro"], "Failed to set read-only flag")
            print("Linux device is read-only")
            return
        require(before["ro"], "Set the drive read-only with make protect first")
        # When sudo is needed to open the disk, create files and run filesystem
        # inspectors as the invoking user, using only the open read-only handle.
        if os.geteuid() == 0 and "SUDO_UID" in os.environ:
            uid, gid = int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"])
            require(uid > 0 and gid > 0, "Expected a non-root invoking user")
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
        extract(source, output, values, args.prefix)


if __name__ == "__main__":
    run(main)
