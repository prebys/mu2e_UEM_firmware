#!/bin/bash
set -e
if (( $# )); then
    echo "Usage: $0" >&2
    exit 2
fi
cd "$(dirname "$(readlink -f "$0")")"
[[ -x ./amc502_pll ]] || make amc502_pll
source /disk2/miniconda3/etc/profile.d/conda.sh
conda activate base
exec python3 setup_carrier.py
