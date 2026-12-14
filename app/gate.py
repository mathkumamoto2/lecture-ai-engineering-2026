"""第8回: 品質ゲート。変更のたびに測り、悪くなったら止め、結果を run として記録する。

使い方:
    uv run --with mlflow==3.18.0 python -m app.gate                       # 段階0 → 段階1。結果を MLflow に記録する
    uv run --with mlflow==3.18.0 python -m app.gate --name 出典の指示なし   # run に名前を付ける
    uv run --with mlflow==3.18.0 python -m app.gate --repeat 3            # 同じ条件で3回測り、平均とばらつきを見る
    uv run python -m app.gate --stage 0                                   # 段階0だけ（APIキー不要。CI 向け）

記録を画面で見る:
    uv run --with mlflow==3.18.0 mlflow server --backend-store-uri sqlite:///.cache/mlflow/mlflow.db --port 5000

段階0: 回答を作らない検査。既存のテストを実行し、ベースラインから変わったものを表示する。LLM は呼ばない
段階1: 退行ケース（data/eval/lec08_regression.jsonl）で回答を作り、ルールで判定する。1件でも不合格なら止める
LLM による採点は使わない。安い検査から順に走らせる、という考え方に合わせている。
"""

import argparse
import hashlib
import json
import math
import os
import re
import statistics
import subprocess
import sys
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GATE_CONFIG = ROOT / "data" / "eval" / "lec08_gate.json"
BASELINE = ROOT / "data" / "eval" / "lec08_baseline.json"
MLFLOW_DIR = ROOT / ".cache" / "mlflow"
EXPERIMENT = "lec08-gate"

# 回答の中の出典「第N回・PDF p.N」。N（回）を取り出す
CITATION = re.compile(r"第\s*(\d+)\s*回\s*[・･、,]?\s*PDF\s*p\.?\s*\d+")
# 英語版の宿題資料にある表記も受け付ける。CITATION の既存の1キャプチャは保つ。
ENGLISH_CITATION = re.compile(r"\bLecture\s+(\d+)\s*[·・･、,]?\s*PDF\s*p\.?\s*\d+", re.IGNORECASE)
CITATION_HEADER = re.compile(
    r"(?:第\s*\d+\s*回|\bLecture\s+\d+)\s*[·・･、,]?\s*PDF\s*p\.?", re.IGNORECASE,
)
NEXT_PAGE = re.compile(r"\s*[,、，]\s*(?:(?:PDF\s*)?p\.?\s*)?(\d+)", re.IGNORECASE)
PAGE_RANGE = re.compile(r"\s*[-–—~〜～]\s*(?:p\.?\s*)?(\d+)", re.IGNORECASE)
# 未対応・不正な継続表記を見つけたら、先頭ページだけで合格させない。
UNPARSED_PAGE = re.compile(
    r"\s*(?:[-–—~〜～]|[,、，]\s*(?:PDF\s*)?p\b|[/;；・&]\s*(?:(?:PDF\s*)?p\b|\d)|p\.?\s*\d|\.\d"
    r"|(?:[,、，]\s*)?(?:and|と|及び|および)\s*(?:p\.?\s*)?\d)",
    re.IGNORECASE,
)
MAX_CITATION_RANGE = 1000  # 不正な巨大範囲を展開してメモリを消費しないための上限
CHECK_NAMES = {
    "citation": "出典", "searched": "検索", "no_search_error": "検索エラーなし",
    "expected_lecture": "根拠の回", "cited_pages": "引用ページ",
}

# 答えを決めるもの（モデル・指示・参照データ・行動・物差し）と、run に記録する項目の対応
CATEGORIES = {
    "モデル": ["model"],
    "指示": ["instructions_sha"],
    "参照データ": ["index_sha", "embedding_model", "rag_top_k"],
    "行動（ツール）": ["tools_sha"],
    "物差し（評価セット）": ["eval_set", "eval_set_sha"],
    "物差し（判定コード）": ["gate_rules_sha"],
    "物差し（規則設定）": ["gate_config_sha"],
}


