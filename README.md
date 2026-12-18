# THEA1200 logical NAND dump

Use the existing Allwinner U-Boot 2014.07 console to copy logical NAND to a sacrificial USB drive. Fedora then reads the drive, verifies each range and extracts the partitions.

**Raw USB writes destroy the selected drive's partition table and data.** Disconnect every other USB storage device from the THEA1200. Keep the board powered at `redquark-six#`. Close Picocom and any other serial clients. Never press Enter on an empty U-Boot prompt because it can repeat the previous command.

The tool only reads NAND. It uses the tested 8 MiB RAM buffer at `0x4007f800`. It does not change the boot environment, reset the board, or capture physical bootloader blocks, spare/OOB data or UDISK.

## UART system Access

Two users with passwords `root` & `emulator`

`emulator` password is `blabla` but the account is disabled for login.

## Access UBoot

Open Terminal and connect with:

```
sudo picocom \                                                                      
  --baud 115200 \
  --databits 8 \
  --parity n \
  --stopbits 1 \
  --flow n \
  --logfile thea1200-boot.log \
  /dev/ttyUSB0
```

hold 's' in terminal and press power on thea1200. You will end up in Uboot. 

## 1. Prepare Fedora

Run these commands from the directory containing this Makefile. Use Python 3.11 or later. Allow at least 1 GiB of free space for each extraction and temporary space for the offline tests.

```sh
sudo dnf install make python3 python3-pip util-linux file e2fsprogs
make setup
make test
make help
```

The setup target creates a local virtual environment and installs PySerial. The tests use mock UART traffic and temporary synthetic files. Plain `make` prints help. Run one step at a time.

The defaults are `PORT=/dev/ttyUSB0`, 115200 baud, 8N1, no flow control, `ENDING=cr` and `PACE_MS=10`. To override defaults consistently, export variables before starting.

```sh
export RUN=runs/my-dump
export PORT=/dev/ttyUSB0
```

Without overrides, logs and manifests go in `runs/default/`. Use a **new RUN directory** for each different board, drive or fresh dump. Keep the same directory throughout a transfer, including resume and host extraction. Use a trusted local directory. Keep the scripts, virtual environment and run directory under your control because the Linux disk steps use sudo.

## 2. Check the console and select the USB drive

Connect a removable USB storage device recognized by U-Boot as device 0, with 512-byte logical sectors and at least 484,442,112 bytes (462 MiB). Any vendor is supported if the drive reports compatible identification and geometry.

```sh
make diagnostic
make probe
```

1. Expect two validated `version` replies. If the port is busy, check `sudo fuser -v "$PORT"` and close other clients. Ensure your user has serial access.
2. The probe checks for exactly one storage device and compares `usb storage` with `usb dev`. It tests a read of hexadecimal sector `11` for `10` blocks. The status must report decimal sector 17 and 16 blocks. After a three-second pause it checks the identity again.
3. Compare the displayed vendor, product, revision and capacity with the physical drive. The probe saves these fields and the sector size in `thea1200-crc32.tsv.usb.json`. It refuses to silently replace a recorded identity. U-Boot does not expose a unique serial here, so identical models can be indistinguishable. Never swap sticks mid-run.

If UART input appears one byte behind, the script verifies the echoed command using a trailing space, sends one terminator, checks the delayed space and sends Ctrl+U padding. It never sends a second Enter. To try LF or slower pacing, use `make diagnostic ENDING=lf PACE_MS=20` only from a known idle console. Export the successful options for subsequent commands.

## 3. Copy and check the first 8 MiB

```sh
make first
```

**Check the drive again before typing the confirmation phrase.** The program displays `ERASE` followed by the uppercase USB vendor, or the uppercase product if the vendor field is empty. For a drive reporting vendor Acme, type `ERASE ACME` exactly in the host terminal. There is no automatic confirmation option.

The first NAND CRC32 must be `627cd862`, a reference for the tested THEA1200. Another board or firmware may differ. Investigate any discrepancy before writing. Expect 16,384 sectors written at sector zero. The tool replaces the RAM contents with different data before USB readback. Both source and destination must return `627cd862`. The tool then stops for review.

## 4. Continue the full dump

```sh
make resume
```

Confirm again if there are new writes. The script compares all recorded ranges with NAND and USB before copying more. Each write requires a matching destination identity. The normal layout is 57 × 8 MiB followed by 6 MiB, covering `[0, 0x1ce00000)`. NAND addresses and lengths are hexadecimal bytes. USB addresses and counts are hexadecimal sectors.

