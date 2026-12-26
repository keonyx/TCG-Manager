import csv
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import deck_builder as builder
import organizer
import tcg


class DeckBuilderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = tcg.connect(self.root / "test.sqlite3")

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def stock(self, cards):
        path = self.root / "source.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=sorted(tcg.FIELDS)); writer.writeheader()
            for game, name, number, quantity, metadata in cards:
                row = dict.fromkeys(tcg.FIELDS, "")
                row.update({"List Type":"Folder","List Name":game+" Venta","Collection":game,"Card Name":name,
                            "Set Code":"TST","Set Name":"Test","Card Number":number,"Quantity":str(quantity),
                            "Printing":"Normal","Language":"en","Condition":"NearMint"})
                writer.writerow(row)
        tcg.import_snapshot(self.db, path)
        with self.db:
            for game,name,number,_,card in cards:
                identifier=self.db.execute("SELECT p.id FROM printings p JOIN cards c ON c.id=p.card_id WHERE p.game=? AND c.name=? AND p.collector_number=?",(game,name,number)).fetchone()[0]
                self.db.execute("INSERT INTO catalog_metadata(printing_id,provider,external_id,fetched_at,attributes_json) VALUES (?,?,?,?,?)",
                                (identifier,"scryfall" if game=="mtg" else "deckodex",str(identifier),"2026-12-25",json.dumps(card)))

    def magic(self, name, kind="Creature — Wizard", colors=("U",), **extra):
        return dict(name=name,type_line=kind,color_identity=list(colors),cmc=2,oracle_text="",legalities={"commander":"legal","modern":"legal"},**extra)

    def test_parser_commander_and_gundam_codes(self):
        text = "About\nName Export\nCommander\n1 Example Hero (TST) 12\nDeck\n3x Island (TST) 2\nSideboard\n1 Spell\nMaybeboard\n1 Other"
        lines, notes = builder.parse_deck(text,"mtg","mtg_commander")
        self.assertEqual([(line["name"],line["quantity"],line["board"]) for line in lines],[("Example Hero",1,"Commander"),("Island",3,"Main Deck"),("Spell",1,"Sideboard")])
        self.assertTrue(notes)
        lines, notes = builder.parse_deck("4 GD01-002_p1 Gundam\nGD02-003 4","gun","gun_standard")
        self.assertEqual(lines[0]["number"],"GD01-002")
        self.assertEqual(lines[1]["number"],"GD02-003")
        self.assertTrue(lines[-1]["generic"])
        self.assertEqual(lines[-1]["quantity"],10)

    def test_goldfish_export_html_and_moxfield_fallback(self):
        response=Mock(); response.read.return_value=b'<html><textarea>Commander\n1 Hero\nDeck\n10 Island</textarea></html>'
        response.__enter__=Mock(return_value=response); response.__exit__=Mock(return_value=False)
        with patch("deck_builder.build_opener") as opener:
            opener.return_value.open.return_value=response
            self.assertIn("10 Island",builder.fetch_deck_text("https://www.mtggoldfish.com/deck/123#paper"))
        with self.assertRaisesRegex(ValueError,"Moxfield"):
            builder.fetch_deck_text("https://moxfield.com/decks/abcdef")
        with self.assertRaises(ValueError):
            builder.fetch_deck_text("https://127.0.0.1/deck/1")

    def test_local_commander_is_complete_and_uses_only_free_stock(self):
        cards=[("mtg","Leader","1",1,self.magic("Leader","Legendary Creature — Wizard")),
               ("mtg","Island","2",40,self.magic("Island","Basic Land — Island",produced_mana=["U"]))]
        cards += [("mtg",f"Spell {i}",str(i+3),1,self.magic(f"Spell {i}")) for i in range(64)]
        self.stock(cards)
        result=builder.recommend(self.db,{"game":"mtg","format":"mtg_commander","commander":"Leader"},self.root)
        self.assertEqual(result["totals"]["quantity"],100)
        self.assertEqual(result["totals"]["free"],100)
        self.assertEqual(result["validation"]["status"],"valid")
        self.assertEqual(len(organizer.inventory_state(self.db)[1]),1)

    def test_gundam_ambiguous_name_requires_code_and_alternates_count_together(self):
        cards=[("gun","Gundam","GD99-001",2,dict(name="Gundam",cardNumber="GD99-001",type="UNIT",color="Blue")),
               ("gun","Gundam","GD99-001_p1",2,dict(name="Gundam",cardNumber="GD99-001",type="UNIT",color="Blue")),
               ("gun","Gundam","GD99-002",3,dict(name="Gundam",cardNumber="GD99-002",type="UNIT",color="White"))]
        self.stock(cards)
        report=builder.published(self.db,{"game":"gun","format":"gun_standard","text":"4 GD99-001\n1 Gundam"},self.root)
        self.assertEqual(report["results"][0]["free"],4)
        self.assertEqual(report["results"][1]["unresolved"],1)
        self.assertEqual(report["results"][2]["missing"],10)

    def test_plan_counts_free_reserved_missing_and_builds_atomically(self):
        self.stock([("mtg","Test Spell","1",3,self.magic("Test Spell"))])
        rows,_,_=organizer.inventory_state(self.db)
        with self.db:
            folder=organizer.save_list(self.db,{"name":"Binder","kind":"Folder","game":"mtg"})
            organizer.move_cards(self.db,{"stock_key":rows[0]["stock_key"],"target":folder["key"],"quantity":2})
            deck=organizer.save_list(self.db,{"name":"Existing","kind":"Deck","game":"mtg","format":"mtg_modern"})
            origin=next(row for row in organizer.inventory_state(self.db)[0] if row["location_key"]!=folder["key"])
            organizer.move_cards(self.db,{"stock_key":origin["stock_key"],"target":deck["key"],"quantity":1,"board":"Main Deck"})
        report=builder.published(self.db,{"game":"mtg","format":"mtg_modern","source_url":"https://moxfield.com/decks/example","text":"1 Test Spell\nSideboard\n3 Test Spell\n1 Absent"},self.root)
        self.assertEqual(report["totals"],dict(quantity=5,assigned=0,free=2,reserved=1,missing=2,unresolved=0))
        with self.db:
            saved=builder.save_plan(self.db,{"name":"Published","game":"mtg","format":"mtg_modern","source":"published","source_url":report["source_url"],"lines":report["lines"]})
            result=builder.build_plan(self.db,saved,self.root)
        self.assertEqual(result["quantity"],2)
        refreshed=builder.load_plan(self.db,saved,self.root)
        self.assertEqual(refreshed["totals"]["assigned"],2)
        self.assertEqual(refreshed["totals"]["free"],0)
        with self.db: self.assertEqual(builder.build_plan(self.db,saved,self.root)["quantity"],0)
        rows,_,conflicts=organizer.inventory_state(self.db)
        self.assertEqual(sum(row["quantity"] for row in rows),3)
        self.assertFalse(conflicts)
        self.assertEqual({row["board"] for row in rows if row["location_key"]==result["deck_key"]},{"Main Deck","Sideboard"})

    def test_missing_magic_uses_exact_catalog_name_over_face_alias(self):
        self.stock([("mtg","Island","2",2,self.magic("Island","Basic Land — Island",produced_mana=["U"]))])
        path=self.root/"scryfall";path.mkdir()
        with gzip.open(path/"default_cards.jsonl.gz","wt",encoding="utf-8") as output:
            for card in [self.magic("Missing Spell",games=["paper"]), self.magic("Other // Missing Spell",games=["paper"],card_faces=[{"name":"Missing Spell"}])]:
                output.write(json.dumps(card)+"\n")
        report=builder.published(self.db,{"game":"mtg","format":"mtg_modern","text":"1 Missing Spell"},self.root)
        self.assertEqual(report["totals"]["missing"],1)
        self.assertEqual(report["totals"]["unresolved"],0)
        self.assertEqual(report["results"][0]["type"],"Creature — Wizard")

    def test_missing_transform_card_ignores_art_series(self):
        self.stock([("mtg","Island","2",2,self.magic("Island","Basic Land — Island",produced_mana=["U"]))])
        path=self.root/"scryfall";path.mkdir()
        face={"name":"Front"}
        with gzip.open(path/"default_cards.jsonl.gz","wt",encoding="utf-8") as output:
            for card in [self.magic("Front // Back",games=["paper"],layout="transform",card_faces=[face]),
                         self.magic("Front // Front",games=["paper"],layout="art_series",card_faces=[face])]:
                output.write(json.dumps(card)+"\n")
        report=builder.published(self.db,{"game":"mtg","format":"mtg_modern","text":"1 Front"},self.root)
        self.assertEqual(report["totals"]["unresolved"],0)
        self.assertEqual(report["results"][0]["display_name"],"Front // Back")


if __name__ == "__main__":
    unittest.main()
