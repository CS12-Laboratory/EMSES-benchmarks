#!/usr/bin/env bash
set -euo pipefail

module unload PrgEnvNvidia
module load PrgEnvIntel/2023
module load intel/2023.2 intelmpi/2023.2
module load hdf5/1.12.2_intel-2023.2-impi fftw/3.3.10_intel-2022.3-impi
module list

export OMP_NUM_THREADS=1 OMP_DYNAMIC=FALSE EMSES_DEBUG=no
exec python3.11 "$1/benchmark.py" run "$@"
