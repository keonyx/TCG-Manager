"""Price observations by physical printing, independent of stock and Sorted imports."""

from decimal import Decimal, InvalidOperation
import json
import re
import unicodedata

import catalog
import tcg


TCGCSV_BASE = "https://tcgcsv.com/tcgplayer/86"
CURRENCIES = {"USD", "EUR", "CLP"}
RARITIES = {"common": "c", "uncommon": "u", "rare": "r", "legend rare": "lr", "promo": "p", "promotional": "p"}
GUNDAM_FINISHES = {"normal": "normal", "foil": "holofoil", "silver foil": "holofoil",
                   "holo foil": "holofoil", "textured holo foil": "holofoil"}


def market_name(value):
    # TCGplayer omits accents and uses ASCII Roman numeral spellings for several names.
    text = unicodedata.normalize("NFKD", str(value or "")).casefold().replace("’", "'").replace("ξ", "xi").replace("∀", "turn a")
    return "".join(c for c in text if not unicodedata.combining(c) and unicodedata.category(c) != "Cf").strip()


def minor_amount(value, currency):
    try:
        if isinstance(value, bool) or not isinstance(currency, str) or currency not in CURRENCIES:
            raise ValueError
        amount = Decimal(str(value)) * 100
        if (not amount.is_finite() or amount <= 0 or amount > 10**12 or amount != amount.to_integral_value()
                or currency == "CLP" and amount % 100):
            raise ValueError
        return int(amount)
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError("Introduce un precio positivo y una moneda válida (CLP sin decimales).")


def printing_exists(db, identifier):
    if type(identifier) is not int or not db.execute("SELECT 1 FROM inventory WHERE printing_id=? LIMIT 1", (identifier,)).fetchone():
        raise ValueError("Selecciona una impresión presente en tu colección.")


def record(db, identifier, source, amount, currency, observed_at, url=None):
    previous = db.execute("SELECT * FROM current_price_updates WHERE printing_id=?", (identifier,)).fetchone()
    if previous and (previous["source"], previous["amount_minor"], previous["currency"], previous["observed_at"], previous["source_url"]) == (source, amount, currency, observed_at, url):
        return False
    db.execute("INSERT INTO price_updates(printing_id,source,amount_minor,currency,observed_at,recorded_at,source_url) VALUES (?,?,?,?,?,?,?)",
               (identifier, source, amount, currency, observed_at, tcg.utc_now(), url))
    return True


def set_manual(db, data):
    identifier = data.get("printing_id")
    printing_exists(db, identifier)
    currency = data.get("currency")
    amount = minor_amount(data.get("price"), currency)
    record(db, identifier, "manual", amount, currency, tcg.utc_now())
    return {"printing_id": identifier, "price_minor": amount, "currency": currency, "source": "manual"}


def restore_sorted(db, data):
    identifier = data.get("printing_id")
    printing_exists(db, identifier)
    record(db, identifier, "sorted", None, None, tcg.utc_now())
    return {"printing_id": identifier, "source": "sorted"}


def history(db, data, cache_dir):
    identifier = data.get("printing_id")
    printing_exists(db, identifier)
    updates = [dict(row) for row in db.execute("SELECT * FROM price_updates WHERE printing_id=? ORDER BY id DESC LIMIT 30", (identifier,))]
    originals = [dict(row) for row in db.execute(
        "SELECT imported_at,condition,market_price_minor,currency,market_status,location,import_source FROM price_history WHERE printing_id=? "
        "ORDER BY import_id DESC LIMIT 30", (identifier,))]
    return {"printing_id": identifier, "updates": updates, "imports": originals}


