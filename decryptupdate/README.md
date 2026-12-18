# decryptupdate — THEA1200 `.rup` firmware decryptor

Standalone tooling to **decrypt and extract** the `.rup` firmware-update files of
the **THEA1200** (Retro Games Ltd Amiga 1200 mini console, Allwinner H6). The
`.rup` is the A1200 equivalent of the A500 Mini `.a5u` container.

Everything here was recovered by disassembling RGL's updater binaries
(`manhattan` / `skyline` / `hudson`) that ship on the device rootfs. The full
derivation, with evidence tiers, is in [`../../../RE-LEDGER.md`](../../../RE-LEDGER.md)
**Part 4, L-035 … L-043**.

```
theA1200-fw-upgrade-v1.0.3.rup   ──►  decryptupdate  ──►  /etc/manifest.dat
   281,379,988 bytes                                    /usr/bin/manhattan
   AES-256-CBC + RSA-2048                               /usr/bin/amiberry
                                                        /usr/bin/privhelperd
                                                        /usr/share/manhattan/resources.bod
                                                        /etc/udev/rules.d/30-mali.rules
                                                        /etc/udev/rules.d/40-fb.rules
```

---

## Quick start (Makefile)

The Makefile is the primary interface. It looks for a **keyfile** (`key.sexp`)
and a **`.rup`** in this directory; if both are present it decrypts.

```bash
# 1. get the key from a NAND dump (or rootfs image)  ->  ./key.sexp
make key  NAND=/path/to/nanddump.bin
make key                          # default: ../rootfs-filesystem.img
make key  BIN=/path/to/manhattan  # ...or from an updater binary

# 2. drop a .rup in this dir (or set RUP=...), then:
make verify                       # verify signature and inspect entries
make test                         # compare against the local unmounted NAND backup
make extract                      # decrypt + write the 7 files into out/
make all                          # key + extract (full pipeline)
```

A **`key.sexp` is already stored in this directory** (recovered from the v1.0.3
rootfs dump), so with a `.rup` present you can go straight to `make verify` /
`make extract`. Re-extract it with `make key` to regenerate.

```bash
make clean                        # remove key.sexp + out/ + *.sexp
make help                         # built-in usage
```

Variables (override on the command line): `NAND`, `BIN`, `RUP`, `KEY`
(default `key.sexp`), `OUT` (default `out`), `PY`.

## Quick start (scripts directly)

```bash
# extract the key  ->  key.sexp   (from a binary, a raw nanddump, or rootfs)
python3 extractkey.py /path/to/manhattan key.sexp
python3 extractkey.py --scan /path/to/nanddump.bin key.sexp
python3 extractkey.py --rootfs ../rootfs-filesystem.img --inode 2355 key.sexp

# decrypt / verify / extract
python3 dumprup.py fw.rup key.sexp out/            # extract files
python3 dumprup.py fw.rup key.sexp . --verify-only # just check
./extract-update.sh fw.rup -k key.sexp -o out      # shell wrapper
```

