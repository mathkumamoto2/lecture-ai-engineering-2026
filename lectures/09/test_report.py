"""第9回の集計を、教材・API・実測データに依存せず検証する。"""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from report import report


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.questions = [
            {"id": f"Q{i:02}", "group": "試験", "question": f"設問{i}", "source": "出典", "criteria": "要点"}
            for i in range(1, 21)
        ]
        self.rows = [
            {
                "id": q["id"],
                "phase": phase,
                "seconds": "1.1",
                "input_tokens": 100,
                "output_tokens": 20,
                "keyword_calls": 1,
                "keyword_hits": k,
                "vector_calls": 0,
                "vector_hits": 0,
                "accepted": 1,
                "rejected": 0,
                "grade": "○",
                "category": "OK",
                "note": "検証用",
                "model": "test",
                "prompt": "a" * 12,
                "index_sha256": "b" * 64,
            }
            for q in self.questions
            for phase, k in [("before", 5), ("after", 3)]
        ]

    def render(self):
        (self.folder / "questions.json").write_text(json.dumps(self.questions), encoding="utf-8")
        with (self.folder / "evidence.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=self.rows[0].keys())
            writer.writeheader()
            writer.writerows(self.rows)
        return report(self.folder)

    def test_orders_by_question_and_detects_swapped_failures(self):
        self.rows[0].update(grade="×", category="検索漏れ")
        self.rows[3].update(grade="×", category="要点不足", input_tokens=40)
        self.rows.reverse()
        output = self.render()
        self.assertIn("合計トークン | 2400 | 2340 | 2.5%", output)
        self.assertIn("秒数合計 | 22.0 | 22.0", output)
        self.assertIn("新たに×になった設問は Q02", output)
        self.assertIn("検索漏れ | 1 | 0", output)
        self.assertIn("要点不足 | 0 | 1", output)
        self.assertIn("発展の判定条件を満たした", output)

    def test_rejects_tradeoff_and_tie(self):
        self.assertIn("発展の判定条件を満たさなかった", self.render())
        self.rows[1].update(grade="×", category="検索漏れ", seconds="0.1", input_tokens=2)
        self.assertIn("発展の判定条件を満たさなかった", self.render())

    def test_no_search_and_time_only_gain(self):
        self.rows[5]["seconds"] = "0.4"
        for row in self.rows:
            row.update(keyword_calls=0, keyword_hits=0, accepted=0, rejected=1)
        output = self.render()
        self.assertIn("発展の判定条件を満たした", output)
        self.assertIn("キーワード取得件数／回 | — | —", output)

    def test_rejects_missing_or_duplicate_pairs(self):
        dropped = self.rows.pop()
        with self.assertRaises(ValueError):
            self.render()
        self.rows.append(self.rows[0])
        with self.assertRaises(ValueError):
            self.render()
        self.rows[-1] = dropped
        self.questions[0]["question"] = self.questions[1]["question"]
        with self.assertRaises(ValueError):
            self.render()

    def test_rejects_mismatches_and_impossible_observations(self):
        original = self.rows[1]
        for changes in [
            {"id": "Q21"},
            {"phase": "other"},
            {"prompt": "f" * 12},
            {"index_sha256": "c" * 64},
            {"model": "other"},
            {"input_tokens": -1},
            {"output_tokens": "1.5"},
            {"seconds": "NaN"},
            {"seconds": "-0.1"},
            {"grade": "？"},
            {"grade": "△"},
            {"category": "取得漏れ"},
            {"note": " "},
            {"keyword_hits": 4},
            {"vector_calls": 1, "vector_hits": 6},
            {"accepted": 4},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.rows[1] = original | changes
                self.render()


if __name__ == "__main__":
    unittest.main()
