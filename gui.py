"""Interfaz local de TCG Manager, sin dependencias externas."""

import argparse
import csv
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import secrets
import sqlite3
from tempfile import TemporaryDirectory
import threading
from urllib.parse import unquote, urlsplit
import webbrowser

import catalog
import commerce
import deck_builder
import deck_optimizer
import deck_validation
import match_simulator
import organizer
import pricing
import tcg


WEB_ROOT = Path(__file__).resolve().parent / "web"
MAX_UPLOAD = 20 * 1024 * 1024
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8")}


def query_rows(db, sql, parameters=()):
    return [dict(row) for row in db.execute(sql, parameters)]


class Application:
    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(tcg.connect(self.db_path)):
            pass
        self.token = secrets.token_urlsafe(32)
        self.write_lock = threading.Lock()
        self.job_lock = threading.Lock()
        self.job = {"status": "idle"}

    def connect(self):
        db = sqlite3.connect(str(self.db_path), timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def state(self):
        with self.job_lock:
            job = dict(self.job)
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            rows, lists, conflicts = organizer.inventory_state(db)
            validations = deck_validation.validate_decks(db, rows, lists)
            imports = query_rows(db, "SELECT i.*, COALESCE(s.source,'sorted') AS source, s.game_scope, "
                                    "COALESCE(l.name,NULLIF(a.binder_name,'')) AS folder_scope, a.mode AS merge_mode, "
                                    "a.added_quantity, a.skipped_quantity "
                                    "FROM imports i LEFT JOIN import_sources s ON s.import_id=i.id "
                                    "LEFT JOIN import_folder_scopes f ON f.import_id=i.id LEFT JOIN locations l ON l.id=f.location_id "
                                    "LEFT JOIN import_additions a ON a.import_id=i.id "
                                    "ORDER BY i.id DESC LIMIT 30")
            warnings = query_rows(db, "SELECT code, detail FROM import_warnings WHERE "
                                      "import_id=(SELECT MAX(id) FROM imports)")
            reviews = query_rows(db, "SELECT * FROM review_notes WHERE status='open' ORDER BY id")
            runs = query_rows(db, "SELECT * FROM catalog_sync_runs ORDER BY id DESC LIMIT 10")
            operations = commerce.history(db)
            plans = deck_builder.plans(db)
        return {"version": tcg.VERSION, "token": self.token, "rows": rows,
                "imports": imports, "warnings": warnings, "reviews": reviews,
                "runs": runs, "job": job, "lists": lists, "conflicts": conflicts,
                "validations": validations, "operations": operations, "deck_plans": plans}

    def organize(self, operation, data):
        if not self.write_lock.acquire(blocking=False):
            raise RuntimeError("Hay otra operación en curso.")
        try:
            with closing(self.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                return operation(db, data)
        finally:
            self.write_lock.release()

    def builder_query(self, operation, data):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            return operation(db, data, self.db_path.parent / "cache")

    def import_csv(self, name, raw, currency, reconcile_ids=None, source="sorted", allow_missing_lists=False, game_scope=None, binder_name=None, merge_mode=None):
        if not self.write_lock.acquire(blocking=False):
            raise RuntimeError("Hay otra operación en curso.")
        try:
            with TemporaryDirectory() as temp:
                # The name is display metadata only. Never use a client-supplied path.
                filename = name.replace("\\", "/").rsplit("/", 1)[-1]
                if (not filename.lower().endswith(".csv") or filename in {".csv", "..csv"}
                        or re.search(r'[<>:"|?*\x00-\x1f]', filename)
                        or Path(filename).is_reserved()):
                    raise ValueError("Selecciona un archivo CSV válido.")
                file = Path(temp) / filename
                file.write_bytes(raw)
                with closing(self.connect()) as db:
                    return tcg.import_snapshot(db, file, currency=currency, reconcile_ids=reconcile_ids,
                                               source=source, allow_missing_lists=allow_missing_lists, game_scope=game_scope,
                                               binder_name=binder_name, merge_mode=merge_mode)
        finally:
            self.write_lock.release()

    def start_sync(self, refresh=False):
        if not self.write_lock.acquire(blocking=False):
            raise RuntimeError("Hay otra operación en curso.")
        with self.job_lock:
            self.job = {"status": "running", "kind": "catalog"}

        def worker():
            try:
                with closing(self.connect()) as db:
                    result = catalog.sync_catalog(db, self.db_path.parent / "cache", refresh=refresh)
                job = {"status": "complete", "kind": "catalog", "result": result}
            except Exception as error:
                job = {"status": "error", "kind": "catalog", "message": str(error)}
            finally:
                with self.job_lock:
                    self.job = job
                self.write_lock.release()

        threading.Thread(target=worker, name="catalog-sync", daemon=True).start()

    def start_price_sync(self, data):
        pricing.refresh_settings(data)
        if not self.write_lock.acquire(blocking=False):
            raise RuntimeError("Hay otra operación en curso.")

        def progress(done, total, message):
            with self.job_lock:
                self.job = {"status": "running", "kind": "prices", "done": done, "total": total, "message": message}

        progress(0, 0, "Consultando precios de mercado…")

        def worker():
            try:
                with closing(self.connect()) as db, db:
                    result = pricing.refresh_prices(db, self.db_path.parent / "cache", data, progress=progress)
                job = {"status": "complete", "kind": "prices", "result": result}
            except Exception as error:
                job = {"status": "error", "kind": "prices", "message": str(error)}
            finally:
                with self.job_lock:
                    self.job = job
                self.write_lock.release()

        threading.Thread(target=worker, name="price-sync", daemon=True).start()

    def export(self):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            rows, _, _ = organizer.inventory_state(db)
            columns = [column[0] for column in db.execute("SELECT * FROM enriched_inventory LIMIT 0").description]
            buffer = io.StringIO(newline="")
            writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        return buffer.getvalue().encode("utf-8-sig")


class Handler(BaseHTTPRequestHandler):
    def send_bytes(self, status, content, content_type, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' https:; "
                         "style-src 'self'; script-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'self'")
        if filename:
            self.send_header("Content-Disposition", 'attachment; filename="{}"'.format(filename))
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, status, data):
        self.send_bytes(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8")

    def local_host(self):
        return self.headers.get("Host") in self.server.allowed_hosts

    def do_GET(self):
        if not self.local_host():
            self.send_json(403, {"error": "Host no permitido."})
            return
        path = urlsplit(self.path).path
        try:
            if path in ASSETS:
                name, content_type = ASSETS[path]
                self.send_bytes(200, (WEB_ROOT / name).read_bytes(), content_type)
            elif path == "/api/state":
                self.send_json(200, self.server.app.state())
            elif path == "/api/export":
                self.send_bytes(200, self.server.app.export(), "text/csv; charset=utf-8",
                                "inventario_enriquecido.csv")
            else:
                self.send_json(404, {"error": "Ruta no encontrada."})
        except (OSError, sqlite3.Error) as error:
            self.send_json(500, {"error": str(error)})

    def do_POST(self):
        app = self.server.app
        if (not self.local_host() or self.headers.get("X-TCG-Token") != app.token
                or self.headers.get("Origin") not in {None, "http://" + self.headers.get("Host", "")}):
            self.send_json(403, {"error": "Solicitud no autorizada."})
            return
        path = urlsplit(self.path).path
        try:
            if path == "/api/import":
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_UPLOAD:
                    raise ValueError("El archivo debe tener entre 1 byte y 20 MB.")
                if self.headers.get("X-Full-Snapshot") != "yes":
                    raise ValueError("Confirma que el CSV contiene toda la colección.")
                currency = self.headers.get("X-Currency") or None
                if currency not in (None, "USD", "CLP", "EUR"):
                    raise ValueError("Moneda no admitida.")
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError("Archivo incompleto.")
                selection = self.headers.get("X-Commerce-Reconcile")
                reconcile_ids = json.loads(selection) if selection is not None else None
                source = self.headers.get("X-Import-Source", "sorted")
                result = app.import_csv(unquote(self.headers.get("X-Filename", "collection.csv")),
                                        raw, currency, reconcile_ids, source=source,
                                        allow_missing_lists=self.headers.get("X-Allow-Missing-Lists") == "yes",
                                        game_scope=self.headers.get("X-Import-Game") or None,
                                        binder_name=unquote(self.headers["X-Import-Binder"]) if "X-Import-Binder" in self.headers else None,
                                        merge_mode=self.headers.get("X-Import-Merge") or None)
                self.send_json(200, result)
            elif path == "/api/sync":
                app.start_sync(refresh=self.headers.get("X-Catalog-Refresh") == "yes")
                self.send_json(202, {"status": "running"})
            elif path == "/api/prices/refresh":
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 10000:
                    raise ValueError("Solicitud de precios inválida.")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Solicitud de precios inválida.")
                app.start_price_sync(data)
                self.send_json(202, {"status": "running", "kind": "prices"})
            elif path in ("/api/builder/recommend", "/api/builder/analyse", "/api/builder/load", "/api/builder/improve", "/api/simulator/run", "/api/prices/history"):
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 250000:
                    raise ValueError("Solicitud de Deck Builder inválida.")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Solicitud de Deck Builder inválida.")
                operation = {"/api/builder/recommend":deck_builder.recommend,
                             "/api/builder/analyse":deck_builder.published,
                             "/api/builder/load":deck_builder.load_plan,
                             "/api/builder/improve":deck_optimizer.improve,
                             "/api/simulator/run":match_simulator.simulate,
                             "/api/prices/history":pricing.history}[path]
                self.send_json(200, app.builder_query(operation, data))
            elif path in ("/api/lists", "/api/move", "/api/resolve", "/api/commerce", "/api/commerce/void",
                          "/api/builder/save", "/api/builder/build", "/api/builder/apply-improvements", "/api/prices/set", "/api/prices/restore"):
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 100000:
                    raise ValueError("Solicitud de organización inválida.")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Solicitud de organización inválida.")
                operations = {"/api/lists": organizer.save_list,
                              "/api/move": organizer.move_cards,
                              "/api/resolve": organizer.resolve_conflict,
                              "/api/commerce": commerce.register,
                              "/api/commerce/void": commerce.void,
                              "/api/builder/save":deck_builder.save_plan,
                              "/api/builder/build":lambda db, data:deck_builder.build_plan(db, data, app.db_path.parent / "cache"),
                              "/api/builder/apply-improvements":deck_optimizer.apply_improvements,
                              "/api/prices/set":pricing.set_manual,
                              "/api/prices/restore":pricing.restore_sorted}
                self.send_json(200, app.organize(operations[path], data))
            else:
                self.send_json(404, {"error": "Ruta no encontrada."})
        except (ValueError, csv.Error, RuntimeError) as error:
            self.send_json(400, {"error": str(error)})
        except (OSError, sqlite3.Error) as error:
            self.send_json(500, {"error": str(error)})


def make_server(db_path, port=8765):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.app = Application(db_path)
    actual_port = server.server_address[1]
    server.allowed_hosts = {"127.0.0.1:{}".format(actual_port), "localhost:{}".format(actual_port)}
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(tcg.ROOT / "data" / "tcg.sqlite3"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    with make_server(args.db, args.port) as server:
        url = "http://127.0.0.1:{}".format(server.server_address[1])
        print("TCG Manager {} — {}".format(tcg.VERSION, url), flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
