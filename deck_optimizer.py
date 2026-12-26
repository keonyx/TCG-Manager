"""Diagnóstico y propuestas incrementales para decks existentes."""

from collections import Counter
from datetime import date, datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlencode

import catalog
import deck_builder as builder
import deck_validation as rules
import organizer
import tcg


MAGIC_ROLES = ("Tierras", "Aceleración", "Robo", "Interacción", "Criaturas")
GUNDAM_TYPES = {"UNIT":"Unidades", "PILOT":"Pilotos", "COMMAND":"Comandos", "BASE":"Bases"}
THEMES = ("artifact", "enchantment", "equipment", "token", "sacrifice", "graveyard", "landfall",
          "counter", "treasure", "bird", "dragon", "wizard", "warrior", "vehicle", "instant", "sorcery",
          "noncreature", "life", "damage", "discard", "draw")


def identity(game, card, fallback, number=""):
    if game == "gun":
        return builder.base_number(card.get("cardNumber") or number) or tcg.folded(fallback)
    return tcg.folded(card.get("name") or fallback)


def card_text(card, game):
    if game == "mtg":
        return " ".join(str(value or "") for value in (card.get("name"), card.get("type_line"), rules.front(card).get("oracle_text"))).casefold()
    return " ".join(str(card.get(key) or "") for key in ("name", "type", "effect", "trait", "traits", "link", "keywords")).casefold()


def magic_roles(card):
    if not card:
        return set()
    if builder.is_land(card):
        return {"Tierras"}
    text = card_text(card, "mtg")
    found = set()
    if re.search(r"\badd (?:\{|(?:one|two|three|four|five|six|x|\d+) mana)|search your library.{0,120}\bland\b.{0,100}onto the battlefield|create.{0,45}\btreasure\b|spells? you cast cost|play an additional land", text):
        found.add("Aceleración")
    if re.search(r"\bdraw (?:a|an|one|two|three|four|x|\d+) cards?\b|\bdraw cards\b|\bimpulse draw\b", text):
        found.add("Robo")
    if re.search(r"(?:destroy|exile|counter|return|damage) (?:up to [^ ]+ )?target|destroy all|exile all|counter that spell|deals? [^.!]{0,60}damage to", text):
        found.add("Interacción")
    if "Creature" in (rules.front(card).get("type_line") or "").split("—")[0]:
        found.add("Criaturas")
    return found


def synergy_tags(card):
    text=card_text(card,"mtg")
    tags={term for term in THEMES if term in text}
    if re.search(r"\bgains? (?:\w+ ){0,5}life\b",text): tags.add("lifegain")
    if re.search(r"\bloses? (?:\w+ ){0,5}life\b|deals? .{0,40}damage to each opponent",text): tags.add("lifeloss")
    return tags


def core_pairs(entries):
    """Recognize explicit reciprocal lifegain/loss payoffs from Oracle text."""
    gain_from_loss, loss_from_gain = [], []
    for entry in main_entries(entries):
        text=(rules.front(entry["card"]).get("oracle_text") or "").casefold()
        if re.search(r"whenever (?:an|each|a) opponent loses life.{0,100}you gain.{0,30}life",text):
            gain_from_loss.append(entry)
        if re.search(r"whenever you gain life.{0,120}opponent loses.{0,30}life",text):
            loss_from_gain.append(entry)
    if not gain_from_loss or not loss_from_gain:
        return set(),[]
    combined=gain_from_loss+loss_from_gain
    return {entry["key"] for entry in combined}, [entry["name"] for entry in combined]


def value_cost(card, game):
    try:
        return max(0.0, float(card.get("cmc" if game == "mtg" else "lv") or 0))
    except (TypeError, ValueError):
        return 0.0


def main_entries(entries):
    return [entry for entry in entries if entry["quantity"] > 0 and rules.section(entry) == "main"]


def link_match(unit, pilot):
    name = (pilot.get("name") or "").casefold()
    link = (unit.get("link") or "").casefold()
    traits = pilot.get("trait") or pilot.get("traits") or []
    if isinstance(traits, str):
        traits = [part.strip() for part in re.split(r"[,/;()]", traits) if part.strip()]
    return bool(name and name in link) or any(str(trait).casefold() in link for trait in traits if trait)


def profile(game, entries):
    main = main_entries(entries)
    counts, roles, curve, colors, mana_sources = Counter(), Counter(), Counter(), Counter(), Counter()
    verified_cost, cost_sum = 0, 0.0
    for entry in entries:
        qty, card = entry["quantity"], entry["card"]
        if qty <= 0:
            continue
        counts[rules.section(entry)] += qty
        if not card or rules.section(entry) != "main":
            continue
        if game == "mtg":
            for role in magic_roles(card):
                roles[role] += qty
            if builder.is_land(card):
                for color in card.get("produced_mana") or []:
                    mana_sources[color] += qty
                continue
            for color in card.get("color_identity") or []:
                colors[color] += qty
        else:
            kind = card.get("type")
            if kind in GUNDAM_TYPES:
                roles[GUNDAM_TYPES[kind]] += qty
            if card.get("color"):
                colors[card["color"]] += qty
        cost = value_cost(card, game)
        curve[str(min(7, int(cost)))] += qty
        verified_cost += qty
        cost_sum += cost * qty
    linked = 0
    if game == "gun":
        pilots = [entry["card"] for entry in main if entry["card"].get("type") == "PILOT"]
        linked = sum(entry["quantity"] for entry in main if entry["card"].get("type") == "UNIT" and any(link_match(entry["card"], pilot) for pilot in pilots))
    return {"total":sum(counts.values()),"main":counts["main"],"commander":counts["commander"],
            "resource":counts["resource"],"side":counts["side"],"roles":dict(roles),"curve":dict(curve),
            "colors":dict(colors),"mana_sources":dict(mana_sources),"linked_units":linked,
            "average":round(cost_sum/verified_cost, 2) if verified_cost else None,
            "unverified":sum(entry["quantity"] for entry in entries if not entry["card"])}


