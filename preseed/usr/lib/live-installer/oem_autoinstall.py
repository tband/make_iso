#!/usr/bin/env python3
"""Automated OEM pre-installation using the Mint live-installer engine.

Target disk handling (no fixed /dev/sda):
  * --disk /dev/XXX   use this disk (validated: must be a whole, writable disk
                      that is not the live medium or the running root disk)
  * no --disk         auto-detect; only continues when exactly ONE suitable
                      disk is found, otherwise it lists the candidates and exits

Examples:
  sudo ./oem_autoinstall.py --dry-run          # show what would be installed
  sudo ./oem_autoinstall.py                    # auto-detect the disk
  sudo ./oem_autoinstall.py --disk /dev/nvme0n1 --wait 0
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from types import SimpleNamespace

import distro

# Ensure installer modules are importable regardless of current working directory
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

IS_MINT = (
    os.path.exists("/usr/share/doc/ubuntu-system-adjustments/copyright")
    or "ubuntu" in distro.like()
)

# Where the live medium (ISO/USB) can be mounted
LIVE_MOUNTS = ("/cdrom", "/run/live/medium", "/isodevice", "/lib/live/mount/medium")
# Device names that are never an install target
IGNORED_PREFIXES = ("zram", "loop", "ram", "sr", "fd", "nbd")

_active_progress = False
_last_message = None


def finish_progress_line():
    """End an in-place carriage-return progress line cleanly before normal output."""
    global _active_progress, _last_message
    if _active_progress:
        print(flush=True)
        _active_progress = False
        _last_message = None


def die(message, code=1):
    finish_progress_line()
    print(f"[ERROR] {message}", file=sys.stderr, flush=True)
    sys.exit(code)


# ---------------------------------------------------------------- disk selection

def run(cmd):
    """Run a command, return stripped stdout ('' on any failure)."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except OSError:
        return ""
    return res.stdout.strip()


def as_bool(value):
    # lsblk -J prints booleans on new util-linux and "0"/"1" strings on old ones
    return str(value).strip().lower() in ("1", "true")


def list_disks():
    out = run(["lsblk", "-J", "-b", "-d", "-p", "-o", "NAME,TYPE,RM,RO,SIZE,MODEL"])
    if not out:
        die("lsblk returned nothing; cannot list disks")
    try:
        devices = json.loads(out)["blockdevices"]
    except (ValueError, KeyError):
        die("could not parse lsblk output")
    disks = []
    for d in devices:
        disks.append({
            "name": os.path.realpath(d["name"]),
            "type": d.get("type"),
            "removable": as_bool(d.get("rm")),
            "readonly": as_bool(d.get("ro")),
            "size": int(d.get("size") or 0),
            "model": (d.get("model") or "").strip(),
        })
    return disks


def parent_disks(device):
    """Whole disks underneath a device (a partition, loop device, mapper...)."""
    out = run(["lsblk", "-snrpo", "NAME,TYPE", device])
    found = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] in ("disk", "rom"):
            found.add(os.path.realpath(parts[0]))
    return found


def protected_disks():
    """The live medium and the disk holding the running root: never install there."""
    protected = set()
    for mp in LIVE_MOUNTS:
        src = run(["findmnt", "-nro", "SOURCE", mp])
        if src.startswith("/dev/"):
            protected |= parent_disks(src)
    root_src = run(["findmnt", "-nro", "SOURCE", "/"])
    if root_src.startswith("/dev/"):         # on the live ISO this is an overlay
        protected |= parent_disks(root_src)
    return protected


