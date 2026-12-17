#!/usr/bin/env bash
set -euo pipefail

# Defaults
DEFAULT_ISO="linuxmint-27-cinnamon-64bit.iso"
DEFAULT_DISK="mint_disk.qcow2"
DEFAULT_DISK_SIZE="40G"
DEFAULT_BOOT="iso"   # "iso" or "disk"
DEFAULT_EFI=0        # 1 = UEFI enabled, 0 = legacy BIOS

ISO="$DEFAULT_ISO"
DISK="$DEFAULT_DISK"
DISK_SPECIFIED=0
BOOT="$DEFAULT_BOOT"
EFI="$DEFAULT_EFI"

usage() {
  cat <<EOF
Usage: $(basename "$0") [-i ISO] [-d DISK] [-b BOOT] [-e] [-h]

Options:
  -i PATH    Path to installation ISO (default: $DEFAULT_ISO)
  -d PATH    Path to qcow2 disk image (default: $DEFAULT_DISK)
  -b ORDER   Boot order: 'iso' or 'disk' (default: $DEFAULT_BOOT)
  -e         Enable UEFI/OVMF boot and use legacy BIOS instead (default: UEFI enabled)
  -h         Show this help message
EOF
}

while getopts ":i:d:b:eh" opt; do
  case "$opt" in
    i)
      ISO="$OPTARG"
      ;;
    d)
      DISK="$OPTARG"
      DISK_SPECIFIED=1
      ;;
    b)
      BOOT="$OPTARG"
      ;;
    e)
      EFI=1
      ;;
    h)
      usage
      exit 0
      ;;
    :)
      echo "Error: Option -$OPTARG requires an argument." >&2
      usage >&2
      exit 1
      ;;
    \?)
      echo "Error: Unknown option '-$OPTARG'" >&2
      usage >&2
      exit 1
      ;;
  esac
done
shift $((OPTIND - 1))

# Validate boot order and map to QEMU -boot order flags
case "$BOOT" in
  iso)
    BOOT_ORDER="d"
    ;;
  disk)
    BOOT_ORDER="c"
    ;;
  *)
    echo "Error: Invalid -b value '$BOOT'. Expected 'iso' or 'disk'." >&2
    exit 1
    ;;
esac

# Check qcow2 disk availability
if [[ ! -f "$DISK" ]]; then
  echo "Error: Disk image '$DISK' was not found." >&2
  if [[ "$DISK_SPECIFIED" -eq 0 ]]; then
    echo "No -d option was provided, and the default disk '$DISK' does not exist." >&2
  fi
  echo "Create it first with qemu-img, for example:" >&2
  echo "  qemu-img create -f qcow2 \"$DISK\" $DEFAULT_DISK_SIZE" >&2
  exit 1
fi

# Configure UEFI or legacy BIOS
efi_args=()
if [[ "$EFI" -eq 1 ]]; then
  cp /usr/share/OVMF/OVMF_VARS_4M.fd mint_vars.fd
  efi_args=(
    -drive "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd"
    -drive "if=pflash,format=raw,file=mint_vars.fd"
  )
fi

# Only attach -cdrom if ISO exists (allows booting straight from disk even if ISO is absent)
cdrom_args=()
if [[ -n "$ISO" && -f "$ISO" ]]; then
  cdrom_args=(-cdrom "$ISO")
elif [[ "$BOOT" == "iso" ]]; then
  echo "Error: Boot order is set to 'iso', but ISO '$ISO' was not found." >&2
  exit 1
fi

exec qemu-system-x86_64 \
  -enable-kvm \
  -m 4G \
  -smp 2 \
  "${cdrom_args[@]}" \
  -drive "file=$DISK,format=qcow2" \
  -virtfs "local,path=./preseed,mount_tag=hostshare,security_model=mapped-xattr" \
  "${efi_args[@]}" \
  -boot "${BOOT_ORDER},menu=off"
