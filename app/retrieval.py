"""第5回: ページ単位のベクトル検索。"""

import argparse
import json
import math
import re
import sqlite3
from contextlib import contextmanager
from collections import defaultdict, deque
from pathlib import Path

from google import genai
from google.genai import types
from pydantic_ai.exceptions import ModelHTTPError
import sqlite_vec

from app.config import (
    EMBEDDING_DIMENSIONS, EMBEDDING_MAX_TOKENS, EMBEDDING_MODEL,
    RAG_DB, RAG_DOCUMENT_IDS, RAG_SOURCE, RAG_TOP_K, RAG_TREE, get_api_key,
    RAG_GRAPH, GRAPH_START_K, GRAPH_HOPS, GRAPH_MAX_RESULTS,
)


def get_all_materials() -> str:
    """全資料を、講義・章・ページの情報付きで1つの文字列にまとめる。"""
    documents = json.loads(RAG_SOURCE.read_text(encoding="utf-8"))
    return "\n\n".join(
        f"資料: {document['id']} / {document['title']}\n"
        f"章: {section['section']}\n"
        f"ページ: PDF p.{page['page']} / {page['title']}\n{page['content']}"
        for document in documents
        for section in document["content"]
        for page in section["content"]
    )

def load_pages(source: Path = RAG_SOURCE) -> list[dict]:
    """資料→章→ページのJSONを、対象資料のページ一覧に変換する。"""
    documents = json.loads(source.read_text(encoding="utf-8"))
    pages = []
    for document in documents:
        if document["id"] not in RAG_DOCUMENT_IDS:
            continue
        for section in document["content"]:
            for page in section["content"]:
                pages.append({"page_id": page["id"], "document_id": document["id"],
                              "lecture": int(document["id"][3:5]), "document_title": document["title"],
                              "section": section["section"], "title": page["title"],
                              "page": page["page"], "content": page["content"]})
    return pages


def browse_tree(node_id: str | None = None) -> dict:
    """直下のページは先頭文、指定したページ自身は全文を返す。"""
    tree = json.loads(RAG_TREE.read_text(encoding="utf-8"))
    tree["children"] = [node for node in tree["children"] if node["id"] in RAG_DOCUMENT_IDS]
    node_id = node_id or tree["id"]
    pages = {page["page_id"]: page for page in load_pages(RAG_SOURCE)}

    def describe(node, full=False):
        info = {key: node[key] for key in ("id", "kind", "title")}
        if node["kind"] == "page":
            info.update({key: value for key, value in pages[node["id"]].items() if key != "page_id"})
            if not full:
                info["content"] = re.split(r"(?<=[。！？])|\n", info["content"].strip(), maxsplit=1)[0]
        return info

    remaining = [tree]
    while remaining:
        node = remaining.pop()
        if node["id"] == node_id:
            return {
                "node": describe(node, full=True),
                "children": [describe(child) for child in node.get("children", [])],
            }
        remaining.extend(node.get("children", []))
    raise ValueError("対象の目次ノードが見つかりません。")


def read_page(page_id: str) -> dict:
    """第1〜3回の本講義から、指定した1ページの本文と引用情報を返す。"""
    for page in load_pages(RAG_SOURCE):
        if page["page_id"] == page_id:
            return page
    raise ValueError("対象のページが見つかりません。")


def normalized_vector(values: list[float]) -> list[float]:
    """ベクトルの長さを1に揃える。"""
    norm = math.hypot(*values)
    if norm == 0:
        raise ValueError("埋め込みがゼロベクトルです。")
    return [value / norm for value in values]


def embed_text(text: str, task_type: str) -> list[float]:
    """Geminiで文章を埋め込む。入力上限を超えた場合は切り捨てず停止する。"""
    with genai.Client(api_key=get_api_key()) as client:
        count = client.models.count_tokens(model=EMBEDDING_MODEL, contents=text).total_tokens
        if count is None or count > EMBEDDING_MAX_TOKENS:
            raise ValueError(f"埋め込み入力が上限を超えるか計測不能です: {count} tokens。")
        response = client.models.embed_content(
            model=EMBEDDING_MODEL, contents=text,
            config=types.EmbedContentConfig(task_type=task_type, output_dimensionality=EMBEDDING_DIMENSIONS),
        )
    embedding = response.embeddings[0]
    if embedding.statistics and embedding.statistics.truncated:
        raise ValueError("埋め込みAPIが本文を切り捨てました。")
    return normalized_vector(embedding.values)


