#!/bin/sh
# Start a compatible server separately. Never download models or change settings here.
set -eu
cd "$(dirname "$0")/.."
backend=${1:?usage: run_local.sh lmstudio_or_ollama model_id [seed] [port]}
model=${2:?exact served model id required}
seed=${3:-1225}
case "$backend" in
  lmstudio) port=${4:-1234} ;;
  ollama) port=${4:-11434} ;;
  *) echo "Choose lmstudio or ollama" >&2; exit 2 ;;
esac
out=$(mktemp -d "./run-$backend-XXXXXX")
echo "Saving $out"
status=0
python3 -B fence_study.py run --backend "$backend" --port "$port" --model "$model" \
  --seed "$seed" --pairs 20 --notes "${STUDY_NOTES:-unspecified}" >"$out/raw.json" || status=$?
python3 -B audit_runs.py "$out/raw.json" >"$out/audit.json"
cat "$out/audit.json"
exit "$status"
