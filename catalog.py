"""Clientes sin dependencias para Scryfall y Deckodex."""

from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


USER_AGENT = "TCG-Manager/0.3.0"
SCRYFALL_BASE = "https://api.scryfall.com"
DECKODEX_BASE = "https://deckodex.com/api/v1"
BULK_THRESHOLD = 100

# Product lists and printing availability, checked against Wizards and mtg.wtf.
# https://magic.wizards.com/en/news/announcements/mystery-booster-revealed-2019-11-11
# https://mtg.wtf/pack/mb1-draft
# https://mtg.wtf/deck/sld/angels-they-re-just-like-us-but-cooler-and-with-wings
PRINTING_ALIASES = {
    ("mb1", "107", "felidar guardian", "mystery booster"): "AER-19",
    ("mb1", "1497", "time sieve", "mystery booster"): "ARB-31",
    ("mb1", "1527", "mistmeadow witch", "mystery booster"): "CMA-203",
    ("mb1", "1675", "great furnace", "mystery booster"): "C18-250",
    ("mb1", "192", "palace jailer", "mystery booster"): "CN2-18",
    ("mb1", "57", "cloudshift", "mystery booster"): "A25-7",
    ("pagl", "31", "swords to plowshares", "angels: they're just like us but cooler and with wings"): "VOC-99",
}


class CatalogError(RuntimeError):
    pass


class NotFound(CatalogError):
    pass


