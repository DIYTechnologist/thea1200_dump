import contextlib
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import diagnostic as diag
import extract
import thea1200_dump as dump
import usb_target as usb

VERSION = b"U-Boot 2014.07 (Aug 20 2026 - 15:17:39) Allwinner Tech"
IDENTITY = (
    "0: Vendor: Kingston Rev: 1.00 Prod: DataTraveler 2.0\r\n"
    " Type: Removable Hard Disk\r\n Capacity: 14800.0 MB = 14.4 GB (30310400 x 512)"
)


class Wire:
    def __init__(self):
        self.buf = bytearray(diag.PROMPT)
        self.sent = bytearray()
        self.echo = True
        self.reply = VERSION

    @property
    def in_waiting(self):
        return min(3, len(self.buf))

    def read(self, n):
        data = bytes(self.buf[:n])
        del self.buf[:n]
        return data

    def write(self, b):
        self.sent.extend(b)
        if b == b"\x15":
            pass
        elif b in (b"\r", b"\n"):
            if self.reply:
                self.buf.extend(b"\r\n" + self.reply + b"\r\n" + diag.PROMPT)
        elif self.echo:
            self.buf.extend(b)
        return 1


class Board:
    def __init__(self):
        self.writes = []
        self.stick = {}
        self.ram = None
        self.corrupt = False

    def command(self, cmd, timeout=10):
        if cmd == "version":
            return VERSION.decode()
        if cmd == "usb start":
            return """(Re)start USB...
USB0:   start sunxi  ehci0...
config usb pin success
config usb clk ok
sunxi ehci0 init ok...
USB EHCI 1.00
scanning bus 0 for devices... 2 USB Device(s) found
       scanning usb for storage devices... 1 Storage Device(s) found"""
        if cmd in ("usb storage", "usb dev"):
            return ("Device " if cmd == "usb storage" else "USB device ") + IDENTITY
        if cmd.startswith("crc32 4007f800 "):
            end = 0x4007F800 + int(cmd.split()[-1], 16) - 1
            return f"crc32 for 4007f800 ... {end:x} ==> {self.ram}"
        kind, op, addr, a, b = cmd.split()
        assert addr == "4007f800"
        start, n = int(a, 16), int(b, 16)
        if kind == "sunxi_flash":
            assert op == "read"
            self.ram = f"{start:08x}" if start else "627cd862"
            if (start, n) == (0x1C800000, 0x2C0000):
                self.ram = "e0eb28fa"
            return f"[553.732]sunxi flash read :offset {start:x}, {n} bytes OK"
        assert kind == "usb" and op in ("read", "write")
        if op == "write":
            self.writes.append((start, n))
            self.stick[start] = self.ram
        else:
            self.ram = "ffffffff" if self.corrupt else self.stick.get(start, "00000000")
        done = "written" if op == "write" else "read"
        return f"USB {op}: device 0 block # {start}, count {n} ... {n} blocks {done}: OK"


