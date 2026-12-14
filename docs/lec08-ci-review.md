# 第8回: 品質ゲートの CI と保護の確認

## 目的と現在の範囲

`.github/workflows/gate.yml` は、PR の変更で回帰ケースが不合格になったときに非成功を返します。Stage 0 は API キーなしのテスト、Stage 1 は実際のモデルを使う評価です。**workflow の追加、Actions の実行確認、マージ制限の有効化は別々の作業**です。設定ファイルだけで、回答品質やブランチ保護の実証が済んだとは扱いません。

この文書は実行手順と運用設計です。実際の run URL、判定、PR での失敗と復元の記録は `lectures/08/answer.md` に記載します。

## 配布雛形からの変更

| 変更 | 目的 |
|---|---|
| `lec08-stage0` と `lec08-stage1` の別 job | API を呼ばない検査と生成回答の評価を見分ける |
| `lec08-quality-gate` の集約 job | Stage 1 の省略・失敗を全体合格にしない |
| Secret を Stage 1 の評価 step に限定 | インストールや Stage 0 の job への不要な提供を避ける |
| 同一リポジトリ内の PR だけで Secret を使う | 外部 fork のコードに秘密を渡さない |
| `contents: read`、checkout の認証情報を保存しない | 評価に不要なリポジトリ書き込み権限を持たせない |
| action の commit SHA、uv、lockfile を固定 | 実行環境の意図しない更新を減らす |
| 同じ PR の古い実行をキャンセル、制限時間を指定 | 無駄な API 呼び出しと実行時間を抑える |
| JSON とログを artifact として 7 日間保存 | commit・条件・判定を対応づけて確認する |

`app.gate` は Stage 1 の実行時にも Stage 0 を再確認します。そのため Stage 1 の評価プロセスは、キーを使える信頼済みコードだけを実行する前提です。Secret を環境変数に渡すこと自体で、同一リポジトリの悪意ある変更から保護できるわけではありません。

## 実行の確認

1. 自分の fork の Actions を有効にします。Settings → Secrets and variables → Actions で `GEMINI_API_KEY` を登録します。Codespaces 用の登録とは別です。キーをコード、答案、PR、ログに貼り付けません。[GitHub: Secrets](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets)
2. 正常な `lec08` の実装でゲートを実行し、Stage 0 と Stage 1 の成功を確認します。
3. `lec08` から `lec08-gate-test` を作り、`app/agent.py` の引用を指示する 1 行だけを削除して commit・push します。自分の fork 内で `lec08-gate-test → lec08` の PR を作ります。
4. Stage 0 が成功したか、Stage 1 のどの規則が不合格になったかを記録します。検索結果にページ情報があるかを結果 JSON と trace で確認し、検索段階と回答生成段階を切り分けます。
5. 当該変更を `git revert` で取り消して push し、新しい commit の Stage 1 が成功することを確認します。生成結果にはばらつきがあるため、必ず不合格になると仮定せず、出た結果を記録します。
6. 失敗時・復元時の commit SHA と run URL を答案へ記載し、検証 PR はマージせずに閉じます。artifact が消える前に必要な結果を確認します。

`workflow_dispatch` は手動診断用です。発展課題の PR ページでの確認には、`pull_request` イベントで起動した実行を使います。required check は対象となる最新 commit の結果を確認します。[GitHub: Required checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)

### 結果の解釈

| 状態 | 意味 |
|---|---|
| Stage 0 成功、Stage 1 成功 | この評価セットを、この実行条件で通過した |
| Stage 0 成功、Stage 1 が規則違反で終了コード 1 | JSON の `checks` で検出した品質上の退行を確認する |
| キー不足、認証・レート制限・接続等で終了コード 2 | 環境または API のため未検証。品質退行を検出した証拠にはしない |
| 依存パッケージの導入失敗、タイムアウト、キャンセル | 実行が完了していない。回答品質の合否は未確認 |
| Stage 1 が skipped | 実際のモデルによる品質は未検証。集約 job は通過させない |

通常の API エラーはゲートが分類して記録します。artifact は環境変数や `.cache/mlflow/` を含めず、講座の固定質問に対する結果と標準出力だけを保存します。ログの自動マスクが常に秘密情報を隠す保証はないため、外部へ共有する前に内容を確認します。[GitHub: Secure use](https://docs.github.com/en/actions/reference/security/secure-use)

## ゲート自体を弱められない運用

次は**適用・検証が必要な運用設計**です。この文書を書いただけでは有効になりません。

1. `lec08` と将来の統合先 `main` の ruleset または branch protection に、`lec08-quality-gate` を必須 status check として登録します。可能なら GitHub Actions をチェックの発行元に指定し、最新の base branch に対する検証を必須にします。
2. PR レビューを必須にし、新しい push で古い承認を取り消す設定と Code Owner の承認を要求します。ゲートの変更を担当する人と承認する人を分けます。管理者による bypass の扱いも明示します。
3. `.github/CODEOWNERS` を保護対象ブランチに置き、少なくとも `.github/workflows/`、`app/gate.py`、`data/eval/`、`tests/test_gate*.py`、`.github/CODEOWNERS` 自体の担当を、実在し write 権限を持つ独立したレビュー担当者に割り当てます。評価の実行条件を変える `pyproject.toml` と `uv.lock` も対象にします。
4. ケース削除、判定閾値の緩和、既存の不合格を無視する変更は、アプリ本体の改善とは別の評価器変更として理由と比較結果をレビューします。

CODEOWNERS は base branch のものが参照されます。ファイルの追加だけでは必須承認にならず、branch protection 側の設定が必要です。単独所有リポジトリでは本人を記載しても独立レビューは成立しないため、担当者を確保するまでは「保護を実証済み」と書きません。[GitHub: Code owners](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners)、[GitHub: Protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)

GitHub では skipped の job が成功扱いになり得るため、必須チェックは各 job の結果を `always()` で確認する集約 job にします。必須チェックや reviewer の設定を実際に試し、拒否された操作と原因を記録して初めて保護の確認になります。[GitHub: Required checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)

## このゲートの限界

引用ページの一致は、回答内容をそのページが裏付けることまで保証しません。3 件の回帰ケースは、未登録の質問型や本番データの変化を網羅しません。ゲート通過を一般的な正確性や障害時の可用性の保証とせず、実運用の失敗事例をレビューして評価セットに追加する運用と組み合わせます。
