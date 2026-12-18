#!/usr/bin/env python3
"""
extractkey.py - Recover the RSA public key embedded in a THEA1200 updater binary.

The `.rup` firmware container is decrypted with an RSA-2048 key pair whose PUBLIC
half is embedded, as a nettle sexp blob, in RGL's updater binaries (manhattan,
skyline, hudson).  The blob is byte-identical across all three:

    (10:public-key(14:rsa-pkcs1-sha1(1:n257:<257B>)(1:e4:<4B>)))

    n atom header "1:n257:"  -> modulus data at +7  (257 bytes, leading 0x00)
    e atom header "1:e4:"    -> exponent  data at +5  (4 bytes, big-endian)

For the v1.0.3 updater the exponent is e = 0x360004FD  (NOT 65537).

Key-blob locations (file offset of "10:public-key(", length 0x136 = 310 B):
    manhattan  0x89D95
    skyline    0x25B55
    hudson     0x265F1

This script locates the blob automatically (by its sexp marker), so it works even
if the offset differs in another build.  It can read the key from:
  * a plain binary file            extractkey.py manhattan
  * a raw image (nanddump, full flash, rootfs image)
                                   extractkey.py --scan nanddump.bin
                                   (scans the whole image for the sexp marker)
  * the rootfs ext2 image          extractkey.py --rootfs rootfs-filesystem.img --inode 2355
                                   (or --path /usr/bin/manhattan)

Output: writes the raw sexp blob to <out>.sexp and prints n / e.

Usage:
    extractkey.py <binary> [out.sexp]
    extractkey.py --scan <raw-image> [out.sexp]
    extractkey.py --rootfs <img> (--inode N | --path PATH) [out.sexp]

Requires: nothing beyond the stdlib for extraction; debugfs only for --rootfs.
"""
import sys, os, re, subprocess, tempfile

KNOWN = {                 # name -> (blob offset, length), for cross-checking
    "manhattan": (0x89D95, 0x136),
    "skyline":   (0x25B55, 0x136),
    "hudson":    (0x265F1, 0x136),
}

# rootfs inode map (from the ext2 geometry in the RE ledger)
ROOTFS_INODES = {
    "manhattan": 2355,
    "skyline": 11,
    "hudson": 1305,
    "privhelperd": 2357,
}


# Match the complete binary record, including delimiters after both atoms.
KEY_RECORD = re.compile(
    rb'10:public-key\(14:rsa-pkcs1-sha1\(1:n257:(\x00.{256})\)\(1:e4:(.{4})\)\)\)',
    re.DOTALL,
)


def find_sexp_blob(data: bytes):
    match = KEY_RECORD.search(data)
    if not match:
        raise ValueError("missing or malformed RSA public key")
    return match.group(), match.start()


def parse_sexp_key(sexp: bytes):
    match = KEY_RECORD.fullmatch(sexp)
    if not match:
        raise ValueError("malformed RSA public key")
    n, e = (int.from_bytes(atom, 'big') for atom in match.groups())
    if n.bit_length() != 2048 or not n % 2 or e < 3 or not e % 2:
        raise ValueError("invalid RSA public key")
    return n, e


def read_from_rootfs(img: str, inode=None, path=None):
    """Dump a file from the rootfs ext2 image via debugfs and return its bytes."""
    if inode is None and path is None:
        raise ValueError("need --inode or --path")
    # debugfs: an inode must be given as "<N>" (angle brackets) or it is treated
    # as a path; a path is passed verbatim.
    target = f"<{inode}>" if inode is not None else path
    tmp = tempfile.NamedTemporaryFile(prefix="rupkey-", delete=False)
    tmp.close()
    try:
        r = subprocess.run(["debugfs", "-R", f"dump {target} {tmp.name}", img],
                           capture_output=True, text=True)
        if r.returncode != 0 or os.path.getsize(tmp.name) == 0:
            raise RuntimeError(f"debugfs dump failed: {r.stderr.strip()[:200]}")
        with open(tmp.name, 'rb') as f:
            return f.read()
    finally:
        os.unlink(tmp.name)


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        sys.exit(1)

    rootfs = None
    scan = None
    inode = None
    rpath = None
    pos = []
    i = 0
    while i < len(args):
        if args[i] == "--rootfs":
            rootfs = args[i + 1]; i += 2
        elif args[i] == "--scan":
            scan = args[i + 1]; i += 2
        elif args[i] == "--inode":
            inode = int(args[i + 1]); i += 2
        elif args[i] == "--path":
            rpath = args[i + 1]; i += 2
        else:
            pos.append(args[i]); i += 1

    if rootfs:
        label = rpath or f"inode {inode}"
        data = read_from_rootfs(rootfs, inode, rpath)
        src = f"{rootfs}:{label}"
    elif scan:
        # raw image (nanddump / full flash / rootfs image): scan the whole thing
        with open(scan, 'rb') as f:
            data = f.read()
        src = scan
        label = os.path.basename(scan)
    else:
        src = pos[0]
        with open(src, 'rb') as f:
            data = f.read()
        label = os.path.basename(src)

    blob, off = find_sexp_blob(data)
    n, e = parse_sexp_key(blob)

    # output path: on the rootfs/scan routes the only positional arg is the
    # output; on the binary route pos[0] is the binary and pos[1] (optional).
    if rootfs or scan:
        out = pos[0] if pos else "key.sexp"
    else:
        out = pos[1] if len(pos) > 1 else (os.path.basename(pos[0]) + ".sexp")
    with open(out, 'wb') as f:
        f.write(blob)

    print(f"[+] source      : {src}")
    print(f"[+] blob offset : 0x{off:x}  (len 0x{len(blob):x})")
    print(f"[+] n bitlen    : {n.bit_length()}")
    print(f"[+] n           : {n:x}")
    print(f"[+] e           : {e:#x} ({e})")
    print(f"[+] wrote       : {out}")

    # cross-check against the known offset for this binary name
    for name, (koff, klen) in KNOWN.items():
        if name in label and koff + klen <= len(data):
            ref = data[koff:koff + klen]
            print(f"[+] known-offset: 0x{koff:x}  match={ref == blob}")
            break


if __name__ == "__main__":
    main()