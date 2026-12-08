#!/usr/bin/env bash
set -euo pipefail
root=$1
export MPLBACKEND=Agg
srun python3.11 "$root/driver/release-history.py" "$root" --plot
