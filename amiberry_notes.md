Found them. I've extracted and verified the configs and startup scripts in amiberry-reference/ (./amiberry-reference/).

### Amiberry configuration files

| File | Original location | Purpose |
|---|---|---|
| amiberry.conf | /mnt/usr/share/amiberry/conf/amiberry.conf | Global emulator defaults, paths and ROMs |
| default.cfg | /var/lib/manhattan/profile/0/default.cfg | Persistent profile settings, memory, JIT, graphics and controller mappings |
| thea1200_system.uae | USB stick root | A1200 Workbench configuration |

default.cfg is particularly interesting. It's inside a permission-restricted directory, so I extracted it directly from uboot/backup/rootfs-filesystem.img using debugfs.

### Startup sequence

The boot scripts are:

1. inittab
2. rcS
3. S99skyline

S99skyline starts the frontend with:

skyline < /dev/null > /dev/null 2>&1 &

The actual Amiberry launch appears to be handled by the compiled /usr/bin/manhattan binary. I found these strings embedded in it:

/usr/bin/amiberry
--config
/tmp/amiberry/default.uae
--config-overlay
/tmp/amiberry/restore.uae
-restore
-is-carousel
-bind-joysticks
-controllerdb
-G
amiberry.ignore_gui=yes
EXTERNAL_FILES_DIR=/usr/share/amiberry
WHDBOOT_SAVE_DATA=/tmp/amiberry/saves

These are individual strings, so the exact command line and argument ordering remain unverified.

### Other useful findings

- /mnt/usr/bin/amiberry and /mnt/emulator/usr/bin/amiberry are hard links to the same executable.
- fstab defines the /emulator chroot and its bind mounts.
- /tmp/amiberry/default.uae appears to be generated at runtime, explaining its absence from the filesystem image.


The responsible component is /usr/bin/manhattan, the compiled frontend. The files are stored inside:

/mnt/usr/share/manhattan/resources.bod

### Extracted factory files

| File | Factory size | Virtual capacity |
|---|---:|---:|
| thea1200_system.uae | 1,699 bytes | — |
| thea1200_system.vhd | 5.51 MiB | 250 MiB |
| thea1200_work.vhd | 11.52 MiB | 1 GiB |

### How USB provisioning works

Disassembling manhattan revealed the following sequence.

1. Search mounted USB devices for existing system and work disks, supporting both .vhd and .hdf.
2. Check for thea1200_system.uae.
3. Select an available USB device if no existing installation is found.
4. Look up the internal resource named WRKBENCH.
5. Extract the missing files from resources.bod.
6. Write them into the USB root directory.
7. Construct the Amiberry launch arguments, including the configuration and DH0/DH1 disk paths.

The VHDs are prebuilt disk images stored inside individual SquashFS filesystems. The UAE configuration is stored as plain text.

### What happens if files already exist?

The firmware uses a bitmask to select which files to extract.

| Existing files | Files created |
|---|---|
| Blank USB | System VHD, Work VHD and UAE |
| System VHD only | Work VHD and UAE |
| Both VHDs | UAE |
| System VHD and UAE | Work VHD |
| All three | None |

### Where they are inside resources.bod

| Resource | Decimal offset | Format |
|---|---:|---|
| System UAE | 128110716 | Plain text |
| System VHD | 215647244 | SquashFS |
| Work VHD | 218970820 | SquashFS |

the factory UAE contains no hard-drive mount definitions. Manhattan supplies those separately when launching Amiberry, explaining why Icouldn't find them in the configuration previously.