def sha(data: bytes | str) -> str:
    """中身の指紋（ハッシュ）の先頭12文字。中身が1文字でも変われば別の値になる。"""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:12]


def load_gate_config() -> dict:
    return json.loads(GATE_CONFIG.read_text(encoding="utf-8"))


def load_cases(config: dict) -> list[dict]:
    path = ROOT / config["eval_set"]
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_baseline() -> dict | None:
    return json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else None


# ---------------------------------------------------------------- 記録（MLflow）
def start_recording():
    """MLflow があれば記録の準備をして返す。なければ None（記録せずに続ける）。"""
    try:
        import mlflow
    except ImportError:
        print("[run] MLflow が見つからないので、記録しません。"
              "記録するには `uv run --with mlflow==3.18.0 python -m app.gate` で実行してください")
        return None
    # app.agent を import する前に呼ぶ。後から呼ぶと、モデルとツールの呼び出しがトレースに残らない
    mlflow.pydantic_ai.autolog()
    MLFLOW_DIR.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(f"sqlite:///{MLFLOW_DIR / 'mlflow.db'}")
    if mlflow.get_experiment_by_name(EXPERIMENT) is None:
        # トレースの本体も .cache/mlflow/ に置く（指定しないと、実行した場所に mlruns/ ができる）
        mlflow.create_experiment(EXPERIMENT, artifact_location=(MLFLOW_DIR / "artifacts").as_uri())
    mlflow.set_experiment(EXPERIMENT)
    return mlflow


# ---------------------------------------------------------------- 版と指紋
def git_info() -> tuple[str, bool]:
    """今のコミットと、コミットしていない変更があるか。"""
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                                capture_output=True, text=True, check=True).stdout.strip()
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT,
                                capture_output=True, text=True, check=True).stdout.strip()
        return commit, bool(status)
    except (OSError, subprocess.CalledProcessError):
        return "不明", False


def fingerprint(agent_module, config: dict) -> dict:
    """答えを決めるものの版と指紋を集める。LLM は呼ばない。"""
    from pydantic_ai.models.test import TestModel

    from app import config as app_config

    # モデルに見えるツール（名前・説明文・引数）を、LLM を呼ばない TestModel で読み出す
    probe = TestModel(call_tools=[])
    agent_module.agent.run_sync("ツール一覧", model=probe)
    tools = [{"name": t.name, "description": t.description, "parameters": t.parameters_json_schema}
             for t in probe.last_model_request_parameters.function_tools]
    index = app_config.RAG_DB
    return {
        "model": app_config.MODEL,
        "instructions_sha": sha(agent_module.INSTRUCTIONS),
        "tools_sha": sha(json.dumps(tools, ensure_ascii=False, sort_keys=True)),
        "index_sha": sha(index.read_bytes()) if index.exists() else "なし",
        "embedding_model": f"{app_config.EMBEDDING_MODEL} ({app_config.EMBEDDING_DIMENSIONS}次元)",
        "rag_top_k": app_config.RAG_TOP_K,
        "eval_set": f"{config['eval_set']} {config['eval_set_version']}",
        "eval_set_sha": sha((ROOT / config["eval_set"]).read_bytes()),
        # 判定規則の追加前後を同じ物差しと誤認しない。補助処理を含むファイル全体の指紋。
        "gate_rules_sha": sha(Path(__file__).read_bytes()),
        "gate_config_sha": sha(json.dumps(config, ensure_ascii=False, sort_keys=True)),
        "rules_version": config.get("rules_version", "v1"),
        "judge": "ルール判定（LLM 採点なし）",
    }


def changed_categories(current: dict, base: dict) -> list[str]:
    return [label for label, keys in CATEGORIES.items() if any(current.get(k) != base.get(k) for k in keys)]


