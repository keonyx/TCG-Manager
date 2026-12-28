#!/usr/bin/env python3
"""TCG Manager: inventario local de cartas respaldado por SQLite."""

import argparse
import csv
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import unicodedata

from import_formats import FIELDS, MARKET, FORMATS, SnapshotImportError, adapter_warnings, get_format


ROOT = Path(__file__).resolve().parent
VERSION = "0.8.0-dev"
GAMES = {"mtg", "gun"}


def folded(value):
    return unicodedata.normalize("NFC", value.strip()).casefold()


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path):
    db = sqlite3.connect(str(path), timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    return db


def parse_price(raw, line):
    if not raw:
        return None
    try:
        value = Decimal(raw)
        minor = value * 100
        if (not value.is_finite() or value < 0 or
                minor != minor.to_integral_value() or minor > 10 ** 12):
            raise ValueError
        return int(minor) or None
    except (InvalidOperation, ValueError, OverflowError):
        raise SnapshotImportError(
            "Fila {}: precio inválido o precisión no soportada: {!r}".format(line, raw)
        )


def status_for(kind, name, parent_name):
    if kind == "Deck":
        return "deck"
    designation = folded(name + " " + parent_name)
    if "intercambio" in designation or "venta" in designation:
        return "available"
    return "collection"


def read_snapshot(path, source="sorted", game_scope=None, binder_name=None):
    path = Path(path)
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    try:
        stream = io.StringIO(data.decode("utf-8-sig"), newline="")
    except UnicodeDecodeError:
        raise SnapshotImportError("El archivo debe estar codificado en UTF-8.")

    first = stream.readline().strip().strip('"')
    offset = 1 if first.lower() == "sep=," else 0
    if not offset:
        stream.seek(0)

    reader = csv.DictReader(stream, strict=True)
    fieldnames = reader.fieldnames or []
    if len(fieldnames) != len(set(fieldnames)):
        raise SnapshotImportError("Hay encabezados repetidos.")
    adapter, columns = get_format(source, fieldnames)
    if binder_name is not None:
        if source != "manabox" or not binder_name.strip():
            raise SnapshotImportError("Indica un nombre válido para la carpeta individual de ManaBox.")
        binder_name = unicodedata.normalize("NFC", binder_name.strip())
    if source == "manabox":
        binder_columns = {"Binder Name", "Binder Type"} & set(columns.values())
        if len(binder_columns) == 1:
            raise SnapshotImportError("La exportación de ManaBox tiene columnas de carpeta incompletas.")
        if not binder_columns and binder_name is None:
            raise SnapshotImportError("Este CSV es de una carpeta o lista individual de ManaBox. Indica el nombre de la carpeta física.")
        if binder_columns and binder_name is not None:
            raise SnapshotImportError("Este CSV contiene nombres de carpetas. Selecciona la importación de colección completa.")

    raw_rows = []
    groups = {}
    metadata = {}
    warnings = []
    source_warnings = Counter()
    printing_locations = defaultdict(set)

    for raw in reader:
        line = reader.line_num + offset
        if None in raw or any(value is None for value in raw.values()):
            raise SnapshotImportError(
                "Fila {}: estructura CSV incompleta o columnas sobrantes.".format(line)
            )
        if not any(value.strip() for value in raw.values()):
            continue

        raw_rows.append((line, raw))
        normalized = {columns[key]: value.strip() for key, value in raw.items()}
        if binder_name is not None:
            normalized.update({"Binder Name": binder_name, "Binder Type": "binder"})
        row = adapter.convert(normalized, line, source_warnings)
        if row is None:
            continue
        game = row["Collection"].lower()
        kind = row["List Type"].title()
        if game not in GAMES or adapter.game and game != adapter.game or kind not in {"Folder", "Deck"}:
            raise SnapshotImportError(
                "Fila {}: juego o tipo de lista no soportado ({}, {}).".format(
                    line, game, kind
                )
            )
        if game_scope and game != game_scope:
            source_warnings["outside_scope"] += 1
            continue

        required = (
            "List Name", "Card Name", "Set Code", "Card Number", "Printing",
            "Language", "Condition",
        )
        if any(not row[key] for key in required):
            raise SnapshotImportError(
                "Fila {}: campo de identidad obligatorio vacío.".format(line)
            )
        if kind == "Deck" and (not row["Format"] or not row["Board"]):
            raise SnapshotImportError(
                "Fila {}: deck sin formato o sección.".format(line)
            )

        try:
            quantity = int(row["Quantity"])
            if not 1 <= quantity <= 10 ** 7:
                raise ValueError
        except ValueError:
            raise SnapshotImportError(
                "Fila {}: cantidad positiva inválida.".format(line)
            )

        price = parse_price(row[MARKET], line)
        location = (
            game, kind, row["List Name"], row["Parent List Type"],
            row["Parent List Name"], row["Format"],
        )
        identity = (
            game, row["Set Code"].upper(), folded(row["Card Number"]),
            folded(row["Printing"]), folded(row["Language"]),
        )
        card_key = folded(row["Card Name"])
        info = (
            card_key, row["Card Name"], row["Set Name"], row["Printing"],
            row["Card Number"], row["Rarity"],
        )
        if identity in metadata and metadata[identity][0] != card_key:
            raise SnapshotImportError(
                "Fila {}: mismo identificador con nombres distintos: {}.".format(
                    line, identity
                )
            )
        metadata.setdefault(identity, info)

        group_key = (location, identity, row["Board"], folded(row["Condition"]))
        groups.setdefault(group_key, {
            "quantity": 0,
            "prices": set(),
            "condition": row["Condition"],
        })
        groups[group_key]["quantity"] += quantity
        groups[group_key]["prices"].add(price)
        printing_locations[identity].add(location)

    if not groups:
        raise SnapshotImportError("Exportación vacía: no se reemplaza el inventario.")

    for group in groups.values():
        prices = group["prices"]
        if len(prices) == 1 and None not in prices:
            group["market_price_minor"] = next(iter(prices))
            group["market_status"] = "known"
        elif prices == {None}:
            group["market_price_minor"] = None
            group["market_status"] = "unpriced"
        else:
            group["market_price_minor"] = None
            group["market_status"] = "conflict"

    for identity, locations in printing_locations.items():
        if len(locations) > 1:
            warnings.append((
                "cross_list",
                "{}: aparece en {}; comprobar que sean copias físicas distintas".format(
                    identity, ", ".join(sorted(loc[2] for loc in locations))
                ),
            ))

    for (location, identity, _board, _condition), group in groups.items():
        if group["market_status"] == "conflict":
            warnings.append((
                "price_conflict",
                "{} / {}: precios distintos; se conservaron las filas originales".format(
                    location[2], identity
                ),
            ))

    unpriced = sum(
        group["quantity"] for group in groups.values()
        if group["market_status"] != "known"
    )
    if unpriced:
        warnings.append((
            "unpriced",
            "{} unidades sin valoración verificable (precio cero, vacío o conflictivo).".format(
                unpriced
            ),
        ))

    warnings.extend(adapter_warnings(source_warnings))
    return digest, raw_rows, groups, metadata, warnings


def ensure_printing(db, identity, info):
    game, set_code, number_key, finish_key, language_key = identity
    card_key, name, set_name, finish, display_number, rarity = info
    db.execute("INSERT OR IGNORE INTO cards(game, name_key, name) VALUES (?, ?, ?)",
               (game, card_key, name))
    card_id = db.execute("SELECT id FROM cards WHERE game = ? AND name_key = ?",
                         (game, card_key)).fetchone()[0]
    printing = db.execute(
        "SELECT id, card_id FROM printings WHERE game = ? AND set_code = ? "
        "AND lower(collector_number) = ? AND finish_key = ? AND language = ?",
        (game, set_code, number_key, finish_key, language_key)).fetchone()
    if printing is None:
        return db.execute(
            "INSERT INTO printings(card_id, game, set_code, set_name, collector_number, finish, "
            "finish_key, language, rarity) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (card_id, game, set_code, set_name, display_number, finish, finish_key, language_key, rarity)
        ).lastrowid
    if printing["card_id"] != card_id:
        raise SnapshotImportError("Conflicto de identidad con el catálogo previo: {}.".format(identity))
    return printing["id"]


def check_commerce_stock(db):
    short = db.execute(
        "SELECT c.name, l.name AS location FROM commerce_adjustments a "
        "JOIN locations l ON l.id=a.source_location_id JOIN printings p ON p.id=a.printing_id "
        "JOIN cards c ON c.id=p.card_id LEFT JOIN holdings h "
        "ON h.import_id=(SELECT MAX(id) FROM imports) AND h.location_id=a.source_location_id "
        "AND h.printing_id=a.printing_id AND h.board=a.source_board AND h.condition=a.condition "
        "WHERE COALESCE(h.quantity,0)+a.delta < 0 LIMIT 1").fetchone()
    if short:
        raise SnapshotImportError("Las operaciones pendientes dejarían stock negativo para {} en {}. "
                                  "Revisa las operaciones reflejadas en Sorted.".format(short["name"], short["location"]))


def prepare_additions(db, groups, source, mode, warnings):
    """Keep existing holdings intact, including their valuation provenance."""
    stock = Counter()
    baseline = Counter()
    for row in db.execute("SELECT game,set_code,collector_number,finish,language,quantity FROM inventory"):
        identity = (row[0], row[1].upper(), folded(row[2]), folded(row[3]), folded(row[4]))
        stock[identity] += row[5]
    for row in db.execute("SELECT p.game,p.set_code,p.collector_number,p.finish,p.language,h.quantity "
                          "FROM holdings h JOIN latest_import i ON i.id=h.import_id JOIN printings p ON p.id=h.printing_id"):
        identity = (row[0], row[1].upper(), folded(row[2]), folded(row[3]), folded(row[4]))
        baseline[identity] += row[5]
    remaining = stock | baseline  # Pending sales cannot cause old copies to be added again.
    occupied = {tuple(row) for row in db.execute("SELECT game,list_type,name,parent_type,parent_name,format FROM locations")}
    accepted = {}
    skipped = 0
    overlap = 0
    for key, group in sorted(groups.items(), key=lambda item: (item[0][0] not in occupied, item[0])):
        identity = key[1]
        matched = min(remaining[identity], group["quantity"])
        remaining[identity] -= matched
        overlap += matched
        quantity = group["quantity"] - matched if mode == "missing" else group["quantity"]
        skipped += group["quantity"] - quantity
        if quantity:
            accepted[key] = dict(group, quantity=quantity)

    # Preserve complete source locations. A colliding name gets a separate
    # folder so no group, imported price or source stock is overwritten.
    mapped = {}
    locations = {key[0] for key in accepted}
    reserved = occupied | locations
    for location in sorted(locations):
        target = location
        if location in occupied:
            label = FORMATS[source].label.split(" (")[0]
            index = 1
            while target in reserved:
                suffix = f" · {label}" if index == 1 else f" · {label} {index}"
                target = (*location[:2], location[2] + suffix, *location[3:])
                index += 1
            reserved.add(target)
            warnings.append(("addition_folder", f"Carpeta existente conservada: {location[2]}. Nuevas copias en {target[2]}."))
        mapped[location] = target
    if skipped:
        warnings.append(("already_in_collection", f"{skipped} copias coinciden con existencias y se conservaron sin añadir duplicados."))
    elif overlap:
        warnings.append(("additional_copies", f"{overlap} copias coinciden con impresiones existentes y se añadieron como copias físicas adicionales."))
    return {(mapped[key[0]], *key[1:]): group for key, group in accepted.items()}, skipped


def import_snapshot(db, path, currency=None, allow_missing_lists=False,
                    allow_historical=False, reconcile_ids=None, source="sorted", game_scope=None, binder_name=None,
                    merge_mode=None):
    adapter = FORMATS.get(source)
    if not adapter:
        raise SnapshotImportError("Formato de importación no admitido.")
    if merge_mode is not None and (source != "manabox" or merge_mode not in {"missing", "all"}):
        raise SnapshotImportError("Modalidad acumulativa no admitida para esta aplicación de origen.")
    if merge_mode and reconcile_ids:
        raise SnapshotImportError("La importación acumulativa conserva las operaciones comerciales pendientes.")
    if game_scope is not None and (game_scope not in GAMES or adapter.game and adapter.game != game_scope):
        raise SnapshotImportError("El juego seleccionado no es compatible con el formato de importación.")
    scope = adapter.game or game_scope
    try:
        digest, raw, groups, metadata, warnings = read_snapshot(path, source, scope, binder_name)
    except csv.Error as error:
        raise SnapshotImportError(f"CSV inválido: {error}") from error
    imported_quantity = sum(group["quantity"] for group in groups.values())
    source_quantity = imported_quantity
    skipped_quantity = 0
    locations = {key[0] for key in groups}
    binder_location = next(iter(locations)) if binder_name is not None else None
    if binder_location:
        binder_name = binder_location[2]
        if reconcile_ids:
            raise SnapshotImportError("La importación de una carpeta individual conserva las operaciones comerciales pendientes.")

    try:
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute("SELECT * FROM latest_import").fetchone()
        if merge_mode:
            previous_addition = db.execute("SELECT a.* FROM import_additions a JOIN imports i ON i.id=a.import_id "
                                           "JOIN import_sources s ON s.import_id=i.id WHERE i.sha256=? AND s.source=? AND a.binder_name=? "
                                           "ORDER BY i.id DESC LIMIT 1", (digest, source, binder_name or "")).fetchone()
            if previous_addition:
                db.rollback()
                return {"status": "unchanged", "import_id": latest["id"], "quantity": latest["total_quantity"],
                        "imported_quantity": 0, "source_quantity": source_quantity, "skipped_quantity": previous_addition["skipped_quantity"],
                        "source": source, "scope": scope, "folder_scope": binder_name, "merge_mode": previous_addition["mode"], "warnings": []}
            groups, skipped_quantity = prepare_additions(db, groups, source, merge_mode, warnings)
            imported_quantity = sum(group["quantity"] for group in groups.values())
            locations = {key[0] for key in groups}
        target_id = None
        if binder_location:
            target = db.execute("SELECT id FROM locations WHERE game=? AND list_type=? AND name=? "
                                "AND parent_type=? AND parent_name=? AND format=?", binder_location).fetchone()
            target_id = target[0] if target else None
        current = latest
        if latest:
            current_id = latest["id"]
            if binder_location:
                origin = db.execute("SELECT COALESCE(lo.origin_import_id,go.origin_import_id,h.import_id) "
                                    "FROM holdings h JOIN locations l ON l.id=h.location_id "
                                    "LEFT JOIN import_location_origins lo ON lo.import_id=h.import_id AND lo.location_id=h.location_id "
                                    "LEFT JOIN import_game_origins go ON go.import_id=h.import_id AND go.game=l.game "
                                    "WHERE h.import_id=? AND h.location_id=? LIMIT 1", (current_id, target_id)).fetchone()
                current_id = origin[0] if origin else None
            elif scope:
                origin = db.execute("SELECT origin_import_id FROM import_game_origins WHERE import_id=? AND game=?",
                                    (current_id, scope)).fetchone()
                if origin:
                    current_id = origin[0]
            current = db.execute("SELECT i.*, COALESCE(s.source,'sorted') AS source,s.game_scope,f.location_id AS folder_id,a.mode AS merge_mode FROM imports i "
                                 "LEFT JOIN import_sources s ON s.import_id=i.id LEFT JOIN import_folder_scopes f ON f.import_id=i.id "
                                 "LEFT JOIN import_additions a ON a.import_id=i.id "
                                 "WHERE i.id=?", (current_id,)).fetchone()
        same_source = bool(not merge_mode and current and current["merge_mode"] is None and current["source"] == source and current["sha256"] == digest and
                           (scope or current["game_scope"] is None) and
                           current["folder_id"] == (target_id if binder_location else None))
        if same_source and reconcile_ids:
            raise SnapshotImportError("Para conciliar operaciones se necesita una instantánea nueva.")
        if same_source and current["currency"] == currency:
            db.rollback()
            return {
                "status": "unchanged",
                "import_id": latest["id"],
                "quantity": latest["total_quantity"],
                "imported_quantity": imported_quantity,
                "source": source, "scope": scope,
                "folder_scope": binder_name,
                "warnings": [],
            }

        pending_ids = {row[0] for row in db.execute(
            "SELECT id FROM commerce_operations WHERE reconciled_import_id IS NULL AND voided_at IS NULL")}
        if pending_ids and reconcile_ids is None:
            raise SnapshotImportError("Indica qué operaciones comerciales ya están reflejadas en el CSV, "
                                      "o confirma que se conservarán todas como pendientes.")
        if reconcile_ids is not None and (not isinstance(reconcile_ids, list)
                or any(type(i) is not int for i in reconcile_ids) or not set(reconcile_ids) <= pending_ids):
            raise SnapshotImportError("Selección de operaciones comerciales no válida. Actualiza el inventario.")
        if scope and reconcile_ids:
            cross_game = db.execute(
                "SELECT 1 FROM commerce_lines a JOIN printings p ON p.id=a.printing_id "
                "WHERE p.game<>? AND a.operation_id IN (" + ",".join("?" for _ in reconcile_ids) + ") LIMIT 1",
                (scope, *reconcile_ids)).fetchone()
            if cross_game:
                raise SnapshotImportError("La importación de un juego no puede conciliar operaciones que incluyan otros juegos.")

        historical = db.execute(
            "SELECT i.id FROM imports i LEFT JOIN import_folder_scopes f ON f.import_id=i.id "
            "LEFT JOIN import_additions a ON a.import_id=i.id "
            "WHERE a.import_id IS NULL AND i.sha256=? AND i.id<>COALESCE(?,0) AND " +
            ("f.location_id=?" if binder_location else "f.location_id IS NULL"),
            (digest, current["id"] if current else None, target_id) if binder_location else
            (digest, current["id"] if current else None),
        ).fetchone()
        if not merge_mode and historical and not same_source and not allow_historical:
            raise SnapshotImportError(
                "El CSV coincide con una instantánea histórica; use una exportación "
                "reciente o --allow-historical para restaurarla."
            )

        previous = {
            tuple(row) for row in db.execute(
                "SELECT DISTINCT l.game, l.list_type, l.name, l.parent_type, "
                "l.parent_name, l.format FROM holdings h "
                "JOIN locations l ON l.id = h.location_id "
                "JOIN latest_import i ON i.id = h.import_id"
            )
        }
        if merge_mode:
            previous = set()
        elif binder_location:
            previous &= {binder_location}
        elif scope:
            previous = {location for location in previous if location[0] == scope}
        missing = previous - locations
        if missing and reconcile_ids:
            expected = defaultdict(lambda: defaultdict(int))
            for row in db.execute(
                "SELECT l.game,l.list_type,l.name,l.parent_type,l.parent_name,l.format,"
                "h.printing_id,h.board,h.condition,h.quantity FROM holdings h "
                "JOIN locations l ON l.id=h.location_id JOIN latest_import i ON i.id=h.import_id"):
                expected[tuple(row)[:6]][tuple(row)[6:9]] += row["quantity"]
            for row in db.execute(
                "SELECT l.game,l.list_type,l.name,l.parent_type,l.parent_name,l.format,"
                "a.printing_id,a.source_board,a.condition,a.quantity,a.direction FROM commerce_lines a "
                "JOIN locations l ON l.id=a.source_location_id WHERE a.operation_id IN (" +
                ",".join("?" for _ in reconcile_ids) + ")", tuple(reconcile_ids)):
                expected[tuple(row)[:6]][tuple(row)[6:9]] += row["quantity"] * (1 if row["direction"] == "in" else -1)
            emptied = {location for location in missing if not any(expected[location].values())}
            if emptied:
                warnings.append(("commerce_empty_lists", "Listas vaciadas por operaciones conciliadas: " +
                                 ", ".join(sorted(location[2] for location in emptied))))
            missing -= emptied
        if missing and not allow_missing_lists:
            raise SnapshotImportError(
                "Faltan listas de la exportación anterior: {}. Exporte toda la "
                "colección o use --allow-missing-lists si las eliminó o renombró.".format(
                    ", ".join(sorted(item[2] for item in missing))
                )
            )
        if missing:
            warnings.append((
                "missing_lists",
                "Listas ausentes por decisión confirmada: {}".format(
                    ", ".join(sorted(item[2] for item in missing))
                ),
            ))

        location_ids = {}
        for location in sorted(locations):
            db.execute(
                "INSERT OR IGNORE INTO locations "
                "(game, list_type, name, parent_type, parent_name, format, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                location + (status_for(location[1], location[2], location[4]),),
            )
            location_ids[location] = db.execute(
                "SELECT id FROM locations WHERE game = ? AND list_type = ? "
                "AND name = ? AND parent_type = ? AND parent_name = ? AND format = ?",
                location,
            ).fetchone()[0]

        printing_ids = {}
        for identity, info in sorted(metadata.items()):
            printing_ids[identity] = ensure_printing(db, identity, info)

        retained_rows, retained_quantity = 0, 0
        retain_filter = "1=1" if merge_mode else "h.location_id<>?" if binder_location else "l.game<>?"
        retain_params = () if merge_mode else (location_ids[binder_location] if binder_location else scope,)
        if scope and latest:
            retained_rows, retained_quantity = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(h.quantity),0) FROM holdings h "
                "JOIN locations l ON l.id=h.location_id WHERE h.import_id=? AND " + retain_filter,
                (latest["id"], *retain_params)).fetchone()
        total = imported_quantity + retained_quantity
        cursor = db.execute(
            "INSERT INTO imports "
            "(imported_at, filename, sha256, currency, source_rows, total_quantity, "
            "consolidated_rows, warning_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (utc_now(), Path(path).name, digest, currency, len(raw), total,
             len(groups) + retained_rows, len(warnings)),
        )
        import_id = cursor.lastrowid
        db.execute("INSERT INTO import_sources VALUES (?, ?, ?)", (import_id, source, scope))
        if merge_mode:
            db.execute("INSERT INTO import_additions VALUES (?, ?, ?, ?, ?)",
                       (import_id, merge_mode, binder_name or "", skipped_quantity, imported_quantity))
        elif binder_location:
            db.execute("INSERT INTO import_folder_scopes VALUES (?, ?)", (import_id, retain_params[0]))
        for game in sorted(GAMES):
            origin_id = import_id
            if scope and game != scope and latest:
                previous_origin = db.execute("SELECT origin_import_id FROM import_game_origins WHERE import_id=? AND game=?",
                                             (latest["id"], game)).fetchone()
                origin_id = previous_origin[0] if previous_origin else latest["id"]
            db.execute("INSERT INTO import_game_origins VALUES (?, ?, ?)", (import_id, game, origin_id))
        db.executemany(
            "INSERT INTO source_rows VALUES (?, ?, ?)",
            [
                (import_id, line, json.dumps(row, ensure_ascii=False))
                for line, row in raw
            ],
        )
        db.executemany(
            "INSERT INTO holdings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    import_id, location_ids[location], printing_ids[identity], board,
                    group["condition"], group["quantity"],
                    group["market_price_minor"], group["market_status"],
                )
                for (location, identity, board, _condition), group in groups.items()
            ],
        )
        if retained_rows:
            db.execute("INSERT INTO holdings SELECT ?,h.location_id,h.printing_id,h.board,h.condition,"
                       "h.quantity,h.market_price_minor,h.market_status FROM holdings h JOIN locations l ON l.id=h.location_id "
                       "WHERE h.import_id=? AND " + retain_filter, (import_id, latest["id"], *retain_params))
            db.execute("INSERT INTO import_location_origins SELECT ?, h.location_id, "
                       "COALESCE(lo.origin_import_id,go.origin_import_id,h.import_id) "
                       "FROM holdings h JOIN locations l ON l.id=h.location_id "
                       "LEFT JOIN import_location_origins lo ON lo.import_id=h.import_id AND lo.location_id=h.location_id "
                       "LEFT JOIN import_game_origins go ON go.import_id=h.import_id AND go.game=l.game "
                       "WHERE h.import_id=? AND " + retain_filter + " GROUP BY h.location_id",
                       (import_id, latest["id"], *retain_params))
        db.executemany(
            "INSERT INTO import_warnings VALUES (?, ?, ?)",
            [(import_id, code, detail) for code, detail in warnings],
        )
        db.executemany("UPDATE commerce_operations SET reconciled_import_id=? WHERE id=?",
                       [(import_id, identifier) for identifier in set(reconcile_ids or [])])
        check_commerce_stock(db)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "status": "imported",
        "import_id": import_id,
        "quantity": total,
        "imported_quantity": imported_quantity,
        "source": source, "scope": scope,
        "folder_scope": binder_name,
        "merge_mode": merge_mode,
        "source_quantity": source_quantity,
        "skipped_quantity": skipped_quantity,
        "source_rows": len(raw),
        "consolidated_rows": len(groups) + retained_rows,
        "warnings": warnings,
    }


