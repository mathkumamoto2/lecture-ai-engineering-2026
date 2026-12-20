"""同じ検索語で返却上限を変えたときの、根拠の残り方を確認する。"""
import unittest

from audit import inspect_calls


class AuditTest(unittest.TestCase):
    def test_recovered_by_other_search(self):
        calls = [
            ["keyword_search", "A", ["a", "b", "c", "d", "e"]],
            ["keyword_search", "B", ["d", "b"]],
            ["vector_search", "C", ["e"]],
        ]
        observation, lost = inspect_calls("before", calls, ["d", "e"])
        self.assertEqual(observation["keyword_hits"], 7)
        self.assertEqual(observation["vector_hits"], 1)
        self.assertEqual(lost, set())
        self.assertEqual(inspect_calls("before", calls[:1], ["d", "a"])[1], {"d"})

    def test_unknown_page_or_too_many_hits(self):
        with self.assertRaises(ValueError):
            inspect_calls("before", [], ["a"])
        with self.assertRaises(ValueError):
            inspect_calls("after", [["keyword_search", "A", ["a", "b", "c", "d"]]], [])
        with self.assertRaises(ValueError):
            inspect_calls("after", [["unknown", "A", []]], [])
