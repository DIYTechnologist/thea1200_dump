"""THEA1200 logical NAND to a removable USB drive. Default mode only probes."""

import os
import re
import time
from pathlib import Path

from diagnostic import connect, parser, require, run, version
from usb_target import (
    SECTOR_SIZE,
    TOTAL_SIZE,
    bind_drive,
    confirm,
    destination,
    load_drive,
)

RAM_ADDRESS = 0x4007F800
CHUNK_SIZE = 0x800000
FIRST = "627cd862"
MANIFEST = Path("thea1200-crc32.tsv")
HEADER = "offset\tlength\tcrc32\tstatus\n"
CHUNKS = [(o, min(CHUNK_SIZE, TOTAL_SIZE - o)) for o in range(0, TOTAL_SIZE, CHUNK_SIZE)]
# The vendor driver rejected even a single sector at 0x1cac0000.
PREFIX_END = 0x1CAC0000
EXTRA = (CHUNKS[-1][0], PREFIX_END - CHUNKS[-1][0])
PREFIX_CHUNKS = CHUNKS[:-1] + [EXTRA]
# Each successfully probed subrange matched its all-FF CRC. Require the
# corresponding combined CRC on real NAND data, never synthesize the bytes.
EXTRA_CRC = "e0eb28fa"


def prefix_path(path):
    return path.with_name(path.name + ".458.75MiB.tsv")


def usb(c, operation, offset, size):
    require(operation in ("read", "write"), "Invalid USB command")
    require(
        offset >= 0
        and size > 0
        and offset + size <= TOTAL_SIZE
        and not (offset % SECTOR_SIZE or size % SECTOR_SIZE),
        "USB bounds",
    )
    sector, count = offset // SECTOR_SIZE, size // SECTOR_SIZE
    if operation == "write":
        require((offset, size) in CHUNKS or (offset, size) == EXTRA, "Invalid write range")
    reply = c.command(f"usb {operation} {RAM_ADDRESS:x} {sector:x} {count:x}", 180)
    done = "read" if operation == "read" else "(?:written|write)"
    pattern = (
        rf"USB {operation}:\s*device\s+0\s+block\s+#\s*{sector},\s*"
        rf"count\s+{count}\s+\.\.\.\s*{count}\s+blocks?\s+{done}:\s*OK"
    )
    require(re.fullmatch(pattern, reply), f"Unexpected USB {operation}: {reply!r}")


def crc(c, size):
    reply = c.command(f"crc32 {RAM_ADDRESS:x} {size:x}", 60)
    m = re.fullmatch(
        rf"crc32 for {RAM_ADDRESS:x} \.\.\. {RAM_ADDRESS + size - 1:x}"
        r" ==> ([0-9a-f]{8})",
        reply,
        re.I,
    )
    require(m, f"Invalid CRC response {reply!r}")
    return m[1].lower()


def read_range(c, offset, size):
    require(
        0 <= offset
        and 0 < size <= CHUNK_SIZE
        and offset + size <= TOTAL_SIZE
        and not (offset % SECTOR_SIZE or size % SECTOR_SIZE),
        "Invalid NAND bounds",
    )
    reply = c.command(f"sunxi_flash read {RAM_ADDRESS:x} {offset:x} {size:x}", 180)
    m = re.fullmatch(
        r"(?:\[\d+\.\d+\])?sunxi flash read\s*:offset ([0-9a-f]+), "
        r"(\d+) bytes OK",
        reply,
        re.I,
    )
    require(m and int(m[1], 16) == offset and int(m[2]) == size, f"Invalid NAND read {reply!r}")
    return crc(c, size)


def nand(c, offset, size):
    if (offset, size) == EXTRA:
        value = read_range(c, offset, size)
        require(value == EXTRA_CRC, f"Additional NAND data CRC {value} != {EXTRA_CRC}")
        return value
    require((offset, size) in CHUNKS, "Invalid NAND range")
    value = read_range(c, offset, size)
    require(offset or value == FIRST, f"First CRC {value} != {FIRST}")
    return value