# ---------------------------------------------------------------- 段階0
def stage0(current: dict, baseline: dict | None) -> bool:
    print("[段階0] テストを実行します（LLM を呼びません）")
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                          cwd=ROOT, capture_output=True, text=True,
                          env={key: value for key, value in os.environ.items()
                               if key not in {"GEMINI_API_KEY", "GOOGLE_API_KEY"}})
    lines = proc.stdout.strip().splitlines()
    print(f"  {lines[-1] if lines else proc.stderr.strip()[-200:]}")
    if baseline:
        changed = changed_categories(current, baseline["fingerprint"])
        if changed:
            print(f"  ベースラインから変わったもの: {'、'.join(changed)}（答えが変わりうるので、段階1で測る必要があります）")
        else:
            print("  ベースラインから変わったもの: なし（答えを決めるものは同じです。CI なら段階1を省けます）")
    else:
        print("  ベースライン（data/eval/lec08_baseline.json）はまだありません")
    if proc.returncode != 0:
        print(proc.stdout[-3000:])
        return False
    return True


# ---------------------------------------------------------------- 段階1
def extract_cited_pages(answer: str) -> set[tuple[int, int]] | None:
    """引用を (回, ページ) にする。不正なページ継続は None、引用なしは空集合。

    対応例: 第2回・PDF p.51, p.52 / Lecture 2 · PDF p.51–53。
    同じ引用のページ列は半角カンマ・読点・全角カンマで区切る。範囲は両端を含めて検査する。
    自然言語による省略や任意の引用形式を理解するパーサーではない。
    """
    matches = [match for pattern in (CITATION, ENGLISH_CITATION) for match in pattern.finditer(answer)]
    # 後続の引用が「p.invalid」などなら、その引用全体を見落として合格させない。
    if len(matches) != len(list(CITATION_HEADER.finditer(answer))):
        return None
    pages: set[tuple[int, int]] = set()
    for match in matches:
        lecture = int(match.group(1))
        page = int(re.search(r"\d+$", match.group()).group())
        if lecture < 1 or page < 1:
            return None
        pages.add((lecture, page))
        position, allow_range = match.end(), True
        while True:
            end = PAGE_RANGE.match(answer, position)
            following = NEXT_PAGE.match(answer, position)
            if end:
                last = int(end.group(1))
                if not allow_range or last < page or last - page + 1 > MAX_CITATION_RANGE:
                    return None
                pages.update((lecture, number) for number in range(page, last + 1))
                page, position, allow_range = last, end.end(), False
            elif following:
                page = int(following.group(1))
                if page < 1:
                    return None
                pages.add((lecture, page))
                position, allow_range = following.end(), True
            else:
                if UNPARSED_PAGE.match(answer, position):
                    return None
                break
    return pages


def check_answer(answer: str, called: list[str], search_errors: list[str], expect_lecture: int,
                 retrieved: set[tuple[int, int]]) -> dict:
    """ルールで判定する。どれも LLM を呼ばずに決まる。

    retrieved は、検索で取得したページの (回, ページ) の集まり。例: {(2, 51), (2, 52)}
    """
    cited = {int(n) for pattern in (CITATION, ENGLISH_CITATION) for n in pattern.findall(answer)}
    cited_pages = extract_cited_pages(answer)
    return {
        "citation": bool(cited),
        "searched": "search_materials" in called,
        "no_search_error": not search_errors,
        "expected_lecture": expect_lecture in cited,
        # 空集合の部分集合判定は True なので、引用があることも明示的に要求する。
        "cited_pages": bool(cited_pages) and cited_pages.issubset(retrieved),
    }


