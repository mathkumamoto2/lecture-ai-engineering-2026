# 第8回: 実測と提出までの手順

提出先は `lectures/08/answer.md` です。課題は基礎・実装・発展のいずれか1つで完了します。ここでは実装課題を中心に、発展のPR検証へ進められる構成を用意しています。コマンドの例や配布ベースラインを自分の測定結果として転記しません。

## 1. 作業ブランチを取り込む

作業中の変更があれば、先にそのブランチで保存してください。`lec08` は公式の `lec08-start` から作成しています。

```bash
git status --short
git fetch origin
git switch lec08
git pull --ff-only origin lec08
uv sync --frozen
bash scripts/run_lec08_checks.sh offline
```

これはStage 0だけです。成功しても実モデルの回答品質を検証したことにはなりません。

## 2. 新しい引用規則を直接確認する

```bash
uv run python -c "from app.gate import check_answer; print(check_answer('第2回・PDF p.52', ['search_materials'], [], 2, {(2, 52)}))"
uv run python -c "from app.gate import check_answer; print(check_answer('第2回・PDF p.99', ['search_materials'], [], 2, {(2, 52)}))"
uv run python -c "from app.gate import check_answer; print(check_answer('第2回・PDF p.52, p.99', ['search_materials'], [], 2, {(2, 52)}))"
```

`cited_pages` の期待値は順に `True`、`False`、`False` です。最後の例では既存4規則が通っても、新規則が未取得の第二ページを検出します。英語版資料の `Lecture 2 · PDF p.52` という表記も扱います。

## 3. 同じ新規則で現行モデルを3回測る

Codespaces用の `GEMINI_API_KEY` が登録され、起動中の環境へ反映されている必要があります。値をターミナル出力やチャットに貼る必要はありません。

```bash
bash scripts/run_lec08_checks.sh live before-change
```

このコマンドはMLflow 3.18.0で記録し、3件×3回を実行します。`REPEAT=1` で回数を減らせますが、基礎課題の比較には3回を使います。API呼び出しには利用枠または利用料が発生し得ます。講師の `data/eval/lec08_baseline.json` は上書きしません。

最後に表示される `outputs/lec08_checks_.../` の `result.json` と `run.log` を確認します。主要項目は次の通りです。

| 項目 | 読み方 |
|---|---|
| `git_commit`, `git_dirty`, `dependency_lock_sha` | 実行したコードと固定依存関係 |
| `fingerprint` | モデル、指示、索引、ツール、評価セット、ゲート本体・規則設定の指紋 |
| `status`, `exit_code`, `stage`, `stage1_completed` | 合否と未検証の区別 |
| `rounds` | 各質問の回答、取得ページ、5規則の判定、使用量、時間 |
| `metrics` | 合格率、引用率、引用ページ一致率、時間の平均・中央値・最大等 |
| `model_versions`, `run_id` | API応答のモデル名とMLflow run ID |

終了コードは、0=指定した段階まで合格、1=テストまたは品質規則で不合格、2=API/環境エラー等により未検証です。`--stage 0` の0と、Stage 1完了の0を区別します。途中でAPIエラーが起きた場合も、それまでの回答は残りますが、`stage1_completed=false` の結果を完走扱いしません。

MLflow画面を見る場合は、リポジトリ直下の別ターミナルで起動します。

```bash
uv run --with mlflow==3.18.0 mlflow server --backend-store-uri sqlite:///.cache/mlflow/mlflow.db --port 5000
```

runの比較で変わった指紋を確認し、トレースで検索結果にページ情報があるか、回答でどの引用が失われたかを確かめます。JSONは判定の記録、トレースは呼び出し順序や検索内容の原因分析に使います。

## 4. 演習の意図的変更と復元

`app/agent.py` の `INSTRUCTIONS` にある、根拠ごとに `第N回・PDF p.N` を付けるという1行だけを削除します。変更を保存し、`git diff app/agent.py` で範囲を確認してから実行します。

```bash
bash scripts/run_lec08_checks.sh live citation-instruction-removed
```

Stage 0の成功、Stage 1の実際の判定、失敗した規則、検索結果のページ情報を記録します。APIキー不足や429を「引用の退行を検出した」と記載しません。指示を消しても引用が残り通過した場合は、その事実と検出の限界を記録し、成功するまで繰り返して選別しません。

削除した1行を元に戻し、`git diff app/agent.py` が空であることを確認して、もう一度実行します。

```bash
bash scripts/run_lec08_checks.sh live restored
```

「元に戻したら必ず合格する」と仮定せず、実結果を記載します。3状態を同じゲートの版で測ることで、規則変更による採点差と指示変更による回答差を混ぜずに比較できます。

## 5. 予備モデルの比較（基礎課題も行う場合）

正常な指示へ復元した後に実行します。

```bash
bash scripts/run_lec08_checks.sh backup backup-model
```

`AIE_MODEL=gemini-3.1-flash-lite` だけを切り替えます。講師ベースラインは参考として残し、直接の比較対象には同じ新規則で測った `before-change` または `restored` を使います。

| 指標 | 現行モデル3回 | 予備モデル3回 |
|---|---|---|
| 合格率 / 引用率 / 引用ページ一致率 | 実測後に記入 | 実測後に記入 |
| 時間の平均 / 中央値 / 最大 | 実測後に記入 | 実測後に記入 |
| requests_per_question / input_tokens / output_tokens | 実測後に記入 | 実測後に記入 |
| model_versions / run_id | 実測後に記入 | 実測後に記入 |

代替候補の事前条件は、3件×3回の全規則通過、検索エラーなし、応答時間・使用量が利用目的の許容範囲内であることです。応答時間の許容値は利用目的を決めてから測定前に設定します。比較後に都合よく基準を変えません。同じ提供者のモデルを切り替えただけで、提供者全体の障害への対策を実証したことにはなりません。

## 6. GitHub Actionsで発展課題を確認する

[CIの説明](lec08-ci-review.md)に沿って、Actions専用の `GEMINI_API_KEY` を登録します。Codespaces用Secretとは別です。

`lec08-gate-test` という検証ブランチで引用指示の1行だけを削除し、`lec08-gate-test → lec08` のPRで失敗理由を確認します。その削除コミットを `git revert` して復元後の実行を確認します。実測後に検証PRをマージせず閉じます。

失敗runと復元runのURL・commit・各段階の判定を `answer.md` に記載します。workflowの存在、PRの赤/緑、required checkによるマージ制限は別々に確認します。

## 7. 最終提出前の整理

- 実測した結果だけを `lectures/08/answer.md` へ追記します。AIが実行した検証と、本人が画面・ログを確認した範囲を分けます。
- `latency_sec` は成功した1試行の時間です。リトライ待ち時間を含む利用者の体感時間や、失敗した試行の使用量を完全には表しません。`cost_usd` も生成APIの推定値で、埋め込み等は含みません。
- 引用ページの取得確認は、回答と出典の意味上の支持関係や、対象外の質問に対する正しさを保証しません。
- 生ログ・MLflow記録はGitの対象外です。提出する要約・画像に秘密情報がないか確認します。配布PDFはリポジトリへ追加しません。
- MLflowサーバーを停止し、作業終了時にはCodespacesも停止します。

根拠: [公式の第8回課題](../lectures/08/problem.md)、配布宿題資料p.3–7、配布講義資料p.20–30・37–44。
