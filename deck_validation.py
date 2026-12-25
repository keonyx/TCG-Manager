"""Deck construction checks using synchronized card identities and official rules."""

from collections import Counter, defaultdict
import json
import re


MAGIC_RULES = "https://magic.wizards.com/en/rules"
GUNDAM_RULES = "https://www.gundam-gcg.com/en/rules/"
GUNDAM_RESTRICTIONS = "https://www.gundam-gcg.com/en/news/01_279.html"
GUNDAM_BANNED = {"GD01-020"}
GUNDAM_LIMITS = {"ST02-016": 2}
GUNDAM_EXCLUSIVE = [
    {"ST01-010", "ST05-010"}, {"GD01-008", "GD05-015"},
    set("GD01-035 GD01-060 GD01-085 GD02-013 GD02-080 GD03-032 GD03-063 GD04-078 "
        "GD05-014 GD05-027 GD05-042 GD05-062 GD05-077 ST01-005 ST04-008 ST05-004 "
        "ST05-009 ST06-004 ST09-005 ST10-005 ST11-008 ST12-010".split()),
]
MAGIC_FORMATS = {"commander", "standard", "modern", "pioneer", "pauper"}
NUMBER_WORDS = dict(zip("one two three four five six seven eight nine ten eleven twelve thirteen".split(), range(1, 14)))


def section(row):
    name = (row.get("board") or "").strip().casefold().replace(" ", "")
    return {"maindeck": "main", "mainboard": "main", "commander": "commander",
            "sideboard": "side", "resourcedeck": "resource"}.get(name, "other")


def front(card):
    return (card.get("card_faces") or [card])[0]


def copy_limit(card, default):
    face = front(card)
    if re.search(r"\bBasic\b.*\bLand\b", face.get("type_line", "").split("—")[0]):
        return float("inf")
    oracle = face.get("oracle_text") or ""
    if re.search(r"A deck can have any number of cards named ", oracle, re.I):
        return float("inf")
    match = re.search(r"A deck can have up to (\w+) cards named ", oracle, re.I)
    if match:
        word = match.group(1).lower()
        return int(word) if word.isdecimal() else NUMBER_WORDS.get(word, default)
    return default


def commander_eligible(card):
    face = front(card)
    type_line = face.get("type_line") or ""
    oracle = face.get("oracle_text") or ""
    return ("can be your commander" in oracle.casefold()
            or ("Legendary" in type_line and (
                "Creature" in type_line.split("—")[0]
                or (re.search(r"\b(Vehicle|Spacecraft)\b", type_line)
                    and face.get("power") is not None and face.get("toughness") is not None))))


def commander_pair(a, b):
    """True for known dual-commander abilities; None for an unrecognized combination."""
    needs_review = False
    for first, second in ((a, b), (b, a)):
        f, s = front(first), front(second)
        keywords = {k.casefold() for k in first.get("keywords", [])}
        other = {k.casefold() for k in second.get("keywords", [])}
        text = f.get("oracle_text") or ""
        second_name = s.get("name") or second.get("name") or ""
        other_text = s.get("oracle_text") or ""
        if ("partner" in keywords and "partner" in other
                and re.search(r"^Partner(?:\s*\(|\s*$)", text, re.M | re.I)
                and re.search(r"^Partner(?:\s*\(|\s*$)", other_text, re.M | re.I) and
                commander_eligible(first) and commander_eligible(second)):
            return True
        if ("friends forever" in keywords and "friends forever" in other and
                commander_eligible(first) and commander_eligible(second)):
            return True
        first_name = f.get("name") or first.get("name") or ""
        if (first_name and second_name
                and re.search(r"^Partner with " + re.escape(second_name) + r"(?:\s*\(|\s*$)", text, re.M | re.I)
                and re.search(r"^Partner with " + re.escape(first_name) + r"(?:\s*\(|\s*$)", other_text, re.M | re.I)
                and commander_eligible(first) and commander_eligible(second)):
            return True
        if ("choose a background" in keywords and commander_eligible(first)
                and "Legendary Enchantment" in s.get("type_line", "") and "Background" in s.get("type_line", "")):
            return True
        if ("doctor's companion" in keywords and commander_eligible(first)
                and s.get("type_line", "").partition("—")[2].strip() == "Time Lord Doctor" and commander_eligible(second)):
            return True
        if (any(k.startswith("partner") and k not in {"partner", "partner with"} for k in keywords)
                or re.search(r"^Partner\s*[—–]", text, re.M | re.I)):
            needs_review = True
    return None if needs_review else False