def make_entry(game, row, card, fetched):
    return {"key":identity(game, card, row["card_name"], row.get("collector_number")),
            "name":card.get("name") or row["card_name"], "number":builder.base_number(card.get("cardNumber") or row.get("collector_number")) if game == "gun" else "",
            "quantity":row["quantity"], "board":row["board"], "card":card, "fetched":fetched,
            "stock_key":row["stock_key"], "location":row["location"], "set_code":row["set_code"],
            "collector_number":row["collector_number"], "blocked":row.get("builder_blocked", False),"initial":True}


def validation(deck, entries):
    rows, metadata = [], {}
    for index, entry in enumerate(entries,1):
        if entry["quantity"] <= 0:
            continue
        rows.append({"printing_id":index,"card_name":entry["name"],"set_code":entry.get("set_code", ""),
                     "collector_number":entry.get("number", ""),"quantity":entry["quantity"],"board":entry["board"],
                     "catalog_status":"matched" if entry["card"] else "unsynced"})
        metadata[index] = (entry["card"] or None, entry.get("fetched"))
    return rules.validate_deck(deck, rows, metadata)


def deck_snapshot(db, deck_key):
    if not isinstance(deck_key,str):
        raise ValueError("Selecciona uno de tus decks.")
    lists = organizer.list_records(db)
    deck = lists.get(deck_key)
    if not deck or deck["kind"] != "Deck":
        raise ValueError("El deck ya no existe.")
    builder.settings({"game":deck["game"],"format":deck["format"]})
    pool = builder.Pool(db, deck["game"], deck_key)
    metadata = builder.metadata(db, deck["game"])
    entries = []
    for row in pool.rows.values():
        if row["location_key"] != deck_key:
            continue
        card, fetched = metadata.get(row["printing_id"], ({},None)) if row["catalog_status"] == "matched" else ({},None)
        entries.append(make_entry(deck["game"],row,card,fetched))
    if not entries:
        raise ValueError("El deck está vacío. Usa el modo de recomendación para construir uno desde cero.")
    fingerprint = deck_fingerprint(deck, entries)
    return deck, pool, entries, fingerprint


def deck_fingerprint(deck, entries):
    signature = sorted((entry["stock_key"],entry["board"],entry["quantity"],entry["key"]) for entry in entries)
    return hashlib.sha256(json.dumps([deck["key"],deck["format"],signature],ensure_ascii=False).encode("utf-8")).hexdigest()


def choose_strategy(game, initial, requested):
    if requested != "auto":
        return requested
    average = initial["average"]
    if game == "mtg":
        spells = max(1,initial["main"]-initial["roles"].get("Tierras",0))
        if average is not None and average <= 2.7 and initial["roles"].get("Criaturas",0) >= spells*.45:
            return "aggressive"
        if initial["roles"].get("Interacción",0) >= spells*.3:
            return "control"
    elif average is not None and average <= 3.2:
        return "aggressive"
    return "balanced"


def goals_for(deck, initial, strategy, leader_count):
    if deck["game"] == "mtg":
        commander = deck["format"] == "mtg_commander"
        main = 100-max(leader_count,1) if commander else max(60,initial["main"])
        land = ({"aggressive":36,"balanced":37,"control":38} if commander else {"aggressive":22,"balanced":24,"control":25})[strategy]
        role_goals = {"Tierras":land,"Aceleración":8 if commander else 3,"Robo":8 if commander else 4,"Interacción":10 if commander else 6}
        return {"main":main,"resource":0,"side":0 if commander else min(initial["side"],15),"roles":role_goals}
    compositions = {"aggressive":(31,10,6,3),"balanced":(28,10,8,4),"control":(25,10,10,5)}
    return {"main":50,"resource":10,"side":10 if deck["format"]=="gun_bo3" and initial["side"] else 0,
            "roles":dict(zip(GUNDAM_TYPES.values(),compositions[strategy]))}


