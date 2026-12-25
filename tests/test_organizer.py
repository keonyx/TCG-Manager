import csv
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import organizer
import tcg


class OrganizerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.db = tcg.connect(self.path / "test.sqlite3")
        self.load_snapshot(3)

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def load_snapshot(self, magic_quantity):
        data = []
        for game, number, count in (("mtg", "7", magic_quantity), ("gun", "GD99-001", 4)):
            for kind, name, quantity, board in (
                    ("Folder", game + " Venta", count, ""),
                    ("Deck", game + " Físico", 1, "Main Deck" if game == "mtg" else "Mainboard")):
                row = dict.fromkeys(tcg.FIELDS, "")
                row.update({"List Type":kind,"List Name":name,"Collection":game,
                            "Format":"Standard" if kind=="Deck" else "", "Board":board,
                            "Quantity":str(quantity),"Card Name":game+" Test","Set Code":"TST",
                            "Set Name":"Test","Card Number":number,"Printing":"Normal",
                            "Condition":"Near Mint","Language":"en","Rarity":"rare",tcg.MARKET:"2.50"})
                data.append(row)
        source = self.path / ("snapshot-{}.csv".format(magic_quantity))
        with source.open("w",encoding="utf-8",newline="") as handle:
            writer=csv.DictWriter(handle,fieldnames=sorted(tcg.FIELDS))
            writer.writeheader()
            writer.writerows(data)
        tcg.import_snapshot(self.db,source)

    def create(self, game, kind, name):
        with self.db:
            return organizer.save_list(self.db, {"game":game,"kind":kind,
                "name":name,"format":"Standard"})["key"]

    def state(self):
        return organizer.inventory_state(self.db)

    def move(self, row, target, qty, board="Main Deck"):
        with self.db:
            return organizer.move_cards(self.db, {"stock_key":row["stock_key"],
                "target":target,"quantity":qty,"board":board})

    def row_at(self, name):
        return next(row for row in self.state()[0] if row["location"]==name)

    def test_create_move_split_and_restore_without_double_counting(self):
        deck = self.create("mtg","Deck","Commander local")
        folder = self.create("mtg","Folder","Foils")
        self.move(self.row_at("mtg Venta"),deck,2)
        self.assertEqual(self.row_at("Commander local")["quantity"],2)
        self.assertEqual(self.row_at("mtg Venta")["quantity"],1)
        self.move(self.row_at("Commander local"),folder,1,"")
        self.assertEqual(self.row_at("Foils")["quantity"],1)
        self.move(self.row_at("Foils"),self.row_at("mtg Venta")["location_key"],1,"")
        self.assertEqual(self.row_at("mtg Venta")["quantity"],2)
        self.assertEqual(sum(row["quantity"] for row in self.state()[0]),9)
        self.assertEqual(self.db.execute("SELECT sum(quantity) FROM inventory").fetchone()[0],9)

    def test_gundam_game_and_quantity_validation(self):
        gundam = self.create("gun","Deck","Gundam local")
        source = self.row_at("gun Venta")
        self.move(source,gundam,2,"Mainboard")
        with self.assertRaises(ValueError):
            self.move(self.row_at("mtg Venta"),gundam,1,"Mainboard")
        with self.assertRaises(ValueError):
            self.move(self.row_at("gun Venta"),gundam,3,"Mainboard")
        self.assertEqual(self.row_at("Gundam local")["quantity"],2)
        self.assertEqual(self.row_at("gun Venta")["quantity"],2)

    def test_edit_imported_deck_and_local_list_name(self):
        imported = self.row_at("mtg Físico")["location_key"]
        self.move(self.row_at("mtg Venta"),imported,2)
        self.assertEqual(sum(row["quantity"] for row in self.state()[0]
                           if row["location_key"]==imported),3)
        folder = self.create("mtg","Folder","Reserva")
        self.move(next(row for row in self.state()[0] if row["location_key"]==imported
                       and row["move_id"] is None),folder,1,"")
        self.assertEqual(self.row_at("Reserva")["quantity"],1)
        record = next(item for item in self.state()[1] if item["key"]==folder)
        with self.db:
            organizer.save_list(self.db,{"id":record["id"],"game":"mtg","kind":"Folder",
                                         "name":"Reserva renombrada","format":""})
        self.assertEqual(self.row_at("Reserva renombrada")["quantity"],1)

    def test_later_import_preserves_moves_and_reports_shortage(self):
        deck=self.create("mtg","Deck","Local")
        self.move(self.row_at("mtg Venta"),deck,3)
        self.load_snapshot(2)
        rows, _, conflicts=self.state()
        self.assertEqual(self.row_at("Local")["quantity"],2)
        self.assertEqual(conflicts[0]["missing"],1)
        self.assertEqual(sum(row["quantity"] for row in rows),8)
        with self.assertRaises(ValueError):
            self.move(self.row_at("Local"),self.row_at("mtg Físico")["location_key"],1)
        with self.db:
            organizer.resolve_conflict(self.db,{"id":conflicts[0]["id"]})
        self.assertEqual(self.state()[2],[])
        self.load_snapshot(4)
        self.assertEqual(self.row_at("Local")["quantity"],2)
        self.assertEqual(self.row_at("mtg Venta")["quantity"],2)

    def test_edit_deck_format_respects_existing_sections(self):
        with self.db:
            deck = organizer.save_list(self.db, {"game":"mtg","kind":"Deck",
                                                  "name":"Comandante","format":"mtg_commander"})
        self.move(self.row_at("mtg Venta"),deck["key"],1,"Commander")
        edit = {"id":deck["id"],"game":"mtg","kind":"Deck",
                "name":"Nuevo nombre","format":"mtg_standard"}
        with self.assertRaises(ValueError), self.db:
            organizer.save_list(self.db,edit)
        edit["format"] = "mtg_commander"
        with self.db:
            organizer.save_list(self.db,edit)
        self.assertEqual(self.row_at("Nuevo nombre")["board"],"Commander")


if __name__ == "__main__":
    unittest.main()
