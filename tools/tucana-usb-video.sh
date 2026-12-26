#!/bin/sh
# Launch the Tucana USB video receiver on an already-configured USB network link.
# Usage: tools/tucana-usb-video.sh INTERFACE [--headless]
set -eu
if [ $# -lt 1 ]; then
    echo "Usage: $(basename "$0") INTERFACE [--headless]" >&2
    echo "Find the USB network interface with: ip -br addr" >&2
    exit 2
fi
iface=$1
shift
if ! ip link show "$iface" >/dev/null 2>&1; then
    echo "No such network interface: $iface" >&2
    exit 2
fi
host_ip=$(ip -4 -o addr show dev "$iface" | awk 'NR == 1 { split($4, a, "/"); print a[1] }')
if [ -z "$host_ip" ]; then
    echo "Interface $iface has no IPv4 address; enable USB tethering first." >&2
    exit 2
fi
echo "$iface: listening on $host_ip:5150 (USB tethering address preserved)" >&2
cd "$(dirname "$0")/.."
exec python3 tools/tucana_usb_video.py --bind "$host_ip" "$@"
