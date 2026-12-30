#!/usr/bin/env bash
set -euo pipefail

PACKAGES=(
    python3
    python3-pyqt6
    sigrok-cli
    sigrok-firmware-fx2lafw
)

if ! command -v apt-get >/dev/null 2>&1; then
    echo "Error: This setup script currently supports Debian/Ubuntu systems (apt-get not found)." >&2
    echo "Please install the equivalent packages manually: ${PACKAGES[*]}" >&2
    exit 1
fi

if [[ "${EUID}" -ne 0 ]] && ! command -v sudo >/dev/null 2>&1; then
    echo "Error: Please run this script as root or install sudo." >&2
    exit 1
fi

run_root() {
    if [[ "${EUID}" -eq 0 ]]; then
        "$@"
    else
        sudo "$@"
    fi
}

echo "==> Updating package index..."
run_root apt-get update

echo "==> Installing required packages: ${PACKAGES[*]}..."
run_root apt-get install -y "${PACKAGES[@]}"

if command -v udevadm >/dev/null 2>&1; then
    echo "==> Reloading udev rules..."
    if ! run_root udevadm control --reload-rules || ! run_root udevadm trigger; then
        echo "Warning: Could not reload udev rules (udevd may not be running)." >&2
    fi
fi

echo "==> Verifying installation..."
python3 --version
sigrok-cli --version

echo
echo "Setup complete!"
echo "If your logic analyzer is already plugged in, unplug and replug it so the new udev rules apply."
echo
echo "Next steps:"
echo "  1. Verify device detection: sigrok-cli --driver fx2lafw --scan"
echo "  2. Run the CLI decoder:     python3 hid_decode.py"
echo "  3. Run the GUI monitor:     python3 hid_gui.py"
