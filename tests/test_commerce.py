import csv
from pathlib import Path
import tempfile
import unittest

import commerce
import organizer
import tcg


class CommerceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = tcg.connect(self.root / "inventory.sqlite3")
        self.import_stock(5, 4)

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def import_stock(self, magic, gun, **options):
        source = self.root / "collection.csv"
        with source.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=sorted(tcg.FIELDS))
            writer.writeheader()
            for game, name, code, count in [("mtg", "Test Mage", "7", magic), ("gun", "Test Gundam", "GD99-001", gun)]:
                if not count:
                    continue
                row = dict.fromkeys(tcg.FIELDS, "")
                row.update({"List Type":"Folder", "List Name":game+" Venta", "Collection":game,
                            "Card Name":name, "Set Code":"TST" if game=="mtg" else "GD99",
                            "Set Name":"Test", "Card Number":code, "Printing":"Normal", "Language":"en",
                            "Condition":"NearMint", "Quantity":str(count), tcg.MARKET:"1.25"})
                writer.writerow(row)
        return tcg.import_snapshot(self.db, source, **options)

    def rows(self):
        return organizer.inventory_state(self.db)[0]

    def stock(self, game):
        return next(row for row in self.rows() if row["game"] == game)

    def operation(self, kind="sale", request_id="operation-1", **extra):
        return dict(request_id=request_id,kind=kind,currency="CLP",party="Collector",note="Test",
                    outgoing=[{"stock_key":self.stock("mtg")["stock_key"],"quantity":2,"unit_value":"1500"}], **extra)

    def register(self, data):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            return commerce.register(self.db, data)

    def cancel(self, identifier):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            return commerce.void(self.db, {"id":identifier})

    def test_sale_is_idempotent_and_preserves_snapshot(self):
        data = self.operation()
        result = self.register(data)
        self.assertEqual(result["cash_minor"], 300000)
        self.assertEqual(self.stock("mtg")["quantity"], 3)
        self.assertEqual(self.db.execute("SELECT SUM(quantity) FROM holdings").fetchone()[0],9)
        self.assertEqual(self.register(data),result)
        self.assertEqual(self.stock("mtg")["quantity"],3)
        with self.assertRaises(ValueError):
            self.register(dict(data,party="different"))
        self.cancel(result["id"])
        self.assertEqual(self.stock("mtg")["quantity"],5)
        self.assertIsNotNone(commerce.history(self.db)[0]["voided_at"])

    def test_sale_stock_and_currency_errors_are_atomic(self):
        data = self.operation()
        data["outgoing"] *= 3
        with self.assertRaises(ValueError): self.register(data)
        data = self.operation()
        data["outgoing"][0]["unit_value"] = "1.5"
        with self.assertRaises(ValueError): self.register(data)
        self.assertEqual(commerce.history(self.db),[])
        self.assertEqual(self.stock("mtg")["quantity"],5)

    def test_cross_game_trade_receives_new_printing_and_can_move_it(self):
        data = self.operation("trade", incoming=[dict(game="gun",card_name="New Gundam",set_code="GD99",
            set_name="Test",collector_number="GD99-002",finish="Normal",language="en",condition="NearMint",
            quantity=3,unit_value="500")], cash_adjustment="-250")
        result = self.register(data)
        self.assertEqual(result["cash_minor"],-25000)
        receipt = next(row for row in self.rows() if row["card_name"]=="New Gundam")
        self.assertEqual(receipt["quantity"],3)
        self.assertEqual(receipt["catalog_status"],"unsynced")
        self.assertEqual(self.stock("mtg")["quantity"],3)
        target = next(item for item in organizer.list_records(self.db).values() if item["name"]=="gun Venta")
        with self.db:
            organizer.move_cards(self.db,{"stock_key":receipt["stock_key"],"target":target["key"],"quantity":1})
        with self.assertRaises(ValueError): self.cancel(result["id"])
        moved = next(row for row in self.rows() if row["card_name"]=="New Gundam" and row["move_id"])
        with self.db:
            organizer.move_cards(self.db,{"stock_key":moved["stock_key"],"target":receipt["location_key"],"quantity":1})
        self.cancel(result["id"])
        self.assertEqual(sum(row["quantity"] for row in self.rows()),9)

    def test_sale_from_local_folder_restores_allocation_on_void(self):
        with self.db:
            folder = organizer.save_list(self.db,{"kind":"Folder","game":"mtg","name":"Trade binder"})
            organizer.move_cards(self.db,{"stock_key":self.stock("mtg")["stock_key"],"target":folder["key"],"quantity":3})
        row = next(row for row in self.rows() if row["location_key"]==folder["key"])
        data = self.operation()
        data["outgoing"][0]["stock_key"]=row["stock_key"]
        result=self.register(data)
        self.assertEqual(next(r for r in self.rows() if r["location_key"]==folder["key"])["quantity"],1)
        self.assertFalse(organizer.inventory_state(self.db)[2])
        self.cancel(result["id"])
        self.assertEqual(next(r for r in self.rows() if r["location_key"]==folder["key"])["quantity"],3)

    def test_reconcile_new_snapshot_without_double_deducting(self):
        result = self.register(self.operation())
        with self.assertRaises(tcg.SnapshotImportError): self.import_stock(3,4)
        with self.assertRaises(tcg.SnapshotImportError): self.import_stock(1,4,reconcile_ids=[])
        self.assertEqual(self.stock("mtg")["quantity"],3)
        imported=self.import_stock(3,4,reconcile_ids=[result["id"]])
        self.assertEqual(self.stock("mtg")["quantity"],3)
        self.assertEqual(commerce.history(self.db)[0]["reconciled_import_id"],imported["import_id"])
        with self.assertRaises(ValueError): self.cancel(result["id"])

    def test_import_can_keep_operations_not_yet_in_sorted(self):
        self.register(self.operation())
        self.import_stock(6,4,reconcile_ids=[])
        self.assertEqual(self.stock("mtg")["quantity"],4)
        self.assertIsNone(commerce.history(self.db)[0]["reconciled_import_id"])

    def test_same_snapshot_cannot_reconcile(self):
        result=self.register(self.operation())
        with self.assertRaises(tcg.SnapshotImportError): self.import_stock(5,4,reconcile_ids=[result["id"]])
        self.assertEqual(self.stock("mtg")["quantity"],3)

    def test_trade_rolls_back_when_receipt_identity_conflicts(self):
        data=self.operation("trade",incoming=[dict(game="mtg",card_name="Wrong name",set_code="TST",
            collector_number="7",finish="Normal",language="en",condition="NearMint",quantity=1)])
        with self.assertRaises(tcg.SnapshotImportError): self.register(data)
        self.assertEqual(self.stock("mtg")["quantity"],5)
        self.assertEqual(commerce.history(self.db),[])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM cards").fetchone()[0],2)

    def test_reconcile_only_selected_operations(self):
        first = self.register(self.operation())
        data = self.operation(request_id="second")
        data["outgoing"][0].update(stock_key=self.stock("gun")["stock_key"],quantity=1)
        second = self.register(data)
        snapshot = self.import_stock(3,4,reconcile_ids=[first["id"]])
        history = {row["id"]:row for row in commerce.history(self.db)}
        self.assertEqual(self.stock("mtg")["quantity"],3)
        self.assertEqual(self.stock("gun")["quantity"],3)
        self.assertEqual(history[first["id"]]["reconciled_import_id"],snapshot["import_id"])
        self.assertIsNone(history[second["id"]]["reconciled_import_id"])

    def test_reconcile_sale_that_empties_folder(self):
        data = self.operation()
        data["outgoing"][0]["quantity"]=5
        result = self.register(data)
        snapshot = self.import_stock(0,4,reconcile_ids=[result["id"]])
        self.assertTrue(any(code=="commerce_empty_lists" for code,_ in snapshot["warnings"]))
        self.assertEqual(sum(row["quantity"] for row in self.rows()),4)

    def test_deck_stock_cannot_be_sold_directly(self):
        with self.db:
            deck = organizer.save_list(self.db,{"kind":"Deck","game":"mtg","name":"Deck","format":"mtg_commander"})
            organizer.move_cards(self.db,{"stock_key":self.stock("mtg")["stock_key"],"target":deck["key"],"quantity":2,"board":"Main Deck"})
        row = next(row for row in self.rows() if row["location_key"]==deck["key"])
        data = self.operation()
        data["outgoing"][0]["stock_key"]=row["stock_key"]
        with self.assertRaises(ValueError): self.register(data)
        self.assertEqual(commerce.history(self.db),[])


if __name__ == "__main__":
    unittest.main()
