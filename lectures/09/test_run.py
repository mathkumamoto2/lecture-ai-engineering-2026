"""配布版で資料やページを取り違えないためのオフライン検査。"""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import run


class IndexTest(unittest.TestCase):
    def test_labels_distinguish_materials_and_pageless_blocks(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.executescript("""
                CREATE TABLE materials (id TEXT, lecture_slug TEXT);
                CREATE TABLE blocks (id TEXT, material_id TEXT, page_number INT, block_number INT);
                INSERT INTO materials VALUES ('a','lecture-01'),('b','lecture-01');
                INSERT INTO blocks VALUES ('x','a',1,0),('y','b',1,0),
                    ('z','b',NULL,1),('w','b',NULL,2);
            """)
            self.assertEqual(
                run.block_labels(conn, official=True),
                {
                    "x": "lecture-01:m1:p1",
                    "y": "lecture-01:m2:p1",
                    "z": "lecture-01:m2:b1",
                    "w": "lecture-01:m2:b2",
                },
            )
            conn.execute("DELETE FROM blocks WHERE material_id='b'")
            self.assertEqual(
                run.block_labels(conn, official=False), {"x": "lecture-01:1"}
            )

    def test_wrong_zip_fails_before_extraction(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            archive = work / "unexpected.zip"
            with ZipFile(archive, "w") as z:
                z.writestr("data/index.sqlite", b"wrong index")
            with self.assertRaises(ValueError):
                run.official_index(archive, work)
            self.assertEqual(list(work.iterdir()), [archive])

    def test_only_expected_file_is_read_and_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            archive = work / "gemini.zip"
            with ZipFile(archive, "w") as z:
                z.writestr("data/index.sqlite", b"test index")
                z.writestr("other", b"ignore")
            with (
                patch.object(run, "ZIP_SHA", run.digest(archive)),
                self.assertRaises(ValueError),
            ):
                run.official_index(archive, work)
            self.assertFalse((work / "other").exists())