def pick_disk(requested, allow_removable, min_size_gb):
    disks = list_disks()
    by_name = {d["name"]: d for d in disks}
    protected = protected_disks()
    min_size = min_size_gb * 1024 ** 3

    if requested:
        real = os.path.realpath(requested)
        if not os.path.exists(real) or not os.path.exists(requested):
            die(f"{requested} does not exist")
        if real not in by_name:
            die(f"{requested} is not a whole disk (partitions and other device types are refused)")
        disk = by_name[real]
        if disk["type"] != "disk":
            die(f"{real} is a {disk['type']}, not a disk")
        if disk["readonly"]:
            die(f"{real} is read-only")
        if real in protected:
            die(f"{real} is the live medium or the running system disk; refusing to wipe it")
        if disk["size"] < min_size:
            die(f"{real} is smaller than {min_size_gb} GiB")
        return disk

    candidates = []
    for d in disks:
        base = os.path.basename(d["name"])
        if d["type"] != "disk" or base.startswith(IGNORED_PREFIXES):
            continue
        if d["readonly"] or d["name"] in protected:
            continue
        if d["removable"] and not allow_removable:
            continue
        if d["size"] < min_size:
            continue
        candidates.append(d)

    if len(candidates) == 1:
        return candidates[0]

    if not candidates:
        print("No suitable target disk found.", file=sys.stderr)
    else:
        print("More than one suitable disk found, refusing to guess:", file=sys.stderr)
        for d in candidates:
            print(f"  {d['name']}  {d['size'] / 1e9:.0f} GB  {d['model']}", file=sys.stderr)
    die("pass the target explicitly with --disk /dev/XXX "
        "(use --allow-removable for USB disks, --min-size-gb to change the size limit)")


def describe_disk(disk):
    print(f"\nTarget disk: {disk['name']}  ({disk['size'] / 1e9:.0f} GB {disk['model']})".rstrip())
    subprocess.run(["lsblk", "-o", "NAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINTS", disk["name"]],
                   check=False)


def _disk_mountpoints(disk_name):
    """Return list of (dev_name, mountpoint) currently mounted on disk_name."""
    out = run(["lsblk", "-lnpo", "NAME,MOUNTPOINT", disk_name])
    active = []
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].strip():
            active.append((parts[0].strip(), parts[1].strip()))
    return active


