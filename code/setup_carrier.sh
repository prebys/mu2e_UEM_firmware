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
[[ -x ./amc502_pll ]] || make amc502_pll
source /disk2/miniconda3/etc/profile.d/conda.sh
conda activate base
exec python3 setup_carrier.py
