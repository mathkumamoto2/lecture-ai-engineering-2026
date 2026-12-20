"""2組の検索語を固定し、上限だけを変えて配布版で再検索する。回答生成なし。"""

import argparse
import asyncio
import csv
import json
import sys
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path

from query_vectors import validate
from run import HERE, PHASES, convert_index, official_index, verify_checkout

# 配布版の各回の本編。講義回とページだけでは演習資料などと区別できない。
MAIN = {8: 1, 10: 2, 18: 3}
EVIDENCE = HERE / "replay.csv"


class CachedQueries:
    """公開済みの8検索語を一度だけ Gemini で埋め込み、双方の索引で再利用。"""

    def __init__(self, vectors):
        validate(vectors)
        self.vectors = vectors

    async def embed(self, text):
        return self.vectors[text]


def compare_text(left, right):
    """本文、検索順位の同点処理に使う行順、チャンク分割を比較。埋め込み値は別。"""
    for sql in (
        "SELECT rowid,* FROM materials ORDER BY rowid",
        "SELECT rowid,* FROM blocks ORDER BY rowid",
        "SELECT id,block_id,chunk_idx,chunk_text FROM chunks ORDER BY id",
    ):
        if any(
            tuple(a) != tuple(b)
            for a, b in zip(left.execute(sql), right.execute(sql), strict=True)
        ):
            raise ValueError("2種類の配布索引で教材または順序が異なります")


def metrics(results, refs, page_map):
    """返却量は重複込み。参照ページへの到達は同じ設問内で重複を除く。"""
    reached = refs & {page_map.get(str(hit.block_id)) for hit in results}
    return (
        len(results),
        sum(len(hit.content) for hit in results),
        " ".join(sorted(reached)),
    )


async def replay(public, gemini, openai, embedder):
    from src.infrastructure.retrieval.sqlite_retriever import (
        SqliteKeywordRetriever as Keyword,
    )
    from src.infrastructure.retrieval.sqlite_retriever import (
        SqliteVectorRetriever as Vector,
    )

    page_map = {
        bid: f"{MAIN[mid]}:{page}"
        for bid, mid, page in gemini.execute(
            "SELECT b.id,m.rowid,b.page_number FROM blocks b JOIN materials m ON b.material_id=m.id"
        )
        if mid in MAIN
    }
    targets = json.loads((HERE / "official_pages.json").read_text(encoding="utf-8"))
    if len(targets) != 20 or any(
        not pages or set(pages) - set(page_map.values()) for pages in targets.values()
    ):
        raise ValueError("対応表を確認してください")
    remaining = {(p, q) for p in PHASES for q in targets}
    rows = []
    for line in (HERE / "retrieval.jsonl").read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        qid, phase = record["id"], record["phase"]
        remaining.remove((phase, qid))
        refs = set(targets[qid])
        results = {5: [], 3: []}
        keywords = vectors = 0
        ranks = []
        for number, (tool, query, expected) in enumerate(record["calls"], 1):
            if tool == "keyword_search":
                keywords += 1
                control = await Keyword(
                    public, top_k=5 if phase == "before" else 3
                ).search(query)
                rankings = {}
                for k, dest in results.items():
                    hits = await Keyword(gemini, top_k=k).search(query)
                    if hits != await Keyword(openai, top_k=k).search(query):
                        raise ValueError(f"配布版のキーワード順位が異なります {qid}")
                    rankings[k] = hits
                    dest.extend(hits)
                if rankings[5][:3] != rankings[3]:
                    raise ValueError(f"上限で順位が変わりました {qid}")
                candidates = rankings[5]
            elif tool == "vector_search":
                vectors += 1
                control = await Vector(public, embedder).search(query)
                candidates = await Vector(gemini, embedder).search(query)
                for dest in results.values():
                    dest.extend(candidates)
            else:
                raise ValueError(f"未知のツール {tool}")
            for rank, hit in enumerate(candidates, 1):
                page = page_map.get(str(hit.block_id))
                if page in refs:
                    ranks.append(f"{number}.{rank}={page}")
            if [f"{b.lecture_slug}:{b.page_number}" for b in control] != expected:
                raise ValueError(
                    f"公開版の検索順位が元の記録と不一致です {qid} {phase}"
                )
        row = {
            "id": qid,
            "query_set": phase,
            "keyword": keywords,
            "vector": vectors,
            "refs": " ".join(sorted(refs)),
            "ref_ranks": " ".join(ranks),
        }
        for k, hits in results.items():
            row[f"hits{k}"], row[f"chars{k}"], row[f"refs{k}"] = metrics(
                hits, refs, page_map
            )
        rows.append(row)
    if remaining:
        raise ValueError("検索記録に欠落があります")
    return rows


