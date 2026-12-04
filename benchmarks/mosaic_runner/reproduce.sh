#!/usr/bin/env bash
set -euo pipefail

if [[ $# -gt 1 ]]; then
    echo "Usage: bash benchmarks/mosaic_runner/reproduce.sh [output-parent]" >&2
    exit 2
fi
if [[ $(uname -s)-$(uname -m) != Linux-x86_64 ]]; then
    echo "Mosaic reproduction requires native x86-64 Linux and Docker." >&2
    exit 2
fi

repo=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
commit=$(git -C "$repo" rev-parse HEAD)
baseline=22676ec9848b4b28cb84edd73b61e5eef630bd55
output_parent=${1:-"$repo/local_runs/mosaic-reproduction"}

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
mkdir -p "$scratch/source" "$scratch/baseline" "$output_parent"
output=$(mktemp -d "$(realpath -- "$output_parent")/mosaic-XXXXXXXX")
printf 'Mosaic reproduction output: %s\n' "$output"

git -C "$repo" archive "$commit" | tar -x -C "$scratch/source"
git -C "$repo" archive "$baseline" | tar -x -C "$scratch/baseline"
docker build --platform linux/amd64 --iidfile "$scratch/image-id" "$scratch/source/benchmarks/mosaic_runner"
image=$(<"$scratch/image-id")

docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
    --mount "type=bind,src=$scratch/source,dst=/source,readonly" \
    --mount "type=bind,src=$scratch/baseline,dst=/baseline,readonly" \
    --mount "type=bind,src=$output,dst=/output" \
    --env ANS_SOURCE=/baseline \
    --env ANS_REPRODUCTION_COMMIT="$commit" \
    --env ANS_BASELINE_COMMIT="$baseline" \
    --env ANS_REPRODUCTION_IMAGE="$image" \
    "$image" python /source/benchmarks/mosaic_runner/reproduce.py /output