The TSV records hexadecimal offsets, lengths, CRC32 and verification status. Each verified row is flushed to disk. Retain the USB identity, all manifests, the UTC UART logs and any `.pending` journal. Ctrl+C stops further commands but a submitted write may still be running. Wait for the board to become idle. Inspect unexpected output before resuming. The journal causes an interrupted write to be checked without reissuing it. Never delete a journal to force a retry.

After a **full** successful transfer run:

```sh
make stop
```

Wait for a successful controller stop and return to the prompt. This leaves the board powered. If the last NAND read fails, see the recovery section below before removing the drive.

## 5. Extract on Fedora

Disable desktop automount before connecting the USB drive to Fedora. On GNOME, record your current settings with `gsettings get org.gnome.desktop.media-handling automount` and `gsettings get org.gnome.desktop.media-handling automount-open`. Set both keys to `false` with `gsettings set` before plugging in, then restore the original values after disconnecting. Decline repair and format prompts.

```sh
make disks
ls -l /dev/disk/by-id/usb-*
```

Identify the whole drive by model, size and serial. Confirm that neither the disk nor its children are mounted. Set `DISK` to its **actual whole-device path**. Replace the example below. Avoid partition links ending in `-part1` or similar.

```sh
export DISK=/dev/disk/by-id/usb-REPLACE_WITH_ACTUAL_ID
make protect
make extract
make verify
```

The disk steps compare Linux USB transport, removable flag, vendor, product, exact capacity and sector size with the U-Boot record. Differences in reported identification stop extraction. The tools open the disk exclusively and read-only. Protection sets the Linux kernel read-only flag for this attachment. Recheck the path and repeat protection after reconnecting. Extraction drops sudo privileges before creating files. Offline verification needs no USB disk.

Outputs go in `$RUN/image/` by default. The output directory must be new. Set `OUT` relative to `RUN` or use an absolute path. Keep the manifests alongside the output directory.

| Full output | Size | Contents |
|---|---:|---|
| thea1200-logical.bin | 462 MiB | Verified logical image with a SHA256 sidecar |
| reserved.bin | 16 MiB | Allwinner `softw411` at byte 8 |
| boot.img | 16 MiB | Android boot image |
| rootfs.img | 430 MiB | Entire rootfs partition including any trailing space |

Extraction runs `file` and `dumpe2fs -h`. Verification checks the length, all CRCs, signatures, SHA256 and each extracted file against the image, then runs `e2fsck -fn`. Preserve the original files. Mount only a working copy if needed.

## Recovery for the tested NAND boundary

Some vendor reads returned an error followed by `bytes OK`. The error takes precedence. On the tested board the first 57 chunks passed, then the final 6 MiB read failed. The following independent diagnostics issue only read commands. Use them individually when investigating that failure.

| Command | Purpose |
|---|---|
| `make tail` | Check smaller ranges in the final 6 MiB |
| `make edge` | Inspect the ext superblock and test around 0x1ca00000 |
| `make narrow START=1ca80000 END=1cb00000` | Check a sector-aligned hexadecimal byte range, end exclusive |

If the original 57 chunks are verified and the same boundary is confirmed, `make extend-prefix` checks the combined 2.75 MiB read at `0x1c800000` against CRC32 `e0eb28fa`. It requests confirmation before any new USB write, revalidates the original ranges and copies only the additional 5,632 sectors. It preserves the original manifest and adds a separate extended TSV. Use the same target to check an interrupted extension.

For a verified 456 MiB or 458.75 MiB **partial** backup, use these targets instead of the full-transfer stop and extraction steps. Follow the same physical removal and Fedora identification precautions as above.

```sh
make stop-prefix
# After successful stop, move the drive to Fedora and identify it again.
make disks
# Set DISK to its current whole-device path before continuing.
make protect-prefix
make extract-prefix
make verify-prefix
```

Partial output has a size-specific image name, `reserved.bin`, `boot.img` and `rootfs-filesystem.img` for the 384 MiB ext filesystem observed on this board. The tool checks that geometry first. The extended image excludes 3.25 MiB at `[0x1cac0000, 0x1ce00000)`. No missing bytes are invented.

## Rebuild extracted files offline

With the matching manifests in `RUN`, use a verified original image to produce a fresh directory. `IMAGE` is relative to the Makefile directory or absolute. For example:

```sh
make rebuild-prefix IMAGE="$RUN/image/thea1200-prefix-458.75MiB.bin" OUT=fresh
make verify-prefix OUT=fresh
```

Use `make rebuild IMAGE=... OUT=fresh` and `make verify OUT=fresh` for a full image. Offline rebuild and verification also work with older manifests lacking USB identity metadata. Device operations require the identity record from the probe.
