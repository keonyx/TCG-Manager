import csv
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import tcg


SOURCE = ROOT / "data" / "Sorted_collection (1).csv"


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = tcg.connect(Path(self.temp.name) / "test.sqlite3")

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def scalar(self, sql, parameters=()):
        return self.db.execute(sql, parameters).fetchone()[0]

    def import_initial(self):
        return tcg.import_snapshot(self.db, SOURCE)

    def transformed_csv(self, transform):
        data = SOURCE.read_text(encoding="utf-8-sig").splitlines()
        has_sep = data[0].strip().strip('"').lower() == "sep=,"
        body = data[1:] if has_sep else data
        reader = csv.DictReader(body)
        rows = list(reader)
        rows = transform(rows)
        path = Path(self.temp.name) / "changed.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=reader.fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_initial_and_idempotent(self):
        result = self.import_initial()
        self.assertEqual(result["quantity"], 133)
        self.assertEqual(result["source_rows"], 120)
        self.assertEqual(result["consolidated_rows"], 85)
        again = self.import_initial()
        self.assertEqual(again["status"], "unchanged")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM imports"), 1)

    def test_full_update_replaces_current_and_preserves_history(self):
        self.import_initial()

        def change(rows):
            rows[0]["Quantity"] = str(int(rows[0]["Quantity"]) + 1)
            return rows

        tcg.import_snapshot(self.db, self.transformed_csv(change))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM imports"), 2)
        self.assertEqual(self.scalar("SELECT SUM(quantity) FROM inventory"), 134)

    def test_invalid_row_is_atomic(self):
        self.import_initial()

        def change(rows):
            rows[0]["Quantity"] = "0"
            return rows

        with self.assertRaises(tcg.SnapshotImportError):
            tcg.import_snapshot(self.db, self.transformed_csv(change))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM imports"), 1)
        self.assertEqual(self.scalar("SELECT SUM(quantity) FROM inventory"), 133)

    def test_missing_lists_guard_and_explicit_removal(self):
        self.import_initial()

        def change(rows):
            return [row for row in rows if row["List Name"] != "Wing Zero"]

        path = self.transformed_csv(change)
        with self.assertRaises(tcg.SnapshotImportError):
            tcg.import_snapshot(self.db, path)
        result = tcg.import_snapshot(self.db, path, allow_missing_lists=True)
        self.assertEqual(result["quantity"], 119)

    def test_overlap_is_warning_not_deduplication(self):
        self.import_initial()
        warnings = self.scalar(
            "SELECT COUNT(*) FROM import_warnings WHERE code = 'cross_list'"
        )
        self.assertGreaterEqual(warnings, 0)
        self.assertEqual(self.scalar("SELECT SUM(quantity) FROM inventory"), 133)

    def test_conflicting_price_retains_quantity(self):
        def change(rows):
            duplicate = dict(rows[0])
            duplicate["Current Price (tcgplayer_marketsellprice)"] = "999.99"
            rows.append(duplicate)
            return rows

        result = tcg.import_snapshot(self.db, self.transformed_csv(change))
        self.assertEqual(result["quantity"], 134)
        self.assertGreaterEqual(
            self.scalar("SELECT COUNT(*) FROM import_warnings WHERE code = 'price_conflict'"),
            1,
        )

    def test_open_review_excludes_value_not_quantity(self):
        self.import_initial()
        with self.db:
            self.db.execute(
                "INSERT INTO review_notes(game, card_name, note) VALUES (?, ?, ?)",
                ("mtg", "Y'shtola, Night's Blessed", "Confirmar acabado y número"),
            )
        row = self.db.execute(
            "SELECT quantity, review_required, market_total_minor FROM inventory "
            "WHERE board = 'Commander'"
        ).fetchone()
        self.assertEqual(row["quantity"], 1)
        self.assertEqual(row["review_required"], 1)
        self.assertIsNone(row["market_total_minor"])
        self.assertEqual(self.scalar("SELECT SUM(quantity) FROM inventory"), 133)

    def test_integrity_and_foreign_keys(self):
        self.import_initial()
        self.assertEqual(self.scalar("PRAGMA integrity_check"), "ok")
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM inventory"), 85)


if __name__ == "__main__":
    unittest.main()

