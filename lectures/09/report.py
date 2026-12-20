"""同じ20問の前後が揃った場合だけ、公開した採点記録から Markdown を再計算する。"""

import csv
import json
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path
from statistics import median

COUNTS = (
    "input_tokens",
    "output_tokens",
    "keyword_calls",
    "keyword_hits",
    "vector_calls",
    "vector_hits",
    "accepted",
    "rejected",
)
COLUMNS = {"id", "phase", "seconds", *COUNTS, "grade", "category", "note", "model", "prompt", "index_sha256"}
GRADES = ("○", "△", "×")


def read_pairs(folder: Path):
    questions = json.loads((folder / "questions.json").read_text(encoding="utf-8"))
    fields = ("id", "question", "source", "group", "criteria")
    if not isinstance(questions, list) or any(
        not isinstance(q, dict) or not all(isinstance(q.get(f), str) and q[f].strip() for f in fields)
        for q in questions
    ):
        raise ValueError("設問・分類・出典・採点基準を確認してください")
    ids = [f"Q{i:02}" for i in range(1, 21)]
    if sorted(q["id"] for q in questions) != ids or len({q["question"].strip() for q in questions}) != 20:
        raise ValueError("設問は重複のない Q01〜Q20 が必要です")

    runs = {"before": {}, "after": {}}
    conditions = set()
    with (folder / "evidence.csv").open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        if set(reader.fieldnames or []) != COLUMNS or len(reader.fieldnames) != len(COLUMNS):
            raise ValueError("CSV の列名・重複を確認してください")
        for row in reader:
            error = f"evidence.csv の {reader.line_num} 行目"
            if None in row or any(not v or not v.strip() for v in row.values()):
                raise ValueError(f"{error}に欠損か余分な列があります")
            phase, qid = row["phase"], row["id"]
            if phase not in runs or qid not in ids or qid in runs[phase]:
                raise ValueError(f"{error}の条件または設問IDが不正・重複です")
            row["category"] = row["category"].strip()
            if row["grade"] not in GRADES or (row["grade"] == "○") != (row["category"] == "OK"):
                raise ValueError(f"{error}の判定と分類を確認してください")
            for field, digits in (("prompt", 12), ("index_sha256", 64)):
                if len(row[field]) != digits or not re.fullmatch("[0-9a-f]+", row[field]):
                    raise ValueError(f"{error}の {field} が不正です")
            conditions.add((row["model"], row["prompt"], row["index_sha256"]))
            if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", row["seconds"]):
                raise ValueError(f"{error}の秒数が不正です")
            row["seconds"] = Decimal(row["seconds"])
            for key in COUNTS:
                if not re.fullmatch("[0-9]+", row[key]):
                    raise ValueError(f"{error}の {key} は非負整数が必要です")
                row[key] = int(row[key])
            row["tokens"] = row["input_tokens"] + row["output_tokens"]
            k = 5 if phase == "before" else 3
            # 未取得IDの申告も除外されるため、取得数で制約するのは採用数だけ。
            if (
                row["keyword_hits"] > k * row["keyword_calls"]
                or row["vector_hits"] > 5 * row["vector_calls"]
                or row["accepted"] > row["keyword_hits"] + row["vector_hits"]
            ):
                raise ValueError(f"{error}の検索件数または採用数が不整合です")
            runs[phase][qid] = row
    for phase, run in runs.items():
        if missing := sorted(set(ids) - run.keys()):
            raise ValueError(f"{phase} の不足分 {' '.join(missing)}")
    if len(conditions) != 1:
        raise ValueError("モデル・プロンプト・教材索引が揃っていません")
    return [(runs["before"][qid], runs["after"][qid]) for qid in ids]


def report(folder: Path) -> str:
    pairs = read_pairs(folder)
    before, after = zip(*pairs)
    lines = ["| 指標 | 変更前 | 変更後 | 減少率 |", "|---|---:|---:|---:|"]

    def metric(label, a, b, percent=False):
        reduction = f"{(a - b) / a:.1%}" if percent and a else "—"
        lines.append(f"| {label} | {a} | {b} | {reduction} |")

    metric("質問数", len(before), len(after))
    for grade in GRADES:
        metric(grade, *(sum(r["grade"] == grade for r in run) for run in (before, after)))
    totals = {}
    for key, label in (
        ("seconds", "秒数合計"),
        ("input_tokens", "入力トークン"),
        ("output_tokens", "出力トークン"),
        ("tokens", "合計トークン"),
        ("accepted", "採用ID数"),
        ("rejected", "除外ID数"),
    ):
        totals[key] = tuple(sum(r[key] for r in run) for run in (before, after))
        metric(label, *totals[key], percent=key not in ("accepted", "rejected"))
    metric("秒数中央値", *(median(r["seconds"] for r in run) for run in (before, after)), True)
    for tool, label in (("keyword", "キーワード"), ("vector", "ベクトル")):
        calls = [sum(r[f"{tool}_calls"] for r in run) for run in (before, after)]
        hits = [sum(r[f"{tool}_hits"] for r in run) for run in (before, after)]
        averages = [f"{h / c:.2f}" if c else "—" for h, c in zip(hits, calls)]
        metric(label + "検索回数", *calls)
        metric(label + "取得総数", *hits)
        metric(label + "取得件数／回", *averages)

    transitions = Counter((a["grade"], b["grade"]) for a, b in pairs)
    lines += ["", "| 変更前 → 変更後 | ○ | △ | × |", "|---|---:|---:|---:|"]
    for grade in GRADES:
        counts = " | ".join(str(transitions[grade, g]) for g in GRADES)
        lines.append(f"| {grade} | {counts} |")
    categories = [Counter(r["category"] for r in run if r["grade"] != "○") for run in (before, after)]
    lines += ["", "| 失敗分類（△・×） | 変更前 | 変更後 |", "|---|---:|---:|"]
    if not any(categories):
        lines.append("| 該当なし | 0 | 0 |")
    for name in sorted(categories[0] | categories[1]):
        safe_name = " ".join(name.splitlines()).replace("|", "&#124;")
        lines.append(f"| {safe_name} | {categories[0][name]} | {categories[1][name]} |")

    lines += ["", "| 設問ごとの変化 | 減少 | 同じ | 増加 |", "|---|---:|---:|---:|"]
    for key, label in (("seconds", "秒数"), ("tokens", "合計トークン")):
        down = sum(a[key] > b[key] for a, b in pairs)
        up = sum(a[key] < b[key] for a, b in pairs)
        lines.append(f"| {label} | {down} | {len(pairs) - down - up} | {up} |")

    new = [a["id"] for a, b in pairs if a["grade"] != "×" and b["grade"] == "×"]
    fixed = [a["id"] for a, b in pairs if a["grade"] == "×" and b["grade"] != "×"]
    cheaper = any(totals[k][0] > totals[k][1] for k in ("seconds", "tokens"))
    result = "満たした" if len(new) <= len(fixed) and cheaper else "満たさなかった"
    lines += [
        "",
        f"新たに×になった設問は {'、'.join(new) or 'なし'}。",
        f"×から改善した設問は {'、'.join(fixed) or 'なし'}。",
        "",
        f"発展の判定条件を{result}（×が増えず、総秒数または合計トークンが減少）。",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        print(report(Path(__file__).resolve().parent))
    except (ValueError, OSError, csv.Error) as exc:
        raise SystemExit(f"集計中止　{exc}") from exc
