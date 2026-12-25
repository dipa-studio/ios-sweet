#!/bin/sh
# Configure the Linux side of the Tucana USB-ECM link and launch the viewer.
# Usage: tools/tucana-usb-video.sh INTERFACE [--headless]
set -eu
if [ $# -lt 1 ]; then
    echo "Usage: $(basename "$0") INTERFACE [--headless]" >&2
    echo "Find the USB network interface with: ip -br link" >&2
    exit 2
fi
iface=$1
shift
if ! ip link show "$iface" >/dev/null 2>&1; then
    echo "No such network interface: $iface" >&2
    exit 2
fi
nmcli dev set "$iface" managed no 2>/dev/null || true
sudo ip addr replace 192.168.7.1/24 dev "$iface"
sudo ip link set "$iface" up
echo "$iface configured: host 192.168.7.1; expected device 192.168.7.2; UDP video port 5150" >&2
cd "$(dirname "$0")/.."
exec python3 tools/tucana_usb_video.py --bind 192.168.7.1 "$@"