def colors_and_themes(deck, entries, initial):
    game = deck["game"]
    notes = []
    leaders = [entry for entry in entries if rules.section(entry)=="commander" and entry["quantity"]>0]
    if game == "mtg" and deck["format"] == "mtg_commander":
        count = sum(entry["quantity"] for entry in leaders)
        known = count in (1,2) and all(isinstance(entry["card"].get("color_identity"),list) for entry in leaders)
        if known and count==1:
            known = rules.commander_eligible(leaders[0]["card"])
        if known and count==2:
            known = len(leaders)==2 and rules.commander_pair(leaders[0]["card"],leaders[1]["card"]) is True
        colors = set().union(*(entry["card"]["color_identity"] for entry in leaders)) if known else None
        if colors is None:
            notes.append("El comandante requiere revisión. Las mejoras que dependen de su identidad de color quedan pendientes.")
        theme_text = " ".join(card_text(entry["card"],game) for entry in leaders)
        related = [theme for theme in THEMES if theme in theme_text]
    elif game == "mtg":
        colors = set(initial["colors"])
        related = []
    else:
        colors = {color for color,_ in sorted(initial["colors"].items(),key=lambda item:(-item[1],item[0]))[:2]}
        related = []
        if len(initial["colors"]) > 2:
            notes.append("Se prioriza conservar los dos colores con más copias principales: " + ", ".join(sorted(colors)) + ".")
    if game == "mtg" and not related:
        terms = Counter()
        for entry in main_entries(entries):
            text = card_text(entry["card"],game)
            for theme in THEMES:
                if theme in text: terms[theme] += entry["quantity"]
        related = [term for term,qty in terms.most_common(3) if qty>=max(4,initial["main"]*.12)]
    return colors, related, notes


def candidate_link(game, card, name, number):
    if game == "gun" and card.get("url"):
        return card["url"]
    return builder.search_link(game,name,number,card)


def released(card, game):
    if game == "gun":
        return card.get("isSpoiler") is not True
    if card.get("layout") in builder.NON_DECK_LAYOUTS or "paper" not in card.get("games", ["paper"]):
        return False
    return not card.get("released_at") or card["released_at"] <= date.today().isoformat()


def fetch_online(game, fmt, colors, cache_dir):
    """Search public catalogs; reuse their cache and degrade visibly on connection errors."""
    fetcher = catalog.JsonFetcher(cache_dir, timeout=12)
    cards, notes = [], []
    provider = "Scryfall" if game == "mtg" else "Deckodex"
    if game == "mtg" and colors is None:
        return [], None, ["La búsqueda en línea requiere una identidad de color confirmada."], "unavailable"
    try:
        if game == "gun":
            payload = catalog.fetch_deckodex_catalog(fetcher)
            cards = payload.get("cards", [])
        else:
            color_filter = "id<=" + "".join(color.lower() for color in builder.MAGIC_COLORS if color in colors) if colors else "id:c"
            base = f"format:{fmt.removeprefix('mtg_')} game:paper {color_filter}"
            queries = ["t:land", '(o:"draw a card" or o:"draw two cards")',
                       '(o:"destroy target" or o:"exile target" or o:"counter target")',
                       '(o:"search your library" or o:"add {" or o:treasure)', "-t:land mv<=5"]
            for clause in queries:
                params = {"q":base+" "+clause,"order":"edhrec" if fmt=="mtg_commander" else "cmc","unique":"cards"}
                encoded = urlencode(params)
                cache_key = "optimizer/scryfall/" + hashlib.sha256(encoded.encode()).hexdigest() + ".json"
                try:
                    response = fetcher.get(catalog.SCRYFALL_BASE+"/cards/search?"+encoded,cache_key)
                except catalog.NotFound:
                    continue
                cards.extend(response.get("data",[]))
        if not cards:
            raise catalog.CatalogError("No se recuperaron candidatos.")
        # Deckodex publishes spoilers alongside released cards. Exclude those entries.
        return cards,fetcher.fetched_at,[f"Consulta de candidatos de {provider} (caché del proveedor cuando está vigente)."],"catalog"
    except (catalog.CatalogError,OSError,ValueError) as error:
        notes.append(f"{provider} no respondió con un catálogo utilizable: {str(error)[:180]}.")
    path = Path(cache_dir)/("scryfall/default_cards.jsonl.gz" if game=="mtg" else "deckodex/gundam.json")
    if path.is_file():
        fetched = datetime.fromtimestamp(path.stat().st_mtime,timezone.utc).isoformat(timespec="seconds")
        try:
            if game == "gun":
                cards = json.loads(path.read_text(encoding="utf-8")).get("cards",[])
            else:
                unique = {}
                with gzip.open(path,"rt",encoding="utf-8") as handle:
                    for line in handle:
                        card=json.loads(line)
                        if (released(card,game) and (card.get("legalities") or {}).get(fmt.removeprefix("mtg_")) in {"legal","restricted"}
                                and isinstance(card.get("color_identity"),list) and set(card["color_identity"])<=colors):
                            unique.setdefault(card.get("name"),card)
                # Bound the fallback candidate set while retaining lands and the major support roles.
                cards=[]
                for role in (*MAGIC_ROLES,"Otros"):
                    matching=[card for card in unique.values() if role in magic_roles(card) or (role=="Otros" and not magic_roles(card))]
                    matching.sort(key=lambda card:(card.get("edhrec_rank") or 10**9,value_cost(card,game)))
                    cards.extend(matching[:200])
            notes.append(f"Se utilizó el catálogo local de {provider} del {fetched[:10]}; comprueba nuevas publicaciones al sincronizar.")
            return cards,fetched,notes,"cached"
        except (OSError,ValueError):
            pass
    notes.append("La evaluación continúa únicamente con las cartas verificadas de la colección.")
    return [],None,notes,"unavailable"


