# 第6回 解答

## 演習・実行確認

Codespacesで `bash scripts/run_lec06_mcp_quiz_check.sh` を実行し、用語集MCPサーバーの公開ツールと、範囲外引数のエラー伝達を確認した。

### 公開ツール一覧

サーバー `glossary` から、次の3ツールがモデルに公開された。

- `glossary_search_glossary`
- `glossary_get_lecture_summary`
- `glossary_make_quiz`

### 範囲外引数のtrace

「第99回の理解確認クイズを3問作ってください」という質問に対し、モデルは `glossary_make_quiz` を `lecture=99`、`count=3`、`include_answers=false` で呼び出した。ツールは `invalid_lecture` と「lectureは1〜7の整数で指定してください」というメッセージを返した。モデルはその結果を受け取り、第99回は存在せず、利用可能な講義は第1〜7回であると利用者に説明した。

## 宿題

- **取り組んだレベル：実装 ＋ 発展**
- **実装課題：** 用語集から理解確認クイズを返す `make_quiz` を実装し、MCPサーバーから公開した。
- **発展課題：** Codexの公式ドキュメントを調査し、MCPサーバーの設定方法を本演習の `app/mcp_servers.json` と比較した。

### 1. 実装課題：make_quiz

`app/tools.py` に `make_quiz(lecture, count=3, include_answers=False)` を追加し、`app/mcp_server.py` で公開した。用語集の定義を問題文に変換する決定的なクイズ生成ツールであり、ランダム生成やLLMによる問題生成は行わない。用語ID順に並べてから指定数まで返すため、同じ入力に対して同じ問題順になる。

| 引数 | 許容範囲 | 範囲外・不正値の応答 |
|---|---|---|
| `lecture` | 1〜7の整数 | `invalid_lecture` と許容範囲を示す |
| `count` | 1〜10の整数 | `invalid_count` と許容範囲を示す |
| `include_answers` | bool | `invalid_include_answers` と型を示す |

Pythonでは `bool` が `int` のサブクラスであるため、`True` / `False` を整数として受け入れないようにした。また、指定回に用語が存在しない場合は `no_terms` を返し、存在しない用語から問題を作らない。正解・解説・関連用語は `include_answers=True` の場合だけ含める。

MCPサーバーでは、既存の `search_glossary` に加えて `get_lecture_summary` と `make_quiz` を公開した。エージェント側の `app/mcp_servers.json` と `app/mcp_agent.py` は変更せず、起動時のMCPツール一覧取得によって新しいツールを認識できる。

テストでは、クイズ件数、正解キーの有無、範囲外の `lecture=99`・`count=0`、boolを整数として受け入れないこと、用語がない回、MCP経由でエラーがモデルへ返る経路を確認した。また、問題文の改行が文字列として正しく含まれることも確認した。

### 2. 発展課題：CodexのMCP設定を公式資料で調査

**調査日：2026年11月28日**

参照した公式資料：
- Model Context Protocol — https://learn.chatgpt.com/docs/extend/mcp
- Configuration Reference — https://learn.chatgpt.com/docs/config-file/config-reference

CodexはMCPサーバーの設定をTOMLで管理する。ユーザー単位の設定ファイルは `~/.codex/config.toml`、プロジェクト単位の設定ファイルは `.codex/config.toml` である。プロジェクト単位の設定は、信頼済みプロジェクトでのみ読み込まれる。Codex CLI、Codex IDE拡張、ChatGPTデスクトップアプリは、同じCodexホスト上のMCP設定を共有する。

| 比較項目 | 本演習（app/mcp_servers.json） | Codex |
|---|---|---|
| 設定形式 | JSON | TOML |
| 設定場所 | リポジトリ内の `app/mcp_servers.json` | ユーザー単位の `~/.codex/config.toml`、または信頼済みプロジェクトの `.codex/config.toml` |
| STDIO起動 | `command` と `args` | `[mcp_servers.<name>]` の `command`、`args`。必要に応じて `env`、`env_vars`、`cwd` |
| Streamable HTTP | `url` | `url`。必要に応じてOAuth、Bearer token環境変数、HTTP headers等 |
| 登録方法 | JSONファイルを直接編集 | `codex mcp add <name> -- <stdio command>`、またはTOMLを編集 |
| 接続確認 | `uv run python -m app.mcp_agent --list-tools` | `codex mcp list`。TUIでは `/mcp` |
| 設定スコープ | この講座エージェントが読むリポジトリ内設定 | ユーザー単位とプロジェクト単位を選択可能。プロジェクト設定は信頼済みの場合のみ |

本演習の `app/mcp_servers.json` は、`app/mcp_agent.py` が読み込むアプリケーション固有の設定ファイルであり、Codexがそのまま読み込む形式ではない。一方、Codexはホスト側の `config.toml` でサーバーを管理し、STDIOでは起動コマンド、HTTPでは接続URLを指定する。

両者はSTDIOとStreamable HTTPの2方式を扱う点で共通するが、設定ファイルの形式・配置・適用範囲は異なる。Codexではユーザー設定とプロジェクト設定を使い分けられる一方、プロジェクト設定は信頼済みであることが条件となる。また、Codexは認証情報やHTTPヘッダー、作業ディレクトリ、ツールごとの承認動作など、運用上の設定項目を細かく指定できる。

### 3. 検証結果

実行ログで、公開ツール3個と、`lecture=99` のエラーがモデルに伝わることを確認した。

**Codespacesの`lec06`ブランチで`uv run pytest -q`を実行し、26 passed / 0 failed（16.97秒）を確認した。** 続けて`bash scripts/run_lec06_mcp_quiz_check.sh`を2回実行した。どちらもMCPツール3個の公開と`glossary_make_quiz(lecture=99)`のエラー伝達が成功し、スクリプト内のpytestもそれぞれ26 passed / 0 failed（6.52秒、6.02秒）だった。2回のモデル実行では`include_answers=False`と`include_answers=True`の違いがあったが、どちらも`invalid_lecture`を受け取り、利用者に1〜7の範囲を案内した。

### 4. 気づき・疑問

MCPでは、ツールの名前・説明・引数スキーマだけでなく、ツールが返すエラーもモデルに渡る重要なコンテキストになる。範囲外の入力を曖昧な空結果として返すのではなく、エラー種別と許容範囲を構造化して返すことで、モデルが利用者に修正方法を案内できる。また、入力検証をサーバー側に置くことで、特定のクライアントやモデルの振る舞いに依存しない制約を実装できる。

## 再現手順

```bash
uv run python -m app.mcp_agent --list-tools
uv run python -m app.mcp_agent --trace "第99回の理解確認クイズを3問作ってください。"
uv run pytest -q
bash scripts/run_lec06_mcp_quiz_check.sh
```

実行ログは `outputs/lec06_mcp_check_日時/` に保存する。APIキーやログ内の秘密情報はGitに含めない。
