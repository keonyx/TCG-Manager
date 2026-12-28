"""Organización local de copias físicas, conservando las instantáneas de Sorted."""

import json
import unicodedata


def source_key(row):
    return (row["source_location_id"], row["printing_id"],
            row["source_board"], row["condition"])


def list_key(kind, identifier):
    return "{}:{}".format(kind, identifier)


def board_options(game, format_name):
    if game == "gun":
        return ["Mainboard", "Resource Deck", "Sideboard"] if format_name == "gun_bo3" else ["Mainboard", "Resource Deck"]
    if "commander" in format_name.casefold():
        return ["Main Deck", "Commander", "Sideboard"]
    return ["Main Deck", "Sideboard"]


def list_records(db):
    records = {}
    for row in db.execute(
        "SELECT l.*, COALESCE(src.source,'sorted') AS import_source FROM locations l "
        "LEFT JOIN latest_import i ON 1=1 LEFT JOIN import_game_origins origin ON origin.import_id=i.id AND origin.game=l.game "
        "LEFT JOIN import_location_origins lo ON lo.import_id=i.id AND lo.location_id=l.id "
        "LEFT JOIN import_sources src ON src.import_id=COALESCE(lo.origin_import_id,origin.origin_import_id,i.id) WHERE l.id IN "
        "(SELECT location_id FROM holdings WHERE import_id=(SELECT MAX(id) FROM imports)) "
        "OR l.id IN (SELECT target_location_id FROM local_moves) "
        "OR l.id IN (SELECT source_location_id FROM commerce_adjustments)"
    ):
        entry = dict(row)
        entry.update(key=list_key("i", row["id"]), local=False, kind=row["list_type"],
                     commerce=row["parent_type"] == "TCG Manager" and row["parent_name"] == "Intercambios")
        records[entry["key"]] = entry
    for row in db.execute("SELECT * FROM local_lists ORDER BY game, name"):
        entry = dict(row)
        entry.update(key=list_key("l", row["id"]), local=True,
                     status="deck" if row["kind"] == "Deck" else "available")
        records[entry["key"]] = entry
    for entry in records.values():
        entry["boards"] = board_options(entry["game"], entry["format"]) if entry["kind"] == "Deck" else []
    return records


def inventory_state(db):
    """Apply allocations in creation order, capping to source stock."""
    lists = list_records(db)
    sources = {}
    for row in db.execute(
        "SELECT i.*, l.id AS source_location_id FROM enriched_inventory i "
        "JOIN locations l ON l.game=i.game AND l.list_type=i.list_type "
        "AND l.name=i.location AND l.parent_type=i.parent_type "
        "AND l.parent_name=i.parent_name AND l.format=i.format"
    ):
        entry = dict(row)
        entry["source_board"] = row["board"]
        entry["location_key"] = list_key("i", row["source_location_id"])
        entry["stock_key"] = "s:" + json.dumps(source_key(entry), ensure_ascii=False)
        entry["move_id"] = None
        sources[source_key(entry)] = entry

    remaining = {key: row["quantity"] for key, row in sources.items()}
    rows = []
    conflicts = []
    for move in db.execute(
        "SELECT m.*, c.name AS card_name FROM local_moves m "
        "JOIN printings p ON p.id=m.printing_id JOIN cards c ON c.id=p.card_id "
        "ORDER BY m.id"
    ):
        origin = source_key(move)
        available = remaining.get(origin, 0)
        applied = min(move["quantity"], available)
        target = list_key("l", move["target_list_id"]) if move["target_list_id"] else list_key("i", move["target_location_id"])
        destination = lists[target]
        if applied < move["quantity"]:
            conflicts.append({
                "id": move["id"], "card_name": move["card_name"],
                "destination": destination["name"], "requested": move["quantity"],
                "applied": applied, "missing": move["quantity"] - applied,
                "origin": list(origin),
            })
        if not applied:
            continue
        remaining[origin] -= applied
        row = dict(sources[origin])
        row.update(stock_key="m:{}".format(move["id"]), move_id=move["id"],
                   location=destination["name"], location_key=target,
                   list_type=destination["kind"], status=destination["status"],
                   format=destination["format"], board=move["target_board"],
                   parent_type=destination.get("parent_type", ""),
                   parent_name=destination.get("parent_name", ""))
        set_quantity(row, applied)
        rows.append(row)

    for key, source in sources.items():
        if remaining[key]:
            set_quantity(source, remaining[key])
            rows.append(source)

    rows.sort(key=lambda row: (row["game"], row["card_name"].casefold(), row["location"]))
    return rows, list(lists.values()), conflicts


def set_quantity(row, quantity):
    row["quantity"] = quantity
    if row["market_total_minor"] is not None:
        row["market_total_minor"] = row["market_price_minor"] * quantity