def probe(c):
    version(c)
    body = c.command("usb start", 60)
    lines = [" ".join(line.split()) for line in body.splitlines()]
    if lines[:1] == ["stop sunxi ehci0 ok..."]:
        lines.pop(0)
    require(
        len(lines) == 8
        and re.fullmatch(
            r"scanning bus 0 for devices\.\.\. [1-9]\d* USB Device\(s\) found", lines[-2]
        ),
        f"Unexpected USB scan {body!r}",
    )
    require(
        lines[:-2]
        == [
            "(Re)start USB...",
            "USB0: start sunxi ehci0...",
            "config usb pin success",
            "config usb clk ok",
            "sunxi ehci0 init ok...",
            "USB EHCI 1.00",
        ]
        and lines[-1] == "scanning usb for storage devices... 1 Storage Device(s) found",
        f"Unexpected USB scan {body!r}",
    )
    drive = destination(c)
    # Distinguish hex arguments from decimal and check decimal status reporting.
    usb(c, "read", 0x11 * SECTOR_SIZE, 0x10 * SECTOR_SIZE)
    print(f"\nProbe passed. {drive}")
    return drive


def load_manifest(path, complete=False, *, extended=False):
    chunks = PREFIX_CHUNKS if extended else CHUNKS
    with path.open("r", encoding="ascii") as f:
        require(f.readline() == HEADER, "Unexpected manifest header")
        result = []
        for i, line in enumerate(f):
            require(i < len(chunks), "Extra manifest row")
            offset, size = chunks[i]
            m = re.fullmatch(rf"{offset:x}\t{size:x}\t([0-9a-f]{{8}})\tverified\n", line)
            require(m and (i or m[1] == FIRST), f"Invalid manifest row {i + 2}")
            if (offset, size) == EXTRA:
                require(m[1] == EXTRA_CRC, "Unexpected prefix CRC")
            result.append(m[1])
        require(not complete or len(result) == len(chunks), "Incomplete manifest")
        return result


def save(f, line):
    f.write(line)
    f.flush()
    os.fsync(f.fileno())


def verify(c, offset, size, previous, pending):
    print("\nReading NAND and checking CRC32")
    source = nand(c, offset, size)
    print(f"\nSource CRC32 {source}")
    if previous is None:
        with pending.open("x", encoding="ascii") as journal:
            save(journal, f"{offset:x}\t{size:x}\t{source}\n")
        print("Writing USB")
        usb(c, "write", offset, size)
    else:
        require(source == previous, f"NAND CRC differs from manifest {previous}")
    # Replace source RAM before verification to expose a no-op USB read.
    print("\nPreparing readback buffer")
    other = CHUNKS[2 if offset == 0 else 0]
    alternate = nand(c, *other)
    if size != other[1]:
        alternate = crc(c, size)
    require(alternate != source, "Readback buffer indistinguishable from source")
    print("\nReading USB and checking CRC32")
    usb(c, "read", offset, size)
    value = crc(c, size)
    print(f"\nDestination CRC32 {value}")
    require(value == source, f"CRC mismatch at {offset:#x}, expected {source}")
    return value


