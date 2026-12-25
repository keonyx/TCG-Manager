import csv
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import tcg


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = tcg.connect(Path(self.temp.name) / "test.sqlite3")
        self.source = Path(self.temp.name) / "fixture.csv"
        base = dict.fromkeys(tcg.FIELDS, "")
        base.update({"List Type": "Folder", "List Name": "Trade", "Collection": "gun",
                     "Quantity": "1", "Card Name": "Test Unit", "Set Code": "GD99",
                     "Set Name": "Test Set", "Card Number": "GD99-001_p1",
                     "Condition": "Near Mint", "Printing": "Holo Foil", "Rarity": "R",
                     "Language": "en", tcg.MARKET: "1.20"})
        rows = [
            base,
            dict(base, Quantity="2"),
            dict(base, **{"List Type": "Deck", "List Name": "Wing Zero",
                          "Format": "Standard", "Board": "Main Deck", "Quantity": "14",
                          "Card Name": "Another Unit", "Card Number": "GD99-002"}),
            dict(base, **{"List Type": "Deck", "List Name": "Commander Test",
                          "Collection": "mtg", "Format": "Commander", "Board": "Commander",
                          "Card Name": "Test Commander", "Set Code": "TST",
                          "Card Number": "7", "Printing": "Normal"}),
        ]
        with self.source.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=sorted(tcg.FIELDS))
            writer.writeheader()
            writer.writerows(rows)

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def scalar(self, sql, parameters=()):
        return self.db.execute(sql, parameters).fetchone()[0]

    def import_initial(self):
        return tcg.import_snapshot(self.db, self.source)

    def transformed_csv(self, transform):
        data = self.source.read_text(encoding="utf-8-sig").splitlines()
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
        self.assertEqual(result["quantity"], 18)
        self.assertEqual(result["source_rows"], 4)
        self.assertEqual(result["consolidated_rows"], 3)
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
        self.assertEqual(self.scalar("SELECT SUM(quantity) FROM inventory"), 19)

    def test_invalid_row_is_atomic(self):
        self.import_initial()

        def change(rows):
            rows[0]["Quantity"] = "0"
            return rows

        with self.assertRaises(tcg.SnapshotImportError):
            tcg.import_snapshot(self.db, self.transformed_csv(change))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM imports"), 1)
        self.assertEqual(self.scalar("SELECT SUM(quantity) FROM inventory"), 18)

    def test_missing_lists_guard_and_explicit_removal(self):
        self.import_initial()

        def change(rows):
            return [row for row in rows if row["List Name"] != "Wing Zero"]

        path = self.transformed_csv(change)
        with self.assertRaises(tcg.SnapshotImportError):
            tcg.import_snapshot(self.db, path)
        result = tcg.import_snapshot(self.db, path, allow_missing_lists=True)
        self.assertEqual(result["quantity"], 4)

    def test_overlap_is_warning_not_deduplication(self):
        def change(rows):
            rows.append(dict(rows[0], **{"List Name": "Other Folder"}))
            return rows

        tcg.import_snapshot(self.db, self.transformed_csv(change))
        warnings = self.scalar(
            "SELECT COUNT(*) FROM import_warnings WHERE code = 'cross_list'"
        )
        self.assertEqual(warnings, 1)
        self.assertEqual(self.scalar("SELECT SUM(quantity) FROM inventory"), 19)

    def test_conflicting_price_retains_quantity(self):
        def change(rows):
            duplicate = dict(rows[0])
            duplicate["Current Price (tcgplayer_marketsellprice)"] = "999.99"
            rows.append(duplicate)
            return rows

        result = tcg.import_snapshot(self.db, self.transformed_csv(change))
        self.assertEqual(result["quantity"], 19)
        self.assertGreaterEqual(
            self.scalar("SELECT COUNT(*) FROM import_warnings WHERE code = 'price_conflict'"),
            1,
        )

    def test_open_review_excludes_value_not_quantity(self):
        self.import_initial()
        with self.db:
            self.db.execute(
                "INSERT INTO review_notes(game, card_name, note) VALUES (?, ?, ?)",
                ("mtg", "Test Commander", "Confirmar acabado y número"),
            )
        row = self.db.execute(
            "SELECT quantity, review_required, market_total_minor FROM inventory "
            "WHERE board = 'Commander'"
        ).fetchone()
        self.assertEqual(row["quantity"], 1)
        self.assertEqual(row["review_required"], 1)
        self.assertIsNone(row["market_total_minor"])
        self.assertEqual(self.scalar("SELECT SUM(quantity) FROM inventory"), 18)

    def test_integrity_and_foreign_keys(self):
        self.import_initial()
        self.assertEqual(self.scalar("PRAGMA integrity_check"), "ok")
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM inventory"), 3)

    def test_collector_number_case_does_not_create_duplicate(self):
        self.import_initial()

        def change(rows):
            for row in rows:
                row["Card Number"] = row["Card Number"].lower()
            return rows

        tcg.import_snapshot(self.db, self.transformed_csv(change))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM printings"), 3)


if __name__ == "__main__":
    unittest.main()

