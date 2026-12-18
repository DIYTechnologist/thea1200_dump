"""Integration checks for the local v1.0.3 update and unmounted NAND backup."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
BACKUP = HERE.parents[1] / "backup"
IMAGE = BACKUP / "rootfs-filesystem.img"
DUMP = BACKUP / "thea1200-prefix-458.75MiB.bin"
RUP = HERE.parents[2] / "theA1200-fw-upgrade-v1.0.3.rup"
KEY = HERE / "key.sexp"
FILES = (
    "etc/manifest.dat", "usr/bin/manhattan", "usr/bin/amiberry",
    "usr/bin/privhelperd", "usr/share/manhattan/resources.bod",
    "etc/udev/rules.d/30-mali.rules", "etc/udev/rules.d/40-fb.rules",
)


def sha256(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


class FirmwareTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.out = self.work / "output"

    def run_cli(self, *options, rup=RUP, optimized=False, success=True):
        cmd = [sys.executable, "-B"]
        if optimized:
            cmd.append("-O")
        cmd.extend([HERE / "dumprup.py", rup, KEY, self.out, *options])
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result

    def test_against_nand(self):
        self.assertEqual(sha256(DUMP), "e1779285837f72bbf057946183d0fefe2d1a8aeb8e0a2d3d4002279ce49abe40")
        self.assertEqual(IMAGE.stat().st_size, 384 * 1024 * 1024)
        with DUMP.open("rb") as raw, IMAGE.open("rb") as image:
            raw.seek(0x02000000)
            for block in iter(lambda: image.read(1024 * 1024), b""):
                self.assertTrue(raw.read(len(block)) == block, "NAND slice mismatch")
        result = self.run_cli()
        self.assertEqual(set(result.stderr.splitlines()), {
            "warning: manifest hash mismatch for /usr/bin/amiberry",
            "warning: manifest hash mismatch for /usr/share/manhattan/resources.bod",
        })
        self.assertEqual({str(p.relative_to(self.out)) for p in self.out.rglob("*") if p.is_file()},
                         set(FILES) | {"rup-keys.txt"})
        for name in FILES:
            with self.subTest(path=name):
                reference = self.work / "reference"
                with reference.open("wb") as output:
                    subprocess.run(["debugfs", "-R", f"cat /{name}", IMAGE],
                                   stdout=output, stderr=subprocess.PIPE, check=True)
                self.assertGreater(reference.stat().st_size, 0)
                self.assertEqual(sha256(reference), sha256(self.out / name))

    def test_modes(self):
        self.run_cli("--verify-only", optimized=True)
        self.assertFalse(self.out.exists())
        self.run_cli("--no-extract")
        self.assertEqual(list(self.out.iterdir()), [self.out / "payload-plain.bin"])
        self.assertEqual((self.out / "payload-plain.bin").stat().st_size, 281379440)

    def test_rejection(self):
        bad = self.work / "bad.rup"
        data = bytearray(RUP.read_bytes())
        for offset, message in [(8, "version mismatch"), (0x124, "signature mismatch")]:
            data[offset] ^= 1
            bad.write_bytes(data)
            data[offset] ^= 1
            for optimized in (False, True):
                with self.subTest(offset=offset, optimized=optimized):
                    result = self.run_cli(rup=bad, optimized=optimized, success=False)
                    self.assertIn(message, result.stderr)
                    self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