def backup(c, path, resume, *, extended=False):
    drive = load_drive(path)
    destination(c, drive)
    chunks = PREFIX_CHUNKS if extended else CHUNKS
    total = PREFIX_END if extended else TOTAL_SIZE
    prior = load_manifest(path) if resume else []
    record = prefix_path(path)
    if extended:
        require(resume and len(prior) == 57, "Recovery requires 57 verified chunks")
        print("PARTIAL recovery only. The last 3.25 MiB remain unverified.")
        if record.exists():
            recovered = load_manifest(record, extended=True)
            require(recovered[:57] == prior, "Prefix manifest conflicts with original")
            prior = recovered
    else:
        require(not record.exists(), "Separate prefix manifest exists. Inspect before continuing.")
        record = path
    if not resume:
        require(not path.exists(), f"{path} exists. Refusing overwrite.")
    pending = path.with_name(path.name + ".pending")
    uncertain = None
    if pending.exists():
        require(resume, "Existing pending write. Inspect the previous session.")
        row = pending.read_text(encoding="ascii")
        for i, (offset, size) in enumerate(chunks):
            match = re.fullmatch(rf"{offset:x}\t{size:x}\t([0-9a-f]{{8}})\n", row)
            if match:
                require(
                    i == len(prior) or (i == len(prior) - 1 and prior[i] == match[1]),
                    "Pending write conflicts with manifest",
                )
                uncertain = (i, match[1])
                print(f"Checking interrupted write at {offset:#x} without rewriting it")
                break
        require(uncertain, "Malformed pending write record")
    if extended and uncertain:
        require(uncertain[0] == 57 and uncertain[1] == EXTRA_CRC, "Unexpected pending range")
    if extended and not record.exists():
        require(not pending.exists(), "Unresolved original write")
        # Test the combined read before committing time to full revalidation.
        nand(c, *CHUNKS[0])
        nand(c, *EXTRA)
    # A pending range is read back, never written again.
    next_write = len(prior) + int(bool(uncertain and uncertain[0] == len(prior)))
    if next_write < len(chunks):
        confirm(drive)
        destination(c, drive)
    started = time.monotonic()
    create = not resume or (extended and not record.exists())
    with record.open("x" if create else "a", encoding="ascii") as f:
        if create:
            save(f, path.read_text(encoding="ascii") if extended else HEADER)
        for i, (offset, size) in enumerate(chunks):
            old = i < len(prior)
            print(
                f"\nChunk {i + 1}/{len(chunks)} NAND {offset:#010x} "
                f"{'revalidate' if old else 'copy'}"
            )
            recovering = uncertain and uncertain[0] == i
            expected = uncertain[1] if recovering else (prior[i] if old else None)
            if expected is None:
                destination(c, drive)
            value = verify(c, offset, size, expected, pending)
            if not old:
                save(f, f"{offset:x}\t{size:x}\t{value}\tverified\n")
            if recovering or not old:
                pending.unlink()
            elapsed = max(time.monotonic() - started, 0.001)
            done = offset + size
            rate = done / elapsed
            print(
                f"{done / 2**20:g}/{total / 2**20:g} MiB verified ({100 * done / total:.2f}%) "
                f"elapsed {elapsed:.1f}s, average {rate / 2**20:.2f} MiB/s, "
                f"ETA {(total - done) / rate:.0f}s"
            )
            if not prior and i == 0:
                print("First chunk verified. Inspect log before running resume.")
                return
    if extended:
        print(f"Partial backup verified through {PREFIX_END:#x} exclusive. Record {record}")
    else:
        print("All 58 chunks verified on target. Await independent host verification.")


def prefix_values(path):
    rows = load_manifest(path)
    require(len(rows) == 57, "Expected 57 verified chunks in original manifest")
    require(not path.with_name(path.name + ".pending").exists(), "Unresolved USB write")
    record = prefix_path(path)
    if record.exists():
        recovered = load_manifest(record, complete=True, extended=True)
        require(recovered[:57] == rows, "Prefix manifest conflicts with original")
        return recovered
    return rows


def stop_usb(c, path, prefix=False):
    if prefix:
        prefix_values(path)
        print("Incomplete backup. Stopping USB for prefix extraction only.")
    else:
        load_manifest(path, complete=True)
    require(not path.with_name(path.name + ".pending").exists(), "Unresolved USB write")
    destination(c, load_drive(path))
    body = c.command("usb stop", 30)
    require(
        re.fullmatch(r"(?:stopping USB\.{2,3}\s+)?stop sunxi ehci0 ok\.{3}", body),
        f"Inspect USB stop status manually before removal: {body!r}",
    )
    print("\nUSB controller stopped. Move the USB drive to Fedora with automount disabled.")


def main():
    p = parser()
    p.add_argument(
        "mode",
        nargs="?",
        choices=["probe", "first", "resume", "extend-prefix", "stop", "stop-prefix"],
        default="probe",
    )
    p.add_argument("--manifest", type=Path, default=MANIFEST)
    args = p.parse_args()
    with connect(args) as c:
        if args.mode in ("stop", "stop-prefix"):
            stop_usb(c, args.manifest, prefix=args.mode == "stop-prefix")
            return
        drive = probe(c)
        if args.mode == "probe":
            # Exercise the same idle period and commands as a human confirmation.
            print("Testing read-only operation after a 3 second pause...")
            time.sleep(3)
            destination(c, drive)
            bind_drive(args.manifest, drive)
            print("Post-pause storage and current device verified.")
        else:
            backup(c, args.manifest, args.mode != "first", extended=args.mode == "extend-prefix")


if __name__ == "__main__":
    run(main)
