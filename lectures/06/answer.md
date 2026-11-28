# 第6回 解答

## 演習

- STEP 1 のツールの名前：Codespacesでの実行確認後に記録
- STEP 2 の [tool call]：Codespacesでの実行確認後に記録
- STEP 3 の [tool call]：Codespacesでの実行確認後に記録
- STEP 4 の [tool call]：Codespacesでの実行確認後に記録
- 気づき・疑問：

## 宿題

- **取り組んだレベル：実装 ＋ 発展**
- **実装課題：** 用語集を基に理解確認クイズを返す `make_quiz` ツールを追加し、MCPサーバーから公開するようにした。
- **発展課題：** Codexの公式ドキュメントを調査し、MCPサーバーの設定方法を本演習の `app/mcp_servers.json` と比較した。

### 1. 実装課題：make_quiz ツール

`app/tools.py` に `make_quiz(lecture, count=3, include_answers=False)` を追加し、`app/mcp_server.py` からMCPツールとして公開した。クイズは用語集の定義を問題文として使用し、正解・解説は `include_answers=True` の場合だけ返す。

入力値は次のように検証する。

| 引数 | 許容範囲 | 範囲外・不正値への応答 |
|---|---|---|
| `lecture` | 1〜7の整数 | `invalid_lecture` と、許容範囲を示すメッセージ |
| `count` | 1〜10の整数 | `invalid_count` と、許容範囲を示すメッセージ |
| `include_answers` | bool | `invalid_include_answers` と型を示すメッセージ |

Pythonでは `bool` が `int` のサブクラスであるため、`True` / `False` を整数として受け入れないよう明示的に除外する。また、指定回に用語集の項目がない場合は `no_terms` を返し、存在しない回の内容を生成しない。

MCPサーバーでは、既存の `search_glossary` に加えて `get_lecture_summary` と `make_quiz` を公開する。エージェント側の設定を変更せず、サーバーが公開するツール一覧から取得できる構成とした。

追加したテスト：
- クイズの問題数と回答キーの有無
- `lecture=99`、`count=0` などの範囲外入力
- 用語集に項目がない回の扱い
- MCP経由で不正引数のエラーメッセージがツール戻り値としてモデル側に渡ること
- MCPツール一覧に `glossary_make_quiz` が含まれること

### 2. 発展課題：CodexのMCP設定を公式資料で調査

**調査日：2026年11月28日**

参照した公式資料：
- Model Context Protocol — https://learn.chatgpt.com/docs/extend/mcp
- Configuration Reference — https://learn.chatgpt.com/docs/config-file/config-reference

CodexではMCPサーバーの設定をTOMLで管理する。既定のユーザー設定ファイルは `~/.codex/config.toml`、プロジェクト単位の設定は `.codex/config.toml` である。プロジェクト単位の設定は、そのプロジェクトを信頼した場合に読み込まれる。Codex CLIでは `codex mcp add` でサーバーを追加し、`codex mcp list` で登録内容を確認できる。

| 比較項目 | 本演習（app/mcp_servers.json） | Codex |
|---|---|---|
| 設定形式 | JSON | TOML |
| 設定場所 | リポジトリ内の `app/mcp_servers.json` | ユーザー単位の `~/.codex/config.toml`、または信頼済みプロジェクトの `.codex/config.toml` |
| STDIO起動 | `command` と `args` | `[mcp_servers.<name>]` の `command` と `args`。必要に応じて `env`、`env_vars`、`cwd` も指定 |
| 外部HTTP接続 | `url` | `url`。Bearer token環境変数、HTTP headers、OAuth等も設定可能 |
| 登録方法 | JSONファイルを直接編集 | `codex mcp add <name> -- <command> <args...>` またはTOMLを編集 |
| 確認方法 | `uv run python -m app.mcp_agent --list-tools` | `codex mcp list`。TUIでは `/mcp` |
| 設定共有範囲 | このリポジトリのエージェント実装に依存 | Codex CLIとIDE拡張で共有。ユーザー単位とプロジェクト単位を選べる |

両者は、STDIOサーバーをコマンドで起動する方式と、Streamable HTTPサーバーへURLで接続する方式を扱う点で共通している。一方、本演習の設定はアプリケーション固有のJSONであり、リポジトリ内に置かれるため、同じコードを使う受講生間で設定を共有しやすい。Codexはユーザー単位の設定を標準とし、プロジェクト単位の設定には信頼済みプロジェクトという条件を設けている。また、認証・環境変数・作業ディレクトリ・ツールの有効／無効や承認方法など、より細かな運用設定を持つ。

この違いから、MCPの接続方式（STDIO / Streamable HTTP）と、各クライアントが採用する設定ファイル・設定スコープは分けて理解する必要がある。サーバー設定に認証情報を直接書かず、環境変数やOAuth等を使うことも重要である。

### 再現可能なMCP検証

ツール一覧、範囲外入力のtrace、pytestをまとめて実行するスクリプト `scripts/run_lec06_mcp_quiz_check.sh` を追加した。ログは `outputs/lec06_mcp_check_日時/` に保存する。

```bash
bash scripts/run_lec06_mcp_quiz_check.sh
```

### 3. 結果・検証状況

コード上では `make_quiz` の入力検証、構造化されたエラー応答、MCPサーバーへの登録を実装した。テストでは、範囲外入力の戻り値がMCPのToolReturnを通じてモデル側へ返る経路をFunctionModelで検証する構成を追加した。

**注意：** この作業環境から受講生のCodespaces内でMCPサーバーを起動したり、Gemini APIを呼び出したりすることはできないため、実際の `--list-tools` と `--trace` の実行ログ、およびpytestの実行結果は未確認である。実行していないログやテスト成功数は記載しない。Codespacesで次を実行して確認する。

```bash
uv run python -m app.mcp_agent --list-tools
uv run python -m app.mcp_agent --trace "第99回の理解確認クイズを3問作ってください。"
uv run pytest -q
```

### 気づき・疑問

MCPでは、モデルが認識するツール名・説明・引数スキーマだけでなく、ツールが返すエラーもモデルにとって重要なコンテキストになる。範囲外の引数を曖昧な空結果として返すのではなく、エラー種別と修正可能な入力範囲を明示することで、モデルが利用者に適切な再入力を促せる。さらに、MCPサーバー側で入力検証を行うことは、クライアントやモデルの実装に依存しない安全策になる。
