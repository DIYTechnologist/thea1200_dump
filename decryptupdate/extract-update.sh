#!/usr/bin/env bash
#
# extract-update.sh - one-shot THEA1200 .rup decryptor.
#
# Extracts the embedded RSA key (if given a binary/rootfs) and runs dumprup.py.
#
# Usage:
#   ./extract-update.sh <file.rup> -b <updater-binary> [outdir]
#   ./extract-update.sh <file.rup> -k <key.sexp>          [outdir]
#   ./extract-update.sh <file.rup> -r <rootfs.img> -i <inode> [outdir]
#
# Options:
#   -b BIN     updater binary (manhattan/skyline/hudson) to pull the key from
#   -k SEXP    raw sexp key blob (from extractkey.py)
#   -r IMG     rootfs ext2 image (with -i inode or -p path)
#   -i N       rootfs inode of the updater  (manhattan=2355 skyline=11 hudson=1305)
#   -p PATH    rootfs path of the updater   (e.g. /usr/bin/manhattan)
#   -v         verify-only (decrypt + check oracles, write no files)
#
# Examples:
#   ./extract-update.sh ../theA1200-fw-upgrade-v1.0.3.rup -b manhattan out/
#   ./extract-update.sh fw.rup -r ../rootfs-filesystem.img -i 2355 out/
#   ./extract-update.sh fw.rup -b manhattan -v
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

RUP="" ; BIN="" ; SEXP="" ; ROOTFS="" ; INODE="" ; RPATH="" ; OUT="rup-out" ; VERIFY=""
# allow the .rup as a positional arg anywhere among the options
ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    -b) BIN="$2"; shift 2 ;;
    -k) SEXP="$2"; shift 2 ;;
    -r) ROOTFS="$2"; shift 2 ;;
    -i) INODE="$2"; shift 2 ;;
    -p) RPATH="$2"; shift 2 ;;
    -o) OUT="$2"; shift 2 ;;
    -v) VERIFY="--verify-only"; shift ;;
    -h|--help) grep '^#   \./extract-update' "$0" | sed 's/^#   //'; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 1 ;;
    *)  ARGS+=("$1"); shift ;;
  esac
done
if [[ ${#ARGS[@]} -ge 1 ]]; then RUP="${ARGS[0]}"; fi
# second positional arg = outdir, but only if -o wasn't given
if [[ ${#ARGS[@]} -ge 2 && "$OUT" == "rup-out" ]]; then OUT="${ARGS[1]}"; fi

if [[ -z "$RUP" ]]; then
  echo "usage: $0 <file.rup> {-b BIN | -k SEXP | -r IMG (-i N | -p PATH)} [-o OUTDIR] [-v]" >&2
  exit 1
fi
[[ -f "$RUP" ]] || { echo "no such .rup: $RUP" >&2; exit 1; }

# Resolve the key source to either a sexp blob or a binary path.
KEYSRC=""
if [[ -n "$SEXP" ]]; then
  KEYSRC="$SEXP"
elif [[ -n "$BIN" ]]; then
  KEYSRC="$BIN"
elif [[ -n "$ROOTFS" ]]; then
  TMPSEXP="$(mktemp /tmp/rupkey.XXXXXX.sexp)"
  if [[ -n "$INODE" ]]; then
    python3 "$HERE/extractkey.py" --rootfs "$ROOTFS" --inode "$INODE" "$TMPSEXP"
  else
    python3 "$HERE/extractkey.py" --rootfs "$ROOTFS" --path "$RPATH" "$TMPSEXP"
  fi
  KEYSRC="$TMPSEXP"
else
  echo "need a key source: -b BIN | -k SEXP | -r IMG (-i N | -p PATH)" >&2
  exit 1
fi

echo "[*] .rup    : $RUP"
echo "[*] key src : $KEYSRC"
[[ -n "$VERIFY" ]] && echo "[*] mode    : verify-only" || echo "[*] outdir  : $OUT"
echo
python3 "$HERE/dumprup.py" "$RUP" "$KEYSRC" "$OUT" $VERIFY