"""Reproducible early-game and simplified combat simulations using local decks."""

from collections import Counter
from dataclasses import dataclass, field, replace
from functools import lru_cache
import random
import re

import deck_optimizer as optimizer
import deck_validation as rules
import simulator_effects as effects


MODEL = "0.7.0-alpha.2"
COLORS = frozenset("WUBRGC")
METRICS = ("resources", "spent", "played", "hand", "board", "power", "linked", "attack", "defense", "playable")


def integer(value, minimum=0):
    try:
        return max(minimum, int(value))
    except (ValueError, TypeError, OverflowError):
        return None


def mana_cost(text):
    """Generic and colored costs, including two-color hybrid. Other symbols need review."""
    if not isinstance(text, str) or not text:
        return None
    symbols = re.findall(r"\{([^{}]+)\}", text)
    if not symbols or "".join("{" + s + "}" for s in symbols) != text:
        return None
    generic, colored = 0, []
    for symbol in symbols:
        if symbol.isdecimal():
            generic += int(symbol)
        elif symbol in COLORS:
            colored.append(symbol)
        elif len(symbol) == 3 and symbol[1] == "/" and symbol[0] in COLORS and symbol[2] in COLORS:
            colored.append(symbol[0] + symbol[2])
        else:
            return None
    return generic, tuple(sorted(colored, key=lambda s: (len(s), s)))


@lru_cache(maxsize=32768)
def payment(sources, cost):
    if cost is None:
        return None
    generic, colored = cost
    if generic + len(colored) > len(sources):
        return None

    def assign(index, remaining):
        if index == len(colored):
            return remaining[:generic]
        for source in remaining:
            if any(color in sources[source] for color in colored[index]):
                result = assign(index + 1, tuple(i for i in remaining if i != source))
                if result is not None:
                    return (source,) + result
        return None

    return assign(0, tuple(range(len(sources))))


@dataclass(frozen=True)
class Card:
    name: str
    kind: str
    cost: object = None
    level: int = 0
    power: int = 0
    health: int = 0
    mana: str = ""
    tapped: bool = False
    haste: bool = False
    flying: bool = False
    reach: bool = False
    vigilance: bool = False
    blocker: bool = False
    link: str = ""
    traits: tuple = ()
    leader: bool = False
    unique: bool = False
    abilities: tuple = ()
    unmodeled: tuple = ()
    keywords: tuple = ()
    types: tuple = ()
    basic_land: bool = False
    aura: bool = False
    mana_count: int = 1
    token: bool = False
    consumable: bool = False
    colors: tuple = ()
    station_threshold: int = 0
    station_keywords: tuple = ()
    instant: bool = False
    uncounterable: bool = False
    free_with_commander: bool = False
    pilot_name: str = ""
    legendary_or_two: bool = False
    aura_target: str = ""
    mana_value: object = None


def compile_card(game, entry, commander_colors=()):
    card = entry["card"]
    name = entry["name"]
    leader = rules.section(entry) == "commander"
    if not card:
        return Card(name, "unknown", leader=leader)
    if game == "mtg":
        face = rules.front(card)
        type_line = (face.get("type_line") or "").split("—")[0]
        oracle = face.get("oracle_text") or ""
        produced = "".join(sorted(COLORS.intersection(card.get("produced_mana") or [])))
        cost = mana_cost(face.get("mana_cost", card.get("mana_cost")))
        mana, mana_count = "", 1
        if "Land" in type_line or "Artifact" in type_line or "Creature" in type_line:
            simple_mana = re.search(r"^\{T\}: Add (\{[WUBRGC]\})(?:\1)?\.?$", oracle, re.M | re.I)
            if simple_mana:
                mana = simple_mana[1][1]; mana_count = simple_mana[0].count(simple_mana[1])
            elif re.search(r"^\{T\}: Add one mana of any (?:color|type)\.?$", oracle, re.M | re.I):
                mana = produced
            elif re.search(r"^\{T\}: Add one mana of any color in your commander's color identity\.$", oracle, re.M | re.I):
                mana = "".join(sorted(set(commander_colors) & COLORS))
            elif "Land" in type_line:
                mana = produced
        power, health = integer(face.get("power")), integer(face.get("toughness"))
        kind = "land" if "Land" in type_line else "creature" if "Creature" in type_line and power is not None and health else "permanent" if "Artifact" in type_line or "Enchantment" in type_line else "spell"
        station=re.search(r"It's an artifact creature at (\d+)\+",oracle,re.I) if "Spacecraft" in (face.get("type_line") or "") else None
        station_threshold=int(station[1]) if station and health else 0
        abilities, unmodeled, keywords, station_keywords = effects.magic_abilities(oracle, name, kind, station_threshold)
        if face.get("type_line") != card.get("type_line") and card.get("card_faces"):
            unmodeled += ("Otras caras de la carta",)
        return Card(name, kind, cost, power=power or 0, health=health or 0, mana=mana,
                    tapped=kind == "land" and bool(re.search(r"enters(?: the battlefield)? tapped", oracle, re.I)),
                    haste="haste" in keywords, flying="flying" in keywords, reach="reach" in keywords,
                    vigilance="vigilance" in keywords, leader=leader, unique="Legendary" in type_line,
                    abilities=abilities, unmodeled=unmodeled, keywords=tuple(sorted(keywords)), types=tuple(type_line.casefold().split()),
                    basic_land="Basic" in type_line and kind == "land", mana_count=mana_count,
                    aura="Aura" in (face.get("type_line") or "").split("—")[-1] and "Enchantment" in type_line,
                    colors=tuple(face.get("colors") or card.get("colors") or []), station_threshold=station_threshold, station_keywords=station_keywords,
                    instant="Instant" in type_line or bool(re.search(r"^Flash(?:\s*\(|$)",oracle,re.M)),
                    uncounterable="This spell can't be countered." in oracle,
                    free_with_commander="If you control a commander, you may cast this spell without paying its mana cost." in oracle,
                    legendary_or_two="As an additional cost to cast this spell, sacrifice a legendary creature or pay {2}." in oracle,
                    aura_target="friendly_land" if any(a.action=="aura_rainbow" for a in abilities) else "creature" if any(a.action=="aura_pacify" for a in abilities) else "",
                    mana_value=integer(face.get("cmc",card.get("cmc"))))
    kind = str(card.get("type", "")).lower()
    cost, level = integer(card.get("cost")), integer(card.get("lv"))
    traits = card.get("trait") or card.get("traits") or []
    if isinstance(traits, str):
        traits = re.findall(r"\(([^)]+)\)", traits) or [traits]
    abilities, unmodeled, keywords = effects.gundam_abilities(card.get("effect"))
    pilot_name=re.search(r"【Pilot】\[([^\]]+)\]", card.get("effect") or "",re.I)
    return Card(name, kind, cost if level is not None else None, level or 0,
                integer(card.get("ap")) or 0, integer(card.get("hp")) or 0,
                blocker="blocker" in keywords, abilities=abilities, unmodeled=unmodeled, keywords=tuple(sorted(keywords)),
                link=(card.get("link") or "").casefold(), traits=tuple(str(t).casefold() for t in traits),
                colors=(str(card.get("color") or "").casefold(),),pilot_name=pilot_name[1] if pilot_name else "")


@dataclass(eq=False)
class Permanent:
    card: Card
    turn: int
    tapped: bool = False
    damage: int = 0
    pilot: Card = None
    linked: bool = False
    counters: int = 0
    turn_ap: int = 0
    battle_ap: int = 0
    lethal_touch: bool = False
    activated_turn: int = 0
    active_target_level: int = 0
    charges: int = 0
    turn_hp: int = 0
    from_trash: bool = False
    temporary_keywords: set = field(default_factory=set)
    earthbent: bool = False
    attached_to: object = None
    attachments: list = field(default_factory=list)

    @property
    def is_creature(self):
        return self.card.kind == "creature" or self.earthbent or bool(self.card.station_threshold and self.charges >= self.card.station_threshold)

    @property
    def power(self):
        return max(0, self.card.power + (self.pilot.power if self.pilot else 0) + self.counters + self.turn_ap + self.battle_ap)

    @property
    def health(self):
        return self.card.health + (self.pilot.health if self.pilot else 0) + self.counters + self.turn_hp

    def has(self, keyword):
        return (keyword in self.card.keywords or bool(self.pilot and keyword in self.pilot.keywords)
                or keyword=="pacified" and any(a.action=="aura_pacify" for p in self.attachments for a in p.card.abilities)
                or self.earthbent and keyword=="haste"
                or keyword in self.temporary_keywords or self.power>=5 and "ap5:"+keyword in self.card.keywords
                or any(self.charges>=threshold and word==keyword for threshold,word in self.card.station_keywords)
                or keyword in {"haste","flying","reach","vigilance"} and bool(getattr(self.card,keyword)))

    def magnitude(self, keyword):
        return sum(int(term.removeprefix("ap5:").removeprefix(keyword + " ")) for card in (self.card, self.pilot) if card
                   for term in card.keywords if term.startswith(keyword + " ") or self.power>=5 and term.startswith("ap5:"+keyword+" "))


@dataclass
class Deck:
    name: str
    game: str
    format: str
    cards: list
    leaders: list
    resource_count: int
    validation: dict
    profile: dict
    unidentified: int


def compile_deck(deck, entries, label, virtual_resources):
    library, leaders = [], []
    profile = optimizer.profile(deck["game"], entries)
    commander_colors = set().union(*(set(entry["card"].get("color_identity") or []) for entry in entries if rules.section(entry) == "commander"))
    for entry in entries:
        qty = entry["quantity"]
        section = rules.section(entry)
        if qty <= 0 or section not in ("main", "commander"):
            continue
        compiled = compile_card(deck["game"], entry, commander_colors)
        (leaders if section == "commander" else library).extend([compiled] * qty)
    minimum = 11 if deck["game"] == "gun" else 7
    if not minimum <= len(library) <= 300 or len(leaders) > 2:
        raise ValueError(f"{label}: se requieren entre {minimum} y 300 cartas principales y hasta dos comandantes para simular.")
    resources = sum(entry["quantity"] for entry in entries if rules.section(entry) == "resource" and entry["card"].get("type") == "RESOURCE")
    if deck["game"] == "gun" and resources < 10 and not virtual_resources:
        raise ValueError(f"{label}: registra diez recursos o habilita recursos virtuales para la simulación.")
    return Deck(label, deck["game"], deck["format"], library, leaders, min(10, resources),
                optimizer.validation(deck, entries), profile, sum(card.kind == "unknown" for card in library + leaders))