def run_case(agent, case: dict, model) -> dict:
    from pydantic_ai.messages import ToolCallPart, ToolReturnPart

    started = time.perf_counter()
    result = agent.run_sync(case["question"], model=model)
    elapsed = time.perf_counter() - started
    parts = [p for m in result.all_messages() for p in m.parts]
    called = [p.tool_name for p in parts if isinstance(p, ToolCallPart)]
    search_errors = []
    retrieved = set()  # 検索で取得したページの (回, ページ)
    for p in parts:
        if isinstance(p, ToolReturnPart) and p.tool_name == "search_materials":
            try:
                payload = json.loads(p.content)
            except (TypeError, ValueError):
                payload = {}
            if payload.get("error"):
                search_errors.append(payload["error"])
            retrieved |= {(hit["lecture"], hit["page"]) for hit in payload.get("results", [])}
    answer = str(result.output)
    checks = check_answer(answer, called, search_errors, case["expect_lecture"], retrieved)
    usage = result.usage
    return {
        "id": case["id"],
        "question": case["question"],
        "answer": answer,
        "checks": checks,
        "passed": all(checks.values()),
        "search_errors": search_errors,
        "retrieved": sorted(retrieved),
        "searches": called.count("search_materials"),
        "requests": usage.requests,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        # 推定コストは Decimal で返るので、JSON や MLflow に渡せる float にしておく
        "cost_usd": float(usage.cost) if usage.cost is not None else None,
        "latency_sec": round(elapsed, 2),
        "model_version": result.response.model_name,
    }


def run_case_with_retry(agent, case: dict, model, wait: float) -> dict:
    """レート制限（429）や混雑（503）のときは、待ってから2回まで再実行する。"""
    from pydantic_ai.exceptions import ModelHTTPError

    from app.config import api_error_message

    for attempt in range(3):
        try:
            return run_case(agent, case, model)
        except ModelHTTPError as e:
            if e.status_code not in (429, 503) or attempt == 2:
                raise
            print(f"  {api_error_message(e.status_code)}（{wait:.0f} 秒待って再実行します）")
            time.sleep(wait)


def print_case(r: dict) -> None:
    marks = "  ".join(f"{CHECK_NAMES[k]} {'✓' if ok else '✗'}" for k, ok in r["checks"].items())
    verdict = "合格" if r["passed"] else "不合格"
    print(f"  {r['id']:<14} {marks}  → {verdict}（モデル応答 {r['requests']} 回・{r['latency_sec']:.1f} 秒）")
    if not r["passed"]:
        for error in r["search_errors"]:
            print(f"      検索のエラー: {error}")
        print(f"      回答の冒頭: {r['answer'][:80].replace(chr(10), ' ')}…")


def summarize(rounds: list[list[dict]]) -> dict:
    """全ケース・全回の結果を、run の metrics にまとめる。"""
    flat = [r for one_round in rounds for r in one_round]

    def rate(key):
        return statistics.mean(r["checks"][key] for r in flat)

    def per_question(key):
        return statistics.mean(r[key] for r in flat)

    metrics = {
        "pass_rate": statistics.mean(r["passed"] for r in flat),
        "citation_rate": rate("citation"),
        "cited_pages_rate": rate("cited_pages"),
        "expected_lecture_rate": rate("expected_lecture"),
        "search_error_rate": 1 - rate("no_search_error"),
        "requests_per_question": per_question("requests"),
        "searches_per_question": per_question("searches"),
        "latency_sec": per_question("latency_sec"),
        # 1件だけ極端に遅いことがあるので、平均だけでなく中央値と最大値も残す
        "latency_sec_median": statistics.median(r["latency_sec"] for r in flat),
        "latency_sec_max": max(r["latency_sec"] for r in flat),
        "input_tokens": sum(r["input_tokens"] for r in flat),
        "output_tokens": sum(r["output_tokens"] for r in flat),
    }
    costs = [r["cost_usd"] for r in flat if r["cost_usd"] is not None]
    if costs:
        metrics["cost_usd"] = sum(costs)
    if len(rounds) > 1:
        # 回ごとの値のばらつき（標準偏差）。1回の点数ではなく、分布で記録する
        for key in ("pass_rate", "citation_rate", "cited_pages_rate"):
            check = {"citation_rate": "citation", "cited_pages_rate": "cited_pages"}.get(key)
            per_round = [statistics.mean(r["passed"] if key == "pass_rate" else r["checks"][check]
                                         for r in one_round) for one_round in rounds]
            metrics[f"{key}_std"] = statistics.stdev(per_round)
    return metrics