@contextmanager
def open_index(path: Path):
    """既存の検索DBを読み取り専用で開き、終了時に閉じる。"""
    if not path.is_file():
        raise FileNotFoundError("検索DBがありません。")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        db.row_factory = sqlite3.Row
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        db.enable_load_extension(False)
        yield db
    finally:
        db.close()


def search(query: str) -> list[dict]:
    """質問を埋め込み、近いページを最大RAG_TOP_K件返す。"""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("検索語が空です。")
    with open_index(RAG_DB) as db:
        vector = embed_text(query.strip(), "RETRIEVAL_QUERY")
        rows = db.execute("""
            SELECT page_id, document_id, lecture, document_title, section, title, page, content,
                   vec_distance_cosine(embedding, ?) AS distance
            FROM chunks ORDER BY distance, page_id LIMIT ?
        """, (sqlite_vec.serialize_float32(vector), RAG_TOP_K))
        return [dict(row) for row in rows]


def search_graph(query: str) -> dict:
    """ベクトル検索を入口に、前後ページと共通用語で候補を広げる。"""
    pages = {page["page_id"]: page for page in load_pages(RAG_SOURCE)}
    graph = json.loads(RAG_GRAPH.read_text(encoding="utf-8"))
    nodes = {node["id"]: node for node in graph["nodes"]
             if node["kind"] == "term" or node["id"] in pages}
    adjacent = defaultdict(set)
    for edge in graph["edges"]:
        a, b = edge["source"], edge["target"]
        if edge["relation"] in ("next_page", "mentions") and a in nodes and b in nodes:
            adjacent[a].add(b)
            adjacent[b].add(a)

    seeds = [hit for hit in search(query) if hit["page_id"] in pages][:min(GRAPH_START_K, GRAPH_MAX_RESULTS)]
    seed_ids = {seed["page_id"] for seed in seeds}
    results, candidates = [], {}
    for rank, seed in enumerate(seeds):
        root = seed["page_id"]
        results.append({**pages[root], "distance": seed["distance"], "hops": 0,
                        "path": [{"id": root, "title": pages[root]["title"]}]})
        queue = deque([(root, [root])])
        visited = {root}
        while queue:
            current, path = queue.popleft()
            if len(path) - 1 >= GRAPH_HOPS:
                continue
            # 同じ深さなら、接続先が少ない用語からたどる。
            neighbors = sorted(adjacent[current], key=lambda n: (len(adjacent[n]), n))
            for neighbor in neighbors:
                if neighbor in visited:
                    continue
                visited.add(neighbor)
                route = path + [neighbor]
                queue.append((neighbor, route))
                if neighbor not in pages or neighbor in seed_ids:
                    continue
                frequency = max((len(adjacent[n]) for n in route if nodes[n]["kind"] == "term"), default=0)
                priority = (len(route) - 1, frequency, rank, neighbor)
                candidate = {**pages[neighbor], "hops": len(route) - 1,
                             "path": [{"id": n, "title": nodes[n]["title"]} for n in route]}
                if neighbor not in candidates or priority < candidates[neighbor][0]:
                    candidates[neighbor] = (priority, candidate)
    expanded = [candidate for _, candidate in sorted(candidates.values())]
    return {"seeds": results, "expanded": expanded[:max(0, GRAPH_MAX_RESULTS - len(results))],
            "max_hops": GRAPH_HOPS}


def _graph_text_key(text: str) -> str:
    """Graph の用語名・別名を照合するため、空白を除いて小文字化する。"""
    return re.sub(r"\s+", "", str(text)).casefold()