def links(unit, pilot):
    return (pilot.pilot_name or pilot.name).casefold() in unit.link or any(f"({trait})" in unit.link for trait in pilot.traits if trait != "-")


@dataclass
class Player:
    deck: Deck
    library: list
    hand: list
    command: list
    life: int
    first: bool
    mulligans: int
    opening: list
    kept: bool
    board: list = field(default_factory=list)
    shields: list = field(default_factory=list)
    base_health: int = 3
    base_card: Card = None
    resource: int = 0
    ex: bool = False
    first_play: int = 0
    total_played: int = 0
    land_misses: int = 0
    commander_played: bool = False
    exhausted: bool = False
    trace: list = field(default_factory=list)
    graveyard: list = field(default_factory=list)
    effect_counts: Counter = field(default_factory=Counter)
    combo_assembled: bool = False
    combo_triggered: bool = False
    life_lost: int = 0
    finish_turn: int = 0
    resource_spent: int = 0
    resource_paid: int = 0
    effect_draws: int = 0
    rng: random.Random = field(default_factory=lambda: random.Random(0))
    limited: bool = False
    stack: object = None
    floating: list = field(default_factory=list)
    casts_this_turn: int = 0
    stack_counts: Counter = field(default_factory=Counter)
    combo_counts: Counter = field(default_factory=Counter)
    exile: list = field(default_factory=list)
    active_turn: bool = False
    base_rested: bool = False


def keep_hand(cards, game):
    if game == "mtg":
        return 2 <= sum(card.kind == "land" for card in cards) <= 5 and any(card.kind != "land" and card.cost is not None and sum((card.cost[0], len(card.cost[1]))) <= 3 for card in cards)
    return any(card.kind == "unit" and card.level <= 3 and card.cost is not None and card.cost <= 3 for card in cards)


def prepare(deck, rng, first, mulligan):
    library = list(deck.cards)
    rng.shuffle(library)
    hand_size = 7 if deck.game == "mtg" else 5
    hand = library[:hand_size]; del library[:hand_size]
    initial_keep = keep_hand(hand, deck.game)
    redraws = 0
    if mulligan and not initial_keep:
        redraws = 1
        if deck.game == "mtg":
            library += hand; rng.shuffle(library)
            hand = library[:hand_size]; del library[:hand_size]
            # One London mulligan, put the least useful card on the bottom.
            land_count = sum(card.kind == "land" for card in hand)
            chosen = max(range(len(hand)), key=lambda i: (hand[i].kind == "land" and land_count > 3,
                         hand[i].kind != "land" and land_count <= 3, hand[i].cost is None,
                         hand[i].cost[0] + len(hand[i].cost[1]) if isinstance(hand[i].cost, tuple) else 0))
            library.append(hand.pop(chosen))
        else:
            library += hand
            hand = library[:hand_size]; del library[:hand_size]
            rng.shuffle(library)
    shields = []
    if deck.game == "gun":
        shields = library[:6]; del library[:6]
    return Player(deck, library, hand, list(deck.leaders), 40 if deck.format == "mtg_commander" else 20,
                  first, redraws, [c.name for c in hand], initial_keep, shields=shields, ex=deck.game == "gun" and not first, rng=rng)


def draw(player):
    if player.library:
        player.hand.append(player.library.pop(0))
    else:
        player.exhausted = True
    if player.deck.game == "gun" and not player.library:
        player.exhausted = True


def defeated(player):
    return player is not None and (player.life <= 0 or player.exhausted)


def note_effect(player, card, ability, events):
    label=f"{card.name} · {effects.describe(ability)}"
    player.effect_counts[label] += 1
    events.append("Efecto: " + label)


@dataclass(eq=False)
class StackItem:
    owner: Player
    rival: Player
    card: Card
    abilities: tuple
    source: Permanent = None
    spell: bool = False
    targets: tuple = ()
    cause: str = ""
    cause_token: bool = False
    cause_actions: tuple = ()


TARGET_ACTIONS = {"damage", "destroy", "exile", "bounce", "rest", "ap", "counter", "blink", "earthbend","aura_attach"}


def mana_slots(player, turn):
    slots = [(None, color) for color in player.floating]
    rainbow=any(a.action=="rainbow_lands" for p in player.board for a in p.card.abilities)
    for permanent in player.board:
        aura_rainbow=any(a.action=="aura_rainbow" for p in permanent.attachments for a in p.card.abilities)
        mana="".join(sorted(set("WUBRG"+permanent.card.mana))) if (rainbow and permanent.card.kind=="land") or aura_rainbow else permanent.card.mana
        if not permanent.tapped and mana and (not permanent.is_creature or permanent.turn < turn or permanent.has("haste")):
            slots.extend([(permanent,mana)] * permanent.card.mana_count)
    return sorted(slots, key=lambda entry: (entry[0] is not None, len(entry[1]), entry[1]))


def effective_magic_cost(player,card,extra=0):
    if card.cost is None: return None
    generic,colored=card.cost
    if card.free_with_commander and any(p.card.leader for p in player.board): generic,colored=0,()
    colors={"white":"W","blue":"U","black":"B","red":"R","green":"G"}
    reduction=sum(a.amount for p in player.board for a in p.card.abilities if a.action=="discount" and
                  (a.target in card.types or a.target=="noncreature" and card.kind!="creature" or colors.get(a.target) in card.colors))
    return max(0,generic+extra-reduction),colored


def magic_payment(player, card, turn):
    slots = mana_slots(player, turn)
    cost = effective_magic_cost(player,card)
    signature=tuple(color for _,color in slots)
    if card.legendary_or_two and cost:
        extra=payment(signature,effective_magic_cost(player,card,2))
        if extra is not None: return slots,extra
        if not any(p.is_creature and p.card.unique for p in player.board): return slots,None
    return slots,payment(signature,cost)


def spend_magic(player, slots, pay):
    used = Counter(id(slots[index][0]) for index in pay if slots[index][0] is not None)
    tapped = set()
    for index in pay:
        permanent, color = slots[index]
        if permanent is None:
            player.floating.remove(color)
        elif id(permanent) not in tapped:
            tapped.add(id(permanent)); permanent.tapped = True
            player.floating.extend([color] * (permanent.card.mana_count - used[id(permanent)]))
            if permanent.card.consumable:
                player.board.remove(permanent)


