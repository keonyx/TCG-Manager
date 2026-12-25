"""Ventas e intercambios de existencias físicas, con conciliación en Sorted."""

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

import organizer
import tcg


CURRENCIES = {"CLP", "USD", "EUR"}
MAX_AMOUNT = 10 ** 14  # hundredths of a currency unit


def text(value, label, limit, required=False):
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise ValueError(f"{label}: introduce un texto válido de hasta {limit} caracteres.")
    return value.strip()


def quantity(value):
    if type(value) is not int or not 1 <= value <= 10 ** 7:
        raise ValueError("Introduce una cantidad positiva de copias.")
    return value


def amount(value, currency, required=False, signed=False):
    if value in (None, "") and not required:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"-?\d{1,12}(?:[.,]\d{1,2})?", value.strip()):
        raise ValueError("Introduce un valor monetario válido.")
    try:
        decimal = Decimal(value.strip().replace(",", "."))
    except InvalidOperation:
        raise ValueError("Importe inválido.") from None
    if (not signed and decimal < 0) or (currency == "CLP" and decimal != decimal.to_integral_value()):
        raise ValueError("El importe debe ser válido para la moneda seleccionada (CLP en pesos enteros).")
    minor = int(decimal * 100)
    if abs(minor) > MAX_AMOUNT or (required and not signed and minor <= 0):
        raise ValueError("El importe está fuera del rango admitido.")
    return minor


def incoming_printing(db, item):
    if item.get("printing_id") is not None:
        if type(item["printing_id"]) is not int:
            raise ValueError("Selecciona una impresión válida.")
        printing = db.execute("SELECT id, game FROM printings WHERE id=?", (item["printing_id"],)).fetchone()
        if not printing:
            raise ValueError("La impresión seleccionada ya no existe.")
        return printing["id"], printing["game"]
    game = item.get("game")
    if not isinstance(game, str) or game not in tcg.GAMES:
        raise ValueError("Selecciona Magic o Gundam para la carta recibida.")
    name = text(item.get("card_name", ""), "Nombre de carta", 200, True)
    set_code = text(item.get("set_code", ""), "Código de edición", 30, True).upper()
    set_name = text(item.get("set_name", ""), "Edición", 200)
    number = text(item.get("collector_number", ""), "Número de carta", 50, True)
    finish = text(item.get("finish", ""), "Acabado", 50, True)
    language = text(item.get("language", ""), "Idioma", 30, True)
    rarity = text(item.get("rarity", ""), "Rareza", 50)
    identity = (game, set_code, tcg.folded(number), tcg.folded(finish), tcg.folded(language))
    info = (tcg.folded(name), name, set_name, finish, number, rarity)
    return tcg.ensure_printing(db, identity, info), game


def receipt_location(db, game, destination, lists):
    if destination:
        if not isinstance(destination, str):
            raise ValueError("Selecciona una carpeta de recepción válida.")
        target = lists.get(destination)
        if not target or target["kind"] != "Folder" or target["game"] != game or target["local"]:
            raise ValueError("Selecciona una carpeta de recepción del mismo juego.")
        return target["id"], target["name"]
    name = "Intercambios recibidos"
    db.execute("INSERT OR IGNORE INTO locations(game,list_type,name,parent_type,parent_name,format,status) "
               "VALUES (?, 'Folder', ?, 'TCG Manager', 'Intercambios', '', 'available')", (game, name))
    identifier = db.execute("SELECT id FROM locations WHERE game=? AND list_type='Folder' AND name=? "
                            "AND parent_type='TCG Manager' AND parent_name='Intercambios' AND format=''",
                            (game, name)).fetchone()[0]
    return identifier, name


def add_line(db, operation, direction, origin, qty, value, location, move=None):
    move = move or {}
    source_id, print_id, board, condition = origin
    db.execute("INSERT INTO commerce_lines(operation_id,direction,printing_id,source_location_id,source_board,"
               "condition,quantity,unit_value_minor,location_name,move_target_list_id,move_target_location_id,"
               "move_target_board) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
               (operation, direction, print_id, source_id, board, condition, qty, value, location,
                move.get("target_list_id"), move.get("target_location_id"), move.get("target_board", "")))


