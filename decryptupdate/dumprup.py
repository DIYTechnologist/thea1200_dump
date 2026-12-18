#!/usr/bin/env python3
"""
dumprup.py - Decrypt & extract THEA1200 `.rup` firmware-update files.

The A1200 equivalent of the A500 Mini `.a5u` format (oleavr/thea500-tools
dumpfirmware.py), recovered by disassembling manhattan/skyline (RGL's updater).
Full derivation: see ../../../RE-LEDGER.md Part 4 (L-035..L-043).

.rup layout (281,379,988 B for v1.0.3):
    +0x00  magic        0x5ECD5ECD  (LE bytes cd 5e cd 5e)
    +0x04  product      0x020020A1  (LE a1 20 00 02)
    +0x08  version      LE u32      (e.g. 0x000F4243 = 1000003)
    +0x0c  hdr_size     LE u32      (= 32)
    +0x10  field        LE u32      (0x000F4628)
    +0x14  build_id     12 bytes    (e.g. 3e 66 1f 50 19 47 b9 6e df 12 1c 6b)
    +0x20  params_size  BE u32      (= 256)
    +0x24  params       256 B       RSA-encrypted key-material blob
    +0x124 payload      AES-256-CBC encrypted manifest+files
    EOF-256  sig        256 B       RSA sig over HMAC-SHA256(payload[:-12])

Decryption (key material from the RSA public key embedded in the updater):
    1. em = params^e mod n            (RSA public-key "decrypt")
    2. PKCS#1 v1.5 type-2 unpad(em)   -> 88-byte plaintext:
          [0:32]  AES-256 key
          [32:48] CBC IV
          [48:80] HMAC-SHA256 key
          [80:84] version (LE u32) == header version        <-- oracle #1
    3. payload decrypted AES-256-CBC with (key, IV)
    4. HMAC-SHA256(plaintext[:-12], hmac_key) == sig^e mod n -> PKCS#1 v1.5
       type-1 wrap of DigestInfo(SHA256)+hash               <-- oracle #2

Plaintext layout:
    +0x00  product      LE u32 (0x020020A1)
    +0x04  version      LE u32
    +0x08  count        LE u32 (= 7)
    +0x0c  first entry offset (16)
    Each entry has five LE u32 fields followed by a NUL-terminated path
    padded to four bytes, file data and the indicated trailing padding.
    The final 12 bytes are outside the HMAC.

Usage:
    dumprup.py <file.rup> <key> [outdir] [options]

    <key> is EITHER
      * a raw sexp key blob (produced by extractkey.py), or
      * an updater binary (manhattan/skyline/hudson) - the sexp blob is
        auto-located inside it.

Options:
    --verify-only     decrypt + check both oracles, don't write files
    --no-extract      decrypt + verify, write payload-plain.bin but skip files
    --keep-payload    (with extract) also write payload-plain.bin

Requires: pycryptodome
"""
import argparse, sys, os, struct, hmac, hashlib, re
from pathlib import Path
from extractkey import find_sexp_blob, parse_sexp_key

MAGIC = 0x5ECD5ECD
PRODUCT = 0x020020A1
DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


# ---------------------------------------------------------------- sexp / RSA
def load_key(path: str):
    blob, _ = find_sexp_blob(Path(path).read_bytes())
    return blob


# ---------------------------------------------------------------- PKCS#1
def pkcs1_v15_type2_unpad(em: bytes):
    """nettle _pkcs1_sec_decrypt_variable: type 2, first zero at idx>=2 is sep."""
    if em[0] != 0x00 or em[1] != 0x02:
        raise ValueError(f"not PKCS#1 type 2 (em[0:2]={em[:2].hex()})")
    for i in range(2, len(em)):
        if em[i] == 0x00:
            offset = i + 1
            if offset < 11:
                raise ValueError("PS too short")
            return em[offset:]
    raise ValueError("no separator")