class MagicStack:
    """LIFO spells and non-mana abilities, with a deterministic priority policy."""
    def __init__(self, active, rival, turn, events, responses=True):
        self.active, self.rival, self.turn, self.events = active,rival,turn,events
        self.items = []
        self.pending = []
        self.responses = responses
        self.resolving = False
        self.current = None
        self.priority=active

    def counter_target(self, owner, ability):
        broad=ability.target=="activated ability, triggered ability, or noncreature spell"
        return next((item for item in reversed(self.items) if item.owner is not owner and (
                    not item.spell and broad or item.spell and not item.card.uncounterable and
                    (ability.target == "spell" or ability.target == "instant spell" and item.card.instant and item.card.kind == "spell" or
                     (ability.target == "noncreature spell" or broad) and item.card.kind != "creature" or ability.target == "creature spell" and item.card.kind == "creature"))),None)

    def push(self, owner, rival, card, abilities, source=None, spell=False):
        targets = []
        for ability in abilities:
            if ability.action == "counter_spell":
                targets.append(self.counter_target(owner,ability))
            elif ability.action in {"reanimate","recover","recover_top"}:
                targets.append(max(grave_choices(owner,ability),key=lambda c:(c.power,c.health),default=None))
            elif ability.action in TARGET_ACTIONS and ability.target not in {"source", "each opponent", "target opponent"}:
                candidates = candidates_for(owner,rival,ability)
                chosen = sorted(candidates,key=lambda p:(p.power,p.health-p.damage),reverse=True)[:max(ability.amount if ability.action=="bounce" else 1,1)]
                targets.append(tuple(chosen) if chosen else rival if ability.target=="any target" else ())
            else:
                targets.append(None)
        item = StackItem(owner,rival,card,tuple(abilities),source,spell,tuple(targets),self.current.card.name if self.current else "",
                         bool(self.current and any(a.action in {"token","token_lands","token_multicolored"} for a in self.current.abilities)),
                         tuple(a.action for a in self.current.abilities) if self.current else ())
        self.items.append(item)
        owner.stack_counts["spells" if spell else "activated" if any(a.event=="activated" for a in abilities) else "triggers"] += 1
        owner.stack_counts["max_depth"] = max(owner.stack_counts["max_depth"],len(self.items))
        self.events.append("Pila +: " + card.name)
        return item

    def trigger(self,owner,rival,card,ability,source):
        self.pending.append((owner,rival,card,ability,source,self.current))

    def place_triggers(self):
        # Active player's simultaneous triggers enter first, then the other player's.
        pending=sorted(self.pending,key=lambda entry:entry[0] is not self.active)
        self.pending.clear()
        for owner,rival,card,ability,source,cause in pending:
            self.current=cause
            if effect_available(owner,rival,ability,source): self.push(owner,rival,card,(ability,),source)
        self.current=None

    def cast(self, owner, rival, card, slots, pay):
        extra_cost=effective_magic_cost(owner,card,2) if card.legendary_or_two else None
        (owner.command if card in owner.command else owner.hand).remove(card)
        owner.casts_this_turn += 1
        owner.commander_played |= card.leader
        self.events.append("Lanza: " + card.name)
        abilities=tuple(a for a in card.abilities if a.event=="cast")
        if card.aura_target: abilities+=(effects.Ability("cast","aura_attach",target=card.aura_target),)
        self.push(owner,rival,card,abilities,spell=True)
        spend_magic(owner,slots,pay)
        if extra_cost and len(pay)<extra_cost[0]+len(extra_cost[1]):
            sacrifice=min((p for p in owner.board if p.is_creature and p.card.unique),key=lambda p:(p.card.leader,p.power))
            send_to_graveyard(owner,rival,sacrifice,self.turn,self.events)
        board_trigger(owner,rival,"cast",self.turn,self.events,spell=card)
        self.priority=owner

    def response(self, owner, rival):
        if not owner or not rival:
            return False
        for card in owner.hand:
            if not card.instant:
                continue
            if card.kind in {"creature","permanent"} and not card.aura and owner is not self.active and not (card.unique and any(p.card.name==card.name for p in owner.board)):
                slots,pay=magic_payment(owner,card,self.turn)
                if pay is not None:
                    self.cast(owner,rival,card,slots,pay); owner.stack_counts["responses"]+=1; owner.total_played+=1; return True
            if card.kind!="spell" or not card.abilities or card.unmodeled: continue
            abilities = [a for a in card.abilities if a.event == "cast"]
            counters = [a for a in abilities if a.action == "counter_spell"]
            # Leave non-interactive draw spells to the normal turn policy.
            if counters:
                if not all(self.counter_target(owner,a) for a in counters): continue
            elif not any(a.action in {"destroy","exile","bounce","damage","blink"} and effect_available(owner,rival,a) for a in abilities):
                continue
            if not all(a.action=="counter_spell" or effect_available(owner,rival,a) for a in abilities): continue
            slots,pay=magic_payment(owner,card,self.turn)
            if pay is None: continue
            self.cast(owner,rival,card,slots,pay)
            owner.stack_counts["responses"] += 1
            owner.total_played += 1
            return True
        return False

    def finish_spell(self,item):
        if item.card.leader:
            cost=item.card.cost
            item.owner.command.append(replace(item.card,cost=(cost[0]+2,cost[1])))
        else:
            item.owner.graveyard.append(item.card)

    def run(self,open_window=False):
        if self.resolving: return
        self.resolving=True
        try:
            count=0
            while (self.items or self.pending or open_window) and not defeated(self.active) and not defeated(self.rival):
                open_window=False
                self.current=None
                self.place_triggers()
                count+=1
                if count>1024:
                    self.active.limited=True; self.items.clear(); self.pending.clear(); self.events.append("Límite de resolución de pila"); break
                if self.responses:
                    second=self.rival if self.priority is self.active else self.active
                    if self.response(self.priority,second) or self.response(second,self.priority): continue
                if not self.items: break
                item=self.items.pop()
                self.current=item
                self.priority=self.active
                owner,rival,card=item.owner,item.rival,item.card
                owner.stack_counts["resolved"] += 1
                self.events.append("Pila −: " + card.name)
                if item.spell and card.kind != "spell":
                    permanent=Permanent(card,self.turn,tapped=card.tapped)
                    if card.aura_target:
                        legal=candidates_for(owner,rival,item.abilities[-1]); locked=item.targets[-1]
                        target=next((p for p in locked if p in legal),None)
                        if not target:
                            owner.stack_counts["invalid_targets"]+=1; self.finish_spell(item); continue
                        permanent.attached_to=target; target.attachments.append(permanent)
                    enter_magic(owner,rival,permanent,self.turn,self.events)
                    continue
                # A spell with targets all illegal on resolution has no effect.
                target_checks=[]
                for ability,locked in zip(item.abilities,item.targets):
                    if ability.action=="counter_spell": target_checks.append(locked in self.items)
                    elif ability.action in {"reanimate","recover","recover_top"}: target_checks.append(locked in owner.graveyard)
                    elif isinstance(locked,tuple): target_checks.append(any(p in candidates_for(owner,rival,ability) for p in locked))
                    elif locked is rival and locked is not None: target_checks.append(not defeated(rival))
                if target_checks and not any(target_checks):
                    owner.stack_counts["invalid_targets"]+=1
                    if item.spell: self.finish_spell(item)
                    continue
                for ability,locked in zip(item.abilities,item.targets):
                    if ability.action=="counter_spell":
                        if locked in self.items and (not locked.spell or not locked.card.uncounterable):
                            self.items.remove(locked)
                            if locked.spell:
                                self.finish_spell(locked); owner.stack_counts["countered"]+=1; locked.owner.stack_counts["spells_countered"]+=1
                            else: owner.stack_counts["abilities_countered"]+=1; locked.owner.stack_counts["own_abilities_countered"]+=1
                            note_effect(owner,card,ability,self.events); self.events.append("Contrarresta: "+locked.card.name)
                        else: owner.stack_counts["invalid_targets"]+=1
                    elif isinstance(locked,tuple):
                        legal=[p for p in locked if p in candidates_for(owner,rival,ability)]
                        if legal: resolve_effect(owner,rival,card,ability,self.turn,self.events,item.source,locked_targets=legal)
                        else: owner.stack_counts["invalid_targets"]+=1
                    elif ability.action in {"reanimate","recover","recover_top"}:
                        if locked in owner.graveyard: resolve_effect(owner,rival,card,ability,self.turn,self.events,item.source,locked_card=locked)
                    else:
                        applied=resolve_effect(owner,rival,card,ability,self.turn,self.events,item.source,locked_targets=[] if locked is rival and locked is not None else None)
                        if applied and card.name=="Aerith Gainsborough" and ability.action=="counter" and item.cause=="Ajani's Welcome":
                            owner.combo_counts["ajani_aerith"]+=1
                        if applied and card.name=="Omnath, Locus of Rage" and ability.action=="token" and item.cause=="Cultivate":
                            owner.combo_counts["cultivate_omnath"]+=1
                        if applied and card.name=="Cathars' Crusade" and ability.action=="counter_all" and item.cause_token:
                            owner.combo_counts["crusade_tokens:"+item.cause]+=1
                if item.spell: self.finish_spell(item)
        finally:
            self.resolving=False; self.current=None


def magic_window(player, opponent, turn, events, responses=True):
    stack=MagicStack(player,opponent,turn,events,responses)
    player.stack=stack
    if opponent: opponent.stack=stack
    return stack


def dispatch(player, opponent, card, ability, turn, events, source=None, battling=()):
    if player.deck.game=="mtg" and player.stack is not None:
        if effect_available(player,opponent,ability,source,battling):
            player.stack.trigger(player,opponent,card,ability,source)
    else:
        resolve_effect(player,opponent,card,ability,turn,events,source,battling)


def enter_magic(player, opponent, permanent, turn, events):
    player.board.append(permanent)
    track_combo(player)
    trigger_permanent(player,opponent,permanent,"enter",turn,events)
    if permanent.card.kind=="land": board_trigger(player,opponent,"land_enter",turn,events,entered=permanent)
    if permanent.is_creature:
        board_trigger(player,opponent,"creature_enter",turn,events,entered=permanent)
        board_trigger(player,opponent,"any_creature_enter",turn,events,entered=permanent)
        if opponent: board_trigger(opponent,player,"any_creature_enter",turn,events,entered=permanent)


def track_combo(player):
    actions = {ability.action for permanent in player.board for ability in permanent.card.abilities}
    if {"gain_from_loss", "drain_from_gain"} <= actions:
        player.combo_assembled = True


def change_life(player, opponent, recipient, amount, events):
    """Apply one life event and enqueue its recognized Magic triggers."""
    if recipient is None or not amount:
        return
    if player.deck.game=="mtg":
        stack=player.stack
        standalone=stack is None
        if standalone: stack=magic_window(player,opponent,0,events,False)
        if amount>0:
            other=opponent if recipient is player else player
            if other and any(a.action=="prevent_gain" for p in other.board for a in p.card.abilities):
                if standalone:
                    player.stack=None
                    if opponent: opponent.stack=None
                return
            for permanent in recipient.board:
                if any(a.action=="double_life" for a in permanent.card.abilities): amount*=2
        recipient.life+=amount
        if amount<0: recipient.life_lost-=amount
        if not defeated(recipient):
            owner=recipient if amount>0 else opponent if recipient is player else player
            rival=opponent if owner is player else player
            if owner:
                event="life_gain" if amount>0 else "opponent_loss"
                for permanent in list(owner.board):
                    for ability in permanent.card.abilities:
                        if ability.event==event:
                            compiled=replace(ability,amount=abs(amount)) if ability.action in {"gain_from_loss","drain_from_gain"} or ability.action=="mill" and not ability.amount else ability
                            dispatch(owner,rival,permanent.card,compiled,stack.turn,events,permanent)
        if standalone:
            stack.run(); player.stack=None
            if opponent: opponent.stack=None
        return
    recipient.life+=amount
    if amount<0: recipient.life_lost-=amount


def board_trigger(player, opponent, event, turn, events, spell=None, entered=None):
    for permanent in list(player.board):
        if permanent not in player.board or defeated(player) or defeated(opponent):
            continue
        for ability in permanent.card.abilities:
            if ability.event == event or event=="creature_enter" and ability.event=="other_creature_enter" and permanent is not entered or event=="creature_dies" and ability.event=="other_creature_dies" and permanent is not entered:
                dispatch(player, opponent, permanent.card, ability, turn, events, permanent)
            elif event == "cast" and spell:
                if ability.event == "cast_spell" and spell.kind == "spell":
                    dispatch(player, opponent, permanent.card, ability, turn, events, permanent)
                if (ability.event == "cast_noncreature3" and spell.kind != "creature" and isinstance(spell.cost, tuple)
                        and (spell.mana_value if spell.mana_value is not None else spell.cost[0] + len(spell.cost[1])) >= 3):
                    dispatch(player, opponent, permanent.card, ability, turn, events, permanent)
                if ability.event=="cast_noncreature" and spell.kind!="creature" or ability.event=="cast_second" and player.casts_this_turn==2 or ability.event=="cast_artifact" and "artifact" in spell.types:
                    dispatch(player,opponent,permanent.card,ability,turn,events,permanent)
            elif event == "end" and ability.event == "end_loss4" and max(player.life_lost, opponent.life_lost if opponent else 0) >= 4:
                dispatch(player, opponent, permanent.card, ability, turn, events, permanent)
            elif event=="end" and ability.event=="end_opponent_loss3" and opponent and opponent.life_lost>=3:
                dispatch(player,opponent,permanent.card,ability,turn,events,permanent)


def draw_by_effect(player, opponent, count, turn, events):
    for _ in range(count):
        if defeated(player) or defeated(opponent):
            break
        before = len(player.hand)
        draw(player)
        if len(player.hand) > before:
            player.effect_draws += 1
            if player.deck.game == "mtg":
                board_trigger(player, opponent, "draw_card", turn, events)


