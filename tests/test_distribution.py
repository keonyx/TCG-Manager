import sqlite3
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_distribution
import tcg


class DistributionTests(unittest.TestCase):
    def test_shareable_package_contains_only_a_new_empty_database(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "distribution.zip"
            build_distribution.build_distribution(output)
            prefix = f"tcg-manager-v{tcg.VERSION}/"
            with zipfile.ZipFile(output) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual(
                    [name for name in archive.namelist() if name.startswith(prefix + "data/")],
                    [prefix + "data/tcg.sqlite3"],
                )
                database = Path(folder) / "empty.sqlite3"
                database.write_bytes(archive.read(prefix + "data/tcg.sqlite3"))

            with closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute("SELECT code FROM games ORDER BY code").fetchall(), [("gun",), ("mtg",)])
                self.assertEqual(db.execute("SELECT COALESCE(SUM(quantity), 0) FROM inventory").fetchone()[0], 0)
                for table in ("cards", "printings", "imports", "holdings", "local_lists", "commerce_operations", "price_updates", "catalog_metadata", "deck_plans"):
                    self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)

            before = output.read_bytes()
            with self.assertRaises(FileExistsError):
                build_distribution.build_distribution(output)
            self.assertEqual(output.read_bytes(), before)
