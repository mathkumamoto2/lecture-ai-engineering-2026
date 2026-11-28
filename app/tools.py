"""第3回: エージェントに持たせるツール。

ここに書いた関数の docstring と型ヒントが、そのままモデルへの「ツールの説明文」になる。
説明文を書き換えると、モデルがツールを使うかどうか・どんな引数で呼ぶかが変わる。
"""

import json
from functools import cache
from pathlib import Path

from app.config import api_error_message

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
MAX_RESULTS = 3


@cache
def load_glossary() -> list[dict]:
    with open(DATA_DIR / "glossary.json", encoding="utf-8") as f:
        return json.load(f)["terms"]


def _normalize(text: str) -> str:
    return text.casefold().replace(" ", "").replace("　", "")


def _names(entry: dict) -> list[str]:
    return [_normalize(entry["term"]), _normalize(entry["id"])] + [
        _normalize(a) for a in entry["aliases"]
    ]


def search_glossary(query: str) -> str:
    """講座の用語集から用語を検索し、定義と、どの回で扱うかを返す。

    AIエンジニアリングの用語や、この講座（AIE2026）に固有の言葉について
    答える前に使うこと。query には調べたい用語を1つだけ入れる（例: "LoRA"）。
    """
    q = _normalize(query)
    if not q:
        return "検索語が空です。調べたい用語を1つ指定してください。"
    glossary = load_glossary()

    exact = [e for e in glossary if q in _names(e)]
    # 「r」のような短い別名が何にでも当たらないよう、名前側が短いものは除く
    partial = [
        e for e in glossary
        if e not in exact and any(q in n or (len(n) >= 3 and n in q) for n in _names(e))
    ]
    in_definition = [
        e for e in glossary
        if e not in exact and e not in partial and q in _normalize(e["definition"])
    ]
    hits = (exact + partial + in_definition)[:MAX_RESULTS]

    if not hits:
        return f"用語集に「{query}」は見つかりませんでした。"
    return json.dumps(
        [
            {
                "term": e["term"],
                "lecture": e["lecture"],
                "definition": e["definition"],
                "related": e["related"],
            }
            for e in hits
        ],
        ensure_ascii=False,
    )


def get_lecture_summary(lecture: int) -> str:
    """指定した回（1始まりの整数）の講義の要点を返す。

    「第3回では何を学ぶ？」のように、回の内容や関係を聞かれたときに使う。
    """
    path = DATA_DIR / "lectures" / f"{lecture:02d}.md"
    if not path.exists():
        available = sorted(p.stem for p in (DATA_DIR / "lectures").glob("*.md"))
        return f"第{lecture}回の要点はまだありません。用意されている回: {', '.join(available)}"
    return path.read_text(encoding="utf-8")



def make_quiz(lecture: int, count: int = 3, include_answers: bool = False) -> str:
    """指定回の用語集から理解確認クイズを作る（lecture: 1〜7、count: 1〜10）。

    範囲外の引数や、その回に用語がない場合は、モデルが利用者へ説明できるJSONエラーを返す。
    include_answers=True の場合だけ、採点用の正解と解説を含める。
    """
    if isinstance(lecture, bool) or not isinstance(lecture, int) or not 1 <= lecture <= 7:
        return json.dumps({
            "error": "invalid_lecture",
            "message": "入力エラー: lecture は1〜7の整数で指定してください。",
        }, ensure_ascii=False)
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 10:
        return json.dumps({
            "error": "invalid_count",
            "message": "入力エラー: count は1〜10の整数で指定してください。",
        }, ensure_ascii=False)
    if not isinstance(include_answers, bool):
        return json.dumps({
            "error": "invalid_include_answers",
            "message": "入力エラー: include_answers は true または false で指定してください。",
        }, ensure_ascii=False)

    entries = sorted(
        (entry for entry in load_glossary() if entry["lecture"] == lecture),
        key=lambda entry: entry["id"],
    )
    available_lectures = sorted({entry["lecture"] for entry in load_glossary()})
    if not entries:
        available = ", ".join(str(number) for number in available_lectures)
        return json.dumps({
            "error": "no_terms",
            "message": f"第{lecture}回の用語は用語集に登録されていません。利用可能な回: {available}。",
        }, ensure_ascii=False)

    questions = []
    for number, entry in enumerate(entries[:count], start=1):
        item = {
            "number": number,
            "question": "次の説明に当てはまる講座用語を答えてください。\\n" + entry["definition"],
            "category": entry.get("category", ""),
        }
        if include_answers:
            item["answer"] = entry["term"]
            item["explanation"] = entry["definition"]
            item["related"] = entry["related"]
        questions.append(item)

    return json.dumps({
        "lecture": lecture,
        "requested_count": count,
        "generated_count": len(questions),
        "include_answers": include_answers,
        "questions": questions,
    }, ensure_ascii=False)


def search_materials(query: str) -> str:
    """第1〜3回の本講義資料を検索し、関連ページの本文・タイトル・ページ番号を返す。

    queryに調べたい内容を指定する。
    """
    from google.genai.errors import APIError
    import sqlite3
    from app.retrieval import search

    try:
        return json.dumps({"results": search(query)}, ensure_ascii=False)
    except (ValueError, FileNotFoundError, sqlite3.Error) as e:
        return json.dumps({"error": str(e), "results": []}, ensure_ascii=False)
    except APIError as e:
        return json.dumps({"error": api_error_message(e.code), "results": []}, ensure_ascii=False)


def browse_tree(node_id: str | None = None) -> str:
    """目次とページの先頭文を返す。ページIDを指定すると全文を返す。

    最初はnode_idを省略する。続いて返されたIDを指定して目次をたどる。
    """
    from app.retrieval import browse_tree as browse

    try:
        return json.dumps(browse(node_id), ensure_ascii=False)
    except (ValueError, OSError) as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False)


def search_graph(query: str) -> str:
    """資料を検索し、前後ページ・共通用語をたどって関連ページの本文と引用情報を返す。

    queryに調べたい内容を指定する。
    """
    import sqlite3
    from google.genai.errors import APIError
    from app.retrieval import search_graph as search

    try:
        return json.dumps(search(query), ensure_ascii=False)
    except (ValueError, OSError, sqlite3.Error) as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False)
    except APIError as e:
        return json.dumps({"error": api_error_message(e.code)}, ensure_ascii=False)

def search_graph_weighted(query: str) -> str:
    """用語の希少度・クエリ一致・関係種別を重み付けしたGraph検索で、根拠候補を返す。

    章をまたぐ質問や、複数の関連概念を比較する質問で使用する。
    """
    import sqlite3
    from google.genai.errors import APIError
    from app.retrieval import search_graph_weighted as retrieve

    try:
        return json.dumps(retrieve(query), ensure_ascii=False)
    except (ValueError, OSError, sqlite3.Error) as e:
        return json.dumps({"error": str(e), "seeds": [], "expanded": []}, ensure_ascii=False)
    except APIError as e:
        return json.dumps({"error": api_error_message(e.code), "seeds": [], "expanded": []}, ensure_ascii=False)