def discard(player, count, top=False):
    if len(player.hand) < count:
        return False
    for _ in range(count):
        card = max(player.hand, key=lambda c: (c.cost is None and c.kind != "land", c.cost[0] + len(c.cost[1]) if isinstance(c.cost, tuple) else c.cost or 0))
        player.hand.remove(card)
        if top:
            player.library.insert(0, card)
        else:
            player.graveyard.append(card)
    return True


def candidates_for(player, opponent, ability, battling=()):
    if ability.target == "source":
        return []
    if player.deck.game == "mtg":
        friendly = ability.target in {"friendly","friendly_land"}
        owner = player if friendly else opponent
        if not owner:
            return []
        candidates = [p for p in owner.board if not p.has("hexproof") or friendly]
        if ability.target=="friendly_land": return [p for p in candidates if p.card.kind=="land"]
        if ability.target in {"creature", "target creature", "any target", "friendly"}:
            return [p for p in candidates if p.is_creature]
        if ability.target in {"artifact", "enchantment", "artifact or enchantment"}:
            return [p for p in candidates if set(p.card.types) & set(ability.target.split(" or "))]
        return []
    if ability.target=="friendly":
        targets=[p for p in player.board if p.card.kind=="unit"]
        if ability.action=="grant_first_strike": targets=[p for p in targets if p.power>=ability.limit and set(p.card.traits)&set(ability.traits)]
        return targets
    if not opponent:
        return []
    kind, _, restriction = ability.target.partition(":")
    targets = [p for p in opponent.board if p.card.kind == "unit" and (kind != "active" or not p.tapped) and (kind != "damaged" or p.damage > 0)]
    if restriction:
        targets = [p for p in targets if {"level":p.card.level, "ap":p.power, "hp":p.health - p.damage}[restriction] <= ability.limit]
    if ability.duration == "battle":
        targets = [p for p in targets if p in battling]
    return targets


def effect_available(player, opponent, ability, source=None, battling=()):
    if ability.require_charges and (source is None or source.charges < ability.require_charges):
        return False
    if ability.condition=="from_trash" and (source is None or not source.from_trash): return False
    if ability.condition=="purple_trash5" and sum("purple" in c.colors for c in player.graveyard)<5: return False
    if ability.condition=="battle_level5" and not any(p in player.board and p.card.level>=5 for p in battling): return False
    if ability.condition=="rest_base" and (not player.base_card or player.base_rested): return False
    if ability.action=="impulse_upgrade":
        return source in player.board and ability.amount<=player.resource-player.resource_spent+int(player.ex) and any(c.kind=="unit" and ability.target in c.name.casefold() and c.level>=ability.limit for c in player.graveyard)
    if ability.action=="grant_first_strike": return bool(candidates_for(player,opponent,ability))
    if ability.action == "recover_unit":
        return any(card.kind == "unit" and ability.target not in card.name.casefold() and set(card.traits) & set(ability.traits) for card in player.graveyard)
    if ability.action == "revive_unit":
        return len(player.board) < 6 and any(card.kind == "unit" and card.level <= ability.limit and gundam_can_pay(player, card) for card in player.graveyard)
    if ability.action == "ready_resource":
        return bool(source and player.resource_spent and set(source.card.traits) & set(ability.traits))
    if ability.action == "active_target":
        return source in player.board
    if ability.action in {"reanimate","recover","recover_top"}:
        return bool(grave_choices(player,ability))
    if ability.action=="counter_spell":
        return bool(player.stack and player.stack.counter_target(player,ability))
    if ability.action in {"blink","earthbend"}:
        return bool(candidates_for(player,opponent,ability))
    if ability.action in {"pump","charge","untap"}:
        return source in player.board
    if ability.traits and not any(p is not source and set(p.card.traits) & set(ability.traits) for p in player.board):
        return False
    if ability.action in {"destroy", "exile", "bounce", "rest", "ap", "damage", "counter"}:
        if ability.action == "counter" and ability.target == "source":
            return source in player.board
        if ability.action == "damage" and ability.target in {"any target", "each opponent", "target opponent"} and opponent:
            return True
        return bool(candidates_for(player, opponent, ability, battling))
    if ability.action == "discard_draw":
        return len(player.hand) >= ability.amount
    if ability.action == "ramp":
        return any(card.basic_land for card in player.library)
    if ability.action == "shield_to_hand":
        return bool(player.shields)
    return True


def send_to_graveyard(owner, opponent, permanent, turn, events, dies=True, exile=False, bounce=False):
    if permanent not in owner.board:
        return
    owner.board.remove(permanent)
    if permanent.attached_to and permanent in permanent.attached_to.attachments:
        permanent.attached_to.attachments.remove(permanent)
    for attached in list(permanent.attachments):
        aura_owner=owner if attached in owner.board else opponent
        if aura_owner: send_to_graveyard(aura_owner,opponent if aura_owner is owner else owner,attached,turn,events,dies=False)
    if permanent.card.leader:
        owner.command.append(replace(permanent.card, cost=(permanent.card.cost[0] + 2, permanent.card.cost[1])))
    elif not permanent.card.token:
        if bounce:
            owner.hand.append(permanent.card)
        elif exile:
            owner.exile.append(permanent.card)
        else:
            owner.graveyard.append(permanent.card)
    if permanent.pilot:
        owner.graveyard.append(permanent.pilot)
    for ability in permanent.card.abilities:
        if ability.event == "leaves" or dies and ability.event == "dies":
            dispatch(owner, opponent, permanent.card, ability, turn, events, permanent)
    if dies and owner.deck.game=="mtg" and permanent.is_creature:
        board_trigger(owner,opponent,"creature_dies",turn,events,entered=permanent)
    if permanent.earthbent and (dies or exile) and not permanent.card.token:
        dispatch(owner,opponent,permanent.card,effects.Ability("leaves","earthbend_return",target="exile" if exile else "graveyard"),turn,events,permanent)


def trigger_permanent(player, opponent, permanent, event, turn, events, battling=()):
    for card in (permanent.card, permanent.pilot):
        if card is None:
            continue
        for ability in card.abilities:
            if ability.event == event:
                dispatch(player, opponent, card, ability, turn, events, permanent, battling=battling)


def deploy_base(player, opponent, card, turn, events):
    if player.base_card:
        player.graveyard.append(player.base_card)
    player.base_card = card
    player.base_health = card.health
    player.base_rested=False
    for ability in card.abilities:
        if ability.event == "enter":
            resolve_effect(player, opponent, card, ability, turn, events)


def grave_choices(player,ability):
    types=set(ability.target.split(" or "))
    if ability.target=="basic land": return [c for c in player.graveyard if c.basic_land]
    return [c for c in player.graveyard if (not ability.target or ability.target=="permanent" and c.kind!="spell" or c.kind in types or types.intersection(c.types)) and (ability.action!="reanimate" or c.kind in {"creature","permanent","land"} and not c.aura)]


def matches_sweep(permanent,category):
    return (permanent.is_creature and "creatures" in category or "artifact" in permanent.card.types and "artifacts" in category or
            "enchantment" in permanent.card.types and "enchantments" in category or category=="nonland permanents" and permanent.card.kind!="land")


