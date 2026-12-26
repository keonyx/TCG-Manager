import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog
import organizer
import pricing
import tcg


class Fetcher:
    fetched_at = "2026-12-26T12:00:00+00:00"

    def __init__(self, responses):
        self.responses = responses
        self.urls = []

    def get(self, url, cache_key=None, refresh=False):
        self.urls.append(url)
        if url not in self.responses:
            raise catalog.NotFound(url)
        return self.responses[url]


class PricingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = tcg.connect(self.root / "tcg.sqlite3")

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def import_cards(self, cards, price="5.00"):
        path = self.root / "sorted.csv"
        with path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=sorted(tcg.FIELDS)); writer.writeheader()
            for game, name, code, set_name, number, finish in cards:
                row = dict.fromkeys(tcg.FIELDS, "")
                row.update({"List Type":"Folder", "List Name":"Test", "Collection":game, "Quantity":"2",
                            "Card Name":name, "Set Code":code, "Set Name":set_name, "Card Number":number,
                            "Printing":finish, "Condition":"NearMint", "Language":"en", "Rarity":"rare", tcg.MARKET:price})
                writer.writerow(row)
        tcg.import_snapshot(self.db, path)
        return {row["collector_number"]+row["finish"]:row["printing_id"] for row in self.db.execute("SELECT * FROM inventory")}

    def test_manual_and_restore_preserve_original_stock_and_import_history(self):
        cards = [("mtg","Mage","TST","Test","7","Normal"), ("mtg","Mage","TST","Test","7","Foil")]
        ids = self.import_cards(cards)
        target = ids["7Foil"]
        with self.db:
            pricing.set_manual(self.db,{"printing_id":target,"price":"1200","currency":"CLP"})
        rows = organizer.inventory_state(self.db)[0]
        foil = next(r for r in rows if r["printing_id"]==target)
        self.assertEqual((foil["market_price_minor"],foil["market_total_minor"],foil["currency"],foil["price_source"]),(120000,240000,"CLP","manual"))
        self.assertEqual(foil["imported_market_price_minor"],500)
        self.assertEqual(next(r for r in rows if r["printing_id"]!=target)["market_price_minor"],500)
        self.import_cards(cards,price="6.00")
        self.assertEqual(self.db.execute("SELECT market_price_minor FROM inventory WHERE printing_id=?",(target,)).fetchone()[0],120000)
        with self.db:
            pricing.restore_sorted(self.db,{"printing_id":target})
        row = self.db.execute("SELECT * FROM inventory WHERE printing_id=?",(target,)).fetchone()
        self.assertEqual((row["market_price_minor"],row["price_source"],row["quantity"]),(600,"sorted",2))
        h = pricing.history(self.db,{"printing_id":target},self.root)
        self.assertEqual([p["source"] for p in h["updates"]],["sorted","manual"])
        self.assertEqual([p["market_price_minor"] for p in h["imports"]],[600,500])
        self.assertEqual(self.db.execute("SELECT SUM(quantity) FROM inventory").fetchone()[0],4)

    def test_scryfall_prices_use_exact_finish_and_preserve_manual(self):
        cards = [("mtg","Mage","TST","Test","7","Normal"),("mtg","Mage","TST","Test","7","Foil")]
        ids = self.import_cards(cards)
        payload={"object":"card","id":"id","name":"Mage","set":"tst","collector_number":"7","lang":"en",
                 "finishes":["nonfoil","foil"],"prices":{"usd":"1.10","usd_foil":"9.99"}, "scryfall_uri":"https://scryfall.com/card/tst/7/mage"}
        fetcher=Fetcher({catalog.SCRYFALL_BASE+"/cards/tst/7/en":payload})
        with self.db:
            pricing.set_manual(self.db,{"printing_id":ids["7Normal"],"price":"2.00","currency":"USD"})
            report=pricing.refresh_prices(self.db,self.root,{"game":"mtg"},fetcher=fetcher)
        self.assertEqual((report["updated"],report["manual"]),(1,1))
        self.assertEqual(self.db.execute("SELECT market_price_minor FROM inventory WHERE finish='Foil'").fetchone()[0],999)
        self.assertEqual(self.db.execute("SELECT market_price_minor FROM inventory WHERE finish='Normal'").fetchone()[0],200)
        with self.db:
            report=pricing.refresh_prices(self.db,self.root,{"game":"mtg","overwrite_manual":True},fetcher=fetcher)
        self.assertEqual((report["updated"],report["unchanged"]),(1,1))
        self.assertEqual(self.db.execute("SELECT market_price_minor FROM inventory WHERE finish='Normal'").fetchone()[0],110)
        for price in ("0","-1","NaN","1.001"):
            with self.assertRaises(ValueError): pricing.minor_amount(price,"USD")

    def test_gundam_reprint_and_alt_art_match_exact_products(self):
        cards=[("gun","Amuro Ray","BETA","Edition Beta","ST01-010_p2","Normal"),
               ("gun","Amuro Ray","GD05","Freedom Ascension","GD05-085","Silver Foil"),
               ("gun","Amuro Ray","GD05","Freedom Ascension","ST01-010_p4","Foil")]
        ids=self.import_cards(cards)
        with self.db:
            for number,base,rare,alt in [("ST01-010_p2","ST01-010","C",False),("GD05-085","GD05-085","R",False),("ST01-010_p4","ST01-010","C+",True)]:
                identifier=next(value for key,value in ids.items() if key.startswith(number))
                attrs={"cardNumber":base,"matched_print":{"cardId":number,"rarity":rare,"isAltArt":alt}}
                self.db.execute("INSERT INTO catalog_metadata(printing_id,provider,external_id,fetched_at,attributes_json) VALUES(?,?,?,?,?)",
                                (identifier,"deckodex",number,Fetcher.fetched_at,json.dumps(attrs)))

        def product(identifier,name,number,rarity):
            return {"productId":identifier,"name":name,"extendedData":[{"name":"Number","value":number},{"name":"Rarity","value":rarity}]}

        def price(identifier,finish,amount):
            return {"productId":identifier,"subTypeName":finish,"marketPrice":amount}

        def response(results): return {"success":True,"results":results}

        beta=[product(10,"Amuro Ray","ST01-010","Common")]
        freedom=[product(20,"Amuro Ray","GD05-085","Rare"),product(21,"Amuro Ray (R+)","GD05-085","R+"),product(22,"Amuro Ray (C+) (SP)","ST01-010","C+")]
        responses={f"{pricing.TCGCSV_BASE}/groups":response([{"groupId":1,"abbreviation":"GD01_b","name":"Edition Beta"},{"groupId":2,"abbreviation":"GD05","name":"Freedom Ascension"}]),
                   f"{pricing.TCGCSV_BASE}/1/products":response(beta),f"{pricing.TCGCSV_BASE}/1/prices":response([price(10,"Normal",1.24)]),
                   f"{pricing.TCGCSV_BASE}/2/products":response(freedom),f"{pricing.TCGCSV_BASE}/2/prices":response([price(20,"Holofoil",0.76),price(21,"Holofoil",38.98),price(22,"Holofoil",114.9)])}
        fetcher=Fetcher(responses)
        with self.db:
            report=pricing.refresh_prices(self.db,self.root,{"game":"gun"},fetcher=fetcher)
        self.assertEqual(report["updated"],3)
        self.assertEqual(len(fetcher.urls),5)
        self.assertEqual({r["collector_number"]:r["market_price_minor"] for r in self.db.execute("SELECT * FROM inventory")},{"ST01-010_p2":124,"GD05-085":76,"ST01-010_p4":11490})
        freedom.append(product(23,"Amuro Ray (C+) (Other)","ST01-010","C+"))
        with self.db:
            report=pricing.refresh_prices(self.db,self.root,{"printing_id":ids["ST01-010_p4Foil"]},fetcher=Fetcher(responses))
        self.assertEqual(report["unavailable"],1)
        self.assertEqual(self.db.execute("SELECT market_price_minor FROM inventory WHERE collector_number='ST01-010_p4'").fetchone()[0],11490)


if __name__ == "__main__":
    unittest.main()
