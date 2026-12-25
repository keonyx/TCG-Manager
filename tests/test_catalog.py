from pathlib import Path
import gzip
import json
import sqlite3
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import catalog
import tcg


class FakeFetcher:
    def __init__(self, responses):
        self.responses = responses
        self.urls = []

    def get(self, url, cache_key=None, refresh=False):
        self.urls.append(url)
        for fragment, response in self.responses.items():
            if fragment in url:
                return response
        raise catalog.NotFound(url)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = tcg.connect(Path(self.temp.name) / "catalog.sqlite3")
        with self.db:
            self.db.execute(
                "INSERT INTO cards(game, name_key, name) VALUES ('mtg', 'test mage', 'Test Mage')"
            )
            mtg_card = self.db.execute("SELECT id FROM cards WHERE game='mtg'").fetchone()[0]
            self.db.execute(
                "INSERT INTO printings(card_id, game, set_code, set_name, collector_number, "
                "finish, finish_key, language, rarity) VALUES (?, 'mtg', 'TST', 'Test', "
                "'7', 'Foil', 'foil', 'en', 'rare')", (mtg_card,)
            )
            self.db.execute(
                "INSERT INTO cards(game, name_key, name) VALUES ('gun', 'test gundam', 'Test Gundam')"
            )
            gun_card = self.db.execute("SELECT id FROM cards WHERE game='gun'").fetchone()[0]
            self.db.execute(
                "INSERT INTO printings(card_id, game, set_code, set_name, collector_number, "
                "finish, finish_key, language, rarity) VALUES (?, 'gun', 'GD99', 'Test', "
                "'GD99-001_p1', 'Holo Foil', 'holo foil', 'en', 'R+')", (gun_card,)
            )
            self.db.execute(
                "INSERT INTO imports(imported_at, filename, sha256, currency, source_rows, "
                "total_quantity, consolidated_rows, warning_count) "
                "VALUES ('now', 'test.csv', 'hash', NULL, 2, 2, 2, 0)"
            )
            import_id = self.db.execute("SELECT id FROM imports").fetchone()[0]
            for game in ('mtg', 'gun'):
                self.db.execute(
                    "INSERT INTO locations(game, list_type, name, status) "
                    "VALUES (?, 'Folder', ?, 'collection')", (game, game)
                )
            rows = self.db.execute("SELECT id, game FROM printings").fetchall()
            for printing_id, game in rows:
                location_id = self.db.execute(
                    "SELECT id FROM locations WHERE game=?", (game,)
                ).fetchone()[0]
                self.db.execute(
                    "INSERT INTO holdings VALUES (?, ?, ?, '', 'Near Mint', 1, NULL, 'unpriced')",
                    (import_id, location_id, printing_id)
                )

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_syncs_scryfall_and_deckodex(self):
        fetcher = FakeFetcher({
            "/cards/tst/7/en": {
                "object": "card", "id": "scryfall-id", "name": "Test Mage",
                "set": "tst", "collector_number": "7", "lang": "en", "finishes": ["foil"],
                "scryfall_uri": "https://scryfall.com/card/tst/7/test-mage",
                "type_line": "Creature — Wizard", "oracle_text": "Draw a card.",
                "color_identity": ["U"], "image_uris": {"normal": "https://img/7.jpg"},
            },
            "gundam/cards": {
                "cards": [{
                    "cardNumber": "GD99-001", "name": "Test Gundam", "type": "UNIT",
                    "color": "Blue", "effect": "Deploy.", "url": "https://deckodex/card",
                    "prints": [
                        {"cardId": "GD99-001_p1", "setCode": "GD99", "imageUrl": "https://img/p1.webp"}
                    ],
                }]
            },
        })
        result = catalog.sync_catalog(
            self.db, Path(self.temp.name) / "cache", fetcher=fetcher
        )
        self.assertEqual(result["matched"], 2)
        self.assertEqual(result["unmatched"], 0)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM catalog_metadata").fetchone()[0], 2
        )
        ids = {row[0] for row in self.db.execute("SELECT external_id FROM external_ids")}
        self.assertEqual(ids, {"scryfall-id", "GD99-001_p1"})

    def test_unmatched_is_explicit(self):
        fetcher = FakeFetcher({
            "/cards/tst/7/en": {
                "object": "card", "id": "scryfall-id", "name": "Test Mage",
                "set": "tst", "collector_number": "7", "lang": "en", "finishes": ["foil"],
                "scryfall_uri": "https://scryfall.com/card/tst/7/test-mage",
                "type_line": "Creature", "oracle_text": None,
                "color_identity": [], "image_uris": {},
            },
            "gundam/cards": {"cards": []},
        })
        result = catalog.sync_catalog(
            self.db, Path(self.temp.name) / "cache", fetcher=fetcher
        )
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["unmatched"], 1)
        issue = self.db.execute("SELECT provider, reason FROM catalog_sync_issues").fetchone()
        self.assertEqual(issue["provider"], "deckodex")
        self.assertIn("GD99-001_p1", issue["reason"])

    def test_scryfall_rejects_wrong_identity_and_finish(self):
        printing = dict(self.db.execute(
            "SELECT p.*, c.name AS card_name FROM printings p JOIN cards c ON c.id=p.card_id "
            "WHERE p.game='mtg'"
        ).fetchone())
        card = {"object": "card", "id": "id", "name": "Test Mage",
                "set": "tst", "collector_number": "7", "lang": "en", "finishes": ["foil"]}
        for field, value in (("name", "Other"), ("lang", "es"), ("finishes", ["nonfoil"])):
            with self.subTest(field=field):
                with self.assertRaises(catalog.NotFound):
                    catalog.fetch_scryfall(printing, FakeFetcher({
                        "/cards/tst/7/en": dict(card, **{field: value})
                    }))

    def test_mystery_booster_alias_preserves_original_number_and_name(self):
        printing = {"set_code": "MB1", "set_name": "Mystery Booster", "collector_number": "107",
                    "language": "en", "finish": "Normal", "card_name": "Felidar Guardian"}
        card = {"object": "card", "id": "list-id", "set": "plst", "collector_number": "AER-19",
                "lang": "en", "name": "Felidar Guardian", "finishes": ["nonfoil"]}
        result = catalog.match_scryfall(printing, card, "now")
        self.assertEqual(result["attributes"]["catalog_match"]["source_number"], "107")
        self.assertEqual(result["attributes"]["catalog_match"]["provider_number"], "AER-19")
        with self.assertRaises(catalog.NotFound):
            catalog.match_scryfall(dict(printing, card_name="Other"), card, "now")

    def test_language_cache_keys_differ(self):
        class RecordingFetcher:
            def __init__(self):
                self.keys = []

            def get(self, url, cache_key=None, refresh=False):
                self.keys.append(cache_key)
                return {"object": "card", "id": "id", "name": "Test Mage", "set": "tst",
                        "collector_number": "7", "lang": url.rsplit("/", 1)[1],
                        "finishes": ["foil"]}

        fetcher = RecordingFetcher()
        printing = {"set_code": "TST", "collector_number": "7", "finish": "Foil",
                    "card_name": "Test Mage", "language": "en"}
        catalog.fetch_scryfall(printing, fetcher)
        catalog.fetch_scryfall(dict(printing, language="es"), fetcher)
        self.assertNotEqual(*fetcher.keys)

    def test_deckodex_rejects_ambiguous_prints(self):
        printing = dict(self.db.execute(
            "SELECT p.*, c.name AS card_name FROM printings p JOIN cards c ON c.id=p.card_id "
            "WHERE p.game='gun'"
        ).fetchone())
        card = {"name": "Test Gundam", "prints": [
            {"cardId": "GD99-001_p1", "setCode": "GD99"}
        ]}
        with self.assertRaises(catalog.NotFound):
            catalog.match_deckodex(printing, {"cards": [card, card]})

    def test_provider_failure_is_visible_and_stops_requests(self):
        class FailingFetcher(FakeFetcher):
            def get(self, url, cache_key=None, refresh=False):
                self.urls.append(url)
                raise catalog.ProviderUnavailable("HTTP 429")

        fetcher = FailingFetcher({})
        result = catalog.sync_catalog(self.db, Path(self.temp.name) / "cache", fetcher=fetcher)
        self.assertEqual(result["errors"], 2)
        self.assertEqual(len(fetcher.urls), 2)
        self.assertEqual(self.db.execute(
            "SELECT COUNT(*) FROM enriched_inventory WHERE catalog_status='pending'"
        ).fetchone()[0], 2)

    def test_bulk_stream_only_keeps_requested_exact_keys(self):
        path = Path(self.temp.name) / "bulk.jsonl.gz"
        cards = [
            {"id":"correct","set":"tst","collector_number":"7","lang":"en"},
            {"id":"spanish","set":"tst","collector_number":"7","lang":"es"},
            {"id":"other","set":"tst","collector_number":"8","lang":"en"},
            {"id":"duplicate1","set":"tst","collector_number":"9","lang":"en"},
            {"id":"duplicate2","set":"tst","collector_number":"9","lang":"en"},
        ]
        with gzip.open(path,"wt",encoding="utf-8") as handle:
            for card in cards:
                handle.write(json.dumps(card)+"\n")
        matches = catalog.read_bulk_matches(path,{("tst","7","en"),("tst","9","en")})
        self.assertEqual(matches[("tst","7","en")]["id"],"correct")
        self.assertIsNone(matches[("tst","9","en")])
        self.assertEqual(len(matches),2)

    def test_special_foil_requires_specific_promo_flag(self):
        printing = {"set_code":"TST","collector_number":"7","language":"en",
                    "card_name":"Test Mage","finish":"Surge Foil"}
        card = {"object":"card","id":"id","set":"tst","collector_number":"7","lang":"en",
                "name":"Test Mage","finishes":["foil"]}
        with self.assertRaises(catalog.NotFound):
            catalog.match_scryfall(printing,card,None)
        card["promo_types"]=["surgefoil"]
        self.assertEqual(catalog.match_scryfall(printing,card,None)["external_id"],"id")

    def test_deckodex_validates_reprint_product_instead_of_original_code(self):
        printing = {"set_code":"SC01","set_name":"Deck Build Box Freedom Ascension [SC01]",
                    "collector_number":"GD01-002_p3","card_name":"Test Unit"}
        card = {"name":"Test Unit","prints":[{"cardId":"GD01-002_p3","setCode":"GD01",
                                             "setName":"Deck Build Box Freedom Ascension [SC01]"}]}
        match = catalog.match_deckodex(printing,{"cards":[card]})
        self.assertEqual(match["external_id"],"GD01-002_p3")
        self.assertEqual(match["attributes"]["catalog_match"]["source_set"],"SC01")
        with self.assertRaises(catalog.NotFound):
            catalog.match_deckodex(dict(printing,set_code="GD01"),{"cards":[card]})

    def test_throne_variant_alias_preserves_sorted_set(self):
        printing = {"set_code":"VELD","set_name":"Throne of Eldraine Variants",
                    "collector_number":"386","language":"en","card_name":"Castle Ardenvale",
                    "finish":"Normal"}
        card = {"object":"card","id":"id","set":"eld","collector_number":"386",
                "lang":"en","name":"Castle Ardenvale","finishes":["nonfoil","foil"]}
        match = catalog.match_scryfall(printing,card,None)
        self.assertEqual(match["attributes"]["catalog_match"]["source_set"],"VELD")
        with self.assertRaises(catalog.NotFound):
            catalog.match_scryfall(dict(printing,set_name="Other set"),card,None)


if __name__ == "__main__":
    unittest.main()
