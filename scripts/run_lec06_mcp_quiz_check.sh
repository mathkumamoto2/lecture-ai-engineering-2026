#!/usr/bin/env bash
# 第6回: MCPツールの公開・範囲外入力・テストをまとめて確認する。
set -uo pipefail

if [[ -z "${GEMINI_API_KEY:-}" ]]; then
  echo "GEMINI_API_KEY が未設定です。Codespaces secret を確認してください。" >&2
  exit 1
fi

RUN_DIR="${OUTPUT_DIR:-outputs/lec06_mcp_check_$(date -u +%Y%m%dT%H%M%SZ)}"
mkdir -p "$RUN_DIR"
SUMMARY="$RUN_DIR/summary.tsv"
printf 'step\tstatus\tlog_file\n' > "$SUMMARY"

run_step() {
  local step="$1"
  shift
  local log_file="$RUN_DIR/$step.log"
  local status="ok"
  echo "=== $step ==="
  if "$@" 2>&1 | tee "$log_file"; then
    status="ok"
  else
    status="error"
    echo "$step が失敗しました。ログを確認してください。" >&2
  fi
  printf '%s\t%s\t%s\n' "$step" "$status" "$log_file" >> "$SUMMARY"
}

run_step list-tools uv run python -m app.mcp_agent --list-tools
run_step invalid-quiz-trace uv run python -m app.mcp_agent --trace "第99回の理解確認クイズを3問作ってください。"
run_step pytest uv run pytest -q

echo
echo "確認ログ: $RUN_DIR"
echo "一覧: $SUMMARY"