**Requirements:** Python 3 + [`pycryptodome`](https://pypi.org/project/pycryptodome/)
(`pip install pycryptodome`). `debugfs` is needed for `--rootfs` and the local NAND comparison.

---

## The `.rup` container

| Offset | Size | Field | v1.0.3 value |
|---|---|---|---|
| `0x000` | u32 LE | magic | `0x5ECD5ECD` |
| `0x004` | u32 LE | product | `0x020020A1` |
| `0x008` | u32 LE | version | `1000003` (→ v1.0.3) |
| `0x00C` | u32 LE | hdr_size | `32` |
| `0x010` | u32 LE | *(unresolved)* | `1001000` |
| `0x014` | 12 B | *(build id / high-entropy)* | `3e661f501947b96edf121c6b` |
| `0x020` | u32 **BE** | params_size | `256` |
| `0x024` | 256 B | RSA-encrypted params blob | — |
| `0x124` | … | AES-256-CBC payload | 281,379,440 B (16-aligned) |
| `EOF-256` | 256 B | RSA-2048 signature | — |

## How decryption works

All key material comes from the **RSA-2048 public key** embedded in the updater
binaries as a nettle sexp blob (byte-identical in all three):

```
10:public-key(14:rsa-pkcs1-sha1(1:n257:<257B>)(1:e4:<4B>)))
```

* `n` atom header `1:n257:` → modulus at `+7` (257 B, leading `0x00`), 2048-bit
* `e` atom header `1:e4:`   → exponent at `+5` (4 B, BE) = **`0x360004FD`** — *not* 65537

**Step 1 — recover the AES/HMAC keys** from the 256-byte params blob:

```
em   = params^e mod n                       (RSA public-key "decrypt")
tail = PKCS#1 v1.5 type-2 unpad(em)         -> exactly 88 bytes
```

| tail offset | size | field |
|---|---|---|
| 0  | 32 | AES-256 key |
| 32 | 16 | CBC IV |
| 48 | 32 | HMAC-SHA256 key |
| 80 | 4  | version (LE u32) — **must equal the header version** *(oracle #1)* |

**Step 2 — decrypt the payload:**

```
plaintext = AES-256-CBC-decrypt(payload, key, iv)
```

**Step 3 — verify the signature** *(oracle #2)*:

```
body  = PKCS#1 v1.5 type-1 unpad(sig^e mod n)     -> DigestInfo + 32-byte hash
hmac  = HMAC-SHA256(plaintext[:-12], hmac_key)    <- note: MINUS the 12-byte trailer
assert body's hash == hmac
```

The 12-byte trailer (`a9900258b0d3b2f8a5985c0c` in v1.0.3) sits at the very end of
the payload, is excluded from the HMAC, and carries no file data.

## Plaintext layout

The first four little-endian u32 values are product, version, entry count and
first entry offset (16). Each entry begins with five little-endian u32 fields.

| Field | Meaning in v1.0.3 |
|---|---|
| Entry size | Total size including both padding regions |
| Kind | 2 for the seven observed files |
| Flags | 2 or 3 |
| Path length | Includes the final NUL |
| Trailing padding | Number of bytes to skip at the end of this entry |

Round the path length up to four bytes after the 20-byte header. File data
starts there and ends before the trailing padding. The entries finish exactly
12 bytes before the end of the plaintext.

The final line of `/etc/manifest.dat` describes the preceding 486 bytes of
the manifest. The complete file is **546 bytes**, including that line.
Each record gives a 16-byte hash in hexadecimal and a little-endian size.
The first 16 bytes of SHA-256 match five records, including the self-record.
The reason for the other two mismatches is unknown. The extractor reports
them as warnings and uses the signed entry boundaries for all seven files.

## Files

### `Makefile`
The primary interface: `key` / `verify` / `extract` / `all` / `clean` / `help`.
Auto-extracts `key.sexp` if missing, auto-detects the `.rup` in the directory.

### `key.sexp`
The recovered RSA public key (310-byte sexp blob), **stored in this directory**,
extracted from the v1.0.3 rootfs dump. Regenerate with `make key`.

### `dumprup.py`
The decryptor. `dumprup.py <file.rup> <key> [outdir]`. `<key>` is either a raw sexp
blob (from `extractkey.py`) or an updater binary (the blob is auto-located). Writes
the 7 files under `outdir`, plus `rup-keys.txt` (key material) and, with
`--keep-payload`, `payload-plain.bin`. Flags: `--verify-only`, `--no-extract`,
`--keep-payload`. Version and signature checks run even under Python optimization.
`--verify-only` checks the table and manifest without writing output.
`--no-extract` writes only `payload-plain.bin`. Keep the two Python scripts
together because they share the public-key parser.

### `extractkey.py`
Recovers the embedded RSA public key from any of:
* a plain updater binary — `extractkey.py <binary> [out.sexp]`
* a raw image (nanddump / full flash / rootfs image) — `extractkey.py --scan <img> [out.sexp]`
* the rootfs ext2 image via debugfs — `extractkey.py --rootfs <img> (--inode N | --path PATH) [out.sexp]`

Locates the sexp blob by its `10:public-key(` header and checks the complete
record structure (robust to offset changes), prints `n`/`e`, and writes the raw blob.

### `extract-update.sh`
One-shot wrapper combining the two. `./extract-update.sh <file.rup> {-b BIN | -k SEXP
| -r IMG (-i N | -p PATH)} [-o OUTDIR] [-v]`.

---

## Key-blob locations & rootfs inodes

The blob is the nettle sexp list (310 bytes, `0x136`):

```
10:public-key(14:rsa-pkcs1-sha1(1:n257:<257B>)(1:e4:<4B>)))
```

| binary | file offset of `10:public-key(` | rootfs inode |
|---|---|---|
| manhattan | `0x89D95` | 2355 |
| skyline   | `0x25B55` | 11 |
| hudson    | `0x265F1` | 1305 |

The blob is **byte-identical** across all three, so any one of them works as the key
source. `extractkey.py` locates it by header (not a hard-coded offset), so it also
works on a raw nanddump or rootfs image via `--scan`. (The rootfs holds four copies —
manhattan, skyline, hudson, and a free-block residue at `0x20DA844`, a stale build
leftover; all carry the same key.)

---

## Verification against the unmounted NAND backup

Run `make test` from this directory with the v1.0.3 update in the workspace root and
`key.sexp` present. The test checks the 458.75 MiB NAND prefix in
`../../backup/` against SHA-256
`e1779285837f72bbf057946183d0fefe2d1a8aeb8e0a2d3d4002279ce49abe40`.
It compares the entire 384 MiB filesystem image byte-for-byte with the
dump range [0x02000000, 0x1a000000). It reads the verified image with
`debugfs` in read-only mode and compares fresh output using full SHA-256.
The test never reads `/mnt`.

| Check | v1.0.3 result |
|---|---|
| Version and signature | Passed |
| All seven files against the backup | Identical, including the complete manifest |
| Manifest hash warnings | `/usr/bin/amiberry` and `/usr/share/manhattan/resources.bod` |
| Modified version or payload | Rejected with normal Python and `python -O` |
| Output modes | Verify writes nothing, payload-only writes one file |

The captured prefix includes the complete filesystem. The remaining
3.25 MiB of the original 462 MiB acquisition target was not captured.
The tests cover extraction and verification only. They do not establish
the device's installation policy.

## References

* `../../../RE-LEDGER.md` Part 4 — L-035 … L-043 (full derivation + evidence tiers)
* oleavr/thea500-tools `dumpfirmware.py` — the A500 Mini `.a5u` decrypt reference
* nettle `pkcs1-decrypt.c` / `pkcs1-sec-decrypt.c` — PKCS#1 type-2 semantics
