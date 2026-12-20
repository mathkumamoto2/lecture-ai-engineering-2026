#!/usr/bin/env bash
# 指定しない限り Gemini API を呼ばない。配布資料と生ログはローカルに留める。
set +x
set -euo pipefail
umask 077

mode="${2:---check}"
if [[ $# -lt 1 || $# -gt 2 || ( "$mode" != --check && "$mode" != --live ) ]]; then
  echo '使い方: bash scripts/run_lec09_official.sh /path/to/aie-index-gemini.zip [--check|--live]' >&2
  exit 2
fi
if [[ ! -f "$1" || ! -r "$1" ]]; then
  echo 'Gemini 版の配布 ZIP または SQLite ファイルを指定してください。' >&2
  exit 2
fi
if [[ "$mode" == --live && -z "${GEMINI_API_KEY:-}" ]]; then
  echo '環境変数 GEMINI_API_KEY が未設定です。Codespaces のシークレットを確認してください。' >&2
  exit 2
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
revision=a5110e8cfdb5e0fc04c322de3aa5b1127e3dbe7a
if [[ -n "${QURI_DIR:-}" ]]; then
  quri="$QURI_DIR"
else
  # 他の作業ツリーの HEAD や仮想環境に触れない。
  quri="$(mktemp -d)"
  trap 'rm -rf -- "$quri"' EXIT
  (
    unset GEMINI_API_KEY OPENAI_API_KEY
    git init --quiet "$quri"
    git -C "$quri" fetch --quiet --depth=1 https://github.com/matsuolab/open-quri.git "$revision"
    git -C "$quri" switch --quiet --detach "$revision"
    cd "$quri"
    uv sync --frozen --package quri-demo-api
  )
fi
if [[ ! -x "$quri/.venv/bin/python" ]]; then
  echo 'QURI_DIR 内に準備済みの .venv が必要です。自動で用意する場合は QURI_DIR の指定を外してください。' >&2
  exit 2
fi

"$quri/.venv/bin/python" "$root/lectures/09/run.py" "$quri" --index "$1" "$mode"
if [[ "$mode" == --live ]]; then
  echo '採点用データは outputs/lec09/official/review.jsonl に保存しました。生ログ・回答は公開しないでください。'
fi
