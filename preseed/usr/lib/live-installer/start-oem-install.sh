#!/bin/bash
# Started from the desktop launcher (in a terminal window).
# Shows which disk will be wiped and only continues after the user types YES.
# Extra arguments (e.g. --disk /dev/nvme0n1) are passed on to the installer.

INSTALLER=/usr/lib/live-installer/oem_autoinstall.py

pause() { echo; read -r -p "Press Enter to close this window..." _; }

# Re-run once as root (the live user has passwordless sudo)
if [[ $EUID -ne 0 ]]; then
  exec sudo "$0" "$@"
fi

echo "=== Unattended Linux Mint OEM installer ==="
echo

# Dry run: picks and validates the disk, changes nothing
if ! "$INSTALLER" --dry-run "$@"; then
  pause
  exit 1
fi

echo
echo "WARNING: everything on the disk above will be erased."
read -r -p "Type YES to wipe it and install Linux Mint: " answer
if [[ $answer != YES ]]; then
  echo "Cancelled, nothing was changed."
  pause
  exit 0
fi

# The confirmation above replaces the countdown
if "$INSTALLER" --wait 0 "$@"; then
  echo
  echo "Installation finished. Shut down, remove the ISO and boot the new system."
else
  echo
  echo "Installation FAILED. See the messages above."
fi
pause