class Optimizer:
    def __init__(self, deck, pool, entries, strategy, theme, limit, online_cards, online_date):
        self.deck = deck
        self.game, self.fmt = deck["game"], deck["format"]
        self.entries = [dict(entry) for entry in entries]
        self.initial = profile(self.game, entries)
        self.strategy = choose_strategy(self.game,self.initial,strategy)
        self.theme, self.limit = theme, limit
        self.colors, self.related, self.notes = colors_and_themes(deck,entries,self.initial)
        self.goals = goals_for(deck,self.initial,self.strategy,self.initial["commander"])
        self.changes, self.removed = [], set()
        self.leaders=[entry["card"] for entry in entries if rules.section(entry)=="commander" and entry["card"]]
        self.leader_tags=set().union(*(synergy_tags(card) for card in self.leaders)) if self.leaders else set()
        self.protected,self.core_names=core_pairs(entries) if self.game=="mtg" else (set(),[])
        if self.core_names:
            self.notes.append("Se protegieron de sustituciones estratégicas las sinergias recíprocas de ganar y perder vida: " + ", ".join(self.core_names) + ".")
        self.candidates = {}
        for group in pool.groups.values():
            if not group["card"]:
                continue
            free = [row for row in group["rows"] if row["status"]!="deck" and not row["builder_blocked"] and row["catalog_status"]=="matched"]
            free.sort(key=lambda row:(row["status"]!="available",tcg.folded(row["finish"])!="normal",row["stock_key"]))
            self.candidates[group["key"]] = {"key":group["key"],"name":group["name"],"number":group["number"],
                "card":group["card"],"fetched":group["date"],"free":[dict(row) for row in free],"online":False,
                "occupied":sum(row["quantity"] for row in group["rows"] if row["status"]=="deck" and row["location_key"]!=deck["key"])}
        for card in online_cards:
            if (not isinstance(card,dict) or not card.get("name") or not released(card,self.game)
                    or (self.game=="gun" and not card.get("cardNumber"))):
                continue
            key=identity(self.game,card,card["name"])
            if not key:
                continue
            item=self.candidates.setdefault(key,{"key":key,"name":card["name"],"number":key if self.game=="gun" else "",
                "card":card,"fetched":online_date,"free":[],"online":True,"occupied":0})
            item.update(card=card,fetched=online_date,online=True)
        self.exclusive = [*rules.GUNDAM_EXCLUSIVE[:-1], set(rules.GUNDAM_EXCLUSIVE[-1])]
        if self.game == "gun":
            self.exclusive[-1].update(entry["key"] for entry in [*self.entries,*self.candidates.values()] if builder.is_vanilla(entry["card"]))
        self.base_scores = {}

    def current(self):
        return profile(self.game,self.entries)

    def copies(self):
        return count_copies(self.entries,self.game)

    def candidate_capacity(self, candidate, section, counts):
        card,key = candidate["card"],candidate["key"]
        if key in self.removed:
            return 0
        free=sum(row["quantity"] for row in candidate["free"])
        supply=free if free else (500 if candidate["online"] else 0)
        if self.game == "mtg":
            if section not in {"main","side"} or self.colors is None:
                return 0
            legal=(card.get("legalities") or {}).get(self.fmt.removeprefix("mtg_"))
            if legal not in {"legal","restricted"} or not isinstance(card.get("color_identity"),list) or not set(card["color_identity"])<=self.colors:
                return 0
            maximum=rules.copy_limit(card,1 if self.fmt=="mtg_commander" or legal=="restricted" else 4)
        else:
            if section=="resource":
                return supply if card.get("type")=="RESOURCE" else 0
            if section not in {"main","side"} or card.get("type") not in GUNDAM_TYPES or card.get("color") not in self.colors:
                return 0
            maximum=0 if key in rules.GUNDAM_BANNED else rules.GUNDAM_LIMITS.get(key,4)
            if any(key in group and any(counts[other]>0 for other in group-{key}) for group in self.exclusive):
                return 0
        return max(0,min(supply,maximum-counts[key]))

    def score(self, entry, current):
        card,key=entry["card"],entry["key"]
        if not card:
            return 0.0
        if key not in self.base_scores:
            self.base_scores[key]=builder.strategy_score(card,self.strategy,self.theme,self.game,self.related)
        score=self.base_scores[key]
        if self.game == "mtg":
            roles=magic_roles(card)
            spell_type=rules.front(card).get("type_line") or ""
            tags=synergy_tags(card)
            score+=min(5.0,1.8*len(tags & self.leader_tags))
            if "noncreature" in self.leader_tags and not builder.is_land(card) and "Creature" not in spell_type:
                leader_text=" ".join(card_text(leader,"mtg") for leader in self.leaders)
                minimum=re.search(r"noncreature spell with mana value (\d+) or greater",leader_text)
                if not minimum or value_cost(card,"mtg")>=int(minimum.group(1)):
                    score+=3.0
            for role in roles:
                goal=self.goals["roles"].get(role)
                if goal is None: continue
                deficit=goal-current["roles"].get(role,0)
                if role=="Tierras":
                    score += 8.5 if deficit>0 else -6.0 if deficit<0 else 0
                    text=card_text(card,"mtg")
                    usable=set(card.get("produced_mana") or []) & (self.colors or set())
                    restricted=re.search(r"spend this mana only to cast (?:a |an )?(\w+)(?: creature)? spells?",text)
                    theme_terms={*self.related,*self.theme.casefold().split(),"creature"}
                    if restricted and restricted.group(1) not in theme_terms:
                        usable=set()
                        score-=6
                    if re.search(r"sacrifice a creature: add one mana of any color",text) and not ({"sacrifice","token"}&theme_terms):
                        usable=set()
                        score-=4
                    for color in usable:
                        score += 2/(1+current["mana_sources"].get(color,0)*.15)
                    if len(usable)>1: score += 2.2*len(usable)
                    if "commander's color identity" in text: score+=5
                    if "search your library for a basic land" in text: score+=3
                    if "enters tapped" in text: score-=.8
                    if self.colors and not usable and "search your library" not in text and "commander's color identity" not in text:
                        score-=3
                    if re.search(r"\{[1-9]\}, \{t\}: add",text): score-=1.5
                elif deficit>0:
                    score += min(4.0,1.0+deficit*.45)
            if not roles:
                score -= .5
        else:
            kind=GUNDAM_TYPES.get(card.get("type"),"")
            if kind:
                deficit=self.goals["roles"][kind]-current["roles"].get(kind,0)
                score += min(5.0,deficit*.65) if deficit>0 else max(-4.0,deficit*.5)
            if card.get("type")=="UNIT" and any(e["card"].get("type")=="PILOT" and link_match(card,e["card"]) for e in main_entries(self.entries)):
                score+=2.5
            if card.get("type")=="PILOT" and any(e["card"].get("type")=="UNIT" and link_match(e["card"],card) for e in main_entries(self.entries)):
                score+=3
        return score

    def best_candidate(self, section, current, excluded=()):
        counts=self.copies()
        options=[]
        for candidate in self.candidates.values():
            if candidate["key"] in excluded:
                continue
            capacity=self.candidate_capacity(candidate,section,counts)
            if not capacity:
                continue
            free=sum(row["quantity"] for row in candidate["free"])
            score=self.score(candidate,current)+(1.0 if free else 0.0)
            if self.game=="mtg" and self.fmt=="mtg_commander":
                rank=candidate["card"].get("edhrec_rank")
                if isinstance(rank,int) and rank>0:
                    score+=max(0,1-rank/12000)
            options.append((score,free>0,candidate["name"],candidate,capacity))
        if not options:
            return None,0,0.0
        score,_,_,candidate,capacity=max(options,key=lambda item:item[:3])
        return candidate,capacity,score

    def violations(self):
        counts=self.copies()
        current=self.current()
        violations=[]
        keep={}
        if self.game=="gun":
            for group in self.exclusive:
                used=group & {key for key,qty in counts.items() if qty>0}
                if len(used)>1:
                    retained=max(used,key=lambda key:(counts[key],key))
                    keep.update({key:retained for key in used if key!=retained})
        for entry in self.entries:
            if not entry["initial"] or entry["quantity"]<=0 or entry["blocked"] or rules.section(entry)=="commander":
                continue
            section,card,key,qty=rules.section(entry),entry["card"],entry["key"],entry["quantity"]
            issue=None
            if section=="other" or (section=="side" and self.goals["side"]==0) or (section=="resource" and self.game=="mtg"):
                issue=(100,qty,"Sección incompatible con el formato seleccionado.")
            elif card and self.game=="mtg":
                legal=(card.get("legalities") or {}).get(self.fmt.removeprefix("mtg_"))
                if legal in {"banned","not_legal"}:
                    issue=(110,qty,"Carta prohibida o no legal en el formato.")
                elif self.fmt=="mtg_commander" and self.colors is not None and isinstance(card.get("color_identity"),list) and not set(card["color_identity"])<=self.colors:
                    issue=(105,qty,"Identidad de color fuera del comandante.")
                else:
                    maximum=rules.copy_limit(card,1 if self.fmt=="mtg_commander" or legal=="restricted" else 4)
                    if counts[key]>maximum:
                        issue=(95,min(qty,int(counts[key]-maximum)),f"Exceso de copias: el formato permite {int(maximum)}.")
            elif card and self.game=="gun":
                if section=="resource" and card.get("type")!="RESOURCE":
                    issue=(110,qty,"El deck de recursos solo admite Resource.")
                elif section in {"main","side"}:
                    if card.get("type") not in GUNDAM_TYPES:
                        issue=(110,qty,"Tipo de carta incompatible con el deck principal.")
                    elif key in rules.GUNDAM_BANNED:
                        issue=(110,qty,"Carta incluida en la lista de prohibiciones de Gundam.")
                    elif card.get("color") and card["color"] not in self.colors:
                        issue=(105,qty,"Tercer color: se conserva la combinación que requiere menos cambios.")
                    elif counts[key]>rules.GUNDAM_LIMITS.get(key,4):
                        maximum=rules.GUNDAM_LIMITS.get(key,4)
                        issue=(95,min(qty,counts[key]-maximum),f"Exceso de copias: máximo {maximum} por número base.")
                    elif key in keep:
                        issue=(90,qty,f"Combinación restringida con {keep[key]}; se conserva la variante con más copias.")
            if issue:
                priority,amount,reason=issue
                violations.append((priority,-self.score(entry,current),entry,amount,reason))
        return sorted(violations,key=lambda item:(-item[0],-item[1],item[2]["name"]))

    def section_board(self, section):
        return {"main":builder.main_board(self.game),"resource":"Resource Deck","side":"Sideboard"}[section]

    def record_change(self, out, removed_qty, candidate, incoming_qty, section, reason, category):
        remove=None
        if out:
            out["quantity"]-=removed_qty
            self.removed.add(out["key"])
            remove={"stock_key":out["stock_key"],"quantity":removed_qty,"name":out["name"],"number":out["number"],
                    "board":out["board"],"set_code":out.get("set_code",""),"collector_number":out.get("collector_number","")}
        addition=None
        if candidate:
            allocations=[]
            remaining=incoming_qty
            for stock in candidate["free"]:
                qty=min(remaining,stock["quantity"])
                if qty:
                    allocations.append({"stock_key":stock["stock_key"],"quantity":qty})
                    stock["quantity"]-=qty
                    remaining-=qty
            occupied=min(remaining,candidate["occupied"])
            candidate["occupied"]-=occupied
            board=self.section_board(section)
            addition={"name":candidate["name"],"number":candidate["number"],"quantity":incoming_qty,"board":board,
                      "allocations":allocations,"missing":remaining,"occupied":occupied,"missing_physical":remaining-occupied,
                      "link":candidate_link(self.game,candidate["card"],candidate["name"],candidate["number"]),
                      "type":candidate["card"].get("type_line") or candidate["card"].get("type") or ""}
            self.entries.append({"key":candidate["key"],"name":candidate["name"],"number":candidate["number"],
                                 "quantity":incoming_qty,"board":board,"card":candidate["card"],"fetched":candidate["fetched"],
                                 "initial":False,"stock_key":"","blocked":False})
        self.changes.append({"id":len(self.changes)+1,"category":category,"reason":reason,"remove":remove,"add":addition,
                             "applicable":not addition or addition["missing"]==0})

    def explain_add(self, candidate, current, section):
        if section=="resource":
            return "Completa el deck separado de diez recursos."
        if self.game=="mtg":
            roles=magic_roles(candidate["card"])
            unmet=[role for role in self.goals["roles"] if role in roles and current["roles"].get(role,0)<self.goals["roles"][role]]
        else:
            role=GUNDAM_TYPES.get(candidate["card"].get("type"))
            unmet=[role] if role and current["roles"].get(role,0)<self.goals["roles"][role] else []
        if unmet:
            return "Refuerza " + ", ".join(f"{role.lower()} ({current['roles'].get(role,0)}/{self.goals['roles'][role]})" for role in unmet) + "."
        return "Encaja con los colores, la curva y la estrategia propuesta."

    def remove_or_replace(self, violation):
        _,_,out,qty,reason=violation
        section=rules.section(out)
        current=self.current()
        excess=max(0,current.get(section,qty)-self.goals.get(section,0))
        if section not in ("main","resource","side") or self.goals.get(section,0)==0 or excess:
            amount=min(qty,excess) if excess else qty
            self.record_change(out,amount,None,0,section,reason,"Reglas")
            return
        # Remove one copy from the simulation before selecting a legal replacement.
        out["quantity"]-=1
        candidate,_,_=self.best_candidate(section,self.current(),{out["key"]})
        revised=self.current()
        out["quantity"]+=1
        if candidate:
            reason += " " + self.explain_add(candidate,revised,section)
        else:
            reason += " Falta una sustitución disponible con los criterios seleccionados."
        self.record_change(out,1,candidate,1 if candidate else 0,section,reason,"Reglas")

    def trim_excess(self):
        current=self.current()
        for section in ("main","resource","side"):
            excess=current[section]-self.goals[section]
            if excess<=0:
                continue
            candidates=[entry for entry in self.entries if entry["initial"] and entry["quantity"]>0 and not entry["blocked"] and rules.section(entry)==section]
            if not candidates:
                continue
            out=min(candidates,key=lambda entry:(self.score(entry,current),entry["name"]))
            self.record_change(out,min(excess,out["quantity"]),None,0,section,f"La sección tiene {current[section]} cartas y su objetivo es {self.goals[section]}; se retira una opción de menor prioridad estratégica.","Estructura")
            return True
        return False

    def fill_deficits(self):
        current=self.current()
        for section in ("main","resource","side"):
            missing=self.goals[section]-current[section]
            if missing<=0:
                continue
            candidate,capacity,_=self.best_candidate(section,current)
            if not candidate:
                continue
            qty=min(missing,int(capacity)) if section=="resource" else 1
            reason=f"Faltan {missing} cartas en esta sección. "+self.explain_add(candidate,current,section)
            self.record_change(None,0,candidate,qty,section,reason,"Estructura")
            return True
        return False

    def strategic_swap(self):
        current=self.current()
        candidates=sorted((entry for entry in main_entries(self.entries) if entry["initial"] and entry["card"] and not entry["blocked"] and entry["key"] not in self.protected),
                          key=lambda entry:(self.score(entry,current),entry["name"]))[:7]
        options=[]
        for out in candidates:
            out["quantity"]-=1
            reduced=self.current()
            candidate,_,score=self.best_candidate("main",reduced,{out["key"]})
            out["quantity"]+=1
            if not candidate:
                continue
            delta=score-self.score(out,reduced)
            if self.game=="mtg" and builder.is_land(out["card"]) and not builder.is_land(candidate["card"]) and current["roles"].get("Tierras",0)<=self.goals["roles"]["Tierras"]:
                continue
            if self.game=="mtg" and builder.is_land(out["card"]) and not builder.is_land(candidate["card"]):
                mana=set(out["card"].get("produced_mana") or []) & (self.colors or set())
                text=card_text(out["card"],"mtg")
                if len(mana)>1 or "commander's color identity" in text or (len(self.colors or set())>=3 and "search your library for a basic land" in text):
                    continue
            if self.game=="mtg":
                scarce={role for role in magic_roles(out["card"]) if role in self.goals["roles"] and current["roles"].get(role,0)<=self.goals["roles"][role]}
                if scarce-magic_roles(candidate["card"]):
                    continue
            else:
                kind=GUNDAM_TYPES.get(out["card"].get("type"))
                if kind and current["roles"].get(kind,0)<=self.goals["roles"][kind] and GUNDAM_TYPES.get(candidate["card"].get("type"))!=kind:
                    continue
                if reduced["linked_units"]<current["linked_units"]:
                    out["quantity"]-=1
                    self.entries.append({"quantity":1,"board":"Mainboard","card":candidate["card"]})
                    linked_after=self.current()["linked_units"]
                    self.entries.pop();out["quantity"]+=1
                    if linked_after<current["linked_units"]: continue
            if delta>=3:
                options.append((delta,out,candidate,reduced))
        if not options:
            return False
        _,out,candidate,reduced=max(options,key=lambda item:item[0])
        reason=self.explain_add(candidate,reduced,"main") + " La sustitución gana prioridad en la puntuación de estrategia y composición."
        self.record_change(out,1,candidate,1,"main",reason,"Estrategia")
        return True

    def run(self):
        while len(self.changes)<self.limit:
            violations=self.violations()
            if not violations: break
            self.remove_or_replace(violations[0])
        while len(self.changes)<self.limit and self.trim_excess():
            pass
        while len(self.changes)<self.limit and self.fill_deficits():
            pass
        if not self.violations():
            for _ in range(min(5,self.limit-len(self.changes))):
                if not self.strategic_swap(): break
        after=self.current()
        for section,label in (("main","deck principal"),("resource","recursos"),("side","sideboard")):
            deficit=self.goals[section]-after[section]
            if deficit>0:
                self.notes.append(f"Quedan {deficit} cartas por completar en {label} con los criterios seleccionados.")
        if self.violations(): self.notes.append("Todavía quedan infracciones por revisar; aumenta el número de propuestas o resuelve las asignaciones pendientes.")
        if self.initial["unverified"]:
            self.notes.append(f"Hay {self.initial['unverified']} copias sin ficha verificada. Se conservan cuando su identidad o función es incierta.")
        return self.changes,after,self.notes


