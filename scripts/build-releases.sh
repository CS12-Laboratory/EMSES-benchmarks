#!/usr/bin/env bash
set -euo pipefail

if (( $# < 3 )); then
    echo "Usage: sbatch [options] scripts/build-releases.sh SOURCE_REPO BUILD_DIR vX.Y.Z [...]" >&2
    exit 2
fi

source_repo=$(realpath "$1")
mkdir -p "$2"
build_root=$(realpath "$2")
shift 2

module unload PrgEnvNvidia
command -v fpm >/dev/null
export BUILD_ENV=camphor OPENMP=0
unset benchmark NOIPO OPTREPORT
export IPO_JOBS=${SLURM_CPUS_PER_TASK:-1}

# Older tags carry compiler setup for retired KUDPC systems. Apply build-script
# changes inside this release's clone and keep the patch beside the build log.
build_source() {
    local release_dir=$1
    if [[ -f env/camphor.env ]]; then
        sed -i 's/\r$//' env/camphor.env || return
        if grep -qE '^  camphor\*\) source env/camphor\.env' build.sh; then
            sed -i 's/^  camphor\*) source env\/camphor\.env/  camphor*|xa*) source env\/camphor.env/' build.sh || return
        fi
        git diff -- build.sh env/camphor.env > "$release_dir/host-routing.patch" &&
        srun make build
        return
    fi

    module load PrgEnvIntel/2023 intel/2023.2 intelmpi/2023.2 || return
    module load hdf5/1.12.2_intel-2023.2-impi fftw/3.3.10_intel-2022.3-impi || return
    module list
    if [[ -f .gitmodules ]]; then
        git submodule update --init --recursive || return
    fi

    local build_script
    if [[ -f build.sh ]]; then
        build_script=build.sh
    elif [[ -f build_in_systemD_kyoto.sh ]]; then
        build_script=build_in_systemD_kyoto.sh
    else
        build_script=build_in_systemBC_camphor.sh
    fi
    sed -i \
        -e 's/\$hostname == camphor\*/$hostname == camphor* || $hostname == xa*/' \
        -e 's@intel/2022.3 intelmpi/2022.3@intel/2023.2 intelmpi/2023.2@g' \
        -e 's@hdf5/1.12.2_intel-2022.3-impi@hdf5/1.12.2_intel-2023.2-impi@g' \
        -e 's@/opt/system/app/intel/2023.1/mpi/2021.9.0/bin/mpiicc@mpiicc@g' \
        -e 's@ -I/opt/app/hdf5-parallel/[^"]*@@g' \
        -e '/^fpm build /d' "$build_script" || return
    git diff -- "$build_script" > "$release_dir/host-routing.patch" || return
    if [[ "$build_script" == build.sh ]]; then
        srun make build
    else
        srun bash "$build_script"
    fi
}

failed=0
for tag in "$@"; do
    if [[ ! "$tag" =~ ^v\.?[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo "Invalid EMSES release tag: $tag" >&2
        exit 2
    fi
    ref="refs/tags/$tag"
    if ! commit=$(git -C "$source_repo" rev-parse --verify "${ref}^{commit}"); then
        echo "$tag: tag not found in $source_repo" >&2
        failed=1
        continue
    fi
    release_dir="$build_root/$tag"
    if ! mkdir "$release_dir"; then
        echo "$tag: use a fresh build directory to retry" >&2
        failed=1
        continue
    fi
    log="$release_dir/build.log"
    printf '%s\n' "$commit" > "$release_dir/commit.txt"

    patch="${EMSES_BUILD_PATCH_DIR:-}/$tag.patch"
    echo "Building $tag ($commit), log: $log"
    if (
        git clone --quiet --no-checkout "$source_repo" "$release_dir/source" &&
        cd "$release_dir/source" &&
        git checkout --quiet --detach "$commit" &&
        if [[ -n "${EMSES_BUILD_PATCH_DIR:-}" && -f "$patch" ]]; then
            cp "$patch" "$release_dir/build-compatibility.patch" &&
            git apply "$patch"
        fi &&
        build_source "$release_dir" &&
        install -m 755 bin/mpiemses3D "$release_dir/.mpiemses3D" &&
        mv "$release_dir/.mpiemses3D" "$release_dir/mpiemses3D"
    ) > "$log" 2>&1; then
        for dependency in "$release_dir"/source/build/dependencies/*; do
            if [[ -e "$dependency/.git" ]]; then
                printf '%s\t%s\n' "${dependency##*/}" "$(git -C "$dependency" rev-parse HEAD)"
            fi
        done > "$release_dir/dependencies.tsv"
        echo "Built $tag"
    else
        echo "$tag: build failed (see $log)" >&2
        failed=1
    fi
done
exit "$failed"