# ---------------------------------------------------------------- decrypt
def decrypt_rup(rup: bytes, sexp: bytes, verbose=True):
    from Crypto.Cipher import AES

    if len(rup) < 0x124 + 32 + 256:
        raise ValueError("truncated update")
    magic, product, version, hdr_size = struct.unpack_from('<IIII', rup)
    if (magic, product, hdr_size) != (MAGIC, PRODUCT, 32):
        raise ValueError("invalid update header")
    params_size = struct.unpack_from('>I', rup, 0x20)[0]
    if params_size != 256 or (len(rup) - 0x124 - 256) % AES.block_size:
        raise ValueError("invalid parameter or payload size")
    params = rup[0x24:0x24 + params_size]
    payload = memoryview(rup)[0x24 + params_size:len(rup) - 256]
    sig = rup[len(rup) - 256:]
    if verbose:
        print(f"[+] magic={magic:#010x} product={product:#x} version={version} "
              f"params_size={params_size} payload={len(payload)} sig={len(sig)}")

    n, e = parse_sexp_key(sexp)
    if verbose:
        print(f"[+] RSA n bitlen={n.bit_length()} e={e:#x}")

    # params: RSA public "decrypt" + PKCS#1 type-2 unpad -> 88-byte tail
    if int.from_bytes(params, 'big') >= n or int.from_bytes(sig, 'big') >= n:
        raise ValueError("RSA value out of range")
    em = pow(int.from_bytes(params, 'big'), e, n).to_bytes(params_size, 'big')
    tail = pkcs1_v15_type2_unpad(em)
    if len(tail) != 88:
        raise ValueError("invalid parameter length")
    aes_key, iv, hmac_key, ver = tail[0:32], tail[32:48], tail[48:80], tail[80:84]
    ver_u32 = struct.unpack('<I', ver)[0]
    if ver_u32 != version:
        raise ValueError("parameter version mismatch")

    # payload decrypt
    cipher = AES.new(aes_key, AES.MODE_CBC, iv)
    plain = cipher.decrypt(payload)

    # Check the entire RSA-2048 encoded message, including the exact padding.
    digest = hmac.new(hmac_key, memoryview(plain)[:-12], hashlib.sha256).digest()
    body = DIGEST_INFO + digest
    expected = b'\x00\x01' + b'\xff' * (253 - len(body)) + b'\x00' + body
    actual = pow(int.from_bytes(sig, 'big'), e, n).to_bytes(256, 'big')
    if not hmac.compare_digest(actual, expected):
        raise ValueError("signature mismatch")
    if struct.unpack_from('<II', plain) != (PRODUCT, version):
        raise ValueError("plaintext header mismatch")
    if verbose:
        print("[+] Version and signature verified")

    return plain, dict(aes_key=aes_key, iv=iv, hmac_key=hmac_key), (n, e)


# ---------------------------------------------------------------- manifest/files
def parse_manifest(text: bytes):
    man = {}
    for line in text.decode('ascii', 'replace').split('\n'):
        m = re.match(r'([0-9a-f]{32})\.([0-9a-f]{8}) (/.*)', line.strip())
        if m:
            h32, szhex, pth = m.groups()
            man[pth] = (h32, struct.unpack("<I", bytes.fromhex(szhex))[0])
    return man