def print_summary(db):
    latest = db.execute("SELECT * FROM latest_import").fetchone()
    if latest is None:
        print("No hay importaciones.")
        return
    source_info = db.execute("SELECT source,game_scope FROM import_sources WHERE import_id=?", (latest["id"],)).fetchone()
    label = FORMATS[source_info["source"]].label if source_info and source_info["source"] in FORMATS else "Sorted"
    print("Instantánea {} | {} | {} | {} UTC".format(latest["id"], latest["filename"], label, latest["imported_at"]))
    print(
        "{} filas originales, {} consolidadas, {} cartas.".format(
            latest["source_rows"], latest["consolidated_rows"],
            latest["total_quantity"],
        )
    )
    print("Moneda: {}".format(latest["currency"] or "no declarada en CSV"))
    effective = db.execute("SELECT COALESCE(SUM(quantity),0) FROM inventory").fetchone()[0]
    print("Existencias vigentes con operaciones comerciales: {} cartas.".format(effective))
    rows = db.execute(
        "SELECT game, status, location, currency, SUM(quantity) AS cards, COUNT(*) AS records, "
        "SUM(market_total_minor) AS value_minor, "
        "SUM(CASE WHEN market_total_minor IS NULL THEN quantity ELSE 0 END) AS unpriced "
        "FROM inventory GROUP BY game, status, location, currency "
        "ORDER BY game, status, location, currency"
    )
    for row in rows:
        value = (row["value_minor"] or 0) / 100
        print(
            "{} | {:10} | {}: {} cartas, {} registros, valoración parcial {:.2f} {}, "
            "{} sin precio confirmado".format(
                row["game"], row["status"], row["location"], row["cards"],
                row["records"], value, row["currency"] or "(moneda sin confirmar)", row["unpriced"],
            )
        )
    print("Advertencias: {}".format(latest["warning_count"]))


