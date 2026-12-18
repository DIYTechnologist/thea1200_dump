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
- The USB configuration currently contains both amiberry.ignore_gui=yes and a later amiberry.ignore_gui=false, alongside use_gui=true.
