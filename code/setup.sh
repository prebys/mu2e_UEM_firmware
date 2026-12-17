#!/bin/bash
set -e
if (( $# )); then
    echo "Usage: $0" >&2
    exit 2
fi
cd "$(dirname "$(readlink -f "$0")")"
sudo ip link set eth1 mtu 9000
sudo firewall-cmd --permanent --add-port=48879/udp
ping 192.168.40.245 -c 1 -W 2
exec ./setup_fmc228.sh