def validate_magic(fmt, entries, counts, errors, warnings):
    commander = fmt == "commander"
    if commander:
        if counts["main"] + counts["commander"] != 100:
            errors.append(f"Commander requiere 100 cartas incluyendo comandantes; hay {counts['main'] + counts['commander']}.")
        if counts["commander"] not in (1, 2):
            errors.append(f"Se requieren uno o dos comandantes compatibles; hay {counts['commander']}.")
        if counts["side"]:
            errors.append("Commander no admite sideboard. Revisa aparte las reglas especiales de Companion.")
    else:
        if counts["main"] < 60:
            errors.append(f"El deck principal requiere al menos 60 cartas; hay {counts['main']}.")
        if counts["side"] > 15:
            errors.append(f"El sideboard admite hasta 15 cartas; hay {counts['side']}.")
        if counts["commander"]:
            errors.append("El formato seleccionado no tiene zona de comandante.")
    if counts["resource"] or counts["other"]:
        errors.append("Hay cartas en secciones incompatibles o desconocidas.")

    copies = Counter()
    cards = {}
    leaders = []
    for row, card in entries:
        if not card:
            continue
        name = card.get("name") or row["card_name"]
        key = name.casefold()
        copies[key] += row["quantity"]
        cards[key] = card
        if section(row) == "commander":
            leaders.extend([card] * min(row["quantity"], 3))
    for key, qty in copies.items():
        card = cards[key]
        name = card.get("name") or key
        legality = (card.get("legalities") or {}).get(fmt)
        if legality in ("banned", "not_legal"):
            errors.append(f"{name}: {'prohibida' if legality == 'banned' else 'no legal'} en {fmt.title()}.")
        elif legality not in ("legal", "restricted"):
            warnings.append(f"{name}: legalidad en {fmt.title()} sin confirmar.")
        limit = copy_limit(card, 1 if commander or legality == "restricted" else 4)
        if qty > limit:
            errors.append(f"{name}: {qty} copias; máximo {limit}.")
    colors = set()
    if commander and len(leaders) == counts["commander"] and len(leaders) in (1, 2):
        if len(leaders) == 1 and not commander_eligible(leaders[0]):
            errors.append(f"{leaders[0].get('name', 'Comandante')}: no reúne los requisitos de comandante.")
        if len(leaders) == 2:
            pair = commander_pair(*leaders)
            if pair is None:
                warnings.append("Verifica manualmente la habilidad especial de los dos comandantes.")
            elif not pair:
                errors.append("Los dos comandantes no forman una pareja permitida.")
        if any(re.search(r"if .* is your commander, choose a color", front(card).get("oracle_text") or "", re.I) for card in leaders):
            warnings.append("El comandante requiere elegir un color antes de validar su identidad de color.")
        elif all(isinstance(card.get("color_identity"), list) for card in leaders):
            colors = set().union(*(card["color_identity"] for card in leaders))
            for card in cards.values():
                identity = card.get("color_identity")
                if not isinstance(identity, list):
                    warnings.append(f"{card.get('name')}: identidad de color sin confirmar.")
                elif set(identity) - colors:
                    errors.append(f"{card.get('name')}: identidad fuera del comandante ({', '.join(sorted(set(identity) - colors))}).")
        else:
            warnings.append("Identidad de color del comandante sin confirmar.")
    return sorted(colors)