def resolve_effect(player, opponent, card, ability, turn, events, source=None, battling=(), locked_targets=None, locked_card=None):
    if defeated(player) or defeated(opponent) or not effect_available(player, opponent, ability, source, battling):
        return False
    action, amount = ability.action, ability.amount
    if action == "burst_deploy" and not (card.kind == "base" or card.kind == "unit" and len(player.board) < 6):
        return False
    targets = locked_targets if locked_targets is not None else candidates_for(player, opponent, ability, battling) if action in TARGET_ACTIONS or action=="grant_first_strike" else []
    target = max(targets, key=lambda p: (p.power, p.health - p.damage), default=None)
    note_effect(player, card, ability, events)
    if action in {"draw", "draw_discard", "draw_putback", "discard_draw"}:
        if action == "discard_draw":
            if discard(player, amount): draw_by_effect(player, opponent, ability.extra, turn, events)
        else:
            draw_by_effect(player, opponent, amount, turn, events)
            if action != "draw": discard(player, min(ability.extra, len(player.hand)), top=action == "draw_putback")
    elif action == "gain_life":
        change_life(player, opponent, player, amount, events)
    elif action == "lose_life":
        change_life(player, opponent, player, -amount, events)
    elif action == "opponent_loses":
        change_life(player, opponent, opponent, -amount, events)
    elif action in {"gain_from_loss","drain_from_gain"}:
        reciprocal="drain_from_gain" if action=="gain_from_loss" else "gain_from_loss"
        cause=player.stack.current if player.stack else None
        if player.combo_assembled and cause and reciprocal in cause.cause_actions and not player.combo_triggered:
            player.combo_triggered=True
            events.append("Combo activado: ganancia de vida y pérdida de vida recíprocas")
        change_life(player,opponent,player if action=="gain_from_loss" else opponent,amount if action=="gain_from_loss" else -amount,events)
    elif action=="mill":
        if opponent:
            opponent.graveyard.extend(opponent.library[:amount]); del opponent.library[:amount]
    elif action=="charge":
        source.charges+=amount
    elif action=="untap":
        source.tapped=False
    elif action=="earthbend" and target:
        target.earthbent=True; target.counters+=amount
    elif action=="earthbend_return":
        zone=player.exile if ability.target=="exile" else player.graveyard
        if card in zone:
            zone.remove(card); enter_magic(player,opponent,Permanent(card,turn,tapped=True),turn,events)
    elif action=="pump":
        source.turn_ap+=amount; source.turn_hp+=ability.extra
    elif action in {"reanimate","recover","recover_top"}:
        recovered=locked_card or max(grave_choices(player,ability),key=lambda c:(c.power,c.health))
        player.graveyard.remove(recovered)
        if action=="reanimate": enter_magic(player,opponent,Permanent(recovered,turn,recovered.tapped),turn,events)
        elif action=="recover_top": player.library.insert(0,recovered)
        else: player.hand.append(recovered)
    elif action=="blink" and target:
        player.board.remove(target)
        for attached in list(target.attachments):
            aura_owner=player if attached in player.board else opponent
            if aura_owner: send_to_graveyard(aura_owner,opponent if aura_owner is player else player,attached,turn,events,dies=False)
        trigger_permanent(player,opponent,target,"leaves",turn,events)
        if not target.card.token:
            enter_magic(player,opponent,Permanent(target.card,turn,target.card.tapped),turn,events)
    elif action in {"destroy_all","modal_sweep"}:
        category=ability.target
        if action=="modal_sweep":
            category=max(("creatures","artifacts and enchantments"),key=lambda c: sum(matches_sweep(p,c) for p in opponent.board if opponent)-sum(matches_sweep(p,c) for p in player.board)) if opponent else "creatures"
        for owner,rival in ((player,opponent),(opponent,player)):
            if owner:
                for permanent in list(owner.board):
                    if matches_sweep(permanent,category) and not permanent.has("indestructible"):
                        send_to_graveyard(owner,rival,permanent,turn,events)
    elif action == "damage":
        if target and ability.target not in {"each opponent", "target opponent"}:
            target.damage += max(0,amount-target.magnitude("reduce_effect"))
            remove_dead(opponent, player, turn, events)
        elif ability.target in {"any target", "each opponent", "target opponent"}:
            change_life(player, opponent, opponent, -amount, events)
    elif action in {"destroy", "exile", "bounce"} and target:
        for chosen in sorted(targets, key=lambda p: (p.power, p.health), reverse=True)[:max(amount, 1)]:
            if action == "destroy" and chosen.has("indestructible"):
                continue
            send_to_graveyard(opponent, player, chosen, turn, events, dies=action == "destroy", exile=action == "exile", bounce=action == "bounce")
    elif action == "rest" and target:
        target.tapped = True
    elif action == "ap" and target:
        if ability.condition=="rest_base": player.base_rested=True
        if ability.duration == "battle": target.battle_ap += amount
        else: target.turn_ap += amount
    elif action=="grant_first_strike" and target:
        target.temporary_keywords.add("first strike")
    elif action=="minerva_filter":
        if player.shields: player.hand.append(player.shields.pop())
        if player.active_turn and len(player.library)>=2:
            first,second=player.library[:2]
            keep=max((first,second),key=lambda c:(c.kind=="unit" and c.level<=player.resource+1,c.power))
            player.library[:2]=[keep]; player.graveyard.append(second if keep is first else first)
    elif action=="gundam_sweep":
        for owner,rival in ((player,opponent),(opponent,player)):
            if owner:
                for permanent in owner.board:
                    if permanent.power<=ability.limit: permanent.damage+=max(0,amount-(permanent.magnitude("reduce_effect") if owner is opponent else 0))
        remove_dead(player,opponent,turn,events)
        if opponent: remove_dead(opponent,player,turn,events)
    elif action=="impulse_upgrade":
        revived=max((c for c in player.graveyard if c.kind=="unit" and ability.target in c.name.casefold() and c.level>=ability.limit),key=lambda c:(bool(opponent and any(a.condition=="from_trash" and effect_available(player,opponent,a,Permanent(c,turn,from_trash=True)) for a in c.abilities)),c.power,c.health))
        gundam_pay(player,amount)
        player.board.remove(source); player.library.append(source.card)
        if source.pilot: player.graveyard.append(source.pilot)
        player.graveyard.remove(revived)
        permanent=Permanent(revived,turn,from_trash=True); player.board.append(permanent)
        events.append("Cambio de unidad: "+source.card.name+" → "+revived.name)
        if any(a.condition=="from_trash" and effect_available(player,opponent,a,permanent) for a in revived.abilities):
            player.combo_counts["impulse_sword"]+=1
        trigger_permanent(player,opponent,permanent,"enter",turn,events)
    elif action == "counter":
        chosen = source if ability.target == "source" else target
        if chosen: chosen.counters += amount
    elif action == "counter_all":
        for permanent in player.board:
            if permanent.is_creature and (not ability.target or ability.target in permanent.card.types or ability.target in permanent.card.name.casefold()): permanent.counters += amount
    elif action == "draw_multicolored":
        draw_by_effect(player,opponent,sum(len(p.card.colors)>1 for p in player.board),turn,events)
    elif action == "token_multicolored":
        count=sum(len(p.card.colors)>1 for p in player.board)
        for _ in range(count):
            enter_magic(player,opponent,Permanent(Card("Robot Token","creature",power=2,health=2,token=True,types=("artifact","creature")),turn,tapped=True),turn,events)
    elif action in {"ramp","cultivate"}:
        land = next((c for c in player.library if c.basic_land), None)
        if land:
            player.library.remove(land)
            if action=="cultivate":
                second=next((c for c in player.library if c.basic_land),None)
                if second: player.library.remove(second); player.hand.append(second)
            player.rng.shuffle(player.library)
            enter_magic(player,opponent,Permanent(land,turn,action=="cultivate" or bool(ability.extra) or land.tapped),turn,events)
            events.append("Aceleración: " + land.name)
    elif action in {"treasure", "token","token_lands"}:
        if action=="token_lands": amount=sum(p.card.kind=="land" for p in player.board)
        for _ in range(amount):
            made = Card("Treasure", "permanent", mana="BGRUW", token=True, consumable=True,types=("artifact",)) if action == "treasure" else Card(ability.target.title()+" Token", "creature", power=ability.extra, health=ability.limit, token=True,types=tuple(ability.target.split()))
            enter_magic(player,opponent,Permanent(made,turn,tapped=ability.duration=="tapped"),turn,events)
    elif action == "shield_to_hand":
        if player.shields: player.hand.append(player.shields.pop())
    elif action == "recover_unit":
        recovered=next(c for c in player.graveyard if c.kind == "unit" and ability.target not in c.name.casefold() and set(c.traits) & set(ability.traits))
        player.graveyard.remove(recovered); player.hand.append(recovered)
        events.append("Recupera: " + recovered.name)
    elif action == "revive_unit":
        revived=max((c for c in player.graveyard if c.kind == "unit" and c.level <= ability.limit and gundam_can_pay(player,c)),key=lambda c:(c.power,c.health))
        gundam_pay(player,revived.cost); player.graveyard.remove(revived)
        permanent=Permanent(revived,turn,from_trash=True); player.board.append(permanent)
        events.append("Despliega desde trash: " + revived.name)
        if any(a.condition=="from_trash" and effect_available(player,opponent,a,permanent) for a in revived.abilities):
            player.combo_counts["awakened_sword"]+=1
        trigger_permanent(player,opponent,permanent,"enter",turn,events)
    elif action == "ready_resource":
        player.resource_spent=max(0,player.resource_spent-amount)
    elif action == "active_target":
        source.active_target_level=ability.limit
    elif action == "burst_hand":
        player.hand.append(card)
    elif action == "burst_deploy":
        if card.kind == "base":
            deploy_base(player, opponent, card, turn, events)
        elif card.kind == "unit" and len(player.board) < 6:
            permanent = Permanent(card, turn); player.board.append(permanent)
            trigger_permanent(player, opponent, permanent, "enter", turn, events)
    return True


def magic_turn(player, turn, events, opponent=None):
    standalone=player.stack is None
    stack=player.stack or magic_window(player,opponent,turn,events,False)
    for permanent in player.board:
        permanent.tapped = False
        permanent.damage = 0
    board_trigger(player,opponent,"upkeep",turn,events)
    stack.run()
    if turn != 1 or not player.first:
        draw(player)
        if not player.exhausted:
            board_trigger(player, opponent, "draw_card", turn, events)
            stack.run()
    if player.exhausted:
        return 0, 0, 0, 0
    lands = [card for card in player.hand if card.kind == "land"]
    if lands:
        current = set().union(*(set(p.card.mana) for p in player.board))
        land = max(lands, key=lambda card: (bool(card.mana), len(set(card.mana) - current), not card.tapped, len(card.mana)))
        player.hand.remove(land)
        permanent = Permanent(land, turn, land.tapped)
        events.append("Tierra: " + land.name)
        enter_magic(player,opponent,permanent,turn,events)
        stack.run()
    else:
        player.land_misses += 1

    spent, played = 0, 0
    actions=0
    while not defeated(player) and not defeated(opponent) and not player.limited:
        actions+=1
        if actions>512:
            player.limited=True; events.append("Límite de acciones de fase principal"); break
        activated=activate_magic(player,opponent,turn,events,stack,ramp_only=True)
        if activated is not None:
            spent+=activated; continue
        choices = [(card, magic_payment(player,card,turn)) for card in player.hand + player.command
                   if (card.kind in {"creature", "permanent"} and (not card.aura or card.aura_target and candidates_for(player,opponent,effects.Ability("cast","aura_attach",target=card.aura_target))) or card.kind=="spell" and card.abilities and not card.unmodeled
                       and all(effect_available(player, opponent, ability) for ability in card.abilities if ability.event == "cast"))
                   and (not card.unique or not any(p.card.name == card.name for p in player.board))]
        choices = [(card, slots, pay) for card, (slots,pay) in choices if pay is not None]
        if not choices:
            activated=activate_magic(player,opponent,turn,events,stack)
            if activated is None: break
            spent+=activated; continue
        card, slots, pay = max(choices, key=lambda item: (bool(item[0].mana), any(a.action in {"ramp", "treasure","cultivate"} for a in item[0].abilities), len(item[2]), item[0].power, item[0].leader))
        spent += len(pay); played += 1
        stack.cast(player,opponent,card,slots,pay)
        stack.run()
    if not defeated(player) and not defeated(opponent) and not player.limited:
        station_actions(player,turn,events)
    signature = tuple(color for _, color in mana_slots(player,turn))
    playable = sum(card.kind == "spell" and payment(signature, card.cost) is not None for card in player.hand)
    resources = sum(p.card.mana_count for p in player.board if p.card.mana)
    player.floating.clear()
    if standalone:
        player.stack=None
        if opponent: opponent.stack=None
    return resources, spent, played, playable


