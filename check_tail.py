"""Read-only final NAND range diagnostic. No USB operations or manifest writes."""

import re

from diagnostic import connect, parser, require, run, version
from thea1200_dump import (
    CHUNKS,
    RAM_ADDRESS,
    SECTOR_SIZE,
    TOTAL_SIZE,
    crc,
    nand,
    read_range,
)


def check_tail(c):
    version(c)
    start, length = CHUNKS[-1]
    mib = 1 << 20
    ranges = [(start + i * mib, mib) for i in range(length // mib - 1)]
    ranges += [(TOTAL_SIZE - mib, mib - SECTOR_SIZE), (TOTAL_SIZE - SECTOR_SIZE, SECTOR_SIZE)]
    check_ranges(c, ranges)


def check_ranges(c, ranges):
    for offset, size in ranges:
        print(f"\nChecking [{offset:#x}, {offset + size:#x})")
        # Replace any previous erased-looking data with a known NAND buffer.
        nand(c, *CHUNKS[0])
        before = crc(c, size)
        value = read_range(c, offset, size)
        require(value != before, f"RAM unchanged at {offset:#x}, inconclusive")
        print(f"\nRead {offset:#x} + {size:#x}, CRC {value}, prior RAM {before}")
    print("All tail subranges responded successfully. No USB operations performed.")


def superblock(c):
    root = 0x2000000
    read_range(c, root, 0x1000)
    addr = RAM_ADDRESS + 0x400
    body = c.command(f"md.b {addr:x} 40")
    lines = body.splitlines()
    require(len(lines) == 4, f"Unexpected superblock dump {body!r}")
    raw = bytearray()
    for i, line in enumerate(lines):
        match = re.fullmatch(
            rf"{addr + i * 16:x}: ((?:[0-9a-f]{{2}} +){{15}}[0-9a-f]{{2}}) +.+", line, re.I
        )
        require(match, f"Unexpected superblock line {line!r}")
        raw.extend(bytes.fromhex(match[1]))
    require(raw[56:58] == b"\x53\xef", "Missing ext magic")
    blocks = int.from_bytes(raw[4:8], "little")
    shift = int.from_bytes(raw[24:28], "little")
    require(shift <= 6 and blocks > 0, "Unexpected ext block count or size")
    size = blocks * (1024 << shift)
    require(root + size <= TOTAL_SIZE, "Filesystem extends beyond requested range")
    print(f"\nRootfs superblock indicates {size} bytes, ending at {root + size:#x} exclusive.")
    return size


def edge(c):
    version(c)
    superblock(c)
    boundary = 0x1CA00000
    # Check the last sector of the good MiB and first sector of the rejected
    # MiB separately. If readable, narrow the remainder without repeating it.
    ranges = [(boundary - SECTOR_SIZE, SECTOR_SIZE), (boundary, SECTOR_SIZE)]
    size = SECTOR_SIZE
    while size < 0x100000:
        ranges.append((boundary + size, size))
        size *= 2
    check_ranges(c, ranges)


def narrow_ranges(start, end):
    """Test one sector, then approach end using progressively smaller reads."""
    require(
        CHUNKS[-1][0] <= start < end <= TOTAL_SIZE
        and start % SECTOR_SIZE == end % SECTOR_SIZE == 0,
        "Expected aligned bounds inside the final 6 MiB",
    )
    ranges = [(start, SECTOR_SIZE)]
    cursor = start + SECTOR_SIZE
    while cursor < end:
        remaining = (end - cursor) // SECTOR_SIZE
        length = max(1, remaining // 2) * SECTOR_SIZE
        ranges.append((cursor, length))
        cursor += length
    return ranges


def main():
    p = parser()
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--narrow",
        nargs=2,
        type=lambda x: int(x, 16),
        metavar=("START", "END"),
        help="test a hex byte range, end exclusive",
    )
    mode.add_argument(
        "--edge",
        action="store_true",
        help="inspect rootfs geometry and narrow the failed read at 0x1ca00000",
    )
    args = p.parse_args()
    ranges = narrow_ranges(*args.narrow) if args.narrow else None
    with connect(args) as c:
        if ranges:
            version(c)
            check_ranges(c, ranges)
        else:
            (edge if args.edge else check_tail)(c)


if __name__ == "__main__":
    run(main)