def save_list(db, data):
    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        raise ValueError("Introduce un nombre de 1 a 100 caracteres.")
    name = name.strip()
    key = unicodedata.normalize("NFC", name).casefold()
    kind = data.get("kind")
    game = data.get("game")
    if kind not in ("Folder", "Deck") or game not in ("mtg", "gun"):
        raise ValueError("Tipo de lista o juego no válido.")
    format_name = data.get("format", "").strip() if isinstance(data.get("format", ""), str) else ""
    if kind == "Folder":
        format_name = ""
    elif not format_name or len(format_name) > 60:
        raise ValueError("Introduce el formato del deck.")
    identifier = data.get("id")
    if identifier is not None:
        existing = db.execute("SELECT * FROM local_lists WHERE id=?", (identifier,)).fetchone()
        if not existing or existing["game"] != game or existing["kind"] != kind:
            raise ValueError("La lista no existe o pertenece a otro juego.")
        if kind == "Deck":
            assigned_boards = {row[0] for row in db.execute(
                "SELECT DISTINCT target_board FROM local_moves WHERE target_list_id=?", (identifier,)
            )}
            if assigned_boards - set(board_options(game, format_name)):
                raise ValueError("Mueve primero las cartas de secciones incompatibles con el nuevo formato.")
    duplicate = db.execute(
        "SELECT id FROM local_lists WHERE game=? AND kind=? AND name_key=?",
        (game, kind, key),
    ).fetchone()
    if duplicate and duplicate["id"] != identifier:
        raise ValueError("Ya tienes una lista local con ese nombre.")
    if any(not item["local"] and item["game"] == game and item["kind"] == kind
           and unicodedata.normalize("NFC", item["name"]).casefold() == key
           for item in list_records(db).values()):
        raise ValueError("Ya existe una lista importada con ese nombre.")
    if identifier is None:
        identifier = db.execute(
            "INSERT INTO local_lists(game,kind,name,name_key,format) VALUES (?,?,?,?,?)",
            (game, kind, name, key, format_name),
        ).lastrowid
    else:
        db.execute("UPDATE local_lists SET name=?,name_key=?,format=? WHERE id=?",
                   (name, key, format_name, identifier))
    return {"key": list_key("l", identifier), "id": identifier}


def move_cards(db, data):
    quantity = data.get("quantity")
    if type(quantity) is not int or quantity <= 0:
        raise ValueError("La cantidad debe ser un entero positivo.")
    rows, lists, conflicts = inventory_state(db)
    row = next((item for item in rows if item["stock_key"] == data.get("stock_key")), None)
    target = next((item for item in lists if item["key"] == data.get("target")), None)
    if row is None or target is None:
        raise ValueError("La carta o la lista ya no está disponible. Actualiza la colección.")
    if target["game"] != row["game"]:
        raise ValueError("Solo puedes mover cartas entre listas del mismo juego.")
    if quantity > row["quantity"]:
        raise ValueError("No hay suficientes copias en esta ubicación.")
    origin = source_key(row)
    if any(tuple(conflict["origin"]) == origin for conflict in conflicts):
        raise ValueError("Resuelve primero la asignación pendiente de esta impresión.")
    board = data.get("board", "") if target["kind"] == "Deck" else ""
    if target["kind"] == "Deck":
        if board not in target["boards"]:
            raise ValueError("Selecciona una sección válida del deck.")
    if row["location_key"] == target["key"] and row["board"] == board:
        raise ValueError("La carta ya está en esa ubicación y sección.")
    apply_move(db, row, target, quantity, board)
    return {"quantity": quantity, "destination": target["name"]}


def apply_move(db, row, target, quantity, board):
    """Persist a move after the caller has checked stock, destination and section."""
    origin = source_key(row)
    if row["move_id"] is not None:
        if quantity == row["quantity"]:
            db.execute("DELETE FROM local_moves WHERE id=?", (row["move_id"],))
        else:
            db.execute("UPDATE local_moves SET quantity=quantity-? WHERE id=?",
                       (quantity, row["move_id"]))
    if target["key"] != list_key("i", row["source_location_id"]) or board != row["source_board"]:
        destination = (target["id"] if target["local"] else None,
                       None if target["local"] else target["id"], board)
        existing = db.execute(
            "SELECT id FROM local_moves WHERE source_location_id=? AND printing_id=? "
            "AND source_board=? AND condition=? AND target_list_id IS ? "
            "AND target_location_id IS ? AND target_board=?",
            (*origin, *destination),
        ).fetchone()
        if existing:
            db.execute("UPDATE local_moves SET quantity=quantity+? WHERE id=?",
                       (quantity, existing["id"]))
        else:
            db.execute(
                "INSERT INTO local_moves(source_location_id,printing_id,source_board,condition,"
                "target_list_id,target_location_id,target_board,quantity) VALUES (?,?,?,?,?,?,?,?)",
                (*origin, *destination, quantity),
            )


def resolve_conflict(db, data):
    _, _, conflicts = inventory_state(db)
    conflict = next((item for item in conflicts if item["id"] == data.get("id")), None)
    if conflict is None:
        raise ValueError("La asignación ya no requiere revisión.")
    if conflict["applied"]:
        db.execute("UPDATE local_moves SET quantity=? WHERE id=?",
                   (conflict["applied"], conflict["id"]))
    else:
        db.execute("DELETE FROM local_moves WHERE id=?", (conflict["id"],))
    return {"released": conflict["missing"]}