def summarize(rows):
    if len(rows) != 40:
        raise ValueError("検索語セットが欠けているか重複しています")
    for phase in PHASES:
        group = [r for r in rows if r["query_set"] == phase]
        if sorted(r["id"] for r in group) != [f"Q{i:02d}" for i in range(1, 21)]:
            raise ValueError("条件ごとに20問が必要です")
        print(
            phase,
            "keyword",
            sum(int(r["keyword"]) for r in group),
            "vector",
            sum(int(r["vector"]) for r in group),
        )
        for k in (5, 3):
            found = [set(r[f"refs{k}"].split()) for r in group]
            print(
                "k",
                k,
                "延べ取得",
                sum(int(r[f"hits{k}"]) for r in group),
                "文字",
                sum(int(r[f"chars{k}"]) for r in group),
                "到達ページ",
                sum(map(len, found)),
                "1ページ以上の問",
                sum(map(bool, found)),
            )
        subset = [r for r in group if r["id"] not in ("Q05", "Q08")]
        print(
            "Q05・08を除いた18問の到達ページ",
            *(sum(len(r[f"refs{k}"].split()) for r in subset) for k in (5, 3)),
        )
        for r in group:
            refs, large, small = (
                set(r[key].split()) for key in ("refs", "refs5", "refs3")
            )
            if not small <= large <= refs:
                raise ValueError("参照先の集合が矛盾しています")
            if large - small:
                print("落ちた参照先", r["id"], *sorted(large - small))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify", nargs=4, type=Path, metavar=("QURI", "GEMINI", "OPENAI", "VECTORS")
    )
    parser.add_argument(
        "--save", action="store_true", help="未保存の初回だけ集計表を作る"
    )
    args = parser.parse_args()
    if not args.verify:
        if args.save:
            parser.error("--save には --verify が必要です")
        with EVIDENCE.open(encoding="utf-8", newline="") as f:
            summarize(list(csv.DictReader(f)))
        return
    quri, gem, oai, vectors = (p.resolve() for p in args.verify)
    sys.path.insert(0, str(verify_checkout(quri)))
    from src.infrastructure.index_db import connect_index

    cache = CachedQueries(json.loads(vectors.read_text(encoding="utf-8")))
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        pub = Path(tmp) / "control.sqlite"
        convert_index(pub)
        dbs = [
            stack.enter_context(closing(connect_index(p)))
            for p in (
                pub,
                official_index(gem, Path(tmp)),
                official_index(oai, Path(tmp), provider="OpenAI"),
            )
        ]
        compare_text(dbs[1], dbs[2])
        rows = asyncio.run(replay(*dbs, cache))
    summarize(rows)
    if args.save:
        with EVIDENCE.open("x", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    with EVIDENCE.open(encoding="utf-8", newline="") as f:
        if list(csv.DictReader(f)) != [{k: str(v) for k, v in r.items()} for r in rows]:
            raise ValueError("公開した配布索引の再検索結果と異なります")
    print("公開版の順位・配布版の検索結果集計を照合しました")


if __name__ == "__main__":
    main()