def activate_magic(player,opponent,turn,events,stack,ramp_only=False):
    for permanent in list(player.board):
        for ability in permanent.card.abilities:
            if ability.event!="activated" or ramp_only!=(ability.action=="ramp") or not effect_available(player,opponent,ability,permanent): continue
            if not ability.tap_cost and not ability.sacrifice and permanent.activated_turn==turn or ability.tap_cost and (permanent.tapped or permanent.is_creature and permanent.turn>=turn and not permanent.has("haste")): continue
            if player.life<=ability.life_cost: continue
            sacrifice=None
            if ability.sacrifice=="a creature":
                sacrifice=min((p for p in player.board if p.is_creature and p.card.token),key=lambda p:p.power,default=None)
                if sacrifice is None: continue
            elif ability.sacrifice:
                sacrifice=permanent
                if ability.action!="ramp" and (permanent.card.kind=="land" and sum(p.card.kind=="land" for p in player.board)<5 or permanent.card.leader): continue
            slots=[slot for slot in mana_slots(player,turn) if slot[0] is not permanent or not ability.tap_cost]
            pay=payment(tuple(color for _,color in slots),mana_cost(ability.mana_cost) if ability.mana_cost else (0,()))
            if pay is None: continue
            stack.push(player,opponent,permanent.card,(ability,),permanent)
            spend_magic(player,slots,pay)
            if ability.tap_cost: permanent.tapped=True
            permanent.activated_turn=turn
            if ability.life_cost: change_life(player,opponent,player,-ability.life_cost,events)
            if sacrifice: send_to_graveyard(player,opponent,sacrifice,turn,events)
            stack.run()
            return len(pay)
    return None


def gundam_can_pay(player, card):
    return (card.cost is not None and card.level <= player.resource + int(player.ex)
            and card.cost <= player.resource - player.resource_spent + int(player.ex))


def gundam_pay(player, cost):
    normal = min(cost, player.resource - player.resource_spent)
    player.resource_spent += normal
    player.resource_paid += cost
    if cost > normal:
        player.ex = False


def gundam_command_choices(player, opponent, event, battling=()):
    def available(card, ability):
        if ability.event != event or ability.action == "discard_draw" and len(player.hand) <= ability.amount:
            return False
        if ability.action == "revive_unit":
            budget = player.resource - player.resource_spent + int(player.ex) - card.cost
            return len(player.board) < 6 and any(c.kind=="unit" and c.level<=ability.limit and c.cost is not None and c.cost<=budget and
                       c.level<=player.resource+int(player.ex and card.cost<=player.resource-player.resource_spent) for c in player.graveyard)
        return effect_available(player, opponent, ability, battling=battling)
    return [card for card in player.hand if card.kind == "command" and gundam_can_pay(player, card) and any(available(card,a) for a in card.abilities)]


def play_gundam_command(player, opponent, card, event, turn, events, battling=()):
    player.hand.remove(card); gundam_pay(player, card.cost)
    events.append("Comando: " + card.name)
    for ability in card.abilities:
        if ability.event == event:
            resolve_effect(player, opponent, card, ability, turn, events, battling=battling)
    player.graveyard.append(card)


def activate_gundam(player, opponent, turn, events):
    for permanent in list(player.board):
        if permanent.activated_turn == turn:
            continue
        for ability in permanent.card.abilities:
            if ability.event == "activate_main" and resolve_effect(player, opponent, permanent.card, ability, turn, events, permanent):
                permanent.activated_turn = turn
    if player.base_card:
        for ability in player.base_card.abilities:
            if ability.event=="activate_main" and ability.condition=="rest_base":
                resolve_effect(player,opponent,player.base_card,ability,turn,events)


def gundam_turn(player, turn, events, opponent=None):
    draw(player)
    if player.exhausted:
        return 0, 0, 0, 0
    for permanent in player.board:
        permanent.tapped = False
    player.active_turn=True
    if opponent: opponent.active_turn=False
    player.base_rested=False
    player.resource = min(10, player.resource + 1)
    player.resource_spent = 0
    player.resource_paid = 0
    played = 0
    while not defeated(player) and not defeated(opponent) and not player.limited:
        activate_gundam(player, opponent, turn, events)
        unpaired = [p for p in player.board if not p.pilot]
        choices = [card for card in player.hand if gundam_can_pay(player, card)
                   and (card.kind == "unit" and card.health > 0 and len(player.board) < 6 or
                        (card.kind == "pilot" or card.pilot_name) and unpaired or card.kind == "base" and card.health > player.base_health)]
        choices += gundam_command_choices(player, opponent, "main")
        if not choices:
            break
        card = max(choices, key=lambda c: ((c.kind == "pilot" or bool(c.pilot_name)) and any(links(p.card, c) for p in unpaired), c.kind == "unit", c.cost, c.power))
        played += 1
        as_pilot=card.kind=="pilot" or bool(card.pilot_name and unpaired and (any(links(p.card,card) for p in unpaired) or card not in gundam_command_choices(player,opponent,"main")))
        if card.kind == "command" and not as_pilot:
            play_gundam_command(player, opponent, card, "main", turn, events); continue
        player.hand.remove(card); gundam_pay(player, card.cost)
        events.append("Juega: " + card.name)
        if card.kind == "unit":
            permanent = Permanent(card, turn); player.board.append(permanent)
            trigger_permanent(player, opponent, permanent, "enter", turn, events)
        elif as_pilot:
            target = max(unpaired, key=lambda p: (links(p.card, card), p.turn == turn, p.power))
            target.pilot = card; target.linked = links(target.card, card)
            trigger_permanent(player, opponent, target, "paired", turn, events)
            if target.linked:
                player.effect_counts["Unidad + piloto · vínculo"] += 1
                events.append(f"Vínculo: {target.card.name} + {card.pilot_name or card.name}")
                if card.pilot_name: player.combo_counts["command_pilot_link:"+target.card.name+":"+card.name]+=1
                trigger_permanent(player, opponent, target, "linked", turn, events)
        else:
            deploy_base(player, opponent, card, turn, events)
    playable = sum(card.kind == "command" and gundam_can_pay(player, card) for card in player.hand)
    return player.resource + int(player.ex), player.resource_paid, played, playable


def eligible_attackers(player, turn):
    return [p for p in player.board if (p.card.kind == "unit" or p.is_creature) and not p.tapped and p.power > 0 and
            not p.has("pacified") and (p.turn < turn or p.has("haste") or p.linked)]


def station_actions(player,turn,events):
    for ship in list(player.board):
        if not ship.card.station_threshold or ship.is_creature: continue
        while ship.charges < ship.card.station_threshold:
            crew=[p for p in player.board if p is not ship and p.is_creature and not p.tapped and p.power>0]
            if not crew: break
            chosen=max(crew,key=lambda p:(p.turn==turn and not p.has("haste"),p.power))
            chosen.tapped=True; ship.charges+=chosen.power
            player.effect_counts[f"{ship.card.name} · Station"]+=1
            events.append(f"Station: {chosen.card.name} carga {ship.card.name} (+{chosen.power}; {ship.charges}/{ship.card.station_threshold})")
        if ship.is_creature:
            events.append(f"Station completado: {ship.card.name} se convierte en criatura")


def remove_dead(player, opponent=None, turn=0, events=None):
    events = [] if events is None else events
    dead = [p for p in player.board if (p.card.kind == "unit" or p.is_creature) and
            (p.health<=0 or (p.damage >= p.health or p.lethal_touch) and not p.has("indestructible"))]
    for permanent in dead:
        send_to_graveyard(player, opponent, permanent, turn, events)


def mark_damage(target, amount, source):
    if amount > 0:
        target.damage += amount
        target.lethal_touch |= source.has("deathtouch")


def magic_combat_damage(player, opponent, attacker, blocker, turn, events):
    blocked = blocker is not None
    if not blocked:
        repeat = 2 if attacker.has("double strike") else 1
        for _ in range(repeat):
            if defeated(opponent) or player.limited: break
            change_life(player, opponent, opponent, -attacker.power, events)
            if attacker.has("lifelink") and not defeated(opponent): change_life(player, opponent, player, attacker.power, events)
        return
    early = any(p.has("first strike") or p.has("double strike") for p in (attacker, blocker))
    for phase in ((True, False) if early else (False,)):
        alive_attack = attacker in player.board
        alive_block = blocker in opponent.board
        if not alive_attack and not alive_block: break
        strikes = lambda permanent: permanent.has("double strike") or permanent.has("first strike") == phase
        outgoing = attacker.power if alive_attack and strikes(attacker) else 0
        incoming = blocker.power if alive_block and alive_attack and strikes(blocker) else 0
        overflow = 0
        if outgoing:
            if alive_block:
                lethal = 1 if attacker.has("deathtouch") else max(0, blocker.health - blocker.damage)
                overflow = max(0, outgoing - lethal) if attacker.has("trample") else 0
                mark_damage(blocker, outgoing - overflow, attacker)
            elif attacker.has("trample"):
                overflow = outgoing
            else:
                outgoing = 0
        if incoming: mark_damage(attacker, incoming, blocker)
        if outgoing and attacker.has("lifelink"):
            change_life(player, opponent, player, outgoing, events)
        if incoming and blocker.has("lifelink"):
            change_life(player, opponent, opponent, incoming, events)
        if overflow: change_life(player, opponent, opponent, -overflow, events)
        remove_dead(player, opponent, turn, events); remove_dead(opponent, player, turn, events)
        if defeated(opponent) or defeated(player) or player.limited: break


def gundam_shield_damage(player, opponent, amount, turn, events, direct=False, suppression=False):
    if amount <= 0:
        return False
    if opponent.base_health > 0:
        opponent.base_health = max(0, opponent.base_health - amount)
        events.append("Ataca la base")
        if opponent.base_health == 0 and opponent.base_card:
            base=opponent.base_card; opponent.base_card=None
            opponent.graveyard.append(base)
            for ability in base.abilities:
                if ability.event == "dies": resolve_effect(opponent,player,base,ability,turn,events)
        return opponent.base_health == 0
    elif opponent.shields:
        revealed = [opponent.shields.pop() for _ in range(min(len(opponent.shields), 2 if suppression else 1))]
        for card in revealed:
            events.append("Destruye un escudo: " + card.name)
            moved = False
            for ability in card.abilities:
                if ability.event == "burst" and resolve_effect(opponent, player, card, ability, turn, events):
                    moved |= ability.action in {"burst_hand", "burst_deploy"}
            if not moved: opponent.graveyard.append(card)
        return True
    elif direct:
        opponent.life = 0
    return False