def _rank_weighted_graph_candidates(
    query: str,
    seeds: list[dict],
    pages: list[dict],
    graph: dict,
    max_results: int,
) -> dict:
    """型付きエッジと用語の希少度を使い、Graph候補を決定的に再ランキングする。

    mentions: page -> term -> page（2 hop）
    related_term: page -> term -> related_term -> page（3 hop）
    next_page: page -> adjacent page（1 hop）

    用語の文書頻度が高いほど IDF を下げ、汎用語だけで候補が増えすぎるのを防ぐ。
    """
    page_by_id = {page["page_id"]: page for page in pages}
    nodes = {
        node["id"]: node
        for node in graph.get("nodes", [])
        if node.get("kind") == "term" or node.get("id") in page_by_id
    }
    term_nodes = {node_id: node for node_id, node in nodes.items() if node.get("kind") == "term"}

    page_terms: dict[str, set[str]] = defaultdict(set)
    term_pages: dict[str, set[str]] = defaultdict(set)
    page_neighbors: dict[str, set[str]] = defaultdict(set)
    related_terms: dict[str, set[str]] = defaultdict(set)

    for edge in graph.get("edges", []):
        source, target, relation = edge.get("source"), edge.get("target"), edge.get("relation")
        if relation == "mentions":
            if source in page_by_id and target in term_nodes:
                page_terms[source].add(target)
                term_pages[target].add(source)
            elif target in page_by_id and source in term_nodes:
                page_terms[target].add(source)
                term_pages[source].add(target)
        elif relation == "next_page" and source in page_by_id and target in page_by_id:
            page_neighbors[source].add(target)
            page_neighbors[target].add(source)
        elif relation == "related_term" and source in term_nodes and target in term_nodes:
            related_terms[source].add(target)
            related_terms[target].add(source)

    query_key = _graph_text_key(query)
    query_matched_terms = set()
    for term_id, node in term_nodes.items():
        labels = [node.get("title", ""), *node.get("aliases", [])]
        if any(
            len(label_key) >= 2 and label_key in query_key
            for label in labels
            if (label_key := _graph_text_key(label))
        ):
            query_matched_terms.add(term_id)

    page_count = max(len(page_by_id), 1)

    def inverse_document_frequency(term_id: str) -> float:
        document_frequency = len(term_pages.get(term_id, ()))
        return math.log((page_count + 1) / (document_frequency + 1)) + 1.0

    def node_title(node_id: str) -> str:
        return nodes.get(node_id, {}).get("title") or page_by_id.get(node_id, {}).get("title", node_id)

    seed_results = []
    seed_ids = set()
    for rank, seed in enumerate(seeds[:max_results]):
        page_id = seed.get("page_id")
        if page_id not in page_by_id or page_id in seed_ids:
            continue
        seed_ids.add(page_id)
        try:
            distance = max(float(seed.get("distance", rank)), 0.0)
        except (TypeError, ValueError):
            distance = float(rank)
        seed_strength = 1.0 / (1.0 + distance)
        seed_results.append({
            **page_by_id[page_id],
            "distance": seed.get("distance"),
            "hops": 0,
            "graph_score": round(seed_strength, 6),
            "path": [{"id": page_id, "title": node_title(page_id)}],
            "relations": ["vector_seed"],
            "matched_terms": [],
        })

    candidates: dict[str, dict] = {}

    def add_candidate(
        page_id: str,
        score: float,
        hops: int,
        path_ids: tuple[str, ...],
        relation: str,
        matched_term_ids: tuple[str, ...] = (),
    ) -> None:
        if page_id not in page_by_id or page_id in seed_ids:
            return
        candidate = candidates.setdefault(page_id, {
            "score": 0.0,
            "best_path_score": -1.0,
            "hops": hops,
            "path": [],
            "relations": set(),
            "matched_terms": set(),
            "seen_paths": set(),
        })
        if path_ids not in candidate["seen_paths"]:
            candidate["score"] += score
            candidate["seen_paths"].add(path_ids)
        if score > candidate["best_path_score"]:
            candidate["best_path_score"] = score
            candidate["path"] = [
                {"id": node_id, "title": node_title(node_id)}
                for node_id in path_ids
            ]
        candidate["hops"] = min(candidate["hops"], hops)
        candidate["relations"].add(relation)
        candidate["matched_terms"].update(node_title(term_id) for term_id in matched_term_ids)

    # クエリ中に明示された用語は、ベクトルseed外のページにも直接反映する。
    for term_id in sorted(query_matched_terms):
        direct_score = 0.75 * inverse_document_frequency(term_id)
        for page_id in sorted(term_pages.get(term_id, ())):
            add_candidate(
                page_id, direct_score, 1, (term_id, page_id),
                "query_term", (term_id,),
            )

    for seed in seed_results:
        root = seed["page_id"]
        seed_strength = 1.0 / (1.0 + max(float(seed.get("distance") or 0.0), 0.0))

        # 1 hop: 隣接ページ。文脈補完には使うが、意味的な関連性は弱く評価する。
        for neighbor in sorted(page_neighbors.get(root, ())):
            add_candidate(
                neighbor, seed_strength * 0.20, 1, (root, neighbor),
                "next_page",
            )

        # 2 hop: seedページと同じ用語を参照するページ。
        for term_id in sorted(page_terms.get(root, ())):
            query_boost = 1.35 if term_id in query_matched_terms else 1.0
            shared_score = seed_strength * inverse_document_frequency(term_id) * query_boost
            for neighbor in sorted(term_pages.get(term_id, ())):
                add_candidate(
                    neighbor, shared_score, 2, (root, term_id, neighbor),
                    "shared_term", (term_id,),
                )

            # 3 hop: 関連用語を経由するページ。直接共有より低い重みを与える。
            for related_id in sorted(related_terms.get(term_id, ())):
                related_boost = 1.35 if related_id in query_matched_terms else 1.0
                related_score = (
                    seed_strength
                    * 0.55
                    * inverse_document_frequency(related_id)
                    * related_boost
                )
                for neighbor in sorted(term_pages.get(related_id, ())):
                    add_candidate(
                        neighbor, related_score, 3,
                        (root, term_id, related_id, neighbor),
                        "related_term", (term_id, related_id),
                    )

    expanded = []
    for page_id, candidate in candidates.items():
        expanded.append({
            **page_by_id[page_id],
            "graph_score": round(candidate["score"], 6),
            "hops": candidate["hops"],
            "path": candidate["path"],
            "relations": sorted(candidate["relations"]),
            "matched_terms": sorted(candidate["matched_terms"]),
        })
    expanded.sort(key=lambda item: (-item["graph_score"], item["hops"], item["page_id"]))

    return {
        "seeds": seed_results,
        "expanded": expanded[:max(0, max_results - len(seed_results))],
        "max_hops": 3,
        "ranking_method": "query-aware IDF-weighted typed-edge expansion",
    }


