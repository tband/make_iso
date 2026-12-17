# make_iso.sh

Adds an unattended installation script to a Linux Mint ISO, and optionally adds or updates packages, to speed up installation. Use the result for a USB stick or an iPXE server.

`make_iso.sh` runs on Debian-based distributions (Mint, Ubuntu, Debian and others). The ISO it customizes should be Linux Mint.

## Installing

The live desktop of the custom ISO has a second installer icon for the unattended installation. It skips the live-installer GUI and uses the installer's own classes and methods to do the work.

> **Warning:** the second installer **wipes the disk**. It only does so if the machine has exactly one disk. Back up your data first.

## Usage

```bash
git clone https://github.com/tband/make_iso
cd make_iso
./make_iso.sh -i linuxmint-27-cinnamon-64bit.iso --update --signal --winboat
```

Output: a new ISO with the date in its name (e.g. `linuxmint-27-cinnamon-64bit-2026-12-16.iso`) and a checksum file.

| Option | Description |
|--------|-------------|
| `-i file.iso` | Input ISO (required) |
| `-o file.iso` | Output file name |
| `--update` | Run `apt-get update && apt-get dist-upgrade` inside the ISO |
| `--signal` | Install Signal |
| `--winboat` | Install WinBoat (run Windows programs) |
| `--chroot` | Open a shell inside the ISO for manual changes; `exit` when done |
| `--help` | Show all options |

## Requirements

- A Debian-based Linux system with internet access
- At least 10 GB free disk space
- sudo rights (for installing tools and mounting filesystems)

Missing tools (`xorriso`, `squashfs-tools`, `bsdtar`) are installed automatically. A build takes 5-15 minutes and produces an ISO of about 3.5-4 GB.

## Updating an existing custom ISO

Use the previous output as input. Signal and WinBoat don't need to be added again.

```bash
git pull
./make_iso.sh -i linuxmint-27-cinnamon-64bit-2026-12-16.iso --update
```

## PXE boot

Set up an iPXE server with [linux-employ](https://github.com/tband/linux-employ):

```bash
sudo ./install.sh --iso linuxmint-27-cinnamon-64bit-2026-12-16.iso
```

## Testing

Test the ISO in a QEMU virtual machine with the included script:

```bash
./run_vm.sh -i linuxmint-27-cinnamon-64bit-2026-12-16.iso
```

## Troubleshooting

- **Permission denied:** `chmod +x make_iso.sh`
- **ISO already exists:** delete the old output file or choose another name with `-o`
