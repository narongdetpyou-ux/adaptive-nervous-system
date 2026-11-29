#!/usr/bin/env bash
set -euo pipefail
umask 022

if [[ $# -lt 3 || $# -gt 4 ]]; then
    echo "Usage: $0 PREPARED_DIR NEW_EVIDENCE_DIR DB_PREFIX [--reuse-imports]" >&2
    exit 2
fi
code="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
prepared="$(cd -- "$1" && pwd)"
mkdir -- "$2"
results="$(cd -- "$2" && pwd)"
prefix="$3"
cd -- "$prepared"

./prepare.sh
docker compose up -d --wait --wait-timeout 90 --no-build --pull never
db=(docker compose exec -T db)
run="$("${db[@]}" mktemp -d /var/lib/postgresql/gate1.XXXXXXXX)"
printf '%s\n' "$run" > "$results/container-path.txt"
"${db[@]}" mkdir "$run/code"
tar -C "$code" -cf - check_september.py fetch_inputs.py fingerprint.py gate1.py inputs.py merge_in_order.py publish.py |
    "${db[@]}" tar -C "$run/code" -xf -

archive="$run/ANS_OSM_Thailand_September_Evidence.zip"
"${db[@]}" sh -c 'umask 077; cat > "$1"' sh "$archive" \
    < data/september/ANS_OSM_Thailand_September_Evidence.zip

status=0
"${db[@]}" python "$run/code/gate1.py" /work/data/september "$run/evidence" \
    --archive "$archive" --prefix "$prefix" "${@:4}" 2>&1 | tee "$results/run.log" || status=$?
if "${db[@]}" test -d "$run/evidence"; then
    "${db[@]}" tar -C "$run/evidence" --exclude='*.tsv.gz' -cf - . | tar -C "$results" -xf -
fi
exit "$status"