def parse_entries(plain):
    """Validate the complete table before writing any files."""
    view = memoryview(plain)
    limit = len(view) - 12
    if limit < 16:
        raise ValueError("truncated payload")
    count, pos = struct.unpack_from('<II', view, 8)
    if pos != 16 or not count:
        raise ValueError("invalid entry table")
    files = {}
    for _ in range(count):
        if pos + 20 > limit:
            raise ValueError("truncated entry header")
        size, kind, _, length, padding = struct.unpack_from('<5I', view, pos)
        end = pos + size
        start = pos + 20 + ((length + 3) & ~3)
        if (kind != 2 or length < 2 or size % 4 or padding > 3
                or end > limit or start > end - padding):
            raise ValueError("invalid entry bounds")
        raw = bytes(view[pos + 20:pos + 20 + length])
        if not raw.endswith(b'\0') or b'\0' in raw[:-1]:
            raise ValueError("invalid path terminator")
        path = raw[:-1].decode()
        if (not path.startswith('/') or path in files
                or any(part in ('', '.', '..') for part in path[1:].split('/'))):
            raise ValueError(f"unsafe or duplicate path {path!r}")
        files[path] = view[start:end - padding]
        pos = end
    if pos != limit or '/etc/manifest.dat' not in files:
        raise ValueError("incomplete entry table")
    return files


def check_manifest(files):
    name = '/etc/manifest.dat'
    manifest = bytes(files[name])
    records = parse_manifest(manifest)
    if set(records) != set(files):
        raise ValueError("manifest and entry paths differ")
    for path, data in files.items():
        if path == name:
            # The final record describes the preceding manifest bytes.
            prefix, _, record = manifest.rstrip(b'\n').rpartition(b'\n')
            if name not in parse_manifest(record):
                raise ValueError("missing final manifest self-record")
            data = prefix + b'\n'
        expected, length = records[path]
        if len(data) != length:
            raise ValueError(f"manifest size mismatch for {path}")
        if hashlib.sha256(data).hexdigest()[:32] != expected:
            print(f"warning: manifest hash mismatch for {path}", file=sys.stderr)


def write_files(files, outdir, verbose=True):
    root = Path(outdir).resolve()
    for path, data in files.items():
        dest = root / path[1:]
        if dest.resolve() != dest:
            raise ValueError(f"symlink in output path for {path}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        if verbose:
            print(f"[=] {path}: {len(data)} bytes -> {dest}")


def extract_files(plain, outdir, verbose=True):
    files = parse_entries(plain)
    check_manifest(files)
    write_files(files, outdir, verbose)


def main():
    parser = argparse.ArgumentParser(description="Verify and extract THEA1200 updates")
    parser.add_argument("rup_path")
    parser.add_argument("key_path")
    parser.add_argument("outdir", nargs="?", default="rup-out")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-only", action="store_true", help="verify without writing files")
    mode.add_argument("--no-extract", action="store_true", help="write only payload-plain.bin")
    mode.add_argument("--keep-payload", action="store_true", help="also write payload-plain.bin")
    args = parser.parse_args()
    rup_path, key_path, outdir = args.rup_path, args.key_path, args.outdir

    sexp = load_key(key_path)
    print(f"[+] key source: {key_path}  ({len(sexp)} B sexp)")
    with open(rup_path, 'rb') as f:
        rup = f.read()

    plain, keys, keypair = decrypt_rup(rup, sexp)

    files = parse_entries(plain)
    check_manifest(files)
    if args.verify_only:
        print("[+] verify-only: both oracles passed")
        return

    os.makedirs(outdir, exist_ok=True)
    if args.keep_payload or args.no_extract:
        with open(os.path.join(outdir, "payload-plain.bin"), 'wb') as f:
            f.write(plain)
    if args.no_extract:
        return
    with open(os.path.join(outdir, "rup-keys.txt"), 'w') as f:
        f.write(f"# decrypted key material from {os.path.basename(rup_path)}\n")
        f.write(f"# key source: {key_path}\n")
        f.write(f"AES_key  = {keys['aes_key'].hex()}\n")
        f.write(f"IV       = {keys['iv'].hex()}\n")
        f.write(f"HMAC_key = {keys['hmac_key'].hex()}\n")
        n, e = keypair
        f.write(f"RSA_n    = {n:x}\n")
        f.write(f"RSA_e    = {e:x}\n")

    write_files(files, outdir)
    print(f"[+] done -> {outdir}/")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(f"error: {exc}")