def search_graph_weighted(query: str) -> dict:
    """ベクトル検索を入口に、IDF・クエリ一致・関係種別でGraph候補を再ランキングする。

    既存 search_graph の比較用ベースラインは変更しない。
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("検索語が空です。")
    pages = load_pages(RAG_SOURCE)
    graph = json.loads(RAG_GRAPH.read_text(encoding="utf-8"))
    seeds = search(query.strip())[:min(GRAPH_START_K, GRAPH_MAX_RESULTS)]
    return _rank_weighted_graph_candidates(
        query=query.strip(),
        seeds=seeds,
        pages=pages,
        graph=graph,
        max_results=GRAPH_MAX_RESULTS,
    )



def run_full_context(agent, question: str, model, instructions: str, prompt_template: str):
    """全資料を一括投入し、検索ツールを使わずに回答する。"""
    prompt = prompt_template.format(materials=get_all_materials(), question=question)
    print(f"[full-context] 入力{len(prompt):,}文字")
    try:
        with agent.override(tools=[], instructions=instructions):
            return agent.run_sync(prompt, model=model)
    except ModelHTTPError as e:
        print(f"[full-context] APIエラー HTTP {e.status_code}: {e.body}")
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="エージェントを使わず、講義資料の検索だけを実行する")
    parser.add_argument("query", help="調べたい内容")
    args = parser.parse_args()
    for i, result in enumerate(search(args.query), 1):
        print(f"\n{'=' * 60}\n検索結果 {i}\n{'=' * 60}")
        print(f"講義: {result['document_title']}")
        print(f"章: {result['section']}")
        print(f"タイトル: {result['title']}")
        print(f"ページ: {result['page']}")
        print(f"\n{result['content']}")
