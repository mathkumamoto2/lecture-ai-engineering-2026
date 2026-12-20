"""公開した数値だけから順位・打ち切り・到達ページの一致を検査する。"""

import csv
import json
import unittest
from types import SimpleNamespace

from query_vectors import queries, validate
from replay import EVIDENCE, HERE, metrics


class ReplayTests(unittest.TestCase):
    def test_hidden_alternative_and_duplicate_results(self):
        a = SimpleNamespace(block_id="a", content="あいう")
        b = SimpleNamespace(block_id="b", content="え")
        self.assertEqual(metrics([a, b, a], {"1:2"}, {"a": "1:2"}), (3, 7, "1:2"))
        self.assertEqual(metrics([b], {"1:2"}, {"a": "1:2"}), (1, 1, ""))

    def test_query_cache_fails_on_missing_or_invalid_vector(self):
        vectors = {term: [1.0] * 768 for term in queries()}
        validate(vectors)
        term = next(iter(vectors))
        for v in ([1] * 767, [0] * 768, [float("nan")] * 768):
            with self.assertRaises(ValueError):
                validate(vectors | {term: v})
        del vectors[term]
        with self.assertRaises(ValueError):
            validate(vectors)

    def test_rank_cutoff_agrees_with_replay(self):
        targets = json.loads((HERE / "official_pages.json").read_text(encoding="utf-8"))
        traces = [
            json.loads(line)
            for line in (HERE / "retrieval.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        calls = {(r["id"], r["phase"]): r["calls"] for r in traces}
        self.assertEqual(len(calls), 40)
        with EVIDENCE.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                tools = [c[0] for c in calls.pop((r["id"], r["query_set"]))]
                self.assertEqual(tools.count("keyword_search"), int(r["keyword"]))
                self.assertEqual(tools.count("vector_search"), int(r["vector"]))
                refs = set(targets[r["id"]])
                self.assertEqual(refs, set(r["refs"].split()))
                expected = {3: set(), 5: set()}
                for item in r["ref_ranks"].split():
                    pos, ref = item.split("=")
                    n, rank = map(int, pos.split("."))
                    self.assertIn(ref, refs)
                    self.assertTrue(1 <= n <= len(tools) and 1 <= rank <= 5)
                    expected[5].add(ref)
                    if rank <= 3 or tools[n - 1] == "vector_search":
                        expected[3].add(ref)
                for k, pages in expected.items():
                    self.assertEqual(pages, set(r[f"refs{k}"].split()))
                    limit = k * int(r["keyword"]) + 5 * int(r["vector"])
                    self.assertTrue(len(pages) <= int(r[f"hits{k}"]) <= limit)
                self.assertLessEqual(int(r["chars3"]), int(r["chars5"]))
        self.assertFalse(calls)
