"""Planificación de decks a partir del stock físico y listas publicadas."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from functools import lru_cache
import gzip
from html.parser import HTMLParser
from itertools import combinations
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

import deck_validation as rules
import organizer
import tcg


FORMATS = {"mtg": {"mtg_" + fmt for fmt in rules.MAGIC_FORMATS}, "gun": {"gun_standard", "gun_bo3"}}
MAGIC_COLORS = "WUBRG"
GUNDAM_COLORS = ["Blue", "Green", "Red", "White", "Purple", "Black"]
STRATEGIES = {"balanced", "aggressive", "control"}
NON_DECK_LAYOUTS = {"art_series", "token", "double_faced_token", "emblem"}
GUN_CODE = re.compile(r"\b(?:[A-Z]{1,6}\d{0,3})-\d{1,4}(?:_p\d+)?\b", re.I)
QUANTITY = re.compile(r"^\s*(\d+)\s*(?:[xX×]\s*)?\s+(.+)$")
MAX_LINES = 250


def settings(data):
    game, fmt = data.get("game"), data.get("format")
    if not isinstance(game, str) or game not in FORMATS or not isinstance(fmt, str) or fmt not in FORMATS[game]:
        raise ValueError("Selecciona un juego y formato reglamentado.")
    return game, fmt


def clean(value, label, limit, required=False):
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise ValueError(f"{label}: introduce un texto válido de hasta {limit} caracteres.")
    return value.strip()


def source_url(value):
    value = clean(value or "", "Enlace", 1000)
    if value:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("El enlace de origen debe ser HTTPS.")
    return value


def base_number(number):
    return re.sub(r"_p\d+$", "", str(number or ""), flags=re.I).upper()


def main_board(game):
    return "Main Deck" if game == "mtg" else "Mainboard"


def plan_line(name, qty, board, number="", set_code="", generic=False):
    return {"name":name, "quantity":qty, "board":board, "number":number, "set_code":set_code, "generic":generic}


def normalize_lines(game, fmt, lines):
    if not isinstance(lines, list) or not lines or len(lines) > MAX_LINES:
        raise ValueError("La lista debe contener entre 1 y 250 líneas de cartas.")
    valid_boards = {main_board(game), "Sideboard"} | ({"Commander"} if game == "mtg" else {"Resource Deck"})
    grouped = {}
    for line in lines:
        if not isinstance(line, dict):
            raise ValueError("Línea de deck inválida.")
        qty, board = line.get("quantity"), line.get("board")
        if type(qty) is not int or not 1 <= qty <= 500 or not isinstance(board, str) or board not in valid_boards:
            raise ValueError("Cantidad o sección de deck no válida.")
        name = clean(line.get("name", ""), "Carta", 200, True)
        number = base_number(clean(line.get("number", ""), "Número", 50)) if game == "gun" else ""
        edition = clean(line.get("set_code", ""), "Edición", 30).upper()
        generic = line.get("generic") is True and game == "gun" and board == "Resource Deck"
        key = (board, tcg.folded(name), number, edition, generic)
        if key not in grouped:
            grouped[key] = plan_line(name, qty, board, number, edition, generic)
        else:
            grouped[key]["quantity"] += qty
    result = list(grouped.values())
    if sum(item["quantity"] for item in result) > 500:
        raise ValueError("El plan supera el límite de 500 cartas.")
    return result


def parse_deck(text, game, fmt, commander=""):
    text = clean(text, "Lista de deck", 50000, True)
    board = main_board(game)
    lines, notes = [], []
    skip = False
    explicit_section = False
    blank = False
    for ordinal, raw in enumerate(text.splitlines(), 1):
        value = raw.strip().lstrip("\ufeff")
        if not value:
            blank = True
            continue
        heading = re.sub(r"^(?://|#)\s*|\s*:\s*$", "", value).strip().casefold()
        if heading in {"about", "name", "deck", "main", "main deck", "mainboard", "mazo", "deck principal",
                       "commander", "commanders", "comandante", "sideboard", "side deck", "side", "resource deck", "resources", "recursos",
                       "companion", "maybeboard", "considering", "tokens", "token", "extras"} or heading.startswith("name "):
            explicit_section = True
            skip = heading in {"about", "name", "maybeboard", "considering", "tokens", "token", "extras"} or heading.startswith("name ")
            if heading in {"deck", "main", "main deck", "mainboard", "mazo", "deck principal"}: board = main_board(game)
            if heading in {"commander", "commanders", "comandante"}: board = "Commander"
            if heading in {"sideboard", "side deck", "side", "companion"}: board = "Sideboard"
            if heading in {"resource deck", "resources", "recursos"}: board = "Resource Deck"
            if heading in {"maybeboard", "considering", "tokens", "token", "extras"}: notes.append(f"Sección opcional omitida: {heading}.")
            blank = False
            continue
        if skip or value.startswith(("#", "//")):
            continue
        side = re.match(r"^SB\s*:\s*(.+)$", value, re.I)
        if side:
            board, value = "Sideboard", side.group(1)
        match = QUANTITY.match(value) or re.match(r"^\s*(\d+)[xX×]\s*(.+)$", value)
        if not match and game == "gun":
            reversed_line = re.fullmatch(r"([A-Za-z0-9_\-]+)\s+(\d+)", value)
            if reversed_line:
                match = QUANTITY.match(reversed_line.group(2) + " " + reversed_line.group(1))
        if not match:
            notes.append(f"Línea {ordinal} sin interpretar: {value[:120]}")
            continue
        qty, name = int(match.group(1)), match.group(2).strip()
        if game == "mtg" and not explicit_section and blank and fmt != "mtg_commander" and sum(l["quantity"] for l in lines if l["board"] == main_board(game)) >= 60:
            board = "Sideboard"
        blank = False
        number, edition, generic = "", "", False
        if game == "gun":
            code = GUN_CODE.search(name)
            if code:
                number = base_number(code.group())
                name = (name[:code.start()] + name[code.end():]).strip(" ()[]-·") or number
            if number.startswith("R-") or tcg.folded(name) in {"resource", "recursos", "resource card"}:
                board_for_line = "Resource Deck"
                generic = not number
            else:
                board_for_line = board
        else:
            # Arena and Moxfield exports may include edition and collector number.
            name = re.sub(r"\s+\*[A-Za-z]+\*\s*$", "", name)
            printing = re.search(r"\s+\(([A-Za-z0-9]{2,12})\)(?:\s+[A-Za-z0-9★-]+)?$", name)
            if printing:
                edition = printing.group(1).upper()
                name = name[:printing.start()].strip()
            board_for_line = board
        lines.append(plan_line(name, qty, board_for_line, number, edition, generic))
    if commander and fmt == "mtg_commander" and not any(line["board"] == "Commander" for line in lines):
        for name in commander.split("|")[:2]:
            name = name.strip()
            if not name:
                continue
            found = next((line for line in lines if line["board"] == main_board(game) and tcg.folded(line["name"]) == tcg.folded(name) and line["quantity"] > 0), None)
            if not found:
                raise ValueError(f"El comandante {name} debe aparecer en la lista principal.")
            found["quantity"] -= 1
            lines.append(dict(found, board="Commander", quantity=1))
        lines = [line for line in lines if line["quantity"] > 0]
    if game == "gun" and not any(line["board"] == "Resource Deck" for line in lines):
        lines.append(plan_line("Resource", 10, "Resource Deck", generic=True))
        notes.append("La lista no traía recursos: se añadieron 10 requisitos genéricos de Resource.")
    return normalize_lines(game, fmt, lines), notes


class ExportParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = None
        self.buffers = []

    def handle_starttag(self, tag, attrs):
        if tag in {"textarea", "pre"}:
            self.active = tag
            self.buffers.append([])

    def handle_endtag(self, tag):
        if tag == self.active:
            self.active = None

    def handle_data(self, data):
        if self.active:
            self.buffers[-1].append(data)


class GoldfishRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.hostname not in {"www.mtggoldfish.com", "mtggoldfish.com"} or not url.path.startswith("/deck/"):
            raise ValueError("El sitio redirigió fuera de la exportación pública.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_deck_text(url):
    parsed = urlsplit(source_url(url))
    if parsed.hostname in {"moxfield.com", "www.moxfield.com"}:
        raise ValueError("En Moxfield, abre el deck, selecciona Export / Copy as plain text y pega la lista aquí. Su API no es pública.")
    match = re.fullmatch(r"/deck/(?:arena_download/|download/)?(\d+)/?", parsed.path)
    if parsed.hostname not in {"mtggoldfish.com", "www.mtggoldfish.com"} or not match:
        raise ValueError("Copia la exportación de texto de esta fuente y pégala aquí. Para MTGGoldfish se admite el enlace de un deck público (/deck/número).")
    endpoint = "https://www.mtggoldfish.com/deck/arena_download/" + match.group(1)
    try:
        with build_opener(GoldfishRedirect()).open(Request(endpoint, headers={"User-Agent":"TCG-Manager/0.5.0", "Accept":"text/plain,text/html;q=0.8"}), timeout=12) as response:
            content = response.read(512001)
            if len(content) > 512000:
                raise ValueError("La respuesta de exportación supera el tamaño admitido.")
            html = content.decode("utf-8-sig", errors="replace")
            if "<html" in html.lower() or "<textarea" in html.lower():
                parser = ExportParser(); parser.feed(html)
                candidates = ["".join(buffer) for buffer in parser.buffers]
                text = max(candidates, key=lambda item: sum(bool(QUANTITY.match(line)) for line in item.splitlines()), default="")
            else:
                text = html
            if not any(QUANTITY.match(line) for line in text.splitlines()):
                raise ValueError("No se encontró una lista en la exportación pública. Copia el texto manualmente desde MTGGoldfish.")
            return text.strip()
    except (HTTPError, URLError, TimeoutError) as error:
        raise ValueError("La exportación pública de MTGGoldfish no está accesible. Abre el deck y pega su texto de Download / Export.") from error


def metadata(db, game):
    return {row["printing_id"]:(json.loads(row["attributes_json"]), row["fetched_at"]) for row in db.execute(
        "SELECT m.printing_id,m.attributes_json,m.fetched_at FROM catalog_metadata m JOIN printings p ON p.id=m.printing_id WHERE p.game=?", (game,))}


def names_for(card, fallback):
    names = {tcg.folded(value or "") for value in (fallback, card.get("name"), card.get("printed_name"), card.get("flavor_name"))}
    for face in card.get("card_faces") or []:
        names.update(tcg.folded(face.get(key) or "") for key in ("name", "printed_name", "flavor_name"))
    return names - {""}


class Pool:
    def __init__(self, db, game, target=None):
        self.game, self.target = game, target
        self.groups = {}
        self.by_name = defaultdict(set)
        rows, _, conflicts = organizer.inventory_state(db)
        conflicting = {tuple(conflict["origin"]) for conflict in conflicts}
        fiches = metadata(db, game)
        self.rows = {row["stock_key"]:row for row in rows if row["game"] == game}
        for row in self.rows.values():
            card, date = fiches.get(row["printing_id"], ({}, None)) if row["catalog_status"] == "matched" else ({}, None)
            if game == "mtg" and card.get("layout") in NON_DECK_LAYOUTS:
                continue
            name = card.get("name") or row["card_name"]
            key = base_number(card.get("cardNumber") or row["collector_number"]) if game == "gun" else tcg.folded(name)
            group = self.groups.setdefault(key, {"key":key,"name":name,"number":key if game=="gun" else "","card":card,"date":date,"rows":[],"free":0})
            if card and not group["card"]:
                group.update(card=card,date=date,name=name)
            group["rows"].append(row)
            row["builder_blocked"] = organizer.source_key(row) in conflicting
            if row["status"] != "deck" and not row["builder_blocked"] and row["catalog_status"] == "matched":
                group["free"] += row["quantity"]
            for alias in names_for(card, row["card_name"]):
                self.by_name[alias].add(key)

    def identify(self, line):
        if line["generic"]:
            return [key for key,group in self.groups.items() if (group["card"].get("type") or "").upper() == "RESOURCE"], False
        if self.game == "gun" and line["number"]:
            key = base_number(line["number"])
            return ([key] if key in self.groups else []), False
        name = tcg.folded(line["name"])
        if self.game == "mtg" and name in self.groups:
            return [name], False
        keys = sorted(self.by_name.get(name, set()))
        return keys, len(keys) > 1


@lru_cache(maxsize=12)
def cached_catalog(path, modified, game, names, numbers):
    """Read the already synchronized cache, selecting logical cards for absent names."""
    names, numbers = set(names), set(numbers)
    matches = defaultdict(dict)
    if game == "mtg":
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                card = json.loads(line)
                key = tcg.folded(card.get("name", ""))
                if not key or "paper" not in card.get("games", []) or card.get("layout") in NON_DECK_LAYOUTS:
                    continue
                for name in names_for(card, card.get("name", "")) & names:
                    matches[name].setdefault(key, card)
    else:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        for card in payload.get("cards", []):
            key = base_number(card.get("cardNumber"))
            name = tcg.folded(card.get("name", ""))
            if key in numbers: matches[key][key] = card
            if name in names: matches[name][key] = card
    return dict(matches)


def lookup_absent(cache_dir, game, lines):
    path = Path(cache_dir) / ("scryfall/default_cards.jsonl.gz" if game == "mtg" else "deckodex/gundam.json")
    if not lines or not path.is_file():
        return {}, None
    try:
        modified = path.stat().st_mtime
        names = tuple(sorted({tcg.folded(line["name"]) for line in lines if not line["number"]}))
        numbers = tuple(sorted({line["number"] for line in lines if line["number"]}))
        result = cached_catalog(str(path), modified, game, names, numbers)
        return result, datetime.fromtimestamp(modified, timezone.utc).isoformat(timespec="seconds")
    except (OSError, ValueError):
        return {}, None


def search_link(game, name, number, card):
    if game == "gun":
        return "https://www.gundam-gcg.com/en/cards/detail.php?detailSearch=" + quote(number) if number else "https://www.gundam-gcg.com/en/cards/"
    return card.get("scryfall_uri") or "https://scryfall.com/search?q=" + quote('!"' + name + '"')


def analyse(db, cache_dir, game, fmt, lines, notes=None, target=None, pool=None):
    pool = pool or Pool(db, game, target)
    lines = normalize_lines(game, fmt, lines)
    plan_notes = list(notes or [])
    notes = list(plan_notes)
    resolved = [(line, *pool.identify(line)) for line in lines]
    absent = [line for line,keys,ambiguous in resolved if not ambiguous and not line["generic"] and (not keys or not pool.groups[keys[0]]["card"])]
    cached, cached_date = lookup_absent(cache_dir, game, absent)
    report_lines = []
    for line, keys, ambiguous in resolved:
        card, date = {}, None
        canonical_name, number = line["name"], line["number"]
        if line["generic"]:
            card = {"name":"Resource", "type":"RESOURCE"}
        elif keys and not ambiguous:
            group = pool.groups[keys[0]]
            card, date, canonical_name, number = group["card"], group["date"], group["name"], group["number"]
            if game == "gun" and line["number"] and tcg.folded(line["name"]) not in names_for(card, canonical_name) | {tcg.folded(number)}:
                notes.append(f"{line['number']} corresponde a {canonical_name}; comprueba el nombre copiado.")
        if not card and not ambiguous and not line["generic"]:
            found = cached.get(line["number"] or tcg.folded(line["name"]), {})
            if game == "mtg" and tcg.folded(line["name"]) in found:
                found = {tcg.folded(line["name"]):found[tcg.folded(line["name"])]}
            if len(found) == 1:
                card = next(iter(found.values()))
                date = cached_date
                canonical_name = card.get("name") or canonical_name
                number = base_number(card.get("cardNumber")) if game == "gun" else ""
                canonical_key = number if game == "gun" else tcg.folded(canonical_name)
                if canonical_key in pool.groups:
                    keys = [canonical_key]
            elif len(found) > 1:
                ambiguous = True
                notes.append(f"{line['name']}: varias identidades de catálogo, añade el número exacto.")
        if ambiguous and keys:
            notes.append(f"{line['name']}: varias cartas disponibles con ese nombre ({', '.join(keys[:8])}). Indica el código exacto.")
        report_lines.append({**line, "display_name":canonical_name,"display_number":number,"keys":[] if ambiguous else keys,
                             "card":card,"date":date,"ambiguous":ambiguous,"assigned":0,"free":0,"reserved":0,
                             "missing":0,"unresolved":0,"link":search_link(game, canonical_name, number, card)})

    # Consume each physical copy once, first those already assigned to the correct section.
    remaining = {key:row["quantity"] for key,row in pool.rows.items()}
    allocations = []
    for entry in report_lines:
        rows = [row for key in entry["keys"] for row in pool.groups[key]["rows"]]
        desired = entry["quantity"]
        for row in rows:
            if target and row["location_key"] == target and row["board"] == entry["board"] and not row["builder_blocked"]:
                qty = min(desired-entry["assigned"], remaining[row["stock_key"]])
                entry["assigned"] += qty; remaining[row["stock_key"]] -= qty
    for entry in report_lines:
        rows = [row for key in entry["keys"] for row in pool.groups[key]["rows"] if row["status"] != "deck" and not row["builder_blocked"]]
        rows.sort(key=lambda row: (row["catalog_status"] != "matched", bool(entry["set_code"]) and row["set_code"] != entry["set_code"], row["status"] != "available", tcg.folded(row["finish"]) != "normal", row["stock_key"]))
        for row in rows:
            qty = min(entry["quantity"]-entry["assigned"]-entry["free"], remaining[row["stock_key"]])
            if qty:
                entry["free"] += qty; remaining[row["stock_key"]] -= qty
                allocations.append({"stock_key":row["stock_key"],"quantity":qty,"board":entry["board"]})
                if row["catalog_status"] != "matched":
                    notes.append(f"{row['card_name']} ({row['collector_number']}): impresión pendiente de confirmar en el catálogo.")
    for entry in report_lines:
        if entry["ambiguous"]:
            entry["unresolved"] = entry["quantity"]
            continue
        need = entry["quantity"]-entry["assigned"]-entry["free"]
        rows = [row for key in entry["keys"] for row in pool.groups[key]["rows"] if row["status"] == "deck" or row["builder_blocked"]]
        for row in rows:
            qty = min(need-entry["reserved"], remaining[row["stock_key"]])
            remaining[row["stock_key"]] -= qty; entry["reserved"] += qty
        entry["missing"] = need-entry["reserved"]

    validation_rows, validation_metadata = [], {}
    for identifier, entry in enumerate(report_lines, 1):
        validation_metadata[identifier] = (entry["card"] or None, entry["date"])
        validation_rows.append({"printing_id":identifier,"card_name":entry["display_name"],"collector_number":entry["display_number"],
                                "set_code":entry["set_code"],"catalog_status":"matched" if entry["card"] else "unsynced",
                                "quantity":entry["quantity"],"board":entry["board"]})
    validation = rules.validate_deck({"game":game,"format":fmt}, validation_rows, validation_metadata)
    totals = {field:sum(entry[field] for entry in report_lines) for field in ("quantity","assigned","free","reserved","missing","unresolved")}
    counts = Counter()
    for entry in report_lines:
        if entry["card"]:
            category = entry["card"].get("type") if game == "gun" else ("Land" if is_land(entry["card"]) else "Spells")
            if category: counts[category] += entry["quantity"]
        else: counts["Sin verificar"] += entry["quantity"]
        # Return concise metadata rather than all provider attributes.
        entry["type"] = entry["card"].get("type_line") or entry["card"].get("type") or ""
        entry.pop("keys"); entry.pop("card"); entry.pop("date")
    if target:
        extras = sum(remaining[row["stock_key"]] for row in pool.rows.values() if row["location_key"] == target)
        if extras: notes.append(f"Hay {extras} copias adicionales en el deck físico o su sección difiere del plan.")
    return {"game":game,"format":fmt,"lines":lines,"results":report_lines,"totals":totals,"counts":dict(counts),
            "validation":validation,"notes":list(dict.fromkeys(notes)),"plan_notes":plan_notes,"allocations":allocations}


def is_land(card):
    return "Land" in (rules.front(card).get("type_line") or "").split("—")[0]


def magic_capacity(group, fmt):
    card = group["card"]
    legality = (card.get("legalities") or {}).get(fmt)
    if not group["free"] or legality not in {"legal","restricted"} or not isinstance(card.get("color_identity"), list):
        return 0
    limit = rules.copy_limit(card, 1 if fmt == "commander" or legality == "restricted" else 4)
    return min(group["free"], limit)


def strategy_score(card, strategy, theme, game, related=()):
    if game == "mtg":
        text = " ".join((card.get("name") or "", card.get("type_line") or "", rules.front(card).get("oracle_text") or "")).casefold()
        cost = float(card.get("cmc") or 0)
        kind = card.get("type_line") or ""
        value = max(0, 5-abs(cost-({"aggressive":2,"balanced":3,"control":3}[strategy])))
        if "Creature" in kind: value += 2 if strategy != "control" else 0
        if any(term in text for term in ("draw a card", "draw two", "counter target", "destroy target", "exile target", "add {", "search your library")):
            value += 2.5 if strategy != "aggressive" else 1
        if strategy == "aggressive" and any(term in text for term in ("haste", "trample", "double strike", "deals damage")): value += 2
    else:
        text = " ".join(str(card.get(field) or "") for field in ("name","effect","link","traits","keywords")).casefold()
        level = float(card.get("lv") or 0)
        cost = float(card.get("cost") or 0)
        value = max(0, 5-abs(level-({"aggressive":2,"balanced":3,"control":4}[strategy]))) + max(0, 3-cost)*.5
        if card.get("type") == "UNIT": value += 2
        if any(term in text for term in ("burst", "draw", "destroy", "blocker", "rest", "damage")): value += 1.5
        if strategy == "aggressive" and any(term in text for term in ("breach", "high-maneuver", "attack")): value += 2
        if strategy == "control" and any(term in text for term in ("blocker", "repair", "rest", "destroy")): value += 2
    if theme and theme.casefold() in text: value += 6
    value += sum(term in text for term in related if term) * 2
    return value


def choose_lands(candidates, capacities, colors, need):
    lands, used, supplied = [], Counter(), Counter()
    while len(lands) < need:
        choices = []
        for group in candidates:
            key, card = group["key"], group["card"]
            if used[key] >= capacities[key]: continue
            mana = set(card.get("produced_mana") or [])
            usable = mana & set(colors)
            # Prefer lands that support the least-served required colors, then untapped basics.
            score = sum(3 / (1+supplied[color]) for color in usable) + len(usable)*.15
            if not colors and "C" in mana: score += 1
            if "Basic" in (card.get("type_line") or ""): score += .3
            if "enters tapped" in (card.get("oracle_text") or "").casefold(): score -= .2
            choices.append((score, group["name"], group, usable))
        if not choices: break
        _, _, group, usable = max(choices, key=lambda item:(item[0],item[1]))
        used[group["key"]] += 1
        for color in usable: supplied[color] += 1/max(1,len(usable))
        lands.append(group)
    return lands


def recommend_magic(pool, fmt, strategy, theme, selected_colors, commander):
    fmt = fmt.removeprefix("mtg_")
    candidates = [group for group in pool.groups.values() if magic_capacity(group,fmt)]
    caps = {group["key"]:magic_capacity(group,fmt) for group in candidates}
    is_commander = fmt == "commander"
    target = 100 if is_commander else 60
    land_goal = (36 if strategy == "aggressive" else 38 if strategy == "control" else 37) if is_commander else (22 if strategy == "aggressive" else 25 if strategy == "control" else 24)
    options = []
    if is_commander:
        leaders = [group for group in candidates if rules.commander_eligible(group["card"])]
        if commander:
            alias=tcg.folded(commander)
            leaders = [group for group in leaders if group["key"]==alias or group["key"] in pool.by_name.get(alias,set())]
        if selected_colors:
            leaders = [group for group in leaders if set(group["card"]["color_identity"]) == set(selected_colors)]
        if not leaders:
            raise ValueError("No hay un comandante libre y legal que corresponda a esta selección.")
        options = [(set(group["card"]["color_identity"]),group) for group in leaders]
    else:
        options = [(set(selected_colors),None)] if selected_colors else [(set(combo),None) for size in (1,2) for combo in combinations(MAGIC_COLORS,size)]
    evaluated = []
    for colors, leader in options:
        allowed = [group for group in candidates if set(group["card"]["color_identity"]) <= colors and (not leader or group["key"] != leader["key"])]
        lands = [group for group in allowed if is_land(group["card"])]
        spells = [group for group in allowed if not is_land(group["card"])]
        count_lands = min(land_goal,sum(caps[group["key"]] for group in lands))
        count_spells = min(target-land_goal-int(bool(leader)),sum(caps[group["key"]] for group in spells))
        coverage = count_lands+count_spells+int(bool(leader))
        score = sum(sorted((strategy_score(group["card"],strategy,theme,"mtg") for group in spells),reverse=True)[:35])
        # Prefer capacity, then the chosen play style and theme, then a simpler mana base.
        score += strategy_score(leader["card"],strategy,theme,"mtg")*3 if leader else 0
        evaluated.append((coverage,score,-len(colors),leader["name"] if leader else "",colors,leader,lands,spells))
    _, _, _, _, colors, leader, lands, spells = max(evaluated,key=lambda item:item[:4])
    related = []
    if leader:
        oracle = (leader["card"].get("oracle_text") or "").casefold()
        related = [term for term in ("artifact","sacrifice","token","graveyard","counter","landfall","equipment","enchantment","bird","dragon","wizard","warrior","treasure","creature") if term in oracle]
    selected_lands = choose_lands(lands,caps,colors,land_goal)
    selected_spells = []
    used = Counter()
    curve = Counter()
    need = target-land_goal-int(bool(leader))
    while len(selected_spells)<need:
        choices=[]
        for group in spells:
            key=group["key"]; card=group["card"]
            if used[key]>=caps[key]: continue
            bucket=min(6,int(card.get("cmc") or 0))
            score=strategy_score(card,strategy,theme,"mtg",related)-curve[bucket]*.12-used[key]*.25
            choices.append((score,group["name"],group,bucket))
        if not choices: break
        _,_,group,bucket=max(choices,key=lambda item:(item[0],item[1]))
        used[group["key"]]+=1;curve[bucket]+=1;selected_spells.append(group)
    chosen=Counter(group["key"] for group in selected_lands+selected_spells)
    lines=[plan_line(pool.groups[key]["name"],qty,"Main Deck") for key,qty in chosen.items()]
    if leader: lines.insert(0,plan_line(leader["name"],1,"Commander"))
    notes=[f"Selección por legalidad, existencias libres, identidad de color y curva de maná. Colores: {', '.join(sorted(colors)) or 'incoloro'}.",
           f"Base de maná propuesta: {len(selected_lands)}/{land_goal} tierras; hechizos: {len(selected_spells)}/{need}."]
    if leader: notes.append(f"Comandante recomendado: {leader['name']}." + (f" Coincidencias temáticas: {', '.join(related)}." if related else ""))
    if len(selected_lands)<land_goal or len(selected_spells)<need: notes.append("El stock legal disponible no alcanza la estructura propuesta; se conserva la recomendación parcial.")
    return lines, notes


def gundam_capacity(group):
    card, number = group["card"], group["number"]
    if not group["free"] or card.get("type") not in {"UNIT","PILOT","COMMAND","BASE"} or number in rules.GUNDAM_BANNED or not card.get("color"):
        return 0
    return min(group["free"], rules.GUNDAM_LIMITS.get(number,4))


def is_vanilla(card):
    return (card.get("type") == "UNIT" and all(str(card.get(key)) == value for key,value in (("lv","2"),("cost","1"),("ap","2"),("hp","2")))
            and "effect" in card and (card.get("effect") or "").strip() in ("","-","—"))


def recommend_gundam(pool, strategy, theme, selected_colors):
    candidates = [group for group in pool.groups.values() if gundam_capacity(group)]
    caps = {group["key"]:gundam_capacity(group) for group in candidates}
    color_options = [set(selected_colors)] if selected_colors else [set(pair) for size in (1,2) for pair in combinations(sorted({group["card"]["color"] for group in candidates}),size)]
    if not color_options: raise ValueError("No hay cartas Gundam verificadas y disponibles para construir.")
    exclusive_groups = [*rules.GUNDAM_EXCLUSIVE[:-1], rules.GUNDAM_EXCLUSIVE[-1] | {group["number"] for group in candidates if is_vanilla(group["card"])}]
    goals = {"aggressive":{"UNIT":31,"PILOT":10,"COMMAND":6,"BASE":3},"balanced":{"UNIT":28,"PILOT":10,"COMMAND":8,"BASE":4},"control":{"UNIT":25,"PILOT":10,"COMMAND":10,"BASE":5}}[strategy]
    evaluated = []
    for colors in color_options:
        allowed = [group for group in candidates if group["card"]["color"] in colors]
        pilots = [group for group in allowed if group["card"]["type"] == "PILOT"]
        units = [group for group in allowed if group["card"]["type"] == "UNIT"]
        used, kinds, curve = Counter(), Counter(), Counter()
        score_total=0
        while sum(used.values())<50:
            options=[]
            for group in allowed:
                key, card = group["key"], group["card"]
                if used[key]>=caps[key] or any(key in restricted and any(used[n] for n in restricted-{key}) for restricted in exclusive_groups):
                    continue
                kind=card["type"]; level=int(card.get("lv") or 0)
                score=strategy_score(card,strategy,theme,"gun") - used[key]*.2 - curve[level]*.10
                score += 4 if kinds[kind]<goals[kind] else -4
                if kind=="UNIT" and any(pilot["name"].casefold() in (card.get("link") or "").casefold() for pilot in pilots): score+=2
                if kind=="PILOT" and any(used[unit["key"]] and group["name"].casefold() in (unit["card"].get("link") or "").casefold() for unit in units): score+=3
                options.append((score,group["name"],group,level))
            if not options: break
            score,_,group,level=max(options,key=lambda item:(item[0],item[1]))
            used[group["key"]]+=1;kinds[group["card"]["type"]]+=1;curve[level]+=1;score_total+=score
        evaluated.append((sum(used.values()),score_total,colors,used,kinds))
    count,_,colors,used,kinds=max(evaluated,key=lambda item:item[:2])
    lines=[plan_line(pool.groups[key]["name"],qty,"Mainboard",key) for key,qty in used.items()]
    lines.append(plan_line("Resource",10,"Resource Deck",generic=True))
    notes=[f"Selección de hasta dos colores: {', '.join(sorted(colors))}. Se aplicaron los límites por número y las combinaciones restringidas.",
           "Composición propuesta: " + ", ".join(f"{name} {kinds[name]}" for name in goals) + ". Se favorecieron la curva de nivel y vínculos entre unidades y pilotos.",
           "El deck de recursos se representa como 10 Resources de cualquier impresión válida."]
    if count<50: notes.append("Las cartas legales y libres no alcanzan las 50 del deck principal.")
    return lines, notes


def recommend(db, data, cache_dir):
    game, fmt = settings(data)
    strategy = data.get("strategy", "balanced")
    theme = clean(data.get("theme", ""), "Temática", 100)
    commander = clean(data.get("commander", ""), "Comandante", 200)
    colors = data.get("colors", [])
    allowed = set(MAGIC_COLORS if game == "mtg" else GUNDAM_COLORS)
    if (not isinstance(strategy,str) or strategy not in STRATEGIES or not isinstance(colors,list) or any(not isinstance(color,str) or color not in allowed for color in colors)
            or (game == "gun" and len(set(colors))>2) or (game == "mtg" and len(set(colors))>5)):
        raise ValueError("Selecciona una estrategia y colores válidos.")
    pool=Pool(db,game)
    if game == "mtg": lines, notes = recommend_magic(pool,fmt,strategy,theme,colors,commander)
    else: lines, notes = recommend_gundam(pool,strategy,theme,colors)
    report=analyse(db,cache_dir,game,fmt,lines,notes,pool=pool)
    report.update(source="local",source_url="",name="",plan_id=None)
    return report


def published(db, data, cache_dir):
    game, fmt = settings(data)
    url = source_url(data.get("source_url", ""))
    raw = clean(data.get("text", ""), "Lista publicada", 50000)
    if not raw and url: raw = fetch_deck_text(url)
    lines, notes = parse_deck(raw,game,fmt,clean(data.get("commander", ""),"Comandante",400))
    report=analyse(db,cache_dir,game,fmt,lines,notes)
    report.update(source="published",source_url=url,name="",plan_id=None)
    return report


def plans(db):
    return [dict(row) for row in db.execute("SELECT id,name,game,format,source,source_url,created_at,target_list_id FROM deck_plans ORDER BY id DESC")]


def get_plan(db, identifier):
    if type(identifier) is not int:
        raise ValueError("Selecciona un plan guardado.")
    row=db.execute("SELECT * FROM deck_plans WHERE id=?",(identifier,)).fetchone()
    if not row: raise ValueError("El plan ya no existe.")
    return row


def load_plan(db, data, cache_dir):
    plan=get_plan(db,data.get("id"))
    target=organizer.list_key("l",plan["target_list_id"]) if plan["target_list_id"] else None
    report=analyse(db,cache_dir,plan["game"],plan["format"],json.loads(plan["lines_json"]),json.loads(plan["notes_json"]),target)
    report.update(source=plan["source"],source_url=plan["source_url"],name=plan["name"],plan_id=plan["id"],target_list_id=plan["target_list_id"])
    return report


def save_plan(db, data):
    game, fmt = settings(data)
    name=clean(data.get("name", ""),"Nombre del plan",100,True)
    source=data.get("source")
    if source not in ("local","published"): raise ValueError("Selecciona un origen de plan válido.")
    lines=normalize_lines(game,fmt,data.get("lines"))
    notes = data.get("notes",[])
    if not isinstance(notes,list) or len(notes)>300 or any(not isinstance(note,str) or len(note)>500 for note in notes): raise ValueError("Las notas del plan no son válidas.")
    identifier=db.execute("INSERT INTO deck_plans(name,game,format,source,source_url,lines_json,notes_json,created_at) VALUES (?,?,?,?,?,?,?,?)",
                          (name,game,fmt,source,source_url(data.get("source_url")),json.dumps(lines,ensure_ascii=False),json.dumps(notes,ensure_ascii=False),tcg.utc_now())).lastrowid
    return {"id":identifier}


def build_plan(db, data, cache_dir):
    plan=get_plan(db,data.get("id"))
    target_key=organizer.list_key("l",plan["target_list_id"]) if plan["target_list_id"] else None
    pool=Pool(db,plan["game"],target_key)
    report=analyse(db,cache_dir,plan["game"],plan["format"],json.loads(plan["lines_json"]),json.loads(plan["notes_json"]),target_key,pool)
    if not report["allocations"] and not target_key:
        raise ValueError("El plan no tiene copias libres para asignar. Puedes conservarlo para consultar las faltantes.")
    if not target_key:
        target=organizer.save_list(db,{"name":plan["name"],"kind":"Deck","game":plan["game"],"format":plan["format"]})
        target_key=target["key"]
        db.execute("UPDATE deck_plans SET target_list_id=? WHERE id=?",(target["id"],plan["id"]))
    target=organizer.list_records(db)[target_key]
    if target["format"] != plan["format"]:
        raise ValueError("El formato del deck físico cambió; debe coincidir con el formato del plan.")
    boards=set(target["boards"])
    count=0
    for allocation in report["allocations"]:
        row=pool.rows[allocation["stock_key"]]; qty=allocation["quantity"]
        if allocation["board"] not in boards or qty>row["quantity"] or row["status"]=="deck" or row["builder_blocked"]:
            raise ValueError("El stock o una sección del plan requiere revisión antes de asignar.")
        organizer.apply_move(db,row,target,qty,allocation["board"])
        row["quantity"]-=qty; count+=qty
    return {"id":plan["id"],"deck_key":target_key,"quantity":count}
