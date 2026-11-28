#!/usr/bin/env bash
# 第5回: 基本RAG・基本Graph・重み付きGraphを同じ質問で比較し、traceを保存する。
# 既定はGraphとWeighted Graphの各条件1回。基本RAGだけ実行する場合は MODES=rag。
# REPEATS=3 などで反復数を変更できる。
set -uo pipefail

if [[ -z "${GEMINI_API_KEY:-}" ]]; then
  echo "GEMINI_API_KEY が未設定です。Codespaces secret を確認してください。" >&2
  exit 1
fi

REPEATS="${REPEATS:-1}"
PAUSE_SECONDS="${PAUSE_SECONDS:-10}"
read -r -a modes <<< "${MODES:-graph weighted-graph}"
if (( ${#modes[@]} == 0 )); then
  echo "MODES に少なくとも1つ指定してください。" >&2
  exit 2
fi
for mode in "${modes[@]}"; do
  case "$mode" in
    rag|graph|weighted-graph) ;;
    *) echo "不明なモード: $mode (rag / graph / weighted-graph)" >&2; exit 2 ;;
  esac
done
RUN_DIR="${OUTPUT_DIR:-outputs/lec05_weighted_graph_$(date -u +%Y%m%dT%H%M%SZ)}"
mkdir -p "$RUN_DIR"
SUMMARY="$RUN_DIR/summary.tsv"
printf 'question_id\tmode\trepetition\tstatus\tlog_file\n' > "$SUMMARY"

run_case() {
  local question_id="$1"
  local mode="$2"
  local repetition="$3"
  local question="$4"
  local log_file="$RUN_DIR/${question_id}_${mode}_r${repetition}.log"
  local status="ok"

  echo "=== $question_id | $mode | repetition=$repetition ==="
  local -a command=(uv run python -m app.agent --trace "$question")
  if [[ "$mode" != "rag" ]]; then
    command=(uv run python -m app.agent "--$mode" --trace "$question")
  fi
  if "${command[@]}" 2>&1 | tee "$log_file"; then
    status="ok"
  else
    status="error"
    echo "この条件は失敗しました。ログを残して次の条件へ進みます。" >&2
  fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$question_id" "$mode" "$repetition" "$status" "$log_file" >> "$SUMMARY"
}

questions=(
  "第2回の説明では、LoRAは何を固定し何を学習しますか？ QLoRAは何を加えますか？"
  "第3回のコンパクションとセッションをまたぐメモリはどう違いますか。日々のメモはすべて長期メモリになりますか？"
  "このRAGシステムの実測平均応答時間と正答率を教えてください。"
)
question_ids=("single_page" "cross_page" "unanswerable")
for i in "${!questions[@]}"; do
  for mode in "${modes[@]}"; do
    for repetition in $(seq 1 "$REPEATS"); do
      run_case "${question_ids[$i]}" "$mode" "$repetition" "${questions[$i]}"
      sleep "$PAUSE_SECONDS"
    done
  done
done

echo
echo "比較ログ: $RUN_DIR"
echo "集計一覧: $SUMMARY"
echo "各ログの [time]・[usage]・[cost]・[tool call]・引用ページを answer.md に転記してください。"