def print_summary(metrics: dict, baseline: dict | None) -> None:
    print("[集計]")
    labels = [("pass_rate", "退行ケースの合格率"), ("citation_rate", "出典付与率"),
              ("cited_pages_rate", "引用ページの整合率"),
              ("search_error_rate", "検索エラーの割合"), ("requests_per_question", "1回の質問のモデル応答")]
    for key, label in labels:
        value = metrics[key]
        text = f"{value:.2f}" + (f" ± {metrics[key + '_std']:.2f}" if key + "_std" in metrics else "")
        if baseline and key in baseline.get("metrics", {}):
            base = baseline["metrics"][key]
            text += f"（ベースライン {base:.2f}" + (
                f" ± {baseline['metrics'][key + '_std']:.2f}" if key + "_std" in baseline["metrics"] else "") + "）"
        print(f"  {label}: {text}")
    base_latency = (baseline or {}).get("metrics", {}).get("latency_sec")
    print(f"  1回の質問の時間: 平均 {metrics['latency_sec']:.1f} 秒・中央値 {metrics['latency_sec_median']:.1f} 秒・"
          f"最大 {metrics['latency_sec_max']:.1f} 秒" + (f"（ベースライン 平均 {base_latency:.1f} 秒）" if base_latency else ""))


# ---------------------------------------------------------------- 実行
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="品質ゲート：段階0（テスト）→ 段階1（退行ケース）")
    parser.add_argument("--stage", type=int, choices=[0, 1], default=1, help="どの段階まで走らせるか（既定 1）")
    parser.add_argument("--repeat", type=int, default=1, help="退行ケースを同じ条件で何回まわすか（既定 1）")
    parser.add_argument("--name", help="MLflow の run の名前（既定はコミット）")
    parser.add_argument("--wait", type=float, default=30, help="レート制限のときに待つ秒数（既定 30）")
    parser.add_argument("--no-record", action="store_true", help="MLflow に記録しない")
    parser.add_argument("--output", type=Path, help="判定と条件を保存する JSON。段階0のみ・未検証・失敗も記録する")
    parser.add_argument("--save-baseline", action="store_true", help="結果をベースラインとして保存する（講師用）")
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat は1以上の整数で指定してください")
    if not math.isfinite(args.wait) or args.wait < 0:
        parser.error("--wait は0以上の有限の秒数で指定してください")

    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    mlflow = None if args.no_record else start_recording()
    from app import agent as agent_module  # autolog の後に import する

    config = load_gate_config()
    baseline = load_baseline()
    if mlflow:
        mlflow.tracing.disable()
    current = fingerprint(agent_module, config)
    if mlflow:
        mlflow.tracing.enable()
    commit, dirty = git_info()
    name = args.name or (commit + ("+未コミットの変更" if dirty else ""))
    print(f"[条件] モデル {current['model']} ／ 指示 {current['instructions_sha']} ／ "
          f"評価セット {current['eval_set']} ／ コミット {commit}{'（未コミットの変更あり）' if dirty else ''}")
    report = {
        "schema_version": 1, "started_at": started_at, "name": name,
        "git_commit": commit, "git_dirty": dirty, "fingerprint": current,
        "python_version": sys.version.split()[0],
        "dependency_lock_sha": sha((ROOT / "uv.lock").read_bytes()),
        "repeat": args.repeat, "requested_stage": args.stage,
        "stage1_completed": False, "run_id": None, "rounds": [],
        "model_versions": [], "metrics": {}, "completed_cases": 0,
    }
    rounds = report["rounds"]

    def finish(code: int, stage: str, error_type: str | None = None) -> int:
        """The process exit code and evidence share one verdict; incomplete is never pass."""
        report.update(status={0: "pass", 1: "fail", 2: "error"}[code],
                      exit_code=code, stage=stage, error_type=error_type,
                      finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        flat = [result for one_round in rounds for result in one_round]
        report["completed_cases"] = len(flat)
        report["model_versions"] = sorted({result["model_version"] for result in flat})
        if flat:
            # Partial API-error runs keep their evidence without pretending the run completed.
            report["metrics"] = summarize([one_round for one_round in rounds if one_round])
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"[evidence] {args.output}")
        if mlflow:
            mlflow.set_tags({"gate": report["status"], "stopped_at": stage})
            if report["model_versions"]:
                mlflow.log_param("model_version", ", ".join(report["model_versions"]))
            if report["metrics"]:
                mlflow.log_metrics(report["metrics"])
            mlflow.log_dict(report, "gate_result.json")
            mlflow.flush_trace_async_logging()
            print(f"[run] MLflow に記録しました（experiment: {EXPERIMENT} ／ run: {name} ／ id: {report['run_id']}）")
        return code

    with (mlflow.start_run(run_name=name) if mlflow else nullcontext()) as run:
        if mlflow:
            report["run_id"] = run.info.run_id
            mlflow.log_params({**current, "git_commit": commit, "git_dirty": dirty, "repeat": args.repeat})

        if not stage0(current, baseline):
            print("[判定] 不合格：段階0のテストが通りません。段階1は走らせずに止めます")
            return finish(1, "stage0", "tests_failed")
        if args.stage == 0:
            print("[判定] 段階0は合格です（段階1は走らせていません）")
            return finish(0, "stage0")
        if not os.getenv("GEMINI_API_KEY"):
            print("[判定] 未検証：GEMINI_API_KEY が未設定です。実APIによる回答品質は判定していません")
            return finish(2, "stage1", "missing_api_key")

        from pydantic_ai.exceptions import ModelHTTPError
        from app.config import api_error_message

        try:
            cases = load_cases(config)
            if not cases:
                print("[判定] 未検証：評価セットが空です。空集合を合格として扱いません")
                return finish(2, "stage1", "empty_eval_set")
            report["requested_cases"] = len(cases) * args.repeat
            model = agent_module.build_model()
            print(f"[段階1] 退行ケース {len(cases)} 件で回答を作り、ルールで判定します（LLM を呼びます）")
            for i in range(args.repeat):
                if args.repeat > 1:
                    print(f"  --- {i + 1} 回目 ---")
                one_round = []
                rounds.append(one_round)
                for case in cases:
                    result = run_case_with_retry(agent_module.agent, case, model, args.wait)
                    print_case(result)
                    one_round.append(result)
        except ModelHTTPError as error:
            # Provider error bodies can contain credentials or user inputs; retain only the status.
            print(api_error_message(error.status_code))
            report["api_status_code"] = error.status_code
            return finish(2, "stage1", "api_error")
        except Exception as error:
            print(f"[判定] 未検証：評価処理で {type(error).__name__} が発生しました")
            report["exception_type"] = type(error).__name__
            return finish(2, "stage1", "evaluation_error")

        report["stage1_completed"] = True
        metrics = summarize(rounds)
        passed = all(result["passed"] for one_round in rounds for result in one_round)
        print_summary(metrics, baseline)
        if baseline and baseline["fingerprint"].get("gate_rules_sha") != current.get("gate_rules_sha"):
            print("  注意：配布ベースラインとは判定コードが異なります。合格率の差を回答品質の改善量とはみなしません")
        failed = sum(not result["passed"] for one_round in rounds for result in one_round)
        print("[判定] 合格：退行ケースはすべて合格しました" if passed else
              f"[判定] 不合格：退行ケースのうち {failed} 件が不合格です。この変更はゲートで止まります")

        if args.save_baseline:
            if not passed:
                print("[baseline] 不合格の結果ではベースラインを上書きしません")
            else:
                versions = sorted({result["model_version"] for one_round in rounds for result in one_round})
                BASELINE.write_text(json.dumps({
                    "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "model_version": versions, "repeat": args.repeat,
                    "fingerprint": current, "metrics": metrics,
                }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                print(f"[baseline] {BASELINE.relative_to(ROOT)} に保存しました")
        return finish(0 if passed else 1, "stage1")


if __name__ == "__main__":
    sys.exit(main())
