"""open-quri の /v1/chat で独立した質問を測定する。使い方は README.md 参照。"""

import argparse
import asyncio
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / "outputs/lec09"
MODEL = "gemini-3.5-flash-lite"
SOURCE = ROOT / "data/rag_data/index.sqlite3"
SOURCE_SHA = "600d7a3633d84c21b6b26d511f9cd701d7dbee32bfe8eab0fd6fee3affb0f69e"
PHASES = ("before", "after")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def convert_index(target):
    """公開済みの各ページを1ブロック・1チャンクとして移す。本文と既存ベクトルは保存。"""
    from src.infrastructure.embeddings import GEMINI_EMBEDDING_MODEL
    from src.infrastructure.index_db import create_index_schema

    if digest(SOURCE) != SOURCE_SHA:
        raise ValueError("講座の索引が変更されています")
    with contextlib.closing(
        sqlite3.connect(f"{SOURCE.as_uri()}?mode=ro", uri=True)
    ) as src:
        pages = src.execute(
            "SELECT document_id,lecture,document_title,page_id,page,content,embedding "
            "FROM chunks ORDER BY lecture,page"
        ).fetchall()
    if len(pages) != 214 or any(len(p[-1]) != 768 * 4 for p in pages):
        raise ValueError("ページ数または埋め込み次元が実験条件と異なります")
    with contextlib.closing(sqlite3.connect(target)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        create_index_schema(db, embedding_model=GEMINI_EMBEDDING_MODEL)
        db.execute("INSERT INTO courses VALUES ('aie','AIエンジニアリング実践講座',0)")
        for doc, n, title, pid, page, body, vector in pages:
            mid = str(uuid5(NAMESPACE_URL, f"aie/{doc}"))
            bid = str(uuid5(NAMESPACE_URL, f"aie/{pid}"))
            if page == 1:
                db.execute("INSERT INTO lectures VALUES ('aie',?,?,?)", (doc, title, n))
                db.execute(
                    "INSERT INTO materials (id,course_slug,lecture_slug,title,file_name) "
                    "VALUES (?,'aie',?,?,?)",
                    (mid, doc, f"第{n}回 {title}", f"{doc}.pdf"),
                )
            db.execute(
                "INSERT INTO blocks VALUES (?,?,?,?,?)", (bid, mid, page, body, page)
            )
            db.execute(
                "INSERT INTO chunks (block_id,chunk_idx,chunk_text,embedding) "
                "VALUES (?,1,?,?)",
                (bid, body, vector),
            )


def load_factories(api, work):
    """元の checkout に書き戻さず、変更後の1行だけを別モジュールとしてロード。"""
    from src.main import create_app

    source = (api / "src/main.py").read_text()
    old = "SqliteKeywordRetriever(_index_conn),"
    new = "SqliteKeywordRetriever(_index_conn, top_k=3),"
    if source.count(old) != 1:
        raise ValueError("open-quri の版を確認してください")
    path = work / "after.py"
    path.write_text(source.replace(old, new))
    spec = importlib.util.spec_from_file_location("lec09_after", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {"before": create_app, "after": module.create_app}


def compact(trace, lookup):
    """採点に使う回答・検索ページ・採否と数値のみ。チャンク本文や会話IDを含めない。"""
    basis = trace["answer_basis"]
    return {
        "model": trace["versions"]["model"],
        "prompt": trace["versions"]["system_prompt_sha256"],
        "seconds": trace["elapsed_s"],
        **trace["usage"],
        "calls": [
            [
                call["name"],
                call["args"].get("query"),
                [lookup[hit["block_id"]] for hit in call["results"]],
            ]
            for call in trace["tool_calls"]
        ],
        "basis": basis.get("answer_type", "undeclared"),
        "accepted": [lookup[k] for k in basis.get("accepted_ids", [])],
        "rejected": [item["reason"] for item in basis.get("rejected", [])],
        "answer": trace["answer"],
    }


async def ask(client, question, trace_path):
    """HTTP 200 でも SSE 中のエラーや、未保存の応答は完了扱いにしない。"""
    offset = trace_path.stat().st_size if trace_path.exists() else 0
    with contextlib.redirect_stdout(io.StringIO()):
        response = await asyncio.wait_for(
            client.post(
                "/v1/chat", json={"message": question, "request_token": str(uuid4())}
            ),
            timeout=120,
        )
    response.raise_for_status()
    data = [
        line[5:].strip()
        for line in response.text.splitlines()
        if line.startswith("data:")
    ]
    if not data or data[-1] != "[DONE]":
        return None
    events = [json.loads(d) for d in data[:-1] if d]
    if (
        not events
        or events[-1].get("reason") != "stop"
        or any(e.get("type") == "error" for e in events)
    ):
        return None
    with trace_path.open("rb") as f:
        f.seek(offset)
        trace = json.loads(f.read())
    if trace["question"] != question or not trace["answer"].strip():
        raise ValueError("質問と記録が一致しません")
    return trace


async def run(api, work, index, live):
    import httpx
    from src.config import AgentSettings
    from src.infrastructure.embeddings import GEMINI_EMBEDDING_MODEL
    from src.infrastructure.index_db import connect_index, ensure_index_embedding_model
    from src.infrastructure.retrieval.sqlite_retriever import SqliteKeywordRetriever

    qs = json.loads((HERE / "questions.json").read_text())
    if [q["id"] for q in qs] != [f"Q{n:02d}" for n in range(1, 21)] or len(
        {q["question"] for q in qs}
    ) != 20:
        raise ValueError("質問の数・重複・順序を確認してください")
    factories = load_factories(api, work)
    sha = digest(index)
    with contextlib.closing(connect_index(index)) as conn:
        ensure_index_embedding_model(conn, GEMINI_EMBEDDING_MODEL)
        lookup = {
            r[0]: f"{r[1]}:{r[2]}"
            for r in conn.execute(
                "SELECT b.id,m.lecture_slug,b.page_number FROM blocks b "
                "JOIN materials m ON b.material_id=m.id"
            )
        }
        if not lookup:
            raise ValueError("空の索引です")
        if index.parent == work:
            hits = await SqliteKeywordRetriever(conn).search("エージェント")
            reduced = await SqliteKeywordRetriever(conn, top_k=3).search("エージェント")
            if len(hits) != 5 or reduced != hits[:3]:
                raise ValueError("上位3件の順序が保存されていません")
    print(f"質問 {len(qs)}件 / ブロック {len(lookup)}件 / 索引 {sha}", flush=True)
    if not live:
        return
    if not os.getenv("GEMINI_API_KEY"):
        raise SystemExit("GEMINI_API_KEY が未設定です")
    OUT.mkdir(parents=True, exist_ok=True)
    review = OUT / "review.jsonl"
    # 完了済みの応答を二重に課金・選別しない。条件が違えば再利用しない。
    fingerprint = [sha, digest(HERE / "questions.json"), digest(Path(__file__)), MODEL]
    plan = [(p, q) for p in PHASES for q in qs]
    rows = (
        [json.loads(line) for line in review.read_text().splitlines()]
        if review.exists()
        else []
    )
    if len(rows) > len(plan) or any(
        (r["phase"], r["id"], r["fingerprint"]) != (p, q["id"], fingerprint)
        for r, (p, q) in zip(rows, plan)
    ):
        raise ValueError(
            "既存の記録と実験条件が異なります。先に出力フォルダを退避してください"
        )
    threads = set()
    last = 0
    for phase in PHASES:
        path = OUT / f"{phase}.jsonl"
        settings = AgentSettings(
            llm_provider="gemini",
            answer_agent_model_name=MODEL,
            index_db_path=str(index),
            quri_trace=True,
            quri_trace_file=str(path),
            chat_db_path=str(work / f"{phase}.sqlite"),
        )
        # TraceLog は生成時の標準出力を保持する。公開ログに教材の抜粋を残さない。
        with contextlib.redirect_stdout(io.StringIO()):
            app = factories[phase](settings)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            for p, q in plan[len(rows) :]:
                if p != phase:
                    continue
                for attempt in range(3):
                    await asyncio.sleep(
                        max(0, last + (60 if attempt else 30) - time.monotonic())
                    )
                    last = time.monotonic()
                    try:
                        trace = await ask(client, q["question"], path)
                    except (TimeoutError, httpx.TransportError):
                        trace = None
                    if trace:
                        break
                    print(phase, q["id"], "応答未完了", attempt + 1, flush=True)
                else:
                    raise SystemExit(
                        "未完了。上限・API設定を確認してから再開してください"
                    )
                if trace["thread_id"] in threads or digest(index) != sha:
                    raise ValueError("スレッドを再利用したか索引が変わりました")
                threads.add(trace["thread_id"])
                row = dict(
                    id=q["id"],
                    phase=p,
                    fingerprint=fingerprint,
                    attempts=attempt + 1,
                    **compact(trace, lookup),
                )
                if row["model"] != MODEL or (
                    rows and row["prompt"] != rows[0]["prompt"]
                ):
                    raise ValueError("モデルかプロンプトが変わりました")
                with review.open("a") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                rows.append(row)
                print(
                    p,
                    row["id"],
                    row["seconds"],
                    row["input_tokens"],
                    row["output_tokens"],
                    row["basis"],
                    flush=True,
                )
        app.state.chat_conn.close()
        app.state.index_conn.close()
    if len(rows) != len(plan):
        raise ValueError("未完了の質問があります")


def main():
    import subprocess

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("quri", type=Path)
    parser.add_argument(
        "--index", type=Path, help="配布された Gemini 用 index.sqlite を使う場合"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    api = args.quri.resolve() / "apps/demo-api"
    rev = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=api, text=True
    ).strip()
    if rev != "a5110e8cfdb5e0fc04c322de3aa5b1127e3dbe7a" or subprocess.call(
        ["git", "diff", "--quiet", "HEAD", "--", "apps/demo-api/src", "packages"],
        cwd=args.quri,
    ):
        raise SystemExit("指定版の未変更の open-quri を使ってください")
    sys.path.insert(0, str(api))
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        index = args.index.resolve() if args.index else work / "index.sqlite"
        if not args.index:
            convert_index(index)
        asyncio.run(run(api, work, index, args.live))


if __name__ == "__main__":
    main()
