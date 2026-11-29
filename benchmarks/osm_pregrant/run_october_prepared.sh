#!/usr/bin/env bash
set -euo pipefail
umask 022

if [[ $# -lt 4 || $# -gt 5 ]]; then
    echo "Usage: $0 PREPARED_DIR EVIDENCE_DIR OCTOBER_START_DB DB_PREFIX [INFRASTRUCTURE_FAILURE_REASON]" >&2
    exit 2
fi
code="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
prepared="$(cd -- "$1" && pwd)"
results="$(realpath -- "$2")"
base="$3"
prefix="$4"
freeze="$code/timing/freeze.json"
resume=()
cd -- "$prepared"

./prepare.sh
docker compose up -d --wait --wait-timeout 90 --no-build --pull never
expected="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["prepared_image_id"])' "$freeze")"
actual="$(docker inspect --format '{{.Image}}' "$(docker compose ps -q db)")"
[[ "$actual" == "$expected" ]]
db=(docker compose exec -T db)
if [[ $# == 5 ]]; then
    run="$(cat "$results/container-path.txt")"
    resume=(--resume-after-infrastructure "$5")
else
    mkdir -- "$results"
    run="$("${db[@]}" mktemp -d /var/lib/postgresql/gate2-oct.XXXXXXXX)"
    printf '%s\n' "$run" > "$results/container-path.txt"
    "${db[@]}" mkdir "$run/code"
    tar -C "$code" -cf - experiment.py verify_timing.py policy.py inputs.py fetch_inputs.py \
        publish.py merge_in_order.py fingerprint.py gate1.py stage_october.py timing/freeze.json |
        "${db[@]}" tar -C "$run/code" -xf -
fi

status=0
"${db[@]}" python "$run/code/experiment.py" october /work/data/october "$run/evidence" \
    --base "$base" --prefix "$prefix" --freeze "$run/code/timing/freeze.json" "${resume[@]}" \
    2>&1 | tee -a "$results/run.log" || status=$?
if [[ "$status" == 0 ]]; then
    "${db[@]}" python "$run/code/verify_timing.py" score "$run/evidence" /work/data/october \
        --freeze "$run/code/timing/freeze.json" --write "$run/evidence/score.json" || status=$?
fi
if "${db[@]}" test -d "$run/evidence"; then
    "${db[@]}" tar -C "$run/evidence" --exclude='*.tsv.gz' -cf - . | tar -C "$results" -xf -
fi
exit "$status"