def count_copies(entries,game):
    counts=Counter()
    for entry in entries:
        if entry["quantity"]>0 and (game=="mtg" or rules.section(entry) in {"main","side"}):
            counts[entry["key"]]+=entry["quantity"]
    return counts


def improve(db, data, cache_dir):
    deck,pool,entries,fingerprint=deck_snapshot(db,data.get("deck_key"))
    mode=data.get("mode","local")
    strategy=data.get("strategy","auto")
    limit=data.get("limit",30)
    theme=builder.clean(data.get("theme",""),"Temática",100)
    if mode not in ("local","online") or strategy not in ("auto","balanced","aggressive","control") or type(limit) is not int or not 1<=limit<=50:
        raise ValueError("Selecciona el origen, estrategia y número de mejoras válidos.")
    initial=profile(deck["game"],entries)
    before=validation(deck,entries)
    online_cards,online_date,source_notes,source_status=[],None,[],"local"
    if mode=="online":
        colors,_,_=colors_and_themes(deck,entries,initial)
        online_cards,online_date,source_notes,source_status=fetch_online(deck["game"],deck["format"],colors,cache_dir)
    optimizer=Optimizer(deck,pool,entries,strategy,theme,limit,online_cards,online_date)
    changes,after,notes=optimizer.run()
    projected=validation(deck,optimizer.entries)
    # Retain the exact proposed quantities and sections for copying a new decklist.
    lines={}
    for entry in optimizer.entries:
        if entry["quantity"]<=0:
            continue
        key=(entry["key"],entry["board"])
        line=lines.setdefault(key,{"name":entry["name"],"number":entry["number"],"board":entry["board"],"quantity":0})
        line["quantity"]+=entry["quantity"]
    return {"deck_key":deck["key"],"name":deck["name"],"game":deck["game"],"format":deck["format"],"fingerprint":fingerprint,
            "mode":mode,"source_status":source_status,"source_date":online_date,"strategy":optimizer.strategy,"theme":theme,
            "colors":sorted(optimizer.colors or []),"related":optimizer.related,"goal":optimizer.goals,
            "before":initial,"after":after,"validation_before":before,"validation_after":projected,
            "changes":changes,"lines":list(lines.values()),"notes":source_notes+notes,
            "external_copies":sum(change["add"]["missing"] for change in changes if change["add"]),
            "missing_physical":sum(change["add"]["missing_physical"] for change in changes if change["add"])}