def validate_gundam(entries, counts, errors, warnings, bo3):
    if counts["main"] != 50:
        errors.append(f"Deck principal: {counts['main']} cartas registradas; se requieren 50.")
    if counts["resource"] != 10:
        errors.append(f"Recursos: {counts['resource']} cartas registradas; se requieren 10.")
    if counts["side"] and (not bo3 or counts["side"] != 10):
        errors.append("El sideboard solo se admite en BO3 y, si se usa, debe tener 10 cartas.")
    if counts["commander"] or counts["other"]:
        errors.append("Hay cartas en secciones incompatibles o desconocidas.")
    copies = Counter()
    colors = set()
    names = {}
    vanilla = set(GUNDAM_EXCLUSIVE[-1])
    for row, card in entries:
        if not card:
            continue
        board = section(row)
        card_type = (card.get("type") or "").upper()
        name = row["card_name"]
        if board == "resource":
            if card_type != "RESOURCE":
                errors.append(f"{name}: el deck de recursos solo admite cartas Resource.")
            continue
        if board not in ("main", "side"):
            continue
        if card_type not in ("UNIT", "PILOT", "COMMAND", "BASE"):
            errors.append(f"{name}: tipo {card_type or 'desconocido'} no admitido en el deck principal o sideboard.")
        number = card.get("cardNumber")
        if not number:
            warnings.append(f"{name}: número base sin confirmar.")
            continue
        number = number.upper()
        copies[number] += row["quantity"]
        names[number] = name
        if card.get("color"):
            colors.add(card["color"])
        else:
            warnings.append(f"{name}: color sin confirmar.")
        if (card_type == "UNIT" and all(str(card.get(key)) == value for key, value in
                (("lv", "2"), ("cost", "1"), ("ap", "2"), ("hp", "2")))
                and "effect" in card and (card.get("effect") or "").strip() in ("", "-", "—")):
            vanilla.add(number)
    if len(colors) > 2:
        errors.append(f"El deck admite hasta dos colores; registrados: {', '.join(sorted(colors))}.")
    for number, qty in copies.items():
        maximum = 0 if number in GUNDAM_BANNED else GUNDAM_LIMITS.get(number, 4)
        if qty > maximum:
            errors.append(f"{names[number]} ({number}): {qty} copias; máximo {maximum}.")
    for group in [*GUNDAM_EXCLUSIVE[:-1], vanilla]:
        present = sorted(group & copies.keys())
        if len(present) > 1:
            errors.append("Combinación restringida: " + ", ".join(f"{names[n]} ({n})" for n in present) + ".")
    return sorted(colors)


def validate_deck(deck, rows, metadata):
    counts = Counter()
    errors, warnings = [], []
    entries = []
    dates = []
    for row in rows:
        counts[section(row)] += row["quantity"]
        card, fetched = metadata.get(row["printing_id"], (None, None))
        if row.get("catalog_status") != "matched" or not card:
            warnings.append(f"{row['card_name']} ({row['set_code']} {row['collector_number']}): ficha sin verificar.")
            card = None
        elif fetched:
            dates.append(fetched)
        entries.append((row, card))

    fmt = deck.get("format", "")
    colors = []
    if deck["game"] == "mtg" and fmt.removeprefix("mtg_") in MAGIC_FORMATS:
        colors = validate_magic(fmt.removeprefix("mtg_"), entries, counts, errors, warnings)
        sources = [MAGIC_RULES, "https://magic.wizards.com/en/banned-restricted-list"]
    elif deck["game"] == "gun" and fmt in ("gun_standard", "gun_bo3"):
        colors = validate_gundam(entries, counts, errors, warnings, fmt == "gun_bo3")
        sources = [GUNDAM_RULES, GUNDAM_RESTRICTIONS]
    else:
        warnings.append("Formato casual o desconocido: selecciona un formato reglamentado para validar la construcción.")
        sources = [MAGIC_RULES if deck["game"] == "mtg" else GUNDAM_RULES]
    return {"status": "invalid" if errors else "review" if warnings else "valid",
            "errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings)),
            "counts": dict(counts), "colors": colors, "sources": sources,
            "catalog_as_of": min(dates, default=None)}


def validate_decks(db, rows, lists):
    metadata = {}
    for row in db.execute("SELECT printing_id, attributes_json, fetched_at FROM catalog_metadata"):
        metadata[row["printing_id"]] = (json.loads(row["attributes_json"]), row["fetched_at"])
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["location_key"]].append(row)
    return {deck["key"]: validate_deck(deck, grouped[deck["key"]], metadata)
            for deck in lists if deck["kind"] == "Deck"}
