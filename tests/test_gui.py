from contextlib import closing
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import gui
import tcg


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.server = gui.make_server(Path(self.temp.name) / "test.sqlite3", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:{}".format(self.server.server_address[1])

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.temp.cleanup()

    def get_state(self):
        with urlopen(self.url + "/api/state", timeout=5) as response:
            return json.load(response)

    def import_request(self, token, full=True, quantity=2, origin=None, folder=False, reconcile_ids=None):
        row = dict.fromkeys(tcg.FIELDS, "")
        row.update({"List Type": "Deck", "List Name": "Test Commander",
                    "Collection": "mtg", "Format": "Commander", "Board": "Commander",
                    "Quantity": str(quantity), "Card Name": "Test Card", "Set Code": "TST",
                    "Set Name": "Test", "Card Number": "7", "Printing": "Normal",
                    "Condition": "Near Mint", "Language": "en", "Rarity": "rare",
                    tcg.MARKET: "1.20"})
        if folder:
            row.update({"List Type":"Folder", "List Name":"Test Venta", "Format":"", "Board":""})
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=sorted(tcg.FIELDS))
        writer.writeheader()
        writer.writerow(row)
        headers = {"X-TCG-Token": token, "X-Filename": "test.csv",
                   "X-Full-Snapshot": "yes" if full else "no",
                   "Origin": origin or self.url, "Content-Type": "application/octet-stream"}
        if reconcile_ids is not None:
            headers["X-Commerce-Reconcile"] = json.dumps(reconcile_ids)
        return Request(self.url + "/api/import", data=buffer.getvalue().encode(),
                       headers=headers, method="POST")

    def test_static_and_empty_inventory(self):
        with urlopen(self.url, timeout=5) as response:
            self.assertIn("TCG Manager", response.read().decode())
        state = self.get_state()
        self.assertEqual(state["rows"], [])
        self.assertEqual(state["version"], tcg.VERSION)
        self.assertEqual(state["validations"], {})
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url + "/README.md", timeout=5)
        self.assertEqual(error.exception.code, 404)

    def test_import_and_export(self):
        token = self.get_state()["token"]
        with urlopen(self.import_request(token), timeout=5) as response:
            self.assertEqual(json.load(response)["quantity"], 2)
        state = self.get_state()
        self.assertEqual(len(state["rows"]), 1)
        self.assertEqual(state["rows"][0]["location"], "Test Commander")
        self.assertEqual(state["rows"][0]["catalog_status"], "unsynced")
        with urlopen(self.url + "/api/export", timeout=5) as response:
            self.assertIn("Test Card", response.read().decode("utf-8-sig"))

    def test_manabox_import_from_empty_web_installation(self):
        token = self.get_state()["token"]
        row = {"Binder Name": "Magic binder", "Binder Type": "binder", "Name": "Test Card", "Set code": "TST",
               "Collector number": "7", "Foil": "foil", "Quantity": "2", "Condition": "near_mint", "Language": "en"}
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=list(row))
        writer.writeheader(); writer.writerow(row)
        headers = {"X-TCG-Token": token, "X-Filename": "ManaBox.csv", "X-Full-Snapshot": "yes",
                   "X-Import-Source": "manabox", "Content-Type": "application/octet-stream"}
        request = Request(self.url + "/api/import", data=buffer.getvalue().encode(), headers=headers, method="POST")
        with urlopen(request, timeout=5) as response:
            result = json.load(response)
        self.assertEqual((result["source"], result["scope"], result["quantity"]), ("manabox", "mtg", 2))
        state = self.get_state()
        self.assertEqual(state["imports"][0]["source"], "manabox")
        self.assertEqual(state["lists"][0]["import_source"], "manabox")
        del row["Binder Name"], row["Binder Type"]
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
        request = Request(self.url + "/api/import", data=buffer.getvalue().encode(),
                          headers={**headers, "X-Import-Binder": quote("Colección individual")}, method="POST")
        with urlopen(request, timeout=5) as response:
            result = json.load(response)
        self.assertEqual((result["quantity"], result["folder_scope"]), (4, "Colección individual"))
        state = self.get_state()
        self.assertEqual(state["imports"][0]["folder_scope"], "Colección individual")
        self.assertEqual({row["location"] for row in state["rows"]}, {"Magic binder", "Colección individual"})
        self.assertEqual((state["rows"][0]["game"], state["rows"][0]["finish"], state["rows"][0]["quantity"]), ("mtg", "Foil", 2))

        gun = dict.fromkeys(tcg.FIELDS, "")
        gun.update({"Collection": "gun", "List Type": "Folder", "List Name": "Gundam", "Card Name": "Test Unit",
                    "Set Code": "GD99", "Card Number": "GD99-001", "Printing": "Normal", "Condition": "NearMint",
                    "Language": "en", "Quantity": "3"})
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=sorted(tcg.FIELDS))
        writer.writeheader(); writer.writerow(gun)
        request = Request(self.url + "/api/import", data=buffer.getvalue().encode(), method="POST",
                          headers={**headers, "X-Filename": "Sorted.csv", "X-Import-Source": "sorted", "X-Import-Game": "gun"})
        with urlopen(request, timeout=5) as response:
            result = json.load(response)
        self.assertEqual((result["scope"], result["quantity"], result["imported_quantity"]), ("gun", 7, 3))
        self.assertEqual({row["location"]: row["quantity"] for row in self.get_state()["rows"]},
                         {"Magic binder": 2, "Colección individual": 2, "Gundam": 3})

    def test_manabox_accumulative_web_import(self):
        token = self.get_state()["token"]
        with urlopen(self.import_request(token), timeout=5) as response:
            self.assertEqual(json.load(response)["quantity"], 2)
        row = {"Name": "Test Card", "Set code": "TST", "Collector number": "7", "Foil": "normal",
               "Quantity": "3", "Condition": "near_mint", "Language": "en"}
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=list(row))
        writer.writeheader(); writer.writerow(row)
        headers = {"X-TCG-Token": token, "X-Filename": "ManaBox.csv", "X-Full-Snapshot": "yes",
                   "X-Import-Source": "manabox", "X-Import-Binder": quote("Nuevo binder"), "X-Import-Merge": "all",
                   "Content-Type": "application/octet-stream"}
        request = Request(self.url + "/api/import", data=buffer.getvalue().encode(), headers=headers, method="POST")
        with urlopen(request, timeout=5) as response:
            result = json.load(response)
        self.assertEqual((result["quantity"], result["imported_quantity"], result["merge_mode"]), (5, 3, "all"))
        with urlopen(request, timeout=5) as response:
            self.assertEqual(json.load(response)["status"], "unchanged")
        state = self.get_state()
        self.assertEqual(state["imports"][0]["folder_scope"], "Nuevo binder")
        self.assertEqual(state["imports"][0]["added_quantity"], 3)
        self.assertEqual({r["location"]: r["quantity"] for r in state["rows"]}, {"Test Commander": 2, "Nuevo binder": 3})

    def test_rejects_unconfirmed_and_cross_origin_import(self):
        token = self.get_state()["token"]
        cases = [(self.import_request("invalid"), 403),
                 (self.import_request(token, full=False), 400),
                 (self.import_request(token, origin="https://example.org"), 403),
                 (self.import_request(token, quantity=0), 400)]
        for request, code in cases:
            with self.assertRaises(HTTPError) as error:
                urlopen(request, timeout=5)
            self.assertEqual(error.exception.code, code)
        self.assertEqual(self.get_state()["imports"], [])

    def test_catalog_job_reports_result(self):
        token = self.get_state()["token"]
        result = {"total": 1, "matched": 1, "unmatched": 0, "errors": 0}
        with patch("gui.catalog.sync_catalog", return_value=result) as sync:
            request = Request(self.url + "/api/sync", headers={"X-TCG-Token": token},
                              data=b"", method="POST")
            with urlopen(request, timeout=5) as response:
                self.assertEqual(response.status, 202)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                job = self.get_state()["job"]
                if job["status"] == "complete":
                    break
                time.sleep(0.02)
            self.assertEqual(job["result"], result)
            sync.assert_called_once()

    def test_create_list_and_move_via_http(self):
        token = self.get_state()["token"]
        with urlopen(self.import_request(token), timeout=5):
            pass

        def post(path, data):
            request = Request(self.url + path, data=json.dumps(data).encode(),
                              headers={"X-TCG-Token":token, "Content-Type":"application/json"},
                              method="POST")
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        target = post("/api/lists", {"kind":"Folder","game":"mtg","name":"Local"})["key"]
        card = self.get_state()["rows"][0]
        post("/api/move", {"stock_key":card["stock_key"],"target":target,
                           "quantity":1,"board":""})
        rows = self.get_state()["rows"]
        self.assertEqual(sum(row["quantity"] for row in rows), 2)
        self.assertEqual(next(row["quantity"] for row in rows if row["location"]=="Local"), 1)
        self.assertEqual(next(row["quantity"] for row in rows if row["location"]=="Test Commander"), 1)

    def test_sale_api_retry_and_reconciliation(self):
        token = self.get_state()["token"]
        with urlopen(self.import_request(token, folder=True, quantity=5), timeout=5):
            pass
        stock_key = self.get_state()["rows"][0]["stock_key"]
        data = {"request_id":"sale-test", "kind":"sale", "currency":"CLP",
                "outgoing":[{"stock_key":stock_key,"quantity":2,"unit_value":"1500"}]}

        def request(secret=token):
            return Request(self.url + "/api/commerce", data=json.dumps(data).encode(),
                           headers={"X-TCG-Token":secret,"Content-Type":"application/json"}, method="POST")

        with self.assertRaises(HTTPError) as error:
            urlopen(request("invalid"), timeout=5)
        self.assertEqual(error.exception.code, 403)
        with urlopen(request(), timeout=5) as response:
            result = json.load(response)
        self.assertEqual(result["cash_minor"], 300000)
        with urlopen(request(), timeout=5) as response:
            self.assertEqual(json.load(response), result)
        state = self.get_state()
        self.assertEqual(state["rows"][0]["quantity"], 3)
        self.assertEqual(len(state["operations"]), 1)
        with self.assertRaises(HTTPError) as error:
            urlopen(self.import_request(token, folder=True, quantity=3), timeout=5)
        self.assertEqual(error.exception.code, 400)
        with urlopen(self.import_request(token, folder=True, quantity=3, reconcile_ids=[result["id"]]), timeout=5) as response:
            snapshot = json.load(response)
        state = self.get_state()
        self.assertEqual(state["rows"][0]["quantity"], 3)
        self.assertEqual(state["operations"][0]["reconciled_import_id"], snapshot["import_id"])

    def test_builder_plan_and_optimizer_via_http(self):
        token = self.get_state()["token"]
        with urlopen(self.import_request(token, folder=True, quantity=6), timeout=5):
            pass
        card = self.get_state()["rows"][0]
        with closing(self.server.app.connect()) as db, db:
            metadata = {"name": "Test Card", "type_line": "Creature — Wizard",
                        "color_identity": ["U"], "cmc": 2, "oracle_text": "",
                        "legalities": {"modern": "legal"}}
            db.execute("INSERT INTO catalog_metadata(printing_id,provider,external_id,fetched_at,attributes_json) VALUES (?,?,?,?,?)",
                       (card["printing_id"], "scryfall", "test-card", tcg.utc_now(), json.dumps(metadata)))

        def post(path, data):
            request = Request(self.url + "/api/builder/" + path, data=json.dumps(data).encode(),
                              headers={"X-TCG-Token": token, "Content-Type": "application/json"}, method="POST")
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        report = post("analyse", {"game": "mtg", "format": "mtg_modern", "text": "5 Test Card"})
        self.assertEqual(report["totals"]["free"], 5)
        plan = post("save", {**report, "name": "Test Plan"})
        built = post("build", plan)
        self.assertEqual(built["quantity"], 5)
        self.assertEqual(post("load", plan)["totals"]["assigned"], 5)
        self.assertEqual(post("build", plan)["quantity"], 0)

        improvement = post("improve", {"deck_key": built["deck_key"], "mode": "local", "limit": 1})
        self.assertTrue(any("5 copias" in error for error in improvement["validation_before"]["errors"]))
        self.assertTrue(improvement["changes"][0]["applicable"])
        self.assertIsNone(improvement["changes"][0]["add"])
        payload = {"deck_key": built["deck_key"], "fingerprint": improvement["fingerprint"],
                   "changes": improvement["changes"], "return_to": card["location_key"]}
        result = post("apply-improvements", payload)
        self.assertEqual(result["removed"], 1)
        self.assertFalse(any("5 copias" in error for error in result["validation"]["errors"]))
        self.assertEqual(result["validation"], improvement["validation_after"])
        with self.assertRaises(HTTPError) as error:
            post("apply-improvements", payload)
        self.assertEqual(error.exception.code, 400)
        state = self.get_state()
        self.assertEqual(sum(row["quantity"] for row in state["rows"]), 6)
        self.assertEqual(sum(row["quantity"] for row in state["rows"] if row["location_key"] == built["deck_key"]), 4)

    def test_trade_api_receipt_and_void(self):
        token = self.get_state()["token"]
        with urlopen(self.import_request(token, folder=True, quantity=5), timeout=5):
            pass

        def post(path, data):
            request = Request(self.url + path, data=json.dumps(data).encode(),
                              headers={"X-TCG-Token":token,"Content-Type":"application/json"}, method="POST")
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        result = post("/api/commerce", {"request_id":"trade-test", "kind":"trade", "currency":"USD",
                      "outgoing":[{"stock_key":self.get_state()["rows"][0]["stock_key"],"quantity":1}],
                      "incoming":[{"game":"gun","card_name":"Test Gundam","set_code":"GD99",
                                   "collector_number":"GD99-001","finish":"Normal","language":"en",
                                   "condition":"NearMint","quantity":2}], "cash_adjustment":"-2.50"})
        self.assertEqual(result["cash_minor"], -250)
        state = self.get_state()
        self.assertEqual(sum(row["quantity"] for row in state["rows"]), 6)
        self.assertEqual(next(row for row in state["rows"] if row["game"]=="gun")["catalog_status"], "unsynced")
        post("/api/commerce/void", {"id":result["id"]})
        state = self.get_state()
        self.assertEqual(len(state["rows"]), 1)
        self.assertEqual(state["rows"][0]["quantity"], 5)
        self.assertIsNotNone(state["operations"][0]["voided_at"])

    def test_simulator_api_is_reproducible_and_read_only(self):
        token = self.get_state()["token"]
        with urlopen(self.import_request(token, folder=True, quantity=60), timeout=5):
            pass
        source = self.get_state()["rows"][0]
        with closing(self.server.app.connect()) as db, db:
            card = {"name": "Test Card", "type_line": "Basic Land — Island", "produced_mana": ["U"],
                    "color_identity": ["U"], "cmc": 0, "legalities": {"modern": "legal"}}
            db.execute("INSERT INTO catalog_metadata(printing_id,provider,external_id,fetched_at,attributes_json) VALUES (?,?,?,?,?)",
                       (source["printing_id"], "scryfall", "test", tcg.utc_now(), json.dumps(card)))

        def post(path, value):
            request = Request(self.url + path, data=json.dumps(value).encode(),
                              headers={"X-TCG-Token": token, "Content-Type": "application/json"}, method="POST")
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        deck = post("/api/lists", {"name": "Test Simulation", "game": "mtg", "kind": "Deck", "format": "mtg_modern"})
        post("/api/move", {"stock_key": source["stock_key"], "target": deck["key"], "quantity": 60, "board": "Main Deck"})
        before = self.get_state()
        inputs = {"deck_key": deck["key"], "games": 10, "turns": 3, "seed": 55, "mode": "solo"}
        report = post("/api/simulator/run", inputs)
        self.assertEqual(report, post("/api/simulator/run", inputs))
        self.assertEqual(report["results"][0]["turns"][2]["resources"], 3)
        self.assertEqual(report["results"][0]["average_played"], 0)
        with self.assertRaises(HTTPError) as error:
            post("/api/simulator/run", {**inputs, "games": 2001})
        self.assertEqual(error.exception.code, 400)
        after = self.get_state()
        self.assertEqual(before["rows"], after["rows"])
        self.assertEqual(before["validations"], after["validations"])

    def test_price_edit_history_restore_and_background_refresh(self):
        token = self.get_state()["token"]
        with urlopen(self.import_request(token, folder=True, quantity=3), timeout=5):
            pass
        row = self.get_state()["rows"][0]
        identifier = row["printing_id"]

        def post(path, data):
            request = Request(self.url + "/api/prices/" + path, data=json.dumps(data).encode(),
                              headers={"X-TCG-Token": token, "Content-Type": "application/json"}, method="POST")
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        self.assertEqual(post("set", {"printing_id":identifier,"price":"1500","currency":"CLP"})["price_minor"],150000)
        saved = self.get_state()["rows"][0]
        self.assertEqual((saved["quantity"],saved["market_price_minor"],saved["currency"],saved["imported_market_price_minor"]), (3,150000,"CLP",120))
        self.assertEqual(post("history", {"printing_id":identifier})["updates"][0]["source"],"manual")
        with self.assertRaises(HTTPError) as error:
            post("set", {"printing_id":identifier,"price":"1.20","currency":"CLP"})
        self.assertEqual(error.exception.code,400)
        post("restore", {"printing_id":identifier})
        self.assertEqual(self.get_state()["rows"][0]["market_price_minor"],120)
        mocked = {"total":1,"updated":1,"unchanged":0,"manual":0,"unavailable":0,"errors":0,"issues":[]}
        with patch("gui.pricing.refresh_prices",return_value=mocked) as refresh:
            self.assertEqual(post("refresh", {"printing_id":identifier})["kind"],"prices")
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                job=self.get_state()["job"]
                if job["status"]=="complete": break
                time.sleep(.02)
            self.assertEqual(job["kind"],"prices")
            self.assertEqual(job["result"],mocked)
            refresh.assert_called_once()


if __name__ == "__main__":
    unittest.main()
