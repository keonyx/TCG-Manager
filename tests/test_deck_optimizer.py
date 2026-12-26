import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import deck_optimizer as optimizer
import organizer
import tcg


class OptimizerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.db=tcg.connect(self.root/"inventory.sqlite3")

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def load(self, game, fmt, cards):
        source=self.root/"collection.csv"
        with source.open("w",encoding="utf-8",newline="") as handle:
            writer=csv.DictWriter(handle,fieldnames=sorted(tcg.FIELDS))
            writer.writeheader()
            for number,name,quantity,board,card in cards:
                row=dict.fromkeys(tcg.FIELDS,"")
                row.update({"List Type":"Deck" if board else "Folder","List Name":"My Deck" if board else "Free cards","Collection":game,
                            "Format":fmt if board else "","Board":board,"Card Name":name,"Set Code":"TEST","Set Name":"Test",
                            "Card Number":number,"Quantity":str(quantity),"Printing":"Normal","Language":"en","Condition":"NearMint"})
                writer.writerow(row)
        tcg.import_snapshot(self.db,source)
        with self.db:
            for number,name,_,_,card in cards:
                identifier=self.db.execute("SELECT id FROM printings WHERE game=? AND collector_number=?",(game,number)).fetchone()[0]
                self.db.execute("INSERT OR IGNORE INTO catalog_metadata(printing_id,provider,external_id,fetched_at,attributes_json) VALUES (?,?,?,?,?)",
                                (identifier,"scryfall" if game=="mtg" else "deckodex",str(identifier),"2026-12-25",json.dumps(card)))
        lists=organizer.list_records(self.db).values()
        return (next(item["key"] for item in lists if item["kind"]=="Deck"),next(item["key"] for item in lists if item["kind"]=="Folder"))

    @staticmethod
    def magic(name, type_line="Creature — Wizard", **extra):
        return dict(name=name,type_line=type_line,color_identity=["U"],cmc=2,oracle_text="",legalities={"commander":"legal"},**extra)

    def magic_deck(self, extra):
        cards=[("1","Leader",1,"Commander",self.magic("Leader","Legendary Creature — Wizard")),
               ("2","Island",37,"Main Deck",self.magic("Island","Basic Land — Island",produced_mana=["U"]))]
        # 61 different spells, one duplicated; optionally a 101st card.
        cards += [(str(n+3),f"Spell {n}",2 if n==0 else 1,"Main Deck",self.magic(f"Spell {n}")) for n in range(61+extra)]
        cards.append(("999","New Spell",2,"",self.magic("New Spell")))
        return self.load("mtg","mtg_commander",cards)

    def test_duplicate_excess_is_removed_and_apply_rejects_stale_report(self):
        deck,folder=self.magic_deck(1)
        with patch("deck_optimizer.fetch_online") as online:
            report=optimizer.improve(self.db,{"deck_key":deck,"mode":"local","limit":1},self.root)
            online.assert_not_called()
        self.assertEqual(report["before"]["total"],101)
        self.assertEqual(report["after"]["total"],100)
        self.assertEqual(report["validation_after"]["status"],"valid")
        self.assertEqual(report["changes"][0]["remove"]["name"],"Spell 0")
        self.assertIsNone(report["changes"][0]["add"])
        payload={"deck_key":deck,"fingerprint":report["fingerprint"],"changes":report["changes"],"return_to":folder}
        with self.db:
            result=optimizer.apply_improvements(self.db,payload)
        self.assertEqual(result["removed"],1)
        self.assertEqual(result["validation"]["status"],"valid")
        self.assertEqual(sum(row["quantity"] for row in organizer.inventory_state(self.db)[0]),103)
        with self.assertRaisesRegex(ValueError,"cambió"):
            with self.db: optimizer.apply_improvements(self.db,payload)

    def test_duplicate_at_exact_size_is_replaced_from_free_stock(self):
        deck,folder=self.magic_deck(0)
        report=optimizer.improve(self.db,{"deck_key":deck,"mode":"local","limit":1},self.root)
        change=report["changes"][0]
        self.assertEqual(change["add"]["name"],"New Spell")
        self.assertTrue(change["applicable"])
        with self.db:
            result=optimizer.apply_improvements(self.db,{"deck_key":deck,"fingerprint":report["fingerprint"],"changes":[change],"return_to":folder})
        self.assertEqual((result["removed"],result["added"]),(1,1))
        self.assertEqual(result["validation"]["status"],"valid")
        self.assertEqual(sum(row["quantity"] for row in organizer.inventory_state(self.db)[0]),102)

    def test_gundam_online_resources_are_hypothetical_and_spoilers_excluded(self):
        cards=[]
        for n in range(12):
            number=f"GD99-{n+1:03}"
            cards.append((number,f"Unit {n}",4,"Mainboard",dict(name=f"Unit {n}",cardNumber=number,type="UNIT",color="Blue" if n<6 else "White",lv=3,cost=2)))
        cards.extend([("GD99-099","Third Color",2,"Mainboard",dict(name="Third Color",cardNumber="GD99-099",type="UNIT",color="Red",lv=2,cost=1)),
                      ("GD99-100","New Blue",4,"",dict(name="New Blue",cardNumber="GD99-100",type="UNIT",color="Blue",lv=3,cost=2))])
        deck,folder=self.load("gun","gun_standard",cards)
        local=optimizer.improve(self.db,{"deck_key":deck,"mode":"local","limit":10},self.root)
        self.assertEqual(local["after"]["main"],50)
        self.assertEqual(local["after"]["resource"],0)
        self.assertEqual(local["external_copies"],0)
        cards=[dict(name="Resource",cardNumber="R-001",type="RESOURCE",color="-",isSpoiler=False),
               dict(name="Unreleased",cardNumber="GD07-001",type="UNIT",color="Blue",lv=2,cost=1,isSpoiler=True)]
        with patch("deck_optimizer.fetch_online",return_value=(cards,"2026-12-25",[],"catalog")):
            report=optimizer.improve(self.db,{"deck_key":deck,"mode":"online","limit":10},self.root)
        self.assertEqual(report["after"]["resource"],10)
        self.assertEqual(report["validation_after"]["status"],"valid")
        self.assertEqual(report["missing_physical"],10)
        self.assertFalse(any(change["add"] and change["add"]["name"]=="Unreleased" for change in report["changes"]))
        external=next(change for change in report["changes"] if not change["applicable"])
        with self.assertRaises(ValueError):
            with self.db: optimizer.apply_improvements(self.db,{"deck_key":deck,"fingerprint":report["fingerprint"],"changes":[external],"return_to":folder})

    def test_recognizes_ramp_and_reciprocal_life_synergy(self):
        self.assertIn("Aceleración",optimizer.magic_roles({"name":"Mana Rock","type_line":"Artifact","oracle_text":"{T}: Add one mana of any color."}))
        entries=[{"key":"a","name":"A","quantity":1,"board":"Main Deck","card":{"oracle_text":"Whenever an opponent loses life, you gain that much life."}},
                 {"key":"b","name":"B","quantity":1,"board":"Main Deck","card":{"oracle_text":"Whenever you gain life, target opponent loses that much life."}}]
        self.assertEqual(optimizer.core_pairs(entries)[0],{"a","b"})


if __name__=="__main__":
    unittest.main()