def scryfall_price(printing, match):
    attributes = match["attributes"]
    finish = catalog.normalized(printing["finish"])
    key = {"normal": "usd", "nonfoil": "usd", "foil": "usd_foil", "etched": "usd_etched", "etched foil": "usd_etched"}.get(finish)
    if finish in {"surge foil", "galaxy foil"} and finish.replace(" ", "") in (attributes.get("promo_types") or []):
        key = "usd_foil"
    if not key or not (attributes.get("prices") or {}).get(key):
        raise catalog.NotFound("Scryfall no publica precio USD para este acabado exacto.")
    try:
        amount = minor_amount(attributes["prices"][key], "USD")
    except ValueError as error:
        raise catalog.NotFound("Precio Scryfall ausente o inválido.") from error
    return amount, match.get("fetched_at") or tcg.utc_now(), match.get("canonical_url")


class GundamPrices:
    """TCGCSV publishes TCGplayer group products and market prices daily."""

    def __init__(self, fetcher):
        self.fetcher = fetcher
        self.groups = None
        self.group_data = {}
        self.group_errors = {}

    def fetch(self, path):
        try:
            payload = self.fetcher.get(f"{TCGCSV_BASE}/{path}", f"tcgcsv/{path.replace('/', '-')}.json", refresh=True)
        except catalog.NotFound:
            raise
        except catalog.CatalogError as error:
            raise catalog.ProviderUnavailable(str(error)) from error
        if not payload.get("success") or not isinstance(payload.get("results"), list):
            raise catalog.ProviderUnavailable("TCGCSV devolvió una colección de datos inválida.")
        return payload["results"]

    def group(self, printing, attributes):
        if self.groups is None:
            try:
                self.groups = self.fetch("groups")
            except catalog.NotFound as error:
                raise catalog.ProviderUnavailable(str(error)) from error
        code = catalog.normalized(printing["set_code"])
        card_type = catalog.normalized(attributes.get("type"))
        if code == "beta":
            code = "gd01_b"
        elif code == "pc02a":
            code = "exrp" if card_type == "ex resource" else "gcg-pr"
        elif code == "sc01" and card_type == "ex base":
            code = "exbp"
        groups = [group for group in self.groups if catalog.normalized(group.get("abbreviation")) == code]
        if not groups:
            name = catalog.normalized(printing["set_name"])
            groups = [group for group in self.groups if catalog.normalized(group.get("name")) == name]
        if len(groups) != 1 or type(groups[0].get("groupId")) is not int:
            raise catalog.NotFound("Sin producto de TCGplayer identificado de forma única para esta edición.")
        return groups[0]["groupId"]

    @staticmethod
    def product_matches(product, printing, attributes):
        data = {catalog.normalized(item.get("name")): catalog.normalized(item.get("value")) for item in product.get("extendedData") or []}
        physical = attributes["matched_print"]
        rarity = data.get("rarity", "")
        expected = catalog.normalized(physical.get("rarity"))
        if data.get("number") != catalog.normalized(attributes.get("cardNumber")):
            return False
        original_name = market_name(printing["card_name"])
        product_name = market_name(product.get("name"))
        # The market appends the exact card number when several cards have the same name.
        product_name = re.sub(r"\s*\(" + re.escape(market_name(attributes["cardNumber"])) + r"\)", "", product_name).strip()
        # Link Rare variants have a separate Deckodex rarity but TCGplayer records
        # the base parallel rarity and marks the Link Rare explicitly in the name.
        link_rare = expected.startswith("lk")
        if link_rare != product_name.endswith(" (link rare)"):
            return False
        if link_rare:
            expected = expected[2:]
            product_name = product_name.removesuffix(" (link rare)")
        if not expected or RARITIES.get(rarity, rarity) != expected:
            return False
        code = catalog.normalized(printing["set_code"])
        kind = catalog.normalized(attributes.get("type"))
        if code == "pc02a":
            # TCGplayer lists this product's singles under the promo and EX Resource groups.
            # Require the verified product label, never a generic Premium Collection listing.
            suffix = " (premium card collection gundam assemble - pc02a)" if kind == "ex resource" else " (premium card collection gundam assemble)"
            if not product_name.endswith(suffix):
                return False
            product_name = product_name.removesuffix(suffix)
            if expected == "lr":
                product_name = product_name.removesuffix(" (lr)")
        elif code == "sc01" and kind == "ex base":
            suffix = " (gd05 freedom ascension deck build box)"
            if not product_name.endswith(suffix):
                return False
            product_name = product_name.removesuffix(suffix)
        elif kind == "unit token":
            product_name = product_name.removesuffix(" token")
        if physical.get("isAltArt"):
            return "+" in expected and product_name.startswith(original_name + " (")
        return product_name == original_name

    def price(self, printing):
        if (printing["catalog_status"] != "matched" or catalog.normalized(printing["language"]) not in {"en", "english"}
                or not printing["attributes_json"]):
            raise catalog.NotFound("Gundam requiere una impresión inglesa verificada por Deckodex.")
        attributes = json.loads(printing["attributes_json"])
        physical = attributes.get("matched_print") or {}
        if catalog.normalized(physical.get("cardId")) != catalog.normalized(printing["collector_number"]):
            raise catalog.NotFound("La variante exacta no está confirmada por Deckodex.")
        finish = GUNDAM_FINISHES.get(catalog.normalized(printing["finish"]))
        if not finish:
            raise catalog.NotFound("Acabado Gundam sin equivalencia de precio comprobada.")
        if (catalog.normalized(printing["set_code"]) == "sc01" and catalog.normalized(attributes.get("type")) in {"unit", "pilot", "command", "base"}
                and finish != "normal"):
            raise catalog.NotFound("Bandai confirma que las reimpresiones SC01 son no foil; Sorted indica foil. Verifica la carta física antes de valorar.")
        group_id = self.group(printing, attributes)
        if group_id in self.group_errors:
            raise catalog.NotFound(self.group_errors[group_id])
        if group_id not in self.group_data:
            try:
                products = self.fetch(f"{group_id}/products")
                prices = self.fetch(f"{group_id}/prices")
            except catalog.NotFound as error:
                self.group_errors[group_id] = str(error)
                raise
            self.group_data[group_id] = products, prices, self.fetcher.fetched_at
        products, prices, fetched_at = self.group_data[group_id]
        matches = [product for product in products if self.product_matches(product, printing, attributes)]
        if len(matches) != 1 or type(matches[0].get("productId")) is not int:
            raise catalog.NotFound("No se identificó un producto de mercado único para el número, rareza y variante.")
        product_id = matches[0]["productId"]
        values = [price for price in prices if price.get("productId") == product_id and catalog.normalized(price.get("subTypeName")) == finish]
        if len(values) != 1:
            available = [str(p.get("subTypeName")) for p in prices if p.get("productId") == product_id and p.get("marketPrice") is not None]
            details = f" Mercado: {', '.join(available)}; registro: {printing['finish']}." if available else ""
            raise catalog.NotFound("El producto no tiene un precio único para este acabado." + details)
        try:
            amount = minor_amount(values[0].get("marketPrice"), "USD")
        except ValueError as error:
            raise catalog.NotFound("TCGplayer no publica precio de mercado para esta variante.") from error
        return amount, fetched_at or tcg.utc_now(), f"https://www.tcgplayer.com/product/{product_id}"