def strict_errors(report):
    structural_prefixes=("Commander requiere 100 cartas", "El deck principal requiere", "Deck principal:", "Recursos:",
                         "El sideboard admite", "El sideboard solo se admite")
    result=set()
    for error in report["errors"]:
        if error.startswith(structural_prefixes):
            continue
        result.add(re.sub(r": \d+ copias; máximo",": copias; máximo",error))
    return result


def apply_improvements(db, data):
    deck,pool,entries,fingerprint=deck_snapshot(db,data.get("deck_key"))
    if data.get("fingerprint")!=fingerprint:
        raise ValueError("La composición del deck cambió. Vuelve a analizarlo antes de aplicar mejoras.")
    changes=data.get("changes")
    if not isinstance(changes,list) or not changes or len(changes)>50 or any(not isinstance(change,dict) for change in changes):
        raise ValueError("Selecciona las propuestas que quieres aplicar.")
    outgoing, incoming, used = Counter(), Counter(), Counter()
    valid_boards=set(deck["boards"])
    for change in changes:
        remove,add=change.get("remove"),change.get("add")
        if remove is not None:
            if not isinstance(remove,dict) or not isinstance(remove.get("stock_key"),str) or type(remove.get("quantity")) is not int or remove["quantity"]<=0:
                raise ValueError("Una salida de cartas no es válida.")
            key=remove["stock_key"]
            row=pool.rows.get(key)
            if not row or row["location_key"]!=deck["key"] or row.get("builder_blocked",False) or rules.section(row)=="commander":
                raise ValueError("La carta que se retira ya no está disponible para editar este deck.")
            outgoing[key]+=remove["quantity"]
            if outgoing[key]>row["quantity"]:
                raise ValueError("La selección retira más copias de las que tiene el deck.")
        if add is not None:
            if (not isinstance(add,dict) or not isinstance(add.get("board"),str) or add["board"] not in valid_boards
                    or add.get("board")=="Commander" or type(add.get("quantity")) is not int or add["quantity"]<=0
                    or not isinstance(add.get("allocations"),list) or add.get("missing")!=0):
                raise ValueError("Solo pueden aplicarse incorporaciones con todas las copias disponibles.")
            total=0
            for item in add["allocations"]:
                if not isinstance(item,dict) or not isinstance(item.get("stock_key"),str) or type(item.get("quantity")) is not int or item["quantity"]<=0:
                    raise ValueError("La asignación propuesta no es válida.")
                key=item["stock_key"]; qty=item["quantity"]
                row=pool.rows.get(key)
                if not row or row["status"]=="deck" or row.get("builder_blocked",False) or row["catalog_status"]!="matched":
                    raise ValueError("Una carta sugerida ya no está libre o verificada. Repite el análisis.")
                used[key]+=qty
                if used[key]>row["quantity"]:
                    raise ValueError("Ya no hay suficientes copias libres para esta selección.")
                incoming[(key,add["board"])]+=qty;total+=qty
            if total!=add["quantity"]:
                raise ValueError("La cantidad de copias asignadas no coincide con la propuesta.")
        if remove is None and add is None:
            raise ValueError("La propuesta no contiene cambios.")
    target_folder=data.get("return_to")
    if outgoing:
        folders=organizer.list_records(db)
        folder=folders.get(target_folder) if isinstance(target_folder,str) else None
        if not folder or folder["kind"]!="Folder" or folder["game"]!=deck["game"]:
            raise ValueError("Elige una carpeta del mismo juego para las cartas que saldrán del deck.")
    before=validation(deck,entries)
    for key,qty in outgoing.items():
        organizer.move_cards(db,{"stock_key":key,"target":target_folder,"quantity":qty})
    for (key,board),qty in incoming.items():
        organizer.move_cards(db,{"stock_key":key,"target":deck["key"],"quantity":qty,"board":board})
    updated,_,after_entries,_=deck_snapshot(db,deck["key"])
    after=validation(updated,after_entries)
    if strict_errors(after)-strict_errors(before):
        raise ValueError("La selección introduce una infracción nueva. Analiza nuevamente o selecciona las correcciones relacionadas juntas.")
    return {"removed":sum(outgoing.values()),"added":sum(incoming.values()),"validation":after,"deck_key":deck["key"]}
