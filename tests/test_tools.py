"""ツールのテスト（LLMもAPIキーも使わない）。"""

import json

from app import tools


def test_glossary_ids_are_unique_and_related_links_exist():
    terms = tools.load_glossary()
    ids = [t["id"] for t in terms]
    assert len(ids) == len(set(ids))
    for t in terms:
        for r in t["related"]:
            assert r in ids, f"{t['id']} の related に存在しない id: {r}"


def test_search_finds_term_by_name_and_alias():
    for query in ["LoRA", "lora", "Low-Rank Adaptation"]:
        hits = json.loads(tools.search_glossary(query))
        assert hits[0]["term"] == "LoRA", query


def test_search_finds_course_specific_term():
    hits = json.loads(tools.search_glossary("lecNN-start"))
    assert hits[0]["term"] == "lecNN-start タグ"


def test_search_limits_number_of_results():
    hits = json.loads(tools.search_glossary("エージェント"))
    assert 1 <= len(hits) <= tools.MAX_RESULTS


def test_search_reports_not_found():
    assert "見つかりませんでした" in tools.search_glossary("存在しない用語xyz")


def test_lecture_summary():
    assert "エージェント" in tools.get_lecture_summary(3)
    assert "まだありません" in tools.get_lecture_summary(99)


def test_default_question_of_lecture1_is_answerable_from_glossary():
    """第1回の既定の質問（app.ask）は、第3回のエージェントが用語集で正しく答えられること。"""
    from app.ask import DEFAULT_QUESTION

    assert "3レベル" in DEFAULT_QUESTION
    hits = json.loads(tools.search_glossary("3レベル"))
    assert hits[0]["term"] == "宿題の3レベル"

def test_make_quiz_returns_deterministic_questions_and_optional_answer_key():
    quiz = json.loads(tools.make_quiz(lecture=6, count=2))
    assert quiz["lecture"] == 6
    assert quiz["generated_count"] == 2
    assert all("question" in item and "answer" not in item for item in quiz["questions"])
    assert "\n" in quiz["questions"][0]["question"]

    with_answers = json.loads(tools.make_quiz(lecture=6, count=2, include_answers=True))
    assert all(item["answer"] and item["explanation"] for item in with_answers["questions"])


def test_make_quiz_reports_out_of_range_arguments():
    lecture_error = json.loads(tools.make_quiz(lecture=99))
    count_error = json.loads(tools.make_quiz(lecture=1, count=0))
    assert lecture_error["error"] == "invalid_lecture"
    assert "1〜7" in lecture_error["message"]
    assert count_error["error"] == "invalid_count"
    assert "1〜10" in count_error["message"]
    assert json.loads(tools.make_quiz(lecture=True))["error"] == "invalid_lecture"
    assert json.loads(tools.make_quiz(lecture=1, count=True))["error"] == "invalid_count"


def test_make_quiz_reports_lecture_without_glossary_terms():
    result = json.loads(tools.make_quiz(lecture=5))
    assert result["error"] == "no_terms"
    assert "第5回" in result["message"]