def list_inventory(db, game=None, status=None):
    clauses = []
    values = []
    if game:
        clauses.append("game = ?")
        values.append(game)
    if status:
        clauses.append("status = ?")
        values.append(status)
    sql = "SELECT * FROM inventory"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY game, location, card_name, set_code, collector_number"
    for row in db.execute(sql, values):
        price = (
            "{:.2f} {}".format(row["market_price_minor"] / 100, row["currency"] or "(moneda sin confirmar)")
            if row["market_price_minor"] is not None else row["market_status"]
        )
        print(
            "{} x {} [{} {} | {}] — {} ({})".format(
                row["quantity"], row["card_name"], row["set_code"],
                row["collector_number"], row["finish"], row["location"], price,
            )
        )


def export_inventory(db, path, game=None, status=None, enriched=False):
    clauses = []
    values = []
    if game:
        clauses.append("game = ?")
        values.append(game)
    if status:
        clauses.append("status = ?")
        values.append(status)
    sql = "SELECT * FROM " + ("enriched_inventory" if enriched else "inventory")
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY game, location, card_name"
    rows = list(db.execute(sql, values))
    columns = list(rows[0].keys()) if rows else []
    with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        if columns:
            writer.writerow(columns)
            writer.writerows(tuple(row) for row in rows)
    print("Exportado: {}".format(path))