class Tests(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.manifest = self.path / "manifest"
        self.board = Board()
        self.drive = usb.Drive.parse("Device " + IDENTITY, "Device ")
        usb.bind_drive(self.manifest, self.drive)
        self.wire = Wire()
        self.c = diag.Console(self.wire, io.StringIO(), delay=0, quiet=0.001)
        self.c.sync()
        self.assertEqual(self.wire.sent, diag.CLEAR + b"version \r")
        self.wire.sent.clear()

    def test_fragmented_stale_prompt_cr_lf(self):
        diag.version(self.c)
        self.c.ending = b"\n"
        diag.version(self.c)
        self.assertEqual(self.wire.sent, b"version\rversion\n")

    def test_one_byte_delay(self):
        class Delayed(Wire):
            pending = b"\x03"

            def write(self, b):
                previous, self.pending = self.pending, b
                if previous == b"\x03":
                    self.buf.extend(b"<INTERRUPT>\r\n" + diag.PROMPT)
                    self.sent.extend(b)
                else:
                    super().write(previous)
                    self.sent[-1:] = b
                return 1

        wire = Delayed()
        console = diag.Console(wire, io.StringIO(), delay=0, quiet=0.002)
        console.sync()
        diag.version(console)
        self.assertTrue(console.lag)
        self.assertEqual(wire.sent, diag.CLEAR + (b"version \r" + diag.CLEAR) * 2)

    def test_terminator_held_for_three_more_bytes(self):
        class Held(Wire):
            pending = b"\x15"
            clears = 0

            def write(self, b):
                if self.pending == b"\r" and self.clears < 3:
                    self.clears += 1
                    self.sent.extend(b)
                    return 1
                previous, self.pending = self.pending, b
                super().write(previous)
                self.sent[-1:] = b
                return 1

        wire = Held()
        c = diag.Console(wire, io.StringIO(), delay=0, quiet=0.002)
        c.sync()
        self.assertTrue(c.ready)
        self.assertEqual(wire.sent.count(b"\r"), 1)
        self.assertEqual(wire.clears, 3)

    def test_delayed_storage_and_edit_cleanup(self):
        class Startup(Wire):
            def write(self, b):
                if not self.sent:
                    self.buf.extend(self.startup)
                return super().write(b)

        for startup in (
            b"\x08" * 8 + b" " * 8 + b"\x08" * 8,
            b"\x08" * 8 + b" " * 7 + b"\x08" * 8,
            b" \x08 \x08" + b"\x08 \x08" * 7,
            b"\r\n Device " + IDENTITY.encode() + b"\r\n" + diag.PROMPT,
        ):
            wire = Startup()
            wire.startup = startup
            c = diag.Console(wire, io.StringIO(), delay=0, quiet=0.002)
            if startup.startswith(b" ") or startup == b"\x08" * 8 + b" " * 8 + b"\x08" * 8:
                c.sync()
                self.assertTrue(c.ready)
            else:
                with self.assertRaises(ValueError):
                    c.sync()
                self.assertEqual(wire.sent, diag.CLEAR)

    def test_partial_interrupt(self):
        wire = Wire()

        def partial(b):
            wire.buf.extend(b"<INTERRUPT>\r\nredq")
            return 1

        wire.write = partial
        console = diag.Console(wire, io.StringIO(), delay=0, quiet=0.002)
        with self.assertRaisesRegex(ValueError, "redq"):
            console.sync()
        self.assertFalse(console.ready)

    def test_late_prompt(self):
        self.wire.buf.extend(diag.PROMPT)
        with self.assertRaises(ValueError):
            diag.version(self.c)
        self.assertEqual(self.wire.sent, b"")

    def test_missing_echo_and_timeout(self):
        self.wire.echo = False
        with self.assertRaises(TimeoutError):
            diag.version(self.c)
        self.assertEqual(self.wire.sent, b"version")

    def test_dropped_terminator(self):
        self.wire.reply = None
        with self.assertRaises(TimeoutError):
            self.c.command("version", 0.005)
        self.assertEqual(self.wire.sent, b"version\r")

    def test_probe_and_identity(self):
        dump.probe(self.board)
        self.assertFalse(self.board.writes)
        good = "Device " + IDENTITY
        for wrong in (
            good.replace("0:", "1:"),
            good.replace("Kingston", "Other"),
            good.replace("2.0", "3.0"),
            good.replace("512", "4096"),
            good.replace("30310400", "30310401"),
            good + "\n" + good,
        ):
            with patch.object(
                self.board, "command", side_effect=[wrong, "USB device " + wrong[7:]]
            ):
                with self.assertRaises(ValueError):
                    dump.destination(self.board, self.drive)

    def test_other_drive_first_chunk_and_changed_device(self):
        other = "0: Vendor: Acme Rev: 3.1 Prod: USB Flash Drive\r\n Type: Removable Hard Disk\r\n Capacity: 4096.0 MB = 4.0 GB (8388608 x 512)"
        path = self.path / "other.tsv"
        with patch(__name__ + ".IDENTITY", other):
            drive = dump.probe(self.board)
            self.assertEqual(drive.phrase, "ERASE ACME")
            usb.bind_drive(path, drive)
            with patch("builtins.open", return_value=io.StringIO("ERASE KINGSTON\n")):
                with self.assertRaisesRegex(ValueError, "Cancelled"):
                    dump.backup(self.board, path, False)
            self.assertFalse(self.board.writes)
            with patch("builtins.open", return_value=io.StringIO("ERASE ACME\n")):
                dump.backup(self.board, path, False)
        with self.assertRaisesRegex(ValueError, "USB changed"):
            dump.backup(self.board, path, True)
        with self.assertRaisesRegex(ValueError, "Different USB"):
            usb.bind_drive(path, self.drive)
        self.assertEqual(self.board.writes, [(0, 16384)])

    def test_reject_ambiguous_and_small(self):
        for line in (
            IDENTITY.replace("30310400", "1000"),
            IDENTITY.replace("Removable Hard Disk", "Hard Disk"),
            IDENTITY.replace("512", "4096"),
            IDENTITY + "\nDevice " + IDENTITY,
        ):
            with self.assertRaises(ValueError):
                usb.Drive.parse("Device " + line, "Device ")
        with patch.object(
            self.board,
            "command",
            side_effect=["Device " + IDENTITY, "USB device " + IDENTITY.replace("1.00", "1.01")],
        ):
            with self.assertRaises(ValueError):
                usb.destination(self.board)

    def test_swap_at_confirmation(self):
        with patch.object(
            dump,
            "confirm",
            side_effect=lambda drive: setattr(
                self.board,
                "command",
                lambda cmd: (
                    ("Device " if cmd == "usb storage" else "USB device ")
                    + IDENTITY.replace("Kingston", "Other")
                ),
            ),
        ):
            with self.assertRaisesRegex(ValueError, "USB changed"):
                dump.backup(self.board, self.manifest, False)
        self.assertFalse(self.board.writes)

    @patch("extract.subprocess.check_output")
    def test_host_disk(self, lsblk):
        disk = dict(
            path="/dev/example",
            type="disk",
            rm=True,
            tran="usb",
            vendor="Kingston ",
            model="DataTraveler 2.0 ",
            size=30310400 * 512,
        )
        disk["log-sec"] = 512

        def inspect(metadata):
            lsblk.return_value = json.dumps(dict(blockdevices=[metadata]))
            return extract.disk_info(Path("/dev/example"), self.drive)

        self.assertEqual(inspect(disk), disk)
        for changes in [
            dict(type="part"),
            dict(rm=False),
            dict(tran="sata"),
            dict(size=512),
            dict(model="Other"),
            {"log-sec": 4096},
        ]:
            with self.assertRaises(ValueError):
                inspect(disk | changes)

    def test_stop_guards(self):
        with patch.object(
            self.board,
            "command",
            side_effect=[
                "Device " + IDENTITY,
                "USB device " + IDENTITY,
                "stopping USB..\r\nstop sunxi ehci0 ok...",
            ],
        ) as cmd:
            self.manifest.write_text(dump.HEADER)
            with self.assertRaises(ValueError):
                dump.stop_usb(self.board, self.manifest)
            rows = [f"{o:x}\t{n:x}\t627cd862\tverified\n" for o, n in dump.CHUNKS]
            self.manifest.write_text(dump.HEADER + "".join(rows))
            pending = self.path / "manifest.pending"
            pending.touch()
            with self.assertRaises(ValueError):
                dump.stop_usb(self.board, self.manifest)
            cmd.assert_not_called()
            pending.unlink()
            dump.stop_usb(self.board, self.manifest)
            self.assertEqual(
                [x.args[0] for x in cmd.call_args_list], ["usb storage", "usb dev", "usb stop"]
            )

    def test_stop_prefix(self):
        with patch.object(
            self.board,
            "command",
            side_effect=["Device " + IDENTITY, "USB device " + IDENTITY, "stop sunxi ehci0 ok..."],
        ) as cmd:
            rows = [f"{o:x}\t{n:x}\t627cd862\tverified\n" for o, n in dump.CHUNKS[:-1]]
            self.manifest.write_text(dump.HEADER + "".join(rows))
            with self.assertRaises(ValueError):
                dump.stop_usb(self.board, self.manifest)
            cmd.assert_not_called()
            dump.stop_usb(self.board, self.manifest, prefix=True)
            self.assertEqual(cmd.call_args.args[0], "usb stop")

    def test_invalid_manifest(self):
        for row in (
            "",
            "0\t800000\t627cd862\tverified",
            "1\t800000\t627cd862\tverified\n",
            "0\t800000\tffffffff\tverified\n",
        ):
            self.manifest.write_text(dump.HEADER + row)
            with self.assertRaises(ValueError):
                dump.load_manifest(self.manifest, complete=not row)

    def test_nand_bounds_and_crc(self):
        for reply in [
            "sunxi flash read :offset 1, 8388608 bytes OK",
            "sunxi flash read :offset 0, 512 bytes OK",
        ]:
            with patch.object(self.board, "command", return_value=reply):
                with self.assertRaises(ValueError):
                    dump.nand(self.board, *dump.CHUNKS[0])
        with patch.object(dump, "crc", return_value="ffffffff"):
            with self.assertRaises(ValueError):
                dump.nand(self.board, *dump.CHUNKS[0])

    def test_vendor_error_overrides_ok(self):
        body = (
            "[1789.098][NE]paramter error!\r\n"
            "[1789.098]sunxi flash read :offset 1c800000, 6291456 bytes OK"
        )
        with patch.object(self.board, "command", return_value=body) as cmd:
            with self.assertRaisesRegex(ValueError, "paramter error"):
                dump.nand(self.board, *dump.CHUNKS[-1])
            cmd.assert_called_once_with("sunxi_flash read 4007f800 1c800000 600000", 180)

    def test_tail_ranges(self):
        from check_tail import check_tail

        with patch.object(self.board, "command", wraps=self.board.command) as cmd:
            check_tail(self.board)
            calls = [item.args[0] for item in cmd.call_args_list]
            self.assertTrue(
                all(line.startswith(("version", "crc32 ", "sunxi_flash read ")) for line in calls)
            )
            cursor = 0x1C800000
            for line in calls:
                if line.startswith("sunxi_flash read "):
                    _, _, _, start, size = line.split()
                    if start != "0":
                        self.assertEqual(int(start, 16), cursor)
                        cursor += int(size, 16)
            self.assertEqual(cursor, 0x1CE00000)
            self.assertEqual(calls[-2], "sunxi_flash read 4007f800 1cdffe00 200")

    def test_superblock_over_uart(self):
        from check_tail import superblock

        raw = bytearray(64)
        raw[4:8] = (384 * 256).to_bytes(4, "little")
        raw[24] = 2
        raw[56:58] = b"\x53\xef"
        dump_text = "\r\n".join(
            f"{0x4007FC00 + i:x}: {raw[i : i + 16].hex(' ')}    ................"
            for i in range(0, 64, 16)
        )
        replies = iter(
            [
                b"[2404.178]sunxi flash read :offset 2000000, 4096 bytes OK",
                b"crc32 for 4007f800 ... 400807ff ==> b0026fef",
                dump_text.encode(),
            ]
        )
        write = self.wire.write

        def respond(b):
            if b == b"\r":
                self.wire.reply = next(replies)
            return write(b)

        with patch.object(self.wire, "write", side_effect=respond):
            self.assertEqual(superblock(self.c), 384 * 2**20)
        self.assertEqual(
            self.wire.sent,
            b"sunxi_flash read 4007f800 2000000 1000\rcrc32 4007f800 1000\rmd.b 4007fc00 40\r",
        )

    def test_command_filter(self):
        for line in (
            "",
            "reset",
            "saveenv",
            "sunxi_flash write 4007f800 0 800000",
            "md.b 4007fc00 40\r",
            "md.b 4007fc00 40; reset",
            "mdxb 4007fc00 40",
        ):
            self.c.ready = True
            with self.assertRaisesRegex(ValueError, "Unsupported command"):
                self.c.command(line)
        self.assertEqual(self.wire.sent, b"")

    def test_edge_and_geometry(self):
        from check_tail import edge, superblock

        raw = bytearray(64)
        raw[4:8] = (384 * 256).to_bytes(4, "little")
        raw[24] = 2
        raw[56:58] = b"\x53\xef"
        original = self.board.command

        def respond(cmd, timeout=10):
            if cmd == "md.b 4007fc00 40":
                return "\r\n".join(
                    f"{0x4007FC00 + i:x}: {raw[i : i + 16].hex(' ')}    ................"
                    for i in range(0, 64, 16)
                )
            if cmd == "sunxi_flash read 4007f800 1ca00000 200":
                return "[NE]paramter error!\r\nsunxi flash read :offset 1ca00000, 512 bytes OK"
            return original(cmd, timeout)

        with patch.object(self.board, "command", side_effect=respond) as cmd:
            self.assertEqual(superblock(self.board), 384 * 2**20)
            with self.assertRaisesRegex(ValueError, "paramter error"):
                edge(self.board)
            self.assertEqual(cmd.call_args.args[0], "sunxi_flash read 4007f800 1ca00000 200")
            self.assertFalse(self.board.writes)
            raw[56] = 0
            with self.assertRaisesRegex(ValueError, "magic"):
                superblock(self.board)

    def test_narrow_bounds(self):
        from check_tail import narrow_ranges

        for n in (1, 2, 3, 513, 1024, 7168):
            start = 0x1CA80000
            end = start + n * 512
            ranges = narrow_ranges(start, end)
            self.assertEqual(ranges[0], (start, 512))
            for pos, size in ranges:
                self.assertEqual(pos, start)
                self.assertGreater(size, 0)
                self.assertEqual(size % 512, 0)
                start += size
            self.assertEqual(start, end)
        for bounds in [
            (0, 512),
            (0x1CA80000, 0x1CE00200),
            (0x1CA80000, 0x1CA80001),
            (0x1CA80000, 0x1CA80000),
        ]:
            with self.assertRaises(ValueError):
                narrow_ranges(*bounds)

    def test_usb_invalid(self):
        for op, done in [("read", "read"), ("write", "written")]:
            good = f"USB {op}: device 0 block # 0, count 16384 ... 16384 blocks {done}: OK"
            for bad in [
                good.replace("device 0", "device 1"),
                good.replace("# 0", "# 1"),
                good.replace("16384 blocks", "1 blocks"),
                good + "\nerror",
            ]:
                with patch.object(self.board, "command", return_value=bad):
                    with self.assertRaises(ValueError):
                        dump.usb(self.board, op, *dump.CHUNKS[0])

    def test_confirmation(self):
        with patch("builtins.open", return_value=io.StringIO("erase kingston\n")):
            with self.assertRaises(ValueError):
                dump.backup(self.board, self.manifest, False)
        self.assertFalse(self.board.writes)

    @patch.object(dump, "confirm")
    def test_interrupt_resume_and_last(self, confirm):
        dump.backup(self.board, self.manifest, False)
        self.assertEqual(self.board.writes, [(0, 0x4000)])
        with self.assertRaises(ValueError):
            dump.backup(self.board, self.manifest, False)
        self.board.corrupt = True
        with self.assertRaises(ValueError):
            dump.backup(self.board, self.manifest, True)
        self.assertEqual(len(self.board.writes), 1)
        self.board.corrupt = False
        original = dump.verify

        def interrupted(c, offset, size, old, pending):
            if offset == 0x1000000:
                raise KeyboardInterrupt
            return original(c, offset, size, old, pending)

        with patch.object(dump, "verify", interrupted), self.assertRaises(KeyboardInterrupt):
            dump.backup(self.board, self.manifest, True)
        self.assertEqual(len(dump.load_manifest(self.manifest)), 2)
        dump.backup(self.board, self.manifest, True)
        self.assertEqual(len(self.board.writes), 58)
        self.assertEqual(self.board.writes[-1], (0x1C800000 // 512, 0x3000))
        self.assertEqual(len(dump.load_manifest(self.manifest, True)), 58)

    @patch.object(dump, "confirm")
    def test_bad_readback(self, confirm):
        self.board.corrupt = True
        with self.assertRaises(ValueError):
            dump.backup(self.board, self.manifest, False)
        self.assertEqual(len(self.board.writes), 1)
        self.assertEqual(dump.load_manifest(self.manifest), [])

        with self.assertRaises(ValueError):
            dump.backup(self.board, self.manifest, True)
        self.assertEqual(len(self.board.writes), 1)
        self.board.corrupt = False
        dump.backup(self.board, self.manifest, True)
        self.assertEqual(len(self.board.writes), 1)
        self.assertEqual(dump.load_manifest(self.manifest), ["627cd862"])

    @patch.object(dump, "confirm")
    def test_extend_prefix(self, confirm):
        rows = []
        for pos, size in dump.CHUNKS[:-1]:
            value = dump.nand(self.board, pos, size)
            self.board.stick[pos // 512] = value
            rows.append(f"{pos:x}\t{size:x}\t{value}\tverified\n")
        original = dump.HEADER + "".join(rows)
        self.manifest.write_text(original)
        self.board.corrupt = True
        with self.assertRaises(ValueError):
            dump.backup(self.board, self.manifest, True, extended=True)
        self.assertFalse(self.board.writes)
        self.board.corrupt = False
        dump.backup(self.board, self.manifest, True, extended=True)
        self.assertEqual(confirm.call_count, 2)
        self.assertEqual(self.board.writes, [(933888, 5632)])
        self.assertEqual(self.manifest.read_text(), original)
        values = dump.prefix_values(self.manifest)
        self.assertEqual(values[-1], "e0eb28fa")
        self.assertEqual(sum(n for _, n in extract.layout(values, True)), 481034240)
        with self.assertRaises(ValueError):
            dump.load_manifest(dump.prefix_path(self.manifest), complete=True)
        dump.backup(self.board, self.manifest, True, extended=True)
        self.assertEqual(len(self.board.writes), 1)
        with self.assertRaises(ValueError):
            dump.backup(self.board, self.manifest, True)

    def test_complete_image(self):
        source = self.path / "synthetic"
        out = self.path / "out"
        with source.open("w+b") as f:
            f.truncate(484442112)
            f.seek(8)
            f.write(b"softw411")
            f.seek(16777216)
            f.write(b"ANDROID!")
            f.flush()
            subprocess.run(
                [
                    "mkfs.ext4",
                    "-q",
                    "-F",
                    "-b",
                    "4096",
                    "-E",
                    "offset=33554432",
                    source,
                    str(384 * 256),
                ],
                check=True,
            )
            f.seek(0)
            values = [f"{zlib.crc32(f.read(n)):08x}" for _, n in dump.CHUNKS]
            f.seek(0)
            digest = hashlib.file_digest(f, "sha256").hexdigest()
            f.seek(0)
            self.assertEqual(extract.extract(f, out, values), digest)
            f.seek(0)
            partial = self.path / "partial"
            extract.extract(f, partial, values[:-1], prefix=True)
            self.assertEqual(f.tell(), 456 * 2**20)
            self.assertFalse((partial / extract.IMAGE).exists())
            self.assertFalse((partial / "rootfs.img").exists())
            self.assertEqual((partial / "rootfs-filesystem.img").stat().st_size, 384 * 2**20)
            with self.assertRaises(ValueError):
                extract.verify_image(partial / "thea1200-prefix-456MiB.bin", values[:-1])
            f.seek(0x1C800000)
            f.write(b"\xff" * 0x2C0000)
            f.seek(0)
            recovered = self.path / "recovered"
            extra = values[:-1] + [dump.EXTRA_CRC]
            digest = extract.extract(f, recovered, extra, prefix=True)
            self.assertEqual(f.tell(), 481034240)
            extract.verify_files(recovered, extra, True)
            prefix_image = recovered / "thea1200-prefix-458.75MiB.bin"
            self.assertEqual(prefix_image.stat().st_size, 481034240)
            with prefix_image.open("rb") as saved:
                self.assertEqual(hashlib.file_digest(saved, "sha256").hexdigest(), digest)
            with self.assertRaises(ValueError):
                extract.verify_image(prefix_image, extra)
        for name, first, end in extract.PARTS:
            self.assertEqual((out / name).stat().st_size, end - first)
        with (out / extract.IMAGE).open("r+b") as f:
            f.seek(-1, 2)
            f.write(b"X")
        with self.assertRaises(ValueError):
            extract.verify_image(out / extract.IMAGE, values)
