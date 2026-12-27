import csv
import json
from pathlib import Path
import tempfile
import unittest

import commerce
import organizer
import pricing
import tcg


class ImportFormatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = tcg.connect(self.root / "inventory.sqlite3")

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def csv_file(self, name, rows, separator=False):
        path = self.root / name
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            if separator:
                handle.write('"sep=,"\n')
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        return path

    def gundam_stock(self, **options):
        row = dict.fromkeys(tcg.FIELDS, "")
        row.update({"Collection": "gun", "List Type": "Folder", "List Name": "Gundam Venta",
                    "Card Name": "Test Gundam", "Set Code": "GD99", "Set Name": "Test",
                    "Card Number": "GD99-001", "Quantity": "4", "Printing": "Normal",
                    "Condition": "NearMint", "Language": "en", tcg.MARKET: "1.25"})
        return tcg.import_snapshot(self.db, self.csv_file("Sorted.csv", [row]), currency="USD", **options)

    def mana_row(self, **changes):
        row = {"Binder Name": "My binder", "Binder Type": "binder", "Name": "Test Mage", "Set code": "TST",
               "Set name": "Test", "Collector number": "7", "Foil": "normal", "Rarity": "rare",
               "Quantity": "2", "ManaBox ID": "123", "Scryfall ID": "synthetic", "Purchase price": "2.50",
               "Condition": "near_mint", "Language": "en", "Purchase price currency": "USD", "Proxy": "false"}
        return dict(row, **changes)

    def dragon_row(self, **changes):
        row = {"Folder Name": "Magic binder", "Quantity": "3", "Trade Quantity": "1", "Card Name": "Test Mage",
               "Set Code": "TST", "Set Name": "Test", "Card Number": "7", "Condition": "NearMint",
               "Printing": "Normal", "Language": "English", "Price Bought": "0.25", "Date Bought": "2026-01-01",
               "LOW": "0.50", "MID": "0.75", "MARKET": "1.75"}
        return dict(row, **changes)

    def rows(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM inventory ORDER BY game, location, finish")]

    def test_manabox_owned_binders_and_registered_decks_preserve_gundam(self):
        original = self.gundam_stock()
        path = self.csv_file("ManaBox.csv", [self.mana_row(),
            self.mana_row(**{"Binder Name": "Physical deck", "Binder Type": "deck", "Foil": "etched", "Quantity": "1"}),
            self.mana_row(**{"Binder Name": "Wishlist", "Binder Type": "list", "Quantity": "9"}),
            self.mana_row(**{"Proxy": "true", "Quantity": "3"})])
        imported = tcg.import_snapshot(self.db, path, source="manabox")
        self.assertEqual((imported["quantity"], imported["imported_quantity"], imported["scope"]), (7, 3, "mtg"))
        gun, etched, normal = self.rows()
        self.assertEqual((gun["quantity"], gun["market_price_minor"], gun["currency"], gun["import_source"]), (4, 125, "USD", "sorted"))
        self.assertEqual((etched["location"], etched["finish"], etched["quantity"]), ("Deck ManaBox · Physical deck", "Etched", 1))
        self.assertEqual((normal["finish"], normal["condition"], normal["quantity"], normal["import_source"]), ("Normal", "NearMint", 2, "manabox"))
        self.assertIsNone(normal["market_price_minor"])
        warnings = {code for code, detail in imported["warnings"]}
        self.assertTrue({"manabox_lists", "manabox_decks", "proxy_rows", "manabox_purchase"} <= warnings)
        raw = self.db.execute("SELECT raw_json FROM source_rows WHERE import_id=? ORDER BY row_number", (imported["import_id"],)).fetchall()
        self.assertEqual(len(raw), 4)
        self.assertEqual(json.loads(raw[0][0])["Purchase price"], "2.50")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM price_history WHERE game='gun'").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT origin_import_id FROM import_game_origins WHERE import_id=? AND game='gun'", (imported["import_id"],)).fetchone()[0], original["import_id"])
        self.assertEqual(tcg.import_snapshot(self.db, path, source="manabox")["status"], "unchanged")

    def test_dragon_shield_market_and_missing_list_guard(self):
        self.gundam_stock()
        path = self.csv_file("DragonShield.csv", [self.dragon_row(), self.dragon_row(**{"Printing": "Foil", "MARKET": "invalid", "Quantity": "1"})], separator=True)
        result = tcg.import_snapshot(self.db, path, source="dragon_shield", currency="EUR")
        self.assertEqual(result["quantity"], 8)
        rows = self.rows()
        self.assertEqual(rows[0]["currency"], "USD")
        foil, normal = rows[1:]
        self.assertEqual((normal["market_price_minor"], normal["currency"], normal["language"], normal["price_source"]), (175, "EUR", "en", "dragon_shield"))
        with self.db:
            pricing.set_manual(self.db, {"printing_id": normal["printing_id"], "price": "3.00", "currency": "USD"})
            pricing.restore_sorted(self.db, {"printing_id": normal["printing_id"]})
        restored = next(row for row in self.rows() if row["printing_id"] == normal["printing_id"])
        self.assertEqual((restored["market_price_minor"], restored["currency"], restored["price_source"]), (175, "EUR", "dragon_shield"))
        self.assertIsNone(foil["market_price_minor"])
        self.assertTrue({"invalid_market", "dragon_shield_trade"} <= {code for code, _ in result["warnings"]})
        renamed = self.csv_file("DragonRenamed.csv", [self.dragon_row(**{"Folder Name": "New binder", "Quantity": "2"})])
        with self.assertRaisesRegex(tcg.SnapshotImportError, "Faltan listas"):
            tcg.import_snapshot(self.db, renamed, source="dragon_shield", currency="EUR")
        self.assertEqual(sum(row["quantity"] for row in self.rows()), 8)
        tcg.import_snapshot(self.db, renamed, source="dragon_shield", currency="EUR", allow_missing_lists=True)
        self.assertEqual(sum(row["quantity"] for row in self.rows()), 6)
        self.assertEqual(self.rows()[0]["game"], "gun")

    def test_mixed_game_pending_operation_cannot_be_reconciled_by_magic_import(self):
        self.gundam_stock()
        stock = organizer.inventory_state(self.db)[0][0]
        with self.db:
            result = commerce.register(self.db, {"request_id": "gun-sale", "kind": "sale", "currency": "USD",
                "outgoing": [{"stock_key": stock["stock_key"], "quantity": 1, "unit_value": "1.25"}]})
        path = self.csv_file("ManaBox.csv", [self.mana_row()])
        with self.assertRaisesRegex(tcg.SnapshotImportError, "otros juegos"):
            tcg.import_snapshot(self.db, path, source="manabox", reconcile_ids=[result["id"]])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM imports").fetchone()[0], 1)
        tcg.import_snapshot(self.db, path, source="manabox", reconcile_ids=[])
        self.assertEqual(self.rows()[0]["quantity"], 3)
        self.assertIsNone(self.db.execute("SELECT reconciled_import_id FROM commerce_operations").fetchone()[0])

    def test_rejects_wrong_format_and_wishlist_only_without_losing_stock(self):
        self.gundam_stock()
        path = self.csv_file("ManaBox.csv", [self.mana_row(**{"Binder Type": "list"})])
        with self.assertRaises(tcg.SnapshotImportError):
            tcg.import_snapshot(self.db, path, source="dragon_shield")
        with self.assertRaisesRegex(tcg.SnapshotImportError, "Exportación vacía"):
            tcg.import_snapshot(self.db, path, source="manabox")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM imports").fetchone()[0], 1)
        self.assertEqual(self.rows()[0]["quantity"], 4)

    def test_legacy_snapshot_without_origin_metadata_preserves_currency(self):
        self.gundam_stock()
        with self.db:
            self.db.execute("DELETE FROM import_game_origins")
            self.db.execute("DELETE FROM import_sources")
        path = self.csv_file("ManaBox.csv", [self.mana_row()])
        tcg.import_snapshot(self.db, path, source="manabox")
        self.assertEqual((self.rows()[0]["currency"], self.rows()[0]["market_price_minor"]), ("USD", 125))
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_scoped_sorted_update_preserves_manabox_and_deduplicates_current_game(self):
        path = self.csv_file("ManaBox.csv", [self.mana_row()])
        magic = tcg.import_snapshot(self.db, path, source="manabox")
        gun = self.gundam_stock(game_scope="gun")
        self.assertEqual((gun["quantity"], gun["imported_quantity"], gun["scope"]), (6, 4, "gun"))
        gun_row, magic_row = self.rows()
        self.assertEqual((gun_row["import_source"], magic_row["import_source"]), ("sorted", "manabox"))
        self.assertEqual(self.db.execute("SELECT origin_import_id FROM import_game_origins WHERE import_id=? AND game='mtg'", (gun["import_id"],)).fetchone()[0], magic["import_id"])
        self.assertEqual(tcg.import_snapshot(self.db, path, source="manabox")["status"], "unchanged")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM imports").fetchone()[0], 2)
        with self.assertRaises(tcg.SnapshotImportError):
            tcg.import_snapshot(self.db, path, source="manabox", game_scope="gun")

    def test_full_sorted_import_after_scoped_import_of_same_file_is_not_ignored(self):
        tcg.import_snapshot(self.db, self.csv_file("ManaBox.csv", [self.mana_row()]), source="manabox")
        row = dict.fromkeys(tcg.FIELDS, "")
        row.update({"List Type": "Folder", "List Name": "Gundam", "Collection": "gun",
                    "Card Name": "Test Gundam", "Set Code": "GD99", "Card Number": "GD99-001",
                    "Quantity": "4", "Printing": "Normal", "Language": "en", "Condition": "NearMint"})
        magic = dict(row, **{"List Name": "Magic Sorted", "Collection": "mtg", "Card Name": "Test Mage",
                             "Set Code": "TST", "Card Number": "7", "Quantity": "8"})
        path = self.csv_file("SortedBoth.csv", [row, magic])
        scoped = tcg.import_snapshot(self.db, path, game_scope="gun")
        self.assertIn("outside_scope", {code for code, _ in scoped["warnings"]})
        self.assertEqual(scoped["quantity"], 6)
        full = tcg.import_snapshot(self.db, path, allow_missing_lists=True)
        self.assertEqual((full["status"], full["quantity"]), ("imported", 12))
        self.assertEqual(self.rows()[1]["import_source"], "sorted")