def refresh_settings(data):
    identifier, game = data.get("printing_id"), data.get("game", "all")
    overwrite = data.get("overwrite_manual", False)
    if (identifier is not None and (type(identifier) is not int or identifier <= 0) or not isinstance(game, str) or game not in {"all", "mtg", "gun"}
            or type(overwrite) is not bool):
        raise ValueError("Selecciona una impresión o juego válido para actualizar precios.")
    return identifier, game, overwrite


def refresh_prices(db, cache_dir, data, fetcher=None, progress=None):
    identifier, game, overwrite = refresh_settings(data)
    if identifier is not None:
        printing_exists(db, identifier)
    clauses = ["p.id IN (SELECT DISTINCT printing_id FROM inventory)"]
    params = []
    if identifier is not None:
        clauses.append("p.id=?"); params.append(identifier)
    elif game != "all":
        clauses.append("p.game=?"); params.append(game)
    printings = list(db.execute(
        "SELECT p.*,c.name AS card_name,m.attributes_json,u.source AS current_source,"
        "EXISTS(SELECT 1 FROM review_notes n WHERE n.game=p.game AND n.card_name=c.name AND n.status='open') AS review_required,"
        "CASE WHEN s.printing_id IS NOT NULL THEN 'pending' WHEN m.printing_id IS NOT NULL THEN 'matched' ELSE 'unsynced' END AS catalog_status "
        "FROM printings p JOIN cards c ON c.id=p.card_id LEFT JOIN catalog_metadata m ON m.printing_id=p.id "
        "AND m.provider=CASE p.game WHEN 'mtg' THEN 'scryfall' ELSE 'deckodex' END "
        "LEFT JOIN catalog_sync_issues s ON s.printing_id=p.id AND s.provider=CASE p.game WHEN 'mtg' THEN 'scryfall' ELSE 'deckodex' END "
        "LEFT JOIN current_price_updates u ON u.printing_id=p.id WHERE " + " AND ".join(clauses) + " ORDER BY p.game,p.set_code,p.collector_number", params))
    eligible = [p for p in printings if overwrite or p["current_source"] != "manual"]
    result = {"total": len(printings), "updated": 0, "unchanged": 0, "manual": len(printings) - len(eligible), "unavailable": 0, "errors": 0, "issues": []}
    bulk_enabled = fetcher is None
    fetcher = fetcher or catalog.JsonFetcher(cache_dir)
    gundam = GundamPrices(fetcher)
    magic = [p for p in eligible if p["game"] == "mtg"]
    bulk, date, unavailable = None, None, {}
    if bulk_enabled and len(magic) >= catalog.BULK_THRESHOLD:
        if progress:
            progress(0, len(eligible), "Descargando precios de Scryfall…")
        try:
            bulk, date = catalog.load_bulk_scryfall(magic, fetcher, cache_dir, refresh=True)
        except catalog.CatalogError as error:
            unavailable["scryfall"] = str(error)
    for index, printing in enumerate(eligible, 1):
        provider = "scryfall" if printing["game"] == "mtg" else "tcgcsv"
        try:
            if printing["review_required"] or printing["catalog_status"] == "pending":
                raise catalog.NotFound("Impresión pendiente de revisión física o de catálogo.")
            if provider in unavailable:
                raise catalog.ProviderUnavailable(unavailable[provider])
            if provider == "scryfall":
                if bulk is None:
                    match = catalog.fetch_scryfall(printing, fetcher, refresh=True)
                else:
                    card = bulk.get(catalog.scryfall_printing_key(printing))
                    if card is None:
                        raise catalog.NotFound("Sin coincidencia única de Scryfall.")
                    match = catalog.match_scryfall(printing, card, date)
                amount, observed, url = scryfall_price(printing, match)
            else:
                amount, observed, url = gundam.price(printing)
            changed = record(db, printing["id"], provider, amount, "USD", observed, url)
            db.execute("DELETE FROM price_sync_issues WHERE printing_id=?", (printing["id"],))
            result["updated" if changed else "unchanged"] += 1
        except (catalog.CatalogError, ValueError) as error:
            if isinstance(error, catalog.ProviderUnavailable):
                unavailable[provider] = str(error)
            result["unavailable" if isinstance(error, catalog.NotFound) else "errors"] += 1
            db.execute("INSERT INTO price_sync_issues(printing_id,provider,reason,checked_at) VALUES(?,?,?,?) "
                       "ON CONFLICT(printing_id) DO UPDATE SET provider=excluded.provider,reason=excluded.reason,checked_at=excluded.checked_at",
                       (printing["id"], provider, str(error), tcg.utc_now()))
            if len(result["issues"]) < 150:
                result["issues"].append({"printing_id": printing["id"], "name": printing["card_name"], "code": printing["collector_number"], "reason": str(error)})
        if progress and (index % 20 == 0 or index == len(eligible)):
            progress(index, len(eligible), f"Precios consultados: {index}/{len(eligible)}")
    result["completed_at"] = tcg.utc_now()
    return result
