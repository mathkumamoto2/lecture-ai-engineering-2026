"""第5回 発展: 重み付きGraph探索の決定性と関係種別を検証する。"""

import pytest

from app.retrieval import _rank_weighted_graph_candidates, search_graph_weighted


@pytest.fixture
def graph_fixture():
    pages = [
        {"page_id": "p1", "title": "seed", "content": "seed page", "page": 1},
        {"page_id": "p2", "title": "rare term target", "content": "rare", "page": 2},
        {"page_id": "p3", "title": "common target", "content": "common", "page": 3},
        {"page_id": "p4", "title": "adjacent target", "content": "adjacent", "page": 4},
        {"page_id": "p5", "title": "related target", "content": "related", "page": 5},
    ]
    nodes = [
        {"id": page["page_id"], "kind": "page", "title": page["title"]}
        for page in pages
    ] + [
        {"id": "term:rare", "kind": "term", "title": "LoRA", "aliases": ["Low-Rank Adaptation"]},
        {"id": "term:common", "kind": "term", "title": "基盤モデル", "aliases": ["model"]},
        {"id": "term:related", "kind": "term", "title": "QLoRA", "aliases": ["Quantized LoRA"]},
    ]
    edges = [
        {"source": "p1", "target": "term:rare", "relation": "mentions"},
        {"source": "p1", "target": "term:common", "relation": "mentions"},
        {"source": "p2", "target": "term:rare", "relation": "mentions"},
        {"source": "p3", "target": "term:common", "relation": "mentions"},
        {"source": "p4", "target": "term:common", "relation": "mentions"},
        {"source": "p1", "target": "p4", "relation": "next_page"},
        {"source": "term:rare", "target": "term:related", "relation": "related_term"},
        {"source": "p5", "target": "term:related", "relation": "mentions"},
    ]
    return pages, {"nodes": nodes, "edges": edges}


def test_weighted_graph_prefers_query_matched_shared_term(graph_fixture):
    pages, graph = graph_fixture
    result = _rank_weighted_graph_candidates(
        query="LoRA",
        seeds=[{"page_id": "p1", "distance": 0.1}],
        pages=pages,
        graph=graph,
        max_results=5,
    )

    expanded_ids = [item["page_id"] for item in result["expanded"]]
    assert expanded_ids[0] == "p2"
    assert "p4" in expanded_ids
    assert "next_page" in next(item for item in result["expanded"] if item["page_id"] == "p4")["relations"]


def test_weighted_graph_uses_related_term_path(graph_fixture):
    pages, graph = graph_fixture
    # QLoRAをクエリに含めるとp5への直接一致経路が生じるため、related_term経路だけを検証する。
    result = _rank_weighted_graph_candidates(
        query="LoRA",
        seeds=[{"page_id": "p1", "distance": 0.1}],
        pages=pages,
        graph=graph,
        max_results=5,
    )

    related = next(item for item in result["expanded"] if item["page_id"] == "p5")
    assert related["hops"] == 3
    assert "related_term" in related["relations"]
    assert [node["id"] for node in related["path"]] == [
        "p1", "term:rare", "term:related", "p5"
    ]


def test_weighted_graph_deduplicates_candidates_and_is_deterministic(graph_fixture):
    pages, graph = graph_fixture
    kwargs = {
        "query": "LoRA",
        "seeds": [{"page_id": "p1", "distance": 0.1}],
        "pages": pages,
        "graph": graph,
        "max_results": 5,
    }
    first = _rank_weighted_graph_candidates(**kwargs)
    second = _rank_weighted_graph_candidates(**kwargs)
    first_ids = [item["page_id"] for item in first["expanded"]]
    assert len(first_ids) == len(set(first_ids))
    assert first == second


def test_weighted_graph_rejects_empty_query():
    with pytest.raises(ValueError, match="検索語が空"):
        search_graph_weighted(" ")
