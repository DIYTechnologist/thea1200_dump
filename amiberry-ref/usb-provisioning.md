# THEA1200 1.0.3 Workbench USB setup

Static evidence from /mnt/usr/bin/manhattan (SHA-256 8233cd7468888bfea5a264e46c27a776fab40d910fc1dd44b49a69e6b7a1f138) and /mnt/usr/share/manhattan/resources.bod. Addresses below are ARM virtual addresses.

## Launch and file selection

- At 0x34c34 the launcher tests flag 0x200. At 0x34c68 it calls 0x50d9c with three output pointers and a zero fourth argument. The following code builds Amiberry arguments including --config, dh0:%s and dh1:%s.
- 0x50d9c checks the names in the table at 0x9b4d8 in order. It searches for system VHD, system HDF, work VHD, work HDF and system UAE. With a system disk found it checks the same directory for a work disk and configuration. 0x339b0 uses stat and tests for a regular file.
- With none found, 0x51128 calls 0x56010 to select an available device. 0x51134 requests mask 7 at 0x50ff4. Bits 1, 2 and 4 select system, work and configuration respectively. With both disks present and no config it requests 4. With only the system disk and config it requests 2. With only the system disk it requests 6.
- 0x50570 looks up WRKBENCH. 0x505a4 obtains its record and calls 0x33c5c to stage resources. 0x55b80 handles mount changes. 0x33890 opens each selected destination with create, truncate and write flags, maps the source and writes its contents. This is not an integrity check or an atomic replacement.
- The caller establishes a Workbench launch path. No live USB event was captured to establish whether insertion alone can start that path.

## Factory files

The resource offset table starts at 0x11464 and offsets are relative to 0x1f964. Entry 44 is the plain config. Entries 66 and 70 are SquashFS images. Reproduce in an empty directory with these commands.

```sh
bod=/mnt/usr/share/manhattan/resources.bod
dd if="$bod" bs=1 skip=128110716 count=1699 of=thea1200_system.uae
unsquashfs -cat -o 215647244 "$bod" thea1200_system.vhd > thea1200_system.vhd
unsquashfs -cat -o 218970820 "$bod" thea1200_work.vhd > thea1200_work.vhd
```

Both 512-byte VHD headers match their USB counterparts. The whole images differ. The 1,699-byte config matches the USB prefix exactly, with four extra settings on the USB stick. The original snapshot also lists 1,699 bytes.