def gundam_action_step(player, opponent, attacker, blocker, turn, events):
    battling = [p for p in (attacker, blocker) if p]
    # Standby player acts first. Only modeled effect clauses with legal targets
    # are offered; alternating passes close the action window.
    while not defeated(player) and not defeated(opponent):
        acted = False
        for owner, rival in ((opponent, player), (player, opponent)):
            if defeated(owner) or defeated(rival) or attacker not in player.board: break
            cards = gundam_command_choices(owner, rival, "action", battling)
            if cards:
                chosen = max(cards, key=lambda c: c.cost)
                play_gundam_command(owner, rival, chosen, "action", turn, events, battling)
                owner.total_played += 1; acted = True
        if not acted or attacker not in player.board:
            break


def combat(player, opponent, turn, events):
    attack = 0
    used_blockers = set()
    for attacker in eligible_attackers(player, turn):
        if attacker not in player.board or defeated(player) or defeated(opponent) or player.limited:
            continue
        if not attacker.has("vigilance"):
            attacker.tapped = True
        trigger_permanent(player, opponent, attacker, "attack", turn, events)
        if player.stack: player.stack.run(open_window=True)
        if attacker not in player.board or defeated(player) or defeated(opponent): continue
        attack += attacker.power
        if opponent is None:
            continue
        if player.deck.game == "mtg":
            blockers = [p for p in opponent.board if p.is_creature and not p.tapped and not p.has("pacified") and id(p) not in used_blockers and
                        (not attacker.has("flying") or p.has("flying") or p.has("reach"))]
            promising = [p for p in blockers if p.health > attacker.power or p.power >= attacker.health or p.has("deathtouch") or opponent.life <= attacker.power]
            blocker = max(promising, key=lambda p: (p.power >= attacker.health, p.health > attacker.power, p.power), default=None)
            if blocker:
                used_blockers.add(id(blocker)); events.append(f"Combate: {attacker.card.name} / {blocker.card.name}")
            else:
                events.append(f"Daño directo: {attacker.power}")
            magic_combat_damage(player, opponent, attacker, blocker, turn, events)
            if player.stack: player.stack.run()
        else:
            targets = [p for p in opponent.board if (p.tapped or attacker.active_target_level and p.card.level<=attacker.active_target_level) and attacker.power >= p.health - p.damage]
            guards = [p for p in opponent.board if (p.card.blocker or p.has("blocker")) and not p.tapped and not attacker.has("high-maneuver")]
            blocker = max(targets, key=lambda p: p.power, default=None)
            if blocker is None and guards:
                blocker = max(guards, key=lambda p: (p.health - p.damage > attacker.power, p.power))
                blocker.tapped = True
            gundam_action_step(player, opponent, attacker, blocker, turn, events)
            if attacker in player.board and not defeated(player) and not defeated(opponent):
                if blocker is not None and blocker in opponent.board:
                    events.append(f"Combate: {attacker.card.name} / {blocker.card.name}")
                    blocker.damage += attacker.power
                    destroyed = blocker.damage >= blocker.health
                    if not (destroyed and attacker.has("first strike")):
                        attacker.damage += blocker.power
                    remove_dead(player, opponent, turn, events); remove_dead(opponent, player, turn, events)
                    breach = attacker.magnitude("breach")
                    if destroyed and breach:
                        player.effect_counts[f"{attacker.card.name} · breach"] += 1
                        events.append(f"Breach {breach}")
                        gundam_shield_damage(player, opponent, breach, turn, events)
                elif blocker is None and not attacker.has("unit_only"):
                    suppression=attacker.has("suppression") or "base:suppression" in attacker.card.keywords and player.base_health>0 or "rested_enemy:suppression" in attacker.card.keywords and any(p.tapped for p in opponent.board)
                    destroyed = gundam_shield_damage(player, opponent, attacker.power, turn, events, direct=True, suppression=suppression)
                    if destroyed and attacker in player.board:
                        trigger_permanent(player,opponent,attacker,"shield_destroyed",turn,events)
            for side in (player, opponent):
                for permanent in side.board: permanent.battle_ap = 0
        if defeated(opponent) or defeated(player) or player.limited: break
    return attack


def take_turn(player, opponent, turn):
    events = []
    previous_played = player.total_played
    player.life_lost = 0
    if opponent: opponent.life_lost = 0
    if player.deck.game == "mtg":
        magic_window(player,opponent,turn,events,responses=bool(opponent and opponent.library))
        for owner in (player,opponent):
            if owner: owner.casts_this_turn=0; owner.floating.clear()
        resources, spent, played, playable = magic_turn(player, turn, events, opponent)
    else:
        resources, spent, played, playable = gundam_turn(player, turn, events, opponent)
    if played and not player.first_play:
        player.first_play = turn
    player.total_played += played
    attack = 0 if defeated(player) or defeated(opponent) or player.limited else combat(player, opponent, turn, events)
    if player.deck.game == "mtg":
        for owner, rival in ((player, opponent), (opponent, player)):
            if owner and not defeated(player) and not defeated(opponent): board_trigger(owner, rival, "end", turn, events)
        board_trigger(player,opponent,"own_end",turn,events)
        player.stack.run()
        for owner in (player,opponent):
            if owner:
                for permanent in owner.board: permanent.turn_ap=0; permanent.turn_hp=0; permanent.damage=0; permanent.lethal_touch=False
                remove_dead(owner,opponent if owner is player else player,turn,events)
        player.stack.run()
        for owner in (player,opponent):
            if owner: owner.stack=None; owner.floating.clear()
    else:
        for permanent in player.board:
            repaired = min(permanent.damage, permanent.magnitude("repair"))
            if repaired:
                permanent.damage -= repaired
                player.effect_counts[f"{permanent.card.name} · repair"] += 1
                events.append(f"Repair {repaired}: {permanent.card.name}")
        for side in (player, opponent):
            if side:
                for permanent in side.board: permanent.turn_ap = 0; permanent.active_target_level = 0; permanent.temporary_keywords.clear()
        spent=player.resource_paid
        played=player.total_played-previous_played
    units = [p for p in player.board if p.card.kind == "unit" or p.is_creature]
    if len(player.hand) > (7 if player.deck.game == "mtg" else 10):
        discard(player, len(player.hand) - (7 if player.deck.game == "mtg" else 10))
    defense = player.life if player.deck.game == "mtg" else len(player.shields)
    record = {"turn": turn, "resources": resources, "spent": spent, "played": played, "hand": len(player.hand),
              "board": len(units), "power": sum(p.power for p in units), "linked": sum(p.linked for p in units),
              "attack": attack, "defense": defense, "playable": playable, "events": events}
    player.trace.append(record)


def run_match(decks, seed, turns, first, mulligan, duel):
    players = [prepare(deck, random.Random(seed + i if duel else seed), first if i == 0 or not duel else not first, mulligan) for i, deck in enumerate(decks)]
    order = players if first or not duel else list(reversed(players))
    practice = {id(p): Player(p.deck, [], [], [], p.life, not p.first, 0, [], True,
                             shields=[Card("Escudo de práctica", "unknown")] * 6 if p.deck.game == "gun" else []) for p in players} if not duel else {}
    winner = None
    for turn in range(1, turns + 1):
        for player in order:
            if defeated(player) or player.limited or player.finish_turn:
                continue
            opponent = next((p for p in players if p is not player), None) if duel else practice[id(player)]
            take_turn(player, opponent, turn)
            if defeated(opponent) and not defeated(player) and not player.limited:
                player.finish_turn = turn
            if duel and (defeated(player) or defeated(opponent) or player.limited or opponent.limited):
                if not player.limited and not opponent.limited and defeated(player) != defeated(opponent):
                    victor = opponent if defeated(player) else player
                    winner = next(i for i,p in enumerate(players) if p is victor)
                    victor.finish_turn = turn
                return players, winner
        if winner is not None or all(defeated(p) or p.finish_turn or p.limited for p in players):
            break
    return players, winner


def additional_interactions(deck, totals, games):
    """Validate only interactions for which the deck contains the actual components."""
    cards={card.name:card for card in deck.cards+deck.leaders}
    specs=[]
    for key,names,actions in (
        ("ajani_aerith",("Ajani's Welcome","Aerith Gainsborough"),("gain_life","counter")),
        ("cultivate_omnath",("Cultivate","Omnath, Locus of Rage"),("cultivate","token")),
        ("impulse_sword",("Impulse Gundam","Sword Impulse Gundam"),("impulse_upgrade","destroy")),
        ("awakened_sword",("Awakened Power","Sword Impulse Gundam"),("revive_unit","destroy"))):
        if all(name in cards and any(a.action==action for a in cards[name].abilities) for name,action in zip(names,actions)):
            specs.append((key,tuple(cards[name] for name in names)))
    crusade=cards.get("Cathars' Crusade")
    if crusade:
        for creator in cards.values():
            if any(a.action in {"token","token_lands","token_multicolored"} for a in creator.abilities): specs.append(("crusade_tokens:"+creator.name,(crusade,creator)))
    for unit in cards.values():
        for pilot in cards.values():
            if unit.kind=="unit" and pilot.pilot_name and links(unit,pilot): specs.append(("command_pilot_link:"+unit.name+":"+pilot.name,(unit,pilot)))
    results=[]
    for key,(first,second) in specs:
        events=[]
        lands=[Card("Tierra de prueba","land",mana="WUBRG",basic_land=True)]*12
        owner=Player(deck,list(lands),[],[],40,True,0,[],True,resource=10)
        rival=Player(deck,list(lands),[],[],40,False,0,[],True)
        if deck.game=="mtg":
            stack=magic_window(owner,rival,3,events,False)
            if key=="ajani_aerith":
                owner.board=[Permanent(first,1),Permanent(second,1)]
                enter_magic(owner,rival,Permanent(Card("Criatura de prueba","creature",power=1,health=1,token=True),3),3,events)
            elif key=="cultivate_omnath":
                owner.board=[Permanent(second,1)]
                stack.push(owner,rival,first,first.abilities,spell=True)
            else:
                owner.board=[Permanent(first,1),Permanent(lands[0],1)]
                ability=next(a for a in second.abilities if a.action in {"token","token_lands","token_multicolored"})
                # Fixture supplies resources and a source, then resolves the exact token instruction.
                source=Permanent(second,1,charges=ability.require_charges)
                if second.kind!="spell": owner.board.append(source)
                stack.push(owner,rival,second,(ability,),source)
            stack.run()
        elif key in {"impulse_sword","awakened_sword"}:
            rival.board=[Permanent(Card("Unidad Lv.3 de prueba","unit",1,3,2,2),1)]
            owner.graveyard=[second]
            if key=="impulse_sword":
                owner.board=[Permanent(first,1)]; activate_gundam(owner,rival,3,events)
            else:
                owner.hand=[first]; play_gundam_command(owner,rival,first,"main",3,events)
        else:
            owner.board=[Permanent(first,1)]; owner.hand=[second]; gundam_turn(owner,3,events,rival)
        results.append({"id":key,"cards":[first.name,second.name],"scenario_verified":owner.combo_counts[key]>0 and not owner.limited,
                        "scenario_events":events[:18],"activations":totals["interactions"][key],
                        "activated_pct":round(100*totals["interaction_games"][key]/games,1)})
    return results