def build_parser():
    parser = argparse.ArgumentParser(prog="tcg.py")
    parser.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    parser.add_argument(
        "--db", default=str(ROOT / "data" / "tcg.sqlite3"),
        help="ruta de la base SQLite",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    import_parser = subparsers.add_parser("import", help="importar CSV completo de una colección compatible")
    import_parser.add_argument("csv")
    import_parser.add_argument("--full", action="store_true", required=True)
    import_parser.add_argument("--source", choices=list(FORMATS), default="sorted",
                               help="aplicación de origen (predeterminada: sorted)")
    import_parser.add_argument("--game-scope", choices=sorted(GAMES),
                               help="actualizar únicamente un juego de una exportación compatible")
    import_parser.add_argument("--binder-name", help="importar una carpeta física individual de ManaBox")
    import_parser.add_argument("--merge-mode", choices=("missing", "all"), help="añadir copias de ManaBox conservando la colección actual")
    import_parser.add_argument("--currency")
    import_parser.add_argument("--allow-missing-lists", action="store_true")
    import_parser.add_argument("--allow-historical", action="store_true")
    reconciliation = import_parser.add_mutually_exclusive_group()
    reconciliation.add_argument("--reconcile-operation", type=int, action="append")
    reconciliation.add_argument("--keep-commerce", action="store_true")

    subparsers.add_parser("summary", help="resumen del inventario vigente")
    list_parser = subparsers.add_parser("list", help="listar inventario")
    list_parser.add_argument("--game", choices=sorted(GAMES))
    list_parser.add_argument("--status", choices=("deck", "available", "collection"))

    export_parser = subparsers.add_parser("export", help="exportar vista normalizada")
    export_parser.add_argument("path")
    export_parser.add_argument("--game", choices=sorted(GAMES))
    export_parser.add_argument("--status", choices=("deck", "available", "collection"))
    export_parser.add_argument("--enriched", action="store_true",
                               help="incluir metadatos y fuentes del catálogo")

    subparsers.add_parser("history", help="mostrar historial de importaciones")
    subparsers.add_parser("review", help="mostrar notas manuales abiertas")
    catalog_parser = subparsers.add_parser(
        "catalog-sync", help="enriquecer impresiones con Scryfall y Deckodex"
    )
    catalog_parser.add_argument("--game", choices=sorted(GAMES))
    catalog_parser.add_argument("--refresh", action="store_true")
    subparsers.add_parser("catalog-status", help="mostrar cobertura del catálogo externo")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with connect(db_path) as db:
            if args.command == "import":
                result = import_snapshot(
                    db, args.csv, currency=args.currency,
                    allow_missing_lists=args.allow_missing_lists,
                    allow_historical=args.allow_historical,
                    reconcile_ids=[] if args.keep_commerce else args.reconcile_operation,
                    source=args.source, game_scope=args.game_scope, binder_name=args.binder_name, merge_mode=args.merge_mode,
                )
                print(json.dumps(result, ensure_ascii=False, indent=2))
            elif args.command == "summary":
                print_summary(db)
            elif args.command == "list":
                list_inventory(db, args.game, args.status)
            elif args.command == "export":
                export_inventory(db, args.path, args.game, args.status, args.enriched)
            elif args.command == "history":
                for row in db.execute("SELECT * FROM imports ORDER BY id DESC"):
                    print(
                        "{} | {} | {} cartas | {} | {}".format(
                            row["id"], row["imported_at"], row["total_quantity"],
                            row["filename"], row["sha256"][:12],
                        )
                    )
            elif args.command == "review":
                for row in db.execute(
                        "SELECT * FROM review_notes WHERE status = 'open' ORDER BY id"):
                    print("{} | {} | {}: {}".format(
                        row["id"], row["game"], row["card_name"], row["note"]
                    ))
            elif args.command == "catalog-sync":
                from catalog import sync_catalog
                result = sync_catalog(
                    db, db_path.parent / "cache", game=args.game,
                    refresh=args.refresh,
                )
                print(json.dumps(result, ensure_ascii=False, indent=2))
                if result["errors"] or result["unmatched"]:
                    return 1
            elif args.command == "catalog-status":
                rows = db.execute(
                    "SELECT p.game, COUNT(DISTINCT p.id) AS total, "
                    "COUNT(DISTINCT CASE WHEN s.printing_id IS NULL "
                    "THEN m.printing_id END) AS enriched "
                    "FROM printings p "
                    "JOIN inventory i ON i.printing_id = p.id "
                    "LEFT JOIN catalog_metadata m ON m.printing_id = p.id "
                    "LEFT JOIN catalog_sync_issues s ON s.printing_id = p.id "
                    "AND s.provider = m.provider "
                    "GROUP BY p.game ORDER BY p.game"
                )
                for row in rows:
                    print("{}: {}/{} enriquecidas".format(
                        row["game"], row["enriched"], row["total"]
                    ))
                issues = db.execute(
                    "SELECT p.game, c.name, p.set_code, p.collector_number, "
                    "s.provider, s.reason FROM catalog_sync_issues s "
                    "JOIN printings p ON p.id = s.printing_id "
                    "JOIN cards c ON c.id = p.card_id "
                    "WHERE p.id IN (SELECT DISTINCT printing_id FROM inventory) "
                    "ORDER BY p.game, c.name"
                )
                for row in issues:
                    print("PENDIENTE {} {} {} {} [{}]: {}".format(*row))
    except (OSError, sqlite3.Error, SnapshotImportError, csv.Error) as error:
        print("ERROR: {}".format(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