def release_disk(disk_name):
    """Unmount and swapoff anything on the target disk and wait for udev/kernel release."""
    if os.path.ismount("/target"):
        subprocess.run(["umount", "-R", "/target"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

    for attempt in range(3):
        out = run(["lsblk", "-lnpo", "NAME", disk_name])
        devs = list(reversed(out.splitlines()))  # partitions before the whole disk
        for dev in devs:
            subprocess.run(["swapoff", dev],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            flag = "-R" if attempt < 2 else "-Rl"
            subprocess.run(["umount", flag, dev],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

        subprocess.run(["udevadm", "settle", "--timeout=5"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

        if not _disk_mountpoints(disk_name):
            time.sleep(0.3)
            return
        time.sleep(0.5)


def remove_launcher(target="/target", name="unattended-install.desktop"):
    """Keep the installer icon out of the installed system.

    The launcher lives in /etc/skel/Desktop of the live image, so it is copied
    to the target, to the temporary oem user and, later, to every new user.
    """
    if not os.path.ismount(target):
        print(f"[WARN] {target} is not mounted; launcher cleanup skipped", file=sys.stderr)
        return
    paths = [
        f"{target}/etc/skel/Desktop/{name}",
        f"{target}/usr/share/applications/{name}",
    ]
    paths += glob.glob(f"{target}/home/*/Desktop/{name}")
    for path in paths:
        try:
            os.remove(path)
            print(f"Removed {path[len(target):]} from the installed system")
        except FileNotFoundError:
            pass
        except OSError as err:
            print(f"[WARN] could not remove {path}: {err}", file=sys.stderr)


# ---------------------------------------------------------------- installer glue

class DummyWidget:
    """Minimal no-op widget for headless partitioning helpers."""

    def get_active(self):
        return False

    def set_active(self, value):
        pass

    def get_model(self):
        return None

    def set_model(self, model):
        pass

    def get_selection(self):
        return SimpleNamespace(
            get_selected=lambda: (None, None),
            select_iter=lambda *args, **kwargs: None,
        )

    def set_sensitive(self, sensitive):
        pass

    def show(self):
        pass

    def hide(self):
        pass


class DummyBuilder:
    """Provides no-op GTK objects if partitioning.py queries self.builder."""

    def __init__(self):
        self._objects = {}

    def get_object(self, name):
        if name not in self._objects:
            self._objects[name] = DummyWidget()
        return self._objects[name]


def progress_hook(percentage, pulse, done, message):
    """Update the progress status in place on one line when TTY output is active."""
    global _active_progress, _last_message
    mode = "PULSE" if pulse else ("DONE" if done else f"{percentage}%")
    extra = ""
    try:
        extra = f"  ({shutil.disk_usage('/target').used // 2 ** 20} MiB used on /target)"
    except OSError:
        pass
    line = f"[{mode}] {message}{extra}"

    if not sys.stdout.isatty():
        if line != _last_message:
            print(line, flush=True)
            _last_message = line
        return

    if _last_message is not None and message != _last_message:
        print(flush=True)

    if done:
        print(f"\r{line}\033[K", flush=True)
        _active_progress = False
        _last_message = None
    else:
        print(f"\r{line}\033[K", end="", flush=True)
        _active_progress = True
        _last_message = message


def error_hook(message):
    finish_progress_line()
    print(f"[ERROR] {message}", file=sys.stderr, flush=True)


def build_oem_setup(Setup, disk):
    setup = Setup()

    # Core OEM + automated disk settings
    setup.is_mint = IS_MINT
    setup.oem_mode = True
    setup.oem_config = False
    setup.automated = True
    setup.skip_mount = False

    # Target disk & bootloader: taken from the detected/validated disk
    setup.disk = disk["name"]
    setup.diskname = f"{disk['model'] or 'Disk'} ({disk['name']})"
    setup.target_disk = setup.disk
    setup.grub_device = setup.disk
    setup.gptonefi = os.path.isdir("/sys/firmware/efi")

    # Optional LUKS encryption & swapfile during automated disk setup
    setup.luks = False
    setup.passphrase1 = None
    setup.passphrase2 = None
    setup.swapfile = None      # None lets create_swapfile() default to True in automated mode
    setup.swapfile_size = 0    # 0 uses partitioning.get_swapfile_size_mb("/target")

    # Initial OEM user & localization defaults (final user is configured during oem-config)
    setup.language = "en_US"
    setup.timezone = "UTC"
    setup.keyboard_model = "pc105"
    setup.keyboard_layout = "us"
    setup.keyboard_variant = ""

    setup.real_name = "Temporary OEM User"
    setup.username = "oem"
    setup.hostname = "oem"
    setup.password1 = "oem"
    setup.password2 = "oem"
    setup.autologin = False
    setup.ecryptfs = False

    return setup


def parse_args():
    p = argparse.ArgumentParser(
        description="Automated OEM pre-installation (wipes the target disk).")
    p.add_argument("--disk", metavar="/dev/XXX",
                   help="target disk (default: auto-detect, must be unambiguous)")
    p.add_argument("--allow-removable", action="store_true",
                   help="also consider removable (USB) disks when auto-detecting")
    p.add_argument("--min-size-gb", type=int, default=10, metavar="N",
                   help="ignore disks smaller than N GiB (default: 10)")
    p.add_argument("--wait", type=int, default=5, metavar="SEC",
                   help="seconds to wait before wiping, Ctrl-C aborts (default: 5)")
    p.add_argument("--dry-run", action="store_true",
                   help="only show which disk would be used, change nothing")
    return p.parse_args()


def main():
    args = parse_args()

    if not args.dry_run and os.geteuid() != 0:
        die("this script must be run as root")

    disk = pick_disk(args.disk, args.allow_removable, args.min_size_gb)
    describe_disk(disk)
    print(f"Firmware of this live session: {'UEFI' if os.path.isdir('/sys/firmware/efi') else 'BIOS'}")

    if args.dry_run:
        print("\nDry run: nothing was changed.")
        return

    if args.wait > 0:
        print(f"\nThis disk will be WIPED in {args.wait} seconds. Press Ctrl-C to abort.")
        time.sleep(args.wait)

    # Import late so --dry-run and --help work outside the installer directory
    from installer import InstallerEngine, Setup
    import partitioning

    release_disk(disk["name"])

    setup = build_oem_setup(Setup, disk)
    setup.print_setup()

    engine = InstallerEngine(setup)
    engine.set_progress_hook(progress_hook)
    engine.set_error_hook(error_hook)

    # partitioning.py expects a module-level `installer` object (normally injected by main.py)
    partitioning.installer = SimpleNamespace(
        setup=setup,
        builder=DummyBuilder(),
        window=None,
    )

    # Note: create_partitions() formats setup.disk when setup.automated is True
    try:
        engine.start_installation()
        remove_launcher()          # while /target is still mounted
        engine.finish_installation()
    except Exception:
        finish_progress_line()
        traceback.print_exc()
        die("installation failed")
    finish_progress_line()
    print("Automated OEM pre-installation finished.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        die("aborted", 130)
