"""CSV adapters for physical collection exports.

Adapters normalize the identity and list fields consumed by the inventory engine.
The source rows are retained separately, including fields the engine cannot use.
"""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


MARKET = "Current Price (tcgplayer_marketsellprice)"
FIELDS = {
    "List Type", "List Name", "Collection", "Format", "Board", "Quantity",
    "Card Name", "Set Code", "Set Name", "Card Number", "Condition",
    "Printing", "Rarity", "Language", "Parent List Type", "Parent List Name",
    MARKET,
}


class SnapshotImportError(ValueError):
    """The collection export cannot safely be imported."""


@dataclass(frozen=True)
class ImportFormat:
    key: str
    label: str
    game: str
    required: frozenset
    convert: object
    optional: frozenset = frozenset()


LANGUAGES = {
    "english": "en", "spanish": "es", "french": "fr", "german": "de",
    "italian": "it", "portuguese": "pt", "japanese": "ja", "korean": "ko",
    "russian": "ru", "chinese simplified": "zhs", "simplified chinese": "zhs",
    "chinese traditional": "zht", "traditional chinese": "zht", "hebrew": "he",
    "latin": "la", "ancient greek": "grc", "arabic": "ar", "sanskrit": "sa",
    "phyrexian": "ph", "chinese (simplified)": "zhs", "chinese (traditional)": "zht",
}
CONDITIONS = {
    "mint": "Mint", "nearmint": "NearMint", "nm": "NearMint",
    "excellent": "Excellent", "ex": "Excellent", "lightplayed": "LightPlayed",
    "lightlyplayed": "LightPlayed", "lp": "LightPlayed", "good": "Good",
    "moderatelyplayed": "ModeratelyPlayed", "mp": "ModeratelyPlayed", "played": "Played",
    "heavilyplayed": "HeavilyPlayed", "hp": "HeavilyPlayed", "poor": "Poor", "damaged": "Damaged",
}
FINISHES = {
    "normal": "Normal", "nonfoil": "Normal", "foil": "Foil",
    "etched": "Etched", "etchedfoil": "Etched",
    "surgefoil": "Surge Foil", "galaxyfoil": "Galaxy Foil",
}
WARNING_TEXT = {
    "manabox_lists": "filas de listas de seguimiento de ManaBox omitidas del inventario físico",
    "manabox_decks": "filas de decks de ManaBox conservadas en carpetas por falta de formato o secciones",
    "manabox_purchase": "filas con coste de compra conservado en el CSV original; se requiere un precio de mercado",
    "proxy_rows": "filas marcadas como proxy omitidas del inventario físico",
    "zero_quantity": "filas con cantidad cero omitidas",
    "dragon_shield_trade": "filas con cantidad para intercambio conservada en el CSV original; revisa su disponibilidad",
    "invalid_market": "filas con precio de mercado no interpretable; se conserva el dato original",
    "outside_scope": "filas de otros juegos conservadas en el CSV original y excluidas de esta actualización",
}


def compact(value):
    return "".join(ch for ch in value.casefold() if ch.isalnum())


def normalize_condition(value):
    return CONDITIONS.get(compact(value), value)


def normalize_finish(value):
    return FINISHES.get(compact(value), value)


def normalize_language(value):
    return LANGUAGES.get(value.casefold(), value.casefold())


def truthy(value):
    return value.casefold() in {"true", "1", "yes", "y"}


def market_price(value, warnings):
    """Only a numeric market reference with cent precision becomes a valuation."""
    if not value:
        return ""
    try:
        price = Decimal(value)
        minor = price * 100
        if not price.is_finite() or price < 0 or minor != minor.to_integral_value() or minor > 10 ** 12:
            raise ValueError
    except (InvalidOperation, ValueError, OverflowError):
        warnings["invalid_market"] += 1
        return ""
    return value


def magic_row(name, folder, quantity, set_code, set_name, number, foil, condition, language, rarity=""):
    row = dict.fromkeys(FIELDS, "")
    row.update({"Collection": "mtg", "List Type": "Folder", "List Name": folder,
                "Quantity": quantity, "Card Name": name, "Set Code": set_code,
                "Set Name": set_name, "Card Number": number, "Printing": normalize_finish(foil),
                "Condition": normalize_condition(condition), "Language": normalize_language(language),
                "Rarity": rarity})
    return row


def sorted_row(row, line, warnings):
    return row


def manabox_row(row, line, warnings):
    kind = row["Binder Type"].casefold()
    if kind in {"list", "wishlist", "buylist"}:
        warnings["manabox_lists"] += 1
        return None
    if kind not in {"binder", "deck"}:
        raise SnapshotImportError(f"Fila {line}: tipo de lista ManaBox no reconocido ({row['Binder Type']}).")
    if truthy(row.get("Proxy", "")):
        warnings["proxy_rows"] += 1
        return None
    if row["Quantity"] == "0":
        warnings["zero_quantity"] += 1
        return None
    folder = row["Binder Name"]
    if kind == "deck":
        # A collection CSV does not reliably identify format or commander/sideboard.
        folder = f"Deck ManaBox · {folder}" if folder else ""
        warnings["manabox_decks"] += 1
    if row.get("Purchase price"):
        warnings["manabox_purchase"] += 1
    return magic_row(row["Name"], folder, row["Quantity"], row["Set code"], row.get("Set name", ""),
                     row["Collector number"], row["Foil"], row["Condition"], row["Language"], row.get("Rarity", ""))


def dragon_shield_row(row, line, warnings):
    if row["Quantity"] == "0":
        warnings["zero_quantity"] += 1
        return None
    if row.get("Trade Quantity", "") not in {"", "0"}:
        warnings["dragon_shield_trade"] += 1
    result = magic_row(row["Card Name"], row["Folder Name"], row["Quantity"], row["Set Code"], row.get("Set Name", ""),
                       row["Card Number"], row["Printing"], row["Condition"], row["Language"], row.get("Rarity", ""))
    result[MARKET] = market_price(row.get("MARKET", "") or row.get("TREND", ""), warnings)
    return result


FORMATS = {
    "sorted": ImportFormat("sorted", "Sorted", "", frozenset(FIELDS), sorted_row),
    "manabox": ImportFormat("manabox", "ManaBox (Magic)", "mtg", frozenset({
        "Name", "Set code", "Collector number", "Foil", "Quantity", "Condition", "Language",
    }), manabox_row, frozenset({"Binder Name", "Binder Type", "Set name", "Rarity", "Purchase price", "Proxy"})),
    "dragon_shield": ImportFormat("dragon_shield", "Dragon Shield (Magic)", "mtg", frozenset({
        "Folder Name", "Quantity", "Card Name", "Set Code", "Card Number", "Condition", "Printing", "Language",
    }), dragon_shield_row, frozenset({"Set Name", "Rarity", "Trade Quantity", "MARKET", "TREND"})),
}


def get_format(key, fieldnames):
    adapter = FORMATS.get(key)
    if not adapter:
        raise SnapshotImportError("Formato de importación no admitido.")
    known = {name.casefold(): name for name in adapter.required | adapter.optional}
    columns = {name: known.get(name.strip().casefold(), name) if key != "sorted" else name for name in fieldnames}
    if len(set(columns.values())) != len(columns):
        raise SnapshotImportError("Hay encabezados repetidos.")
    missing = adapter.required - set(columns.values())
    if missing:
        raise SnapshotImportError(f"Faltan columnas de {adapter.label}: " + ", ".join(sorted(missing)))
    return adapter, columns


def adapter_warnings(counts: Counter):
    return [(code, f"{count} {WARNING_TEXT[code]}.") for code, count in counts.items()]