class ProviderUnavailable(CatalogError):
    """Stop contacting a provider for the remainder of the run."""


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JsonFetcher:
    """GET JSON con cabeceras explícitas, caché local y ritmo prudente."""

    def __init__(self, cache_dir, min_interval=0.12, timeout=30):
        self.cache_dir = Path(cache_dir)
        self.min_interval = min_interval
        self.timeout = timeout
        self._last_request = 0.0
        self._responses = {}
        self.fetched_at = None
        self._response_times = {}

    def get(self, url, cache_key=None, refresh=False):
        if url in self._responses:
            self.fetched_at = self._response_times[url]
            return self._responses[url]
        cache_path = self.cache_dir / cache_key if cache_key else None
        if cache_path and cache_path.exists() and not refresh:
            max_age = 3600 if url.startswith(DECKODEX_BASE) else 86400
            try:
                if time.time() - cache_path.stat().st_mtime < max_age:
                    payload = json.loads(cache_path.read_text(encoding="utf-8"))
                    if isinstance(payload, dict):
                        self._responses[url] = payload
                        self.fetched_at = datetime.fromtimestamp(
                            cache_path.stat().st_mtime, timezone.utc
                        ).isoformat(timespec="seconds")
                        self._response_times[url] = self.fetched_at
                        return payload
            except (OSError, ValueError):
                pass

        elapsed = time.monotonic() - self._last_request
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        request = Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json;q=0.9,*/*;q=0.8",
            },
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.load(response)
        except HTTPError as error:
            if error.code == 404:
                raise NotFound("No encontrado: {}".format(url))
            if error.code in (403, 429) or error.code >= 500:
                raise ProviderUnavailable("HTTP {} al consultar {}".format(error.code, url))
            raise CatalogError("HTTP {} al consultar {}".format(error.code, url))
        except (URLError, TimeoutError) as error:
            raise ProviderUnavailable("Error consultando {}: {}".format(url, error))
        except ValueError as error:
            raise CatalogError("Error consultando {}: {}".format(url, error))
        finally:
            self._last_request = time.monotonic()

        if not isinstance(payload, dict):
            raise CatalogError("Respuesta JSON inesperada: {}".format(url))
        self.fetched_at = utc_now()
        if cache_path:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache_path.parent,
                                    delete=False) as handle:
                temporary = Path(handle.name)
                json.dump(payload, handle, ensure_ascii=False)
            try:
                temporary.replace(cache_path)
            finally:
                temporary.unlink(missing_ok=True)
        self._responses[url] = payload
        self._response_times[url] = self.fetched_at
        return payload


def _image_from_scryfall(card):
    images = card.get("image_uris") or {}
    if images.get("normal"):
        return images["normal"]
    for face in card.get("card_faces") or []:
        face_images = face.get("image_uris") or {}
        if face_images.get("normal"):
            return face_images["normal"]
    return None


def _rules_from_scryfall(card):
    if card.get("oracle_text"):
        return card["oracle_text"]
    return "\n//\n".join(
        face.get("oracle_text", "") for face in card.get("card_faces") or []
        if face.get("oracle_text")
    ) or None


def fetch_scryfall(printing, fetcher, refresh=False):
    set_code, number, language = scryfall_printing_key(printing)
    url = "{}/cards/{}/{}".format(
        SCRYFALL_BASE, quote(set_code, safe=""), quote(number, safe="")
    )
    url += "/{}".format(quote(language, safe=""))
    card = fetcher.get(
        url,
        "scryfall/{}.json".format(hashlib.sha256(url.encode("utf-8")).hexdigest()),
        refresh=refresh,
    )
    return match_scryfall(printing, card, getattr(fetcher, "fetched_at", None))


def scryfall_key(set_code, number, language):
    language = normalized(language)
    return (normalized(set_code), normalized(number), "en" if language == "english" else language)


def scryfall_printing_key(printing):
    set_code = printing["set_code"]
    number = printing["collector_number"]
    alias = PRINTING_ALIASES.get(tuple(normalized(dict(printing).get(field)) for field in
                                      ("set_code", "collector_number", "card_name", "set_name")))
    if alias:
        set_code, number = "plst", alias
    # Wizards lists the extended-art Throne of Eldraine cards in ELD.
    # Sorted exports the variants as VELD, with the original collector numbers.
    if (normalized(set_code) == "veld"
            and normalized(dict(printing).get("set_name")) == "throne of eldraine variants"):
        set_code = "eld"
    return scryfall_key(set_code, number, printing["language"])


def match_scryfall(printing, card, fetched_at):
    set_code, number, language = scryfall_printing_key(printing)
    if not isinstance(card, dict):
        raise CatalogError("Respuesta Scryfall inválida")
    if card.get("object") == "error":
        raise NotFound(card.get("details") or "Scryfall no encontró la carta")
    if card.get("object") != "card" or not card.get("id"):
        raise CatalogError("Respuesta Scryfall sin identificador de carta")
    if (normalized(card.get("set")) != normalized(set_code)
            or normalized(card.get("collector_number")) != normalized(number)
            or normalized(card.get("lang")) != language):
        raise NotFound("Scryfall devolvió otra edición, número o idioma")
    names = {normalized(card.get("name")), normalized(card.get("printed_name")),
             normalized(card.get("flavor_name"))}
    for face in card.get("card_faces") or []:
        names.update({normalized(face.get("name")), normalized(face.get("printed_name")),
                      normalized(face.get("flavor_name"))})
    if normalized(printing["card_name"]) not in names:
        raise NotFound("Scryfall devolvió otro nombre de carta")
    physical_finish = normalized(printing["finish"])
    special_finish = {"surge foil": "surgefoil", "galaxy foil": "galaxyfoil"}.get(physical_finish)
    finish = {"normal": "nonfoil", "nonfoil": "nonfoil", "foil": "foil",
              "etched": "etched", "etched foil": "etched"}.get(physical_finish)
    if special_finish and special_finish in (card.get("promo_types") or []):
        finish = "foil"
    if finish is None or finish not in (card.get("finishes") or []):
        raise NotFound("Acabado no confirmado por Scryfall: {}".format(printing["finish"]))
    attributes = dict(card)
    if normalized(printing["set_code"]) != set_code:
        attributes["catalog_match"] = {
            "source_set": printing["set_code"], "provider_set": card.get("set"),
            "source_number": printing["collector_number"], "provider_number": card.get("collector_number"),
            "method": "verified_variant_set_alias",
        }
    return {
        "provider": "scryfall",
        "fetched_at": fetched_at,
        "external_id": card["id"],
        "canonical_url": card.get("scryfall_uri"),
        "image_url": _image_from_scryfall(card),
        "card_type": card.get("type_line"),
        "color_identity": json.dumps(card.get("color_identity") or []),
        "rules_text": _rules_from_scryfall(card),
        "attributes": attributes,
    }


def normalized(value):
    return unicodedata.normalize("NFC", str(value or "").strip()).casefold()


def read_bulk_matches(path, wanted):
    """Stream JSONL without loading the full Scryfall dataset into memory."""
    matches = {}
    with gzip.open(path, "rt", encoding="utf-8") as file:
        for line in file:
            card = json.loads(line)
            key = scryfall_key(card.get("set"), card.get("collector_number"), card.get("lang"))
            if key in wanted:
                if key in matches and (matches[key] is None or matches[key].get("id") != card.get("id")):
                    matches[key] = None
                else:
                    matches[key] = card
    return matches


def load_bulk_scryfall(printings, fetcher, cache_dir, refresh=False):
    wanted = {scryfall_printing_key(p) for p in printings}
    kind = "default_cards" if all(key[2] == "en" for key in wanted) else "all_cards"
    payload = fetcher.get(SCRYFALL_BASE + "/bulk-data", "scryfall/bulk-info.json", refresh=refresh)
    descriptor = next((item for item in payload.get("data", []) if item.get("type") == kind), None)
    if not descriptor:
        raise ProviderUnavailable("Scryfall no publicó el catálogo masivo requerido.")

    url = descriptor.get("jsonl_download_uri", "")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != "data.scryfall.io":
        raise ProviderUnavailable("Scryfall no publicó una descarga JSONL válida.")
    size = descriptor.get("compressed_size")
    directory = Path(cache_dir) / "scryfall"
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / (kind + ".jsonl.gz")
    marker = directory / (kind + ".source")
    try:
        current = (destination.exists() and marker.exists() and
                   marker.read_text(encoding="utf-8") == url and
                   destination.stat().st_size == size)
        if not current:
            with NamedTemporaryFile(dir=directory, delete=False) as temporary:
                temporary_path = Path(temporary.name)
                try:
                    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
                    with urlopen(request, timeout=90) as response:
                        shutil.copyfileobj(response, temporary)
                except Exception:
                    temporary.close()
                    temporary_path.unlink(missing_ok=True)
                    raise
            try:
                if size and temporary_path.stat().st_size != size:
                    raise ProviderUnavailable("Descarga masiva de Scryfall incompleta.")
                # Verify gzip and JSONL before replacing any previous cache.
                matches = read_bulk_matches(temporary_path, wanted)
                temporary_path.replace(destination)
                marker.write_text(url, encoding="utf-8")
            finally:
                temporary_path.unlink(missing_ok=True)
        else:
            matches = read_bulk_matches(destination, wanted)
    except (OSError, EOFError, ValueError) as error:
        raise ProviderUnavailable("Catálogo masivo Scryfall: {}".format(error))
    return matches, descriptor.get("updated_at") or utc_now()


def fetch_deckodex_catalog(fetcher, refresh=False):
    return fetcher.get(
        "{}/gundam/cards".format(DECKODEX_BASE),
        "deckodex/gundam.json",
        refresh=refresh,
    )


def match_deckodex(printing, payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("cards"), list):
        raise CatalogError("Respuesta Deckodex sin lista de cartas")
    target = normalized(printing["collector_number"])
    matches = []
    alternate_products = set()
    for card in payload["cards"]:
        for card_print in card.get("prints") or []:
            if normalized(card_print.get("cardId")) != target:
                continue
            product_name = card_print.get("setName") or ""
            product_codes = {normalized(code) for code in re.findall(r"\[([A-Za-z0-9]+)\]", product_name)}
            source_code = normalized(printing["set_code"])
            source_set_name = normalized(dict(printing).get("set_name"))
            # Deckodex's setCode can be the original card number prefix for reprints.
            if product_codes:
                same_product = source_code in product_codes
            else:
                same_product = (source_code == normalized(card_print.get("setCode"))
                                or bool(source_set_name and source_set_name == normalized(product_name)))
            if not same_product:
                if normalized(card.get("name")) == normalized(printing["card_name"]):
                    alternate_products.add(product_name or card_print.get("setCode") or "desconocido")
                continue
            matches.append((card, card_print))
    if len(matches) != 1:
        if not matches and alternate_products:
            raise NotFound("Número y nombre encontrados en {}, pero Sorted indica {}. Confirma el producto físico.".format(
                ", ".join(sorted(alternate_products)), printing["set_code"]))
        raise NotFound("Deckodex: {} coincidencias para {} en {}".format(
            len(matches), printing["collector_number"], printing["set_code"]))
    card, card_print = matches[0]
    if normalized(card.get("name")) != normalized(printing["card_name"]):
        raise NotFound("Deckodex devolvió otro nombre de carta")
    attributes = dict(card)
    attributes["matched_print"] = card_print
    if normalized(card_print.get("setCode")) != normalized(printing["set_code"]):
        attributes["catalog_match"] = {
            "source_set": printing["set_code"], "provider_set": card_print.get("setCode"),
            "provider_product": card_print.get("setName"), "method": "verified_reprint_product",
        }
    return {
        "provider": "deckodex",
        "external_id": card_print["cardId"],
        "canonical_url": card.get("url"),
        "image_url": card_print.get("imageUrl"),
        "card_type": card.get("type"),
        "color_identity": card.get("color"),
        "rules_text": card.get("effect"),
        "attributes": attributes,
    }


def _store_match(db, printing_id, match):
    now = match.get("fetched_at") or utc_now()
    db.execute(
        "INSERT INTO external_ids(printing_id, provider, external_id) VALUES (?, ?, ?) "
        "ON CONFLICT(printing_id, provider) DO UPDATE SET external_id=excluded.external_id",
        (printing_id, match["provider"], match["external_id"]),
    )
    db.execute(
        "INSERT INTO catalog_metadata "
        "(printing_id, provider, external_id, fetched_at, canonical_url, image_url, "
        "card_type, color_identity, rules_text, attributes_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(printing_id, provider) DO UPDATE SET "
        "external_id=excluded.external_id, fetched_at=excluded.fetched_at, "
        "canonical_url=excluded.canonical_url, image_url=excluded.image_url, "
        "card_type=excluded.card_type, color_identity=excluded.color_identity, "
        "rules_text=excluded.rules_text, attributes_json=excluded.attributes_json",
        (
            printing_id, match["provider"], match["external_id"], now,
            match["canonical_url"], match["image_url"], match["card_type"],
            match["color_identity"], match["rules_text"],
            json.dumps(match["attributes"], ensure_ascii=False),
        ),
    )
    db.execute(
        "DELETE FROM catalog_sync_issues WHERE printing_id = ? AND provider = ?",
        (printing_id, match["provider"]),
    )


def _store_issue(db, printing_id, provider, reason):
    db.execute(
        "INSERT INTO catalog_sync_issues(printing_id, provider, reason, observed_at) "
        "VALUES (?, ?, ?, ?) ON CONFLICT(printing_id, provider) DO UPDATE SET "
        "reason=excluded.reason, observed_at=excluded.observed_at",
        (printing_id, provider, reason, utc_now()),
    )


def sync_catalog(db, cache_dir, game=None, refresh=False, fetcher=None):
    use_bulk = fetcher is None
    fetcher = fetcher or JsonFetcher(cache_dir)
    started = utc_now()
    cursor = db.execute(
        "INSERT INTO catalog_sync_runs(started_at, requested_game) VALUES (?, ?)",
        (started, game),
    )
    run_id = cursor.lastrowid
    clauses = [
        "p.id IN (SELECT DISTINCT printing_id FROM inventory)",
    ]
    values = []
    if game:
        clauses.append("p.game = ?")
        values.append(game)
    printings = list(db.execute(
        "SELECT p.*, c.name AS card_name FROM printings p "
        "JOIN cards c ON c.id = p.card_id WHERE " + " AND ".join(clauses) +
        " ORDER BY p.game, p.set_code, p.collector_number",
        values,
    ))

    matched = 0
    unmatched = 0
    errors = 0
    deckodex_payload = None
    deckodex_fetched_at = None
    unavailable = {}
    magic = [printing for printing in printings if printing["game"] == "mtg"]
    bulk_matches = None
    bulk_fetched_at = None
    if use_bulk and len(magic) >= BULK_THRESHOLD:
        try:
            bulk_matches, bulk_fetched_at = load_bulk_scryfall(magic, fetcher, cache_dir, refresh)
        except CatalogError as error:
            unavailable["scryfall"] = str(error)
    for printing in printings:
        provider = "scryfall" if printing["game"] == "mtg" else "deckodex"
        try:
            if provider in unavailable:
                raise ProviderUnavailable(unavailable[provider])
            if provider == "scryfall":
                if bulk_matches is None:
                    match = fetch_scryfall(printing, fetcher, refresh=refresh)
                else:
                    key = scryfall_printing_key(printing)
                    if bulk_matches.get(key) is None:
                        if key in {("trk", "441", "en"), ("trk", "442", "en")}:
                            raise NotFound("Scryfall registra esta impresión TRK en klingon (tlh); Sorted indica inglés (en). Confirma el idioma físico.")
                        raise NotFound("Scryfall no contiene una coincidencia única para {} {}".format(
                            printing["set_code"], printing["collector_number"]))
                    match = match_scryfall(printing, bulk_matches[key], bulk_fetched_at)
            else:
                if deckodex_payload is None:
                    try:
                        deckodex_payload = fetch_deckodex_catalog(fetcher, refresh=refresh)
                        deckodex_fetched_at = getattr(fetcher, "fetched_at", None)
                    except CatalogError as error:
                        raise ProviderUnavailable(str(error))
                match = match_deckodex(printing, deckodex_payload)
                match["fetched_at"] = deckodex_fetched_at
            _store_match(db, printing["id"], match)
            matched += 1
        except NotFound as error:
            _store_issue(db, printing["id"], provider, str(error))
            unmatched += 1
        except ProviderUnavailable as error:
            unavailable[provider] = str(error)
            _store_issue(db, printing["id"], provider, str(error))
            errors += 1
        except CatalogError as error:
            _store_issue(db, printing["id"], provider, str(error))
            errors += 1

    db.execute(
        "UPDATE catalog_sync_runs SET completed_at = ?, matched = ?, unmatched = ?, "
        "errors = ? WHERE id = ?",
        (utc_now(), matched, unmatched, errors, run_id),
    )
    db.commit()
    return {
        "run_id": run_id,
        "requested_game": game,
        "total": len(printings),
        "matched": matched,
        "unmatched": unmatched,
        "errors": errors,
    }