def register(db, data):
    request_id = text(data.get("request_id", ""), "Identificador de operación", 100, True)
    fingerprint = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    existing = db.execute("SELECT id, cash_minor, request_fingerprint FROM commerce_operations WHERE request_id=?", (request_id,)).fetchone()
    if existing:
        if existing["request_fingerprint"] != fingerprint:
            raise ValueError("El identificador ya pertenece a una operación distinta. Abre una nueva operación.")
        return {"id": existing["id"], "cash_minor": existing["cash_minor"]}
    kind = data.get("kind")
    currency = data.get("currency")
    if kind not in ("sale", "trade") or not isinstance(currency, str) or currency not in CURRENCIES:
        raise ValueError("Selecciona el tipo de operación y la moneda.")
    outgoing, incoming = data.get("outgoing"), data.get("incoming", [])
    if (not isinstance(outgoing, list) or not isinstance(incoming, list) or not outgoing
            or len(outgoing) + len(incoming) > 100
            or any(not isinstance(item, dict) for item in outgoing + incoming)
            or (kind == "sale" and incoming) or (kind == "trade" and not incoming)):
        raise ValueError("Añade cartas que entregas y, para intercambios, las cartas que recibes (máximo 100 líneas).")
    party = text(data.get("party", ""), "Contacto", 100)
    note = text(data.get("note", ""), "Nota", 1000)
    rows, lists, conflicts = organizer.inventory_state(db)
    stock = {row["stock_key"]: row for row in rows}
    lists = {item["key"]: item for item in lists}
    conflicting = {tuple(item["origin"]) for item in conflicts}
    moves = {row["id"]: dict(row) for row in db.execute("SELECT * FROM local_moves")}
    quantities = Counter()
    delivered, received = [], []
    for item in outgoing:
        key = item.get("stock_key")
        row = stock.get(key) if isinstance(key, str) else None
        qty = quantity(item.get("quantity"))
        if not row or row["status"] == "deck":
            raise ValueError("La carta ya no está disponible o está asignada a un deck.")
        if organizer.source_key(row) in conflicting:
            raise ValueError("Resuelve la asignación pendiente de esta carta antes de comerciar.")
        quantities[key] += qty
        if quantities[key] > row["quantity"]:
            raise ValueError(f"Stock insuficiente para {row['card_name']} en {row['location']}.")
        value = amount(item.get("unit_value"), currency, required=kind == "sale")
        delivered.append((row, qty, value))
    for item in incoming:
        qty = quantity(item.get("quantity"))
        printing, game = incoming_printing(db, item)
        condition = text(item.get("condition", ""), "Condición", 50, True)
        location_id, name = receipt_location(db, game, item.get("destination"), lists)
        # Match the same physical condition despite casing differences in manual entry.
        for row in rows:
            if (row["source_location_id"] == location_id and row["printing_id"] == printing
                    and row["source_board"] == "" and tcg.folded(row["condition"]) == tcg.folded(condition)):
                condition = row["condition"]
                break
        value = amount(item.get("unit_value"), currency)
        received.append(((location_id, printing, "", condition), qty, value, name))
    cash = sum(qty * value for _, qty, value in delivered) if kind == "sale" else (
        amount(data.get("cash_adjustment"), currency, signed=True) or 0)
    if abs(cash) > MAX_AMOUNT or any(qty * (value or 0) > MAX_AMOUNT for _, qty, value in delivered) or any(
            qty * (value or 0) > MAX_AMOUNT for _, qty, value, _ in received):
        raise ValueError("El total de la operación supera el rango admitido.")
    identifier = db.execute("INSERT INTO commerce_operations(request_id,request_fingerprint,kind,created_at,party,note,currency,cash_minor) "
                            "VALUES (?,?,?,?,?,?,?,?)", (request_id, fingerprint, kind, tcg.utc_now(), party, note, currency, cash)).lastrowid
    for row, qty, value in delivered:
        add_line(db, identifier, "out", organizer.source_key(row), qty, value, row["location"], moves.get(row["move_id"]))
    for key, qty in quantities.items():
        row = stock[key]
        if row["move_id"] is not None:
            if row["quantity"] == qty:
                db.execute("DELETE FROM local_moves WHERE id=?", (row["move_id"],))
            else:
                db.execute("UPDATE local_moves SET quantity=quantity-? WHERE id=?", (qty, row["move_id"]))
    for origin, qty, value, location in received:
        add_line(db, identifier, "in", origin, qty, value, location)
    tcg.check_commerce_stock(db)
    return {"id": identifier, "cash_minor": cash}


def void(db, data):
    identifier = data.get("id")
    if type(identifier) is not int:
        raise ValueError("Selecciona una operación válida.")
    operation = db.execute("SELECT * FROM commerce_operations WHERE id=?", (identifier,)).fetchone()
    if not operation or operation["reconciled_import_id"] is not None or operation["voided_at"] is not None:
        raise ValueError("Solo puedes anular una operación comercial pendiente de conciliación.")
    lines = list(db.execute("SELECT * FROM commerce_lines WHERE operation_id=?", (identifier,)))
    db.execute("UPDATE commerce_operations SET voided_at=? WHERE id=?", (tcg.utc_now(), identifier))
    for line in lines:
        if line["direction"] != "out" or not (line["move_target_list_id"] or line["move_target_location_id"]):
            continue
        origin = organizer.source_key(line)
        target = (line["move_target_list_id"], line["move_target_location_id"], line["move_target_board"])
        previous = db.execute("SELECT id FROM local_moves WHERE source_location_id=? AND printing_id=? "
                              "AND source_board=? AND condition=? AND target_list_id IS ? AND target_location_id IS ? "
                              "AND target_board=?", (*origin, *target)).fetchone()
        if previous:
            db.execute("UPDATE local_moves SET quantity=quantity+? WHERE id=?", (line["quantity"], previous[0]))
        else:
            db.execute("INSERT INTO local_moves(source_location_id,printing_id,source_board,condition,"
                       "target_list_id,target_location_id,target_board,quantity) VALUES (?,?,?,?,?,?,?,?)",
                       (*origin, *target, line["quantity"]))
    tcg.check_commerce_stock(db)
    _, _, conflicts = organizer.inventory_state(db)
    origins = {organizer.source_key(line) for line in lines}
    if any(tuple(item["origin"]) in origins for item in conflicts):
        raise ValueError("Devuelve primero las copias recibidas a su carpeta de origen o resuelve las asignaciones relacionadas.")
    return {"id": identifier}


def history(db):
    lines = defaultdict(list)
    for line in db.execute("SELECT l.*,p.game,p.set_code,p.collector_number,p.finish,p.language,c.name AS card_name "
                           "FROM commerce_lines l JOIN printings p ON p.id=l.printing_id JOIN cards c ON c.id=p.card_id "
                           "ORDER BY l.id"):
        lines[line["operation_id"]].append(dict(line))
    return [dict(operation, lines=lines[operation["id"]]) for operation in db.execute(
        "SELECT id,kind,created_at,party,note,currency,cash_minor,reconciled_import_id,voided_at "
        "FROM commerce_operations ORDER BY id DESC")]
