"""引用元の照合を、生成モデルやAPIキーなしで検証する。

自然言語の意味的な正しさではなく、引用した全 (回, ページ) の来歴を検査する。
"""

import pytest

from app import gate


@pytest.mark.parametrize(
    ("answer", "retrieved"),
    [
        ("元の重みは固定します（第2回・PDF p.52）", {(2, 52)}),
        ("Lecture 2 · PDF p.52", {(2, 52)}),
        ("第 2 回 PDF p. 51, p. 52", {(2, 51), (2, 52)}),
        ("第2回・PDF p.51、52，p.53", {(2, 51), (2, 52), (2, 53)}),
        ("第2回・PDF p.52, p.52", {(2, 52)}),
        ("第2回・PDF p.51, PDF p.52", {(2, 51), (2, 52)}),
        ("第2回・PDF p.52、第3回・PDF p.39", {(2, 52), (3, 39)}),
        ("第2回・PDF p.52 と Lecture 3 · PDF p.52", {(2, 52), (3, 52)}),
        ("第2回・PDF p.51-53", {(2, 51), (2, 52), (2, 53)}),
        ("Lecture 2 · PDF p.51–p.53, p.55", {(2, 51), (2, 52), (2, 53), (2, 55)}),
        ("第2回・PDF p.51〜53", {(2, 51), (2, 52), (2, 53)}),
    ],
)
def test_all_cited_pages_were_retrieved(answer, retrieved):
    checks = gate.check_answer(answer, ["search_materials"], [], 2, retrieved)
    assert all(checks.values())


@pytest.mark.parametrize(
    ("answer", "retrieved"),
    [
        ("第2回・PDF p.99", {(2, 52)}),
        ("Lecture 2 · PDF p.99", {(2, 52)}),
        ("第2回・PDF p.51, p.99", {(2, 51)}),
        ("第2回・PDF p.51、99", {(2, 51)}),
        ("第2回・PDF p.52", {(3, 52)}),
        ("第2回・PDF p.52 と 第3回・PDF p.99", {(2, 52), (3, 39)}),
        # 両端が取得済みでも、範囲の途中が未取得なら合格させない。
        ("第2回・PDF p.51–53", {(2, 51), (2, 53)}),
        ("第2回・PDF p.52", set()),
        ("第2回・PDF p.52, p.invalid", {(2, 52)}),
        ("第2回・PDF p.52, 第3回・PDF p.invalid", {(2, 52)}),
        ("第2回・PDF p.52 / p.99", {(2, 52)}),
        ("第2回・PDF p.52, PDF p.99", {(2, 52)}),
        ("第2回・PDF p.52; p.invalid", {(2, 52)}),
        ("第2回・PDF p.52 / p.invalid", {(2, 52)}),
        ("第2回・PDF p.52 and p.99", {(2, 52)}),
        ("第2回・PDF p.53-51", {(2, 51), (2, 52), (2, 53)}),
        ("第2回・PDF p.51-52-53", {(2, 51), (2, 52), (2, 53)}),
        ("第2回・PDF p.52-999999999", {(2, 52)}),
        ("第2回・PDF p.0", {(2, 0)}),
    ],
)
def test_missing_or_invalid_page_cannot_pass(answer, retrieved):
    checks = gate.check_answer(answer, ["search_materials"], [], 2, retrieved)
    assert not checks["cited_pages"]
    assert not all(checks.values())


@pytest.mark.parametrize("answer", ["", "元の重みは固定します。", "p.52 を参照"])
def test_no_citation_is_not_a_vacuous_success(answer):
    checks = gate.check_answer(answer, ["search_materials"], [], 2, {(2, 52)})
    assert not checks["citation"]
    assert not checks["cited_pages"]


def test_new_rule_catches_a_failure_the_original_four_rules_missed():
    checks = gate.check_answer("第2回・PDF p.52, p.99", ["search_materials"], [], 2, {(2, 52)})
    assert all(checks[name] for name in ("citation", "searched", "no_search_error", "expected_lecture"))
    assert not checks["cited_pages"]


def test_valid_citation_does_not_override_search_failure():
    checks = gate.check_answer("第2回・PDF p.52", [], ["retrieval failed"], 2, {(2, 52)})
    assert checks["cited_pages"]
    assert not checks["searched"]
    assert not checks["no_search_error"]
    assert not all(checks.values())


def test_original_citation_keeps_single_lecture_capture():
    assert gate.CITATION.findall("第2回・PDF p.52 と 第3回・PDF p.39") == ["2", "3"]


def test_rule_change_is_distinct_from_eval_set_change():
    assert gate.changed_categories({"gate_rules_sha": "new"}, {"gate_rules_sha": "old"}) == [
        "物差し（判定コード）"
    ]
    # 古いベースラインには規則コードのハッシュがない。上書きせず差分として見せる。
    assert gate.changed_categories({"gate_rules_sha": "new"}, {}) == ["物差し（判定コード）"]


def test_summary_separates_citation_presence_from_page_provenance():
    records = []
    for answer in ("第2回・PDF p.52", "第2回・PDF p.99"):
        checks = gate.check_answer(answer, ["search_materials"], [], 2, {(2, 52)})
        records.append({
            "checks": checks, "passed": all(checks.values()), "requests": 2, "searches": 1,
            "latency_sec": 1.0, "input_tokens": 10, "output_tokens": 5, "cost_usd": None,
        })
    summary = gate.summarize([[records[0]], [records[1]]])
    assert summary["citation_rate"] == 1.0
    assert summary["cited_pages_rate"] == 0.5
    assert summary["pass_rate"] == 0.5
    assert summary["cited_pages_rate_std"] == pytest.approx(2 ** -0.5)
