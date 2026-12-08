#!/usr/bin/env bash
set -euo pipefail

list=$1
builder=$2
source_repo=$3
build_root=$4
mapfile -t tags < "$list"
tag=${tags[${SLURM_ARRAY_TASK_ID:?}]}
exec bash "$builder" "$source_repo" "$build_root" "$tag"
