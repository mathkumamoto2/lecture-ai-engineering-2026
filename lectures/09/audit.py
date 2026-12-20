"""検索件数を照合し、変更前の検索だけを使って、採用ページへの直接の影響を調べる。"""

import json
from pathlib import Path

from report import read_pairs


def inspect_calls(phase, calls, accepted):
    """検索を追加しない場合に、元の採用ページが別経路からも消えるか調べる。"""
    seen, kept = set(), set()
    stats = {"keyword_calls": 0, "keyword_hits": 0, "vector_calls": 0, "vector_hits": 0}
    limits = {"keyword_search": 5 if phase == "before" else 3, "vector_search": 5}
    for name, _, pages in calls:
        if name not in limits or len(pages) > limits[name]:
            raise ValueError("ツール名または1回あたりの件数が実験と不一致")
        tool = name.removesuffix("_search")
        stats[tool + "_calls"] += 1
        stats[tool + "_hits"] += len(pages)
        seen.update(pages)
        kept.update(pages[:3] if name == "keyword_search" else pages)
    if set(accepted) - seen:
        raise ValueError("取得していないページを採用")
    return stats, set(accepted) - kept


def audit(folder):
    pairs = read_pairs(folder)
    rows = {(r["id"], r["phase"]): r for pair in pairs for r in pair}
    lost, exposed, total = {}, [], 0
    retried = set()
    for line in (folder / "retrieval.jsonl").read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        qid, phase = item["id"], item["phase"]
        row = rows.pop((qid, phase), None)
        if row is None:
            raise ValueError(f"検索記録の重複か未知の条件 {qid} {phase}")
        if item["attempts"] > 1:
            retried.add(qid)
        calls = item["calls"]
        stats, missing = inspect_calls(phase, calls, item["accepted"])
        stats.update(accepted=len(item["accepted"]), rejected=len(item["rejected"]))
        if any(row[k] != n for k, n in stats.items()):
            raise ValueError(f"採点表と検索記録に差異 {qid} {phase}")
        if phase == "before":
            cuts = sum(max(0, len(pages) - 3) for name, _, pages in calls if name == "keyword_search")
            total += cuts
            if cuts:
                exposed.append(qid)
            if missing:
                lost[qid] = sorted(missing)
    if rows:
        raise ValueError("検索記録の不足")
    print(f"上位3件に絞ると返却数が変わる設問　{len(exposed)}/20問、延べ{total}件減")
    print("該当ID　" + ("、".join(sorted(exposed)) or "なし"))
    print(f"他の検索を合わせても採用ページを失う設問　{len(lost)}/20問")
    for qid, pages in sorted(lost.items()):
        print(qid, *pages)

    # 変更が直接作用しない設問の影響を調べる。全20問での主判定は変えない。
    unused = [a["id"] for a, b in pairs if a["keyword_calls"] == b["keyword_calls"] == 0]
    print("両条件ともキーワード検索なし　" + ("、".join(unused) or "なし"))
    groups = {
        "両条件ともキーワード検索なしの問を除外": [
            pair for pair in pairs if pair[0]["id"] not in unused
        ],
        "変更後に総検索回数が増加": [
            (a, b) for a, b in pairs
            if b["keyword_calls"] + b["vector_calls"] > a["keyword_calls"] + a["vector_calls"]
        ],
    }
    groups["両条件とも再試行なし"] = [(a, b) for a, b in pairs if a["id"] not in retried]
    for a, b in pairs:
        groups.setdefault(f"{a['grade']}→{b['grade']}", []).append((a, b))
    for label, subset in groups.items():
        before = sum(a["tokens"] for a, _ in subset)
        after = sum(b["tokens"] for _, b in subset)
        print(f"{label}　{len(subset)}問　合計トークン {before} → {after}（{after-before:+}）")

    total_change = sum(b["tokens"] - a["tokens"] for a, b in pairs)
    for a, b in pairs:
        change = total_change - (b["tokens"] - a["tokens"])
        if total_change * change < 0:
            base = sum(left["tokens"] for left, _ in pairs) - a["tokens"]
            print(f"{a['id']}だけを除くと符号が反転　{change:+}（{change / base:+.2%}）")


async def replay(folder, quri):
    """公開索引と公式の検索器で、記録したキーワード検索の順位をオフライン再検証する。"""
    import sys
    import tempfile
    from contextlib import closing

    from run import convert_index

    sys.path.insert(0, str(quri.resolve() / "apps/demo-api"))
    from src.infrastructure.index_db import connect_index
    from src.infrastructure.retrieval.sqlite_retriever import SqliteKeywordRetriever

    count = 0
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "index.sqlite"
        convert_index(path)
        with closing(connect_index(path)) as db:
            for line in (folder / "retrieval.jsonl").read_text(encoding="utf-8").splitlines():
                record = json.loads(line)
                limit = 5 if record["phase"] == "before" else 3
                search = SqliteKeywordRetriever(db, top_k=limit)
                for name, query, pages in record["calls"]:
                    if name != "keyword_search":
                        continue
                    results = await search.search(query)
                    actual = [f"{hit.lecture_slug}:{hit.page_number}" for hit in results]
                    if actual != pages:
                        raise ValueError(f"検索順位が不一致　{record['id']} {record['phase']}")
                    count += 1
    print(f"キーワード検索 {count}回の取得ページと順位が全件一致")


if __name__ == "__main__":
    import argparse
    import asyncio

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", type=Path, metavar="OPEN_QURI", help="検索を再現する場合のパス")
    args = parser.parse_args()
    folder = Path(__file__).resolve().parent
    audit(folder)
    if args.replay:
        asyncio.run(replay(folder, args.replay))
