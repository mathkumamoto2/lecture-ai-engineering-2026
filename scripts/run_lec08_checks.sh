#!/usr/bin/env bash
# Keep the exit code: a recorded failed evaluation must still fail in CI.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

MODE="${1:-offline}"
RUN_NAME="${2:-lec08-${MODE}}"
REPEAT="${REPEAT:-3}"
if [[ $# -gt 2 || ! "$REPEAT" =~ ^[1-9][0-9]*$ ]]; then
  printf '%s\n' 'Usage: bash scripts/run_lec08_checks.sh [offline|live|backup] [run-name]' >&2
  exit 2
fi

COMMAND=(uv run --frozen)
case "$MODE" in
  offline)
    COMMAND+=(python -m app.gate --stage 0 --no-record)
    ;;
  live|backup)
    if [[ -z "${GEMINI_API_KEY:-}" ]]; then
      printf '%s\n' 'GEMINI_API_KEY が未設定です。実APIによる品質検証は未実施です。' >&2
      printf '%s\n' 'Codespaces secret を設定して再起動後に実行してください。キーの値を共有しないでください。' >&2
      exit 2
    fi
    if [[ "$MODE" == backup ]]; then
      export AIE_MODEL=gemini-3.1-flash-lite
    fi
    COMMAND+=(--with mlflow==3.18.0 python -m app.gate --repeat "$REPEAT")
    ;;
  *)
    printf 'Unknown mode: %s\n' "$MODE" >&2
    exit 2
    ;;
esac

mkdir -p "$ROOT/outputs"
EVIDENCE_DIR="$(mktemp -d "$ROOT/outputs/lec08_checks_$(date -u +%Y%m%dT%H%M%SZ)_XXXXXX")"
COMMAND+=(--name "$RUN_NAME" --output "$EVIDENCE_DIR/result.json")
set +e
"${COMMAND[@]}" 2>&1 | tee "$EVIDENCE_DIR/run.log"
PIPELINE_RESULT=("${PIPESTATUS[@]}")
RESULT=${PIPELINE_RESULT[0]}
set -e
if [[ ${PIPELINE_RESULT[1]} -ne 0 ]]; then
  printf '%s\n' 'ログ保存に失敗したため、検証完了として扱いません。' >&2
  RESULT=2
fi
printf '\n確認ログ: %s\n終了コード: %s\n' "${EVIDENCE_DIR#"$ROOT/"}" "$RESULT"
exit "$RESULT"