def summarize(deck, totals, games, example, virtual_resources):
    aggregate = [{"turn": i + 1, "samples": count, **{key: round(sums[key] / count, 2) if count else None for key in METRICS}}
                 for i, (count, sums) in enumerate(totals["turns"])]
    all_cards = deck.cards + deck.leaders
    coverage = Counter(all_cards)
    unsupported = sum(card.kind == "unknown" or card.aura and not card.aura_target or bool(card.unmodeled) or
                      card.kind in {"spell", "command"} and not card.abilities or card.kind == "land" and not card.mana or
                      card.kind != "land" and card.cost is None for card in all_cards)
    supported = sum(bool(card.abilities or card.keywords or card.station_threshold) or card.mana_count > 1 for card in all_cards)
    combo_cards = {}
    for card in all_cards:
        for ability in card.abilities:
            if ability.action in {"gain_from_loss", "drain_from_gain"}:
                combo_cards.setdefault(ability.action, card)
    combo = None
    if len(combo_cards) == 2:
        owner = Player(deck, [], [], [], 40, True, 0, [], True,
                       board=[Permanent(card, 0) for card in combo_cards.values()])
        target = Player(deck, [], [], [], 40, False, 0, [], True)
        events = []
        track_combo(owner)
        change_life(owner, target, target, -1, events)
        combo = {"cards": [card.name for card in combo_cards.values()], "assembled_pct": round(100 * totals["combo_assembled"] / games, 1),
                 "activated_pct": round(100 * totals["combo_triggered"] / games, 1),
                 "scenario_verified": target.life <= 0 and owner.combo_triggered and not owner.limited,
                 "scenario_events": events[:10], "scenario_final_life": target.life}
    return {"name": deck.name, "validation": deck.validation, "profile": deck.profile, "unidentified": deck.unidentified,
            "unsupported_copies": unsupported,
            "supported_effect_copies": supported,
            "effects_per_game": round(sum(totals["effects"].values()) / games, 2),
            "effect_draws_per_game": round(totals["effect_draws"] / games, 2),
            "effect_games_pct": round(100 * totals["effect_games"] / games, 1),
            "finish_pct": round(100 * totals["finished"] / games, 1),
            "average_finish_turn": round(totals["finish_turns"] / totals["finished"], 2) if totals["finished"] else None,
            "limited_games": totals["limited"],
            "effect_counts": [{"effect": label, "activations": amount} for label, amount in totals["effects"].most_common()],
            "combo": combo,
            "interactions": additional_interactions(deck,totals,games),
            "stack": {**dict(totals["stack"]),"max_depth":totals["stack_depth"]},
            "coverage": [{"name":card.name,"copies":qty,"effects":[effects.describe(a) for a in card.abilities],
                          "keywords":list(card.keywords)+([f"Station ({card.station_threshold} cargas)"] if card.station_threshold else [])+[f"{word} ({threshold}+ cargas)" for threshold,word in card.station_keywords],"unmodeled":list(card.unmodeled) + (["Aura: anexar a objetivo"] if card.aura and not card.aura_target else [])}
                         for card,qty in coverage.items() if card.abilities or card.keywords or card.unmodeled or card.aura or card.station_threshold],
            "virtual_resources": (10 - deck.resource_count) if deck.game == "gun" and virtual_resources else 0,
            "opening_keep_pct": round(100 * totals["kept"] / games, 1), "mulligan_pct": round(100 * totals["mulligans"] / games, 1),
            "play_by_turn_3_pct": round(100 * totals["early"] / games, 1),
            "average_first_play": round(totals["first_play"] / totals["played_games"], 2) if totals["played_games"] else None,
            "average_played": round(totals["played"] / games, 2), "commander_pct": round(100 * totals["commander"] / games, 1),
            "average_missed_lands": round(totals["missed"] / games, 2), "average_attack": round(totals["attack"] / games, 2),
            "turns": aggregate, "example": example}


def simulate(db, data, cache_dir):
    mode, games, turns = data.get("mode", "solo"), data.get("games", 200), data.get("turns", 8)
    seed, position = data.get("seed", 42), data.get("position", "alternate")
    mulligan, virtual_resources = data.get("mulligan", True), data.get("virtual_resources", False)
    if (mode not in {"solo", "duel", "compare"} or type(games) is not int or not 1 <= games <= 2000 or
            type(turns) is not int or not 3 <= turns <= 12 or type(seed) is not int or not 0 <= seed <= 2**32 - 1 or
            position not in {"first", "second", "alternate"} or type(mulligan) is not bool or type(virtual_resources) is not bool):
        raise ValueError("Configura de 1 a 2.000 partidas, 3 a 12 turnos, una semilla válida y un modo de simulación.")
    deck, pool, entries, fingerprint = optimizer.deck_snapshot(db, data.get("deck_key"))
    variants = [compile_deck(deck, entries, deck["name"], virtual_resources)]
    changes = []
    if mode == "compare":
        engine = optimizer.Optimizer(deck, pool, entries, "auto", "", 30, [], None)
        changes, _, _ = engine.run()
        variants.append(compile_deck(deck, engine.entries, deck["name"] + " (mejoras locales)", virtual_resources))
    elif mode == "duel":
        opponent, _, opposing_entries, _ = optimizer.deck_snapshot(db, data.get("opponent_key"))
        if opponent["game"] != deck["game"] or opponent["format"] != deck["format"]:
            raise ValueError("El duelo requiere decks del mismo juego y formato.")
        variants.append(compile_deck(opponent, opposing_entries, opponent["name"], virtual_resources))

    aggregates = [{"kept": 0, "mulligans": 0, "early": 0, "first_play": 0, "played_games": 0, "played": 0,
                   "commander": 0, "missed": 0, "attack": 0, "effect_games":0, "effects":Counter(), "effect_draws":0,
                   "combo_assembled":0, "combo_triggered":0, "finished":0, "finish_turns":0, "limited":0,
                   "interactions":Counter(),"interaction_games":Counter(),"stack":Counter(),"stack_depth":0,
                   "turns": [(0, Counter()) for _ in range(turns)]} for _ in variants]
    examples, wins = [], Counter()
    generator = random.Random(seed)
    for index in range(games):
        first = position == "first" or position == "alternate" and index % 2 == 0
        players, winner = run_match(variants, generator.getrandbits(64), turns, first, mulligan, mode == "duel")
        wins[winner] += 1
        for i, player in enumerate(players):
            total = aggregates[i]
            total["kept"] += player.kept; total["mulligans"] += player.mulligans
            total["early"] += 0 < player.first_play <= 3
            total["played_games"] += bool(player.first_play); total["first_play"] += player.first_play
            total["played"] += player.total_played; total["commander"] += player.commander_played
            total["missed"] += player.land_misses; total["attack"] += sum(row["attack"] for row in player.trace)
            total["effect_games"] += bool(player.effect_counts); total["effects"].update(player.effect_counts)
            total["effect_draws"] += player.effect_draws; total["combo_assembled"] += player.combo_assembled; total["combo_triggered"] += player.combo_triggered
            total["interactions"].update(player.combo_counts)
            total["interaction_games"].update(k for k,v in player.combo_counts.items() if v)
            total["stack"].update({k:v for k,v in player.stack_counts.items() if k!="max_depth"})
            total["stack_depth"]=max(total["stack_depth"],player.stack_counts["max_depth"])
            total["finished"] += bool(player.finish_turn); total["finish_turns"] += player.finish_turn; total["limited"] += player.limited
            for row in player.trace:
                at = row["turn"] - 1
                count, sums = total["turns"][at]
                sums.update({key: row[key] for key in METRICS}); total["turns"][at] = (count + 1, sums)
            if index == 0:
                examples.append({"first": player.first, "opening": player.opening, "mulligans": player.mulligans, "trace": player.trace})
    notes = ["Modelo experimental: interpreta un conjunto de efectos y disparos explícitamente identificados. La cobertura indica qué instrucciones se modelaron y cuáles quedan pendientes; los hechizos con instrucciones desconocidas se conservan sin lanzar.",
             "Entrenamiento y comparación utilizan un rival de práctica que no toma turnos. Los porcentajes describen este modelo. Las partidas sin vencedor al límite se cuentan como inconclusas."]
    if deck["game"] == "mtg":
        notes.append("Magic: pila LIFO de hechizos y habilidades reconocidas, contrarrestos, respuestas automáticas, objetivos elegidos al anunciar y revisados al resolver, habilidades de activación con costes simples, Landfall, Earthbend, Auras sencillas y efectos estáticos específicos. Se modela un bloqueo por atacante y comandante en 1 contra 1. Quedan pendientes las Auras complejas, cambios de cara, costes alternativos complejos, daño de comandante, multijugador y otras reglas o textos específicos.")
    else:
        notes.append("Gundam: recursos y nivel, Main y Action, Burst, Deploy, vínculos, comandos con uso alternativo como piloto, habilidades condicionales reconocidas, recuperación y cambios de unidades Impulse desde el trash. Las condiciones y efectos específicos no identificados y el sideboard quedan pendientes.")
    return {"model": MODEL, "mode": mode, "game": deck["game"], "games": games, "turn_limit": turns, "seed": seed,
            "position": position, "mulligan": mulligan, "fingerprint": fingerprint, "notes": notes,
            "results": [summarize(d, a, games, sample, virtual_resources) for d, a, sample in zip(variants, aggregates, examples)],
            "outcomes": {"first_deck": wins[0], "second_deck": wins[1], "unfinished": wins[None]} if mode == "duel" else None,
            "changes": [{"remove": c["remove"], "add": c["add"], "reason": c["reason"]} for c in changes]}
