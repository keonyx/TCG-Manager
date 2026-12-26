"""Reproducible early-game and simplified combat simulations using local decks."""

from collections import Counter
from dataclasses import dataclass, field, replace
from functools import lru_cache
import random
import re

import deck_optimizer as optimizer
import deck_validation as rules
import simulator_effects as effects


MODEL = "0.7.0-alpha.1"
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
                    colors=tuple(face.get("colors") or card.get("colors") or []), station_threshold=station_threshold, station_keywords=station_keywords)
    kind = str(card.get("type", "")).lower()
    cost, level = integer(card.get("cost")), integer(card.get("lv"))
    traits = card.get("trait") or card.get("traits") or []
    if isinstance(traits, str):
        traits = re.findall(r"\(([^)]+)\)", traits) or [traits]
    abilities, unmodeled, keywords = effects.gundam_abilities(card.get("effect"))
    return Card(name, kind, cost if level is not None else None, level or 0,
                integer(card.get("ap")) or 0, integer(card.get("hp")) or 0,
                blocker="blocker" in keywords, abilities=abilities, unmodeled=unmodeled, keywords=tuple(sorted(keywords)),
                link=(card.get("link") or "").casefold(), traits=tuple(str(t).casefold() for t in traits))


@dataclass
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

    @property
    def is_creature(self):
        return self.card.kind == "creature" or bool(self.card.station_threshold and self.charges >= self.card.station_threshold)

    @property
    def power(self):
        return max(0, self.card.power + (self.pilot.power if self.pilot else 0) + self.counters + self.turn_ap + self.battle_ap)

    @property
    def health(self):
        return self.card.health + (self.pilot.health if self.pilot else 0) + self.counters

    def has(self, keyword):
        return (keyword in self.card.keywords or bool(self.pilot and keyword in self.pilot.keywords)
                or any(self.charges>=threshold and word==keyword for threshold,word in self.card.station_keywords)
                or keyword in {"haste","flying","reach","vigilance"} and bool(getattr(self.card,keyword)))

    def magnitude(self, keyword):
        return sum(int(term.removeprefix(keyword + " ")) for card in (self.card, self.pilot) if card
                   for term in card.keywords if term.startswith(keyword + " "))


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
    return pilot.name.casefold() in unit.link or any(f"({trait})" in unit.link for trait in pilot.traits if trait != "-")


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


def track_combo(player):
    actions = {ability.action for permanent in player.board for ability in permanent.card.abilities}
    if {"gain_from_loss", "drain_from_gain"} <= actions:
        player.combo_assembled = True


def change_life(player, opponent, recipient, amount, events):
    """Process gain/loss events until the queue resolves or a player loses.

    Only the two exact reciprocal life triggers are eligible for the loop. Life
    loss is a single event per resolved ability, rather than one trigger per point.
    """
    if recipient is None or not amount:
        return
    from collections import deque
    queue = deque([(recipient, amount)])
    triggered = {id(p): set() for p in (player, opponent) if p is not None}
    resolved = 0
    while queue:
        resolved += 1
        if resolved > 512:
            player.limited = True
            events.append("Límite del modelo: cadena de disparos no resuelta")
            break
        target, delta = queue.popleft()
        if defeated(player) or defeated(opponent):
            break
        target.life += delta
        if delta < 0:
            target.life_lost += -delta
        if target.life <= 0:
            break
        owner = target if delta > 0 else opponent if target is player else player
        rival = opponent if owner is player else player
        if owner is None or rival is None:
            continue
        event = "life_gain" if delta > 0 else "opponent_loss"
        for permanent in list(owner.board):
            for ability in permanent.card.abilities:
                if ability.event != event:
                    continue
                if ability.action == "gain_from_loss":
                    queue.append((owner, -delta))
                elif ability.action == "drain_from_gain":
                    queue.append((rival, -delta))
                else:
                    continue
                note_effect(owner, permanent.card, ability, events)
                triggered[id(owner)].add(ability.action)
                if len(triggered[id(owner)]) == 2 and not owner.combo_triggered:
                    owner.combo_triggered = True
                    events.append("Combo activado: ganancia de vida y pérdida de vida recíprocas")


def board_trigger(player, opponent, event, turn, events, spell=None):
    for permanent in list(player.board):
        if permanent not in player.board or defeated(player) or defeated(opponent):
            continue
        for ability in permanent.card.abilities:
            if ability.event == event:
                resolve_effect(player, opponent, permanent.card, ability, turn, events, permanent)
            elif event == "cast" and spell:
                if ability.event == "cast_spell" and spell.kind == "spell":
                    resolve_effect(player, opponent, permanent.card, ability, turn, events, permanent)
                if (ability.event == "cast_noncreature3" and spell.kind != "creature" and isinstance(spell.cost, tuple)
                        and spell.cost[0] + len(spell.cost[1]) >= 3):
                    resolve_effect(player, opponent, permanent.card, ability, turn, events, permanent)
            elif event == "end" and ability.event == "end_loss4" and max(player.life_lost, opponent.life_lost if opponent else 0) >= 4:
                resolve_effect(player, opponent, permanent.card, ability, turn, events, permanent)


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
        friendly = ability.target == "friendly"
        owner = player if friendly else opponent
        if not owner:
            return []
        candidates = [p for p in owner.board if not p.has("hexproof") or friendly]
        if ability.target in {"creature", "target creature", "any target", "friendly"}:
            return [p for p in candidates if p.is_creature]
        if ability.target in {"artifact", "enchantment", "artifact or enchantment"}:
            return [p for p in candidates if set(p.card.types) & set(ability.target.split(" or "))]
        return []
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
    if ability.action == "recover_unit":
        return any(card.kind == "unit" and ability.target not in card.name.casefold() and set(card.traits) & set(ability.traits) for card in player.graveyard)
    if ability.action == "revive_unit":
        return len(player.board) < 6 and any(card.kind == "unit" and card.level <= ability.limit and gundam_can_pay(player, card) for card in player.graveyard)
    if ability.action == "ready_resource":
        return bool(source and player.resource_spent and set(source.card.traits) & set(ability.traits))
    if ability.action == "active_target":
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
    if permanent.card.leader:
        owner.command.append(replace(permanent.card, cost=(permanent.card.cost[0] + 2, permanent.card.cost[1])))
    elif not permanent.card.token:
        if bounce:
            owner.hand.append(permanent.card)
        elif not exile:
            owner.graveyard.append(permanent.card)
    if permanent.pilot:
        owner.graveyard.append(permanent.pilot)
    for ability in permanent.card.abilities:
        if ability.event == "leaves" or dies and ability.event == "dies":
            resolve_effect(owner, opponent, permanent.card, ability, turn, events, permanent)


def trigger_permanent(player, opponent, permanent, event, turn, events, battling=()):
    for card in (permanent.card, permanent.pilot):
        if card is None:
            continue
        for ability in card.abilities:
            if ability.event == event:
                resolve_effect(player, opponent, card, ability, turn, events, permanent, battling=battling)


def deploy_base(player, opponent, card, turn, events):
    if player.base_card:
        player.graveyard.append(player.base_card)
    player.base_card = card
    player.base_health = card.health
    for ability in card.abilities:
        if ability.event == "enter":
            resolve_effect(player, opponent, card, ability, turn, events)


def resolve_effect(player, opponent, card, ability, turn, events, source=None, battling=()):
    if defeated(player) or defeated(opponent) or not effect_available(player, opponent, ability, source, battling):
        return False
    action, amount = ability.action, ability.amount
    if action == "burst_deploy" and not (card.kind == "base" or card.kind == "unit" and len(player.board) < 6):
        return False
    targets = candidates_for(player, opponent, ability, battling) if action in {"damage", "destroy", "exile", "bounce", "rest", "ap", "counter"} else []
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
    elif action == "damage":
        if target and ability.target not in {"each opponent", "target opponent"}:
            target.damage += amount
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
        if ability.duration == "battle": target.battle_ap += amount
        else: target.turn_ap += amount
    elif action == "counter":
        chosen = source if ability.target == "source" else target
        if chosen: chosen.counters += amount
    elif action == "counter_all":
        for permanent in player.board:
            if permanent.is_creature: permanent.counters += amount
    elif action == "draw_multicolored":
        draw_by_effect(player,opponent,sum(len(p.card.colors)>1 for p in player.board),turn,events)
    elif action == "token_multicolored":
        count=sum(len(p.card.colors)>1 for p in player.board)
        for _ in range(count):
            player.board.append(Permanent(Card("Robot Token","creature",power=2,health=2,token=True,types=("artifact","creature")),turn,tapped=True))
    elif action == "ramp":
        land = next((c for c in player.library if c.basic_land), None)
        if land:
            player.library.remove(land); player.rng.shuffle(player.library)
            player.board.append(Permanent(land, turn, bool(ability.extra) or land.tapped))
            events.append("Aceleración: " + land.name)
    elif action in {"treasure", "token"}:
        for _ in range(amount):
            made = Card("Treasure", "permanent", mana="BGRUW", token=True, consumable=True) if action == "treasure" else Card(ability.target.title()+" Token", "creature", power=ability.extra, health=ability.limit, token=True)
            player.board.append(Permanent(made, turn, tapped=ability.duration == "tapped"))
    elif action == "shield_to_hand":
        if player.shields: player.hand.append(player.shields.pop())
    elif action == "recover_unit":
        recovered=next(c for c in player.graveyard if c.kind == "unit" and ability.target not in c.name.casefold() and set(c.traits) & set(ability.traits))
        player.graveyard.remove(recovered); player.hand.append(recovered)
        events.append("Recupera: " + recovered.name)
    elif action == "revive_unit":
        revived=max((c for c in player.graveyard if c.kind == "unit" and c.level <= ability.limit and gundam_can_pay(player,c)),key=lambda c:(c.power,c.health))
        gundam_pay(player,revived.cost); player.graveyard.remove(revived)
        permanent=Permanent(revived,turn); player.board.append(permanent)
        events.append("Despliega desde trash: " + revived.name)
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
    for permanent in player.board:
        permanent.tapped = False
        permanent.damage = 0
    if turn != 1 or not player.first:
        draw(player)
        if not player.exhausted:
            board_trigger(player, opponent, "draw_card", turn, events)
    if player.exhausted:
        return 0, 0, 0, 0
    lands = [card for card in player.hand if card.kind == "land"]
    if lands:
        current = set().union(*(set(p.card.mana) for p in player.board))
        land = max(lands, key=lambda card: (bool(card.mana), len(set(card.mana) - current), not card.tapped, len(card.mana)))
        player.hand.remove(land)
        permanent = Permanent(land, turn, land.tapped)
        player.board.append(permanent)
        events.append("Tierra: " + land.name)
        trigger_permanent(player, opponent, permanent, "enter", turn, events)
    else:
        player.land_misses += 1

    floating = []

    def available():
        slots = [(None, color) for color in floating]
        for permanent in player.board:
            if not permanent.tapped and permanent.card.mana and (not permanent.is_creature or permanent.turn < turn or permanent.has("haste")):
                slots.extend([(permanent, permanent.card.mana)] * permanent.card.mana_count)
        return sorted(slots, key=lambda entry: (entry[0] is not None, len(entry[1]), entry[1]))

    spent, played = 0, 0
    while not defeated(player) and not defeated(opponent) and not player.limited:
        sources = available()
        signature = tuple(color for _, color in sources)
        choices = [(card, payment(signature, card.cost)) for card in player.hand + player.command
                   if (card.kind in {"creature", "permanent"} and not card.aura or card.kind=="spell" and card.abilities and not card.unmodeled
                       and all(effect_available(player, opponent, ability) for ability in card.abilities if ability.event == "cast"))
                   and (not card.unique or not any(p.card.name == card.name for p in player.board))]
        choices = [(card, cost) for card, cost in choices if cost is not None]
        if not choices:
            break
        card, pay = max(choices, key=lambda item: (bool(item[0].mana), any(a.action in {"ramp", "treasure"} for a in item[0].abilities), len(item[1]), item[0].power, item[0].leader))
        used = Counter(id(sources[index][0]) for index in pay if sources[index][0] is not None)
        tapped = set()
        for index in pay:
            permanent, color = sources[index]
            if permanent is None:
                floating.remove(color)
            elif id(permanent) not in tapped:
                tapped.add(id(permanent)); permanent.tapped = True
                floating.extend([color] * (permanent.card.mana_count - used[id(permanent)]))
                if permanent.card.consumable:
                    player.board.remove(permanent)
        (player.command if card in player.command else player.hand).remove(card)
        player.commander_played |= card.leader
        events.append("Lanza: " + card.name)
        spent += len(pay); played += 1
        board_trigger(player, opponent, "cast", turn, events, spell=card)
        if defeated(player) or defeated(opponent) or player.limited:
            break
        if card.kind == "spell":
            for ability in card.abilities:
                if ability.event == "cast": resolve_effect(player, opponent, card, ability, turn, events)
            player.graveyard.append(card)
        else:
            permanent = Permanent(card, turn); player.board.append(permanent)
            track_combo(player); trigger_permanent(player, opponent, permanent, "enter", turn, events)
    if not defeated(player) and not defeated(opponent) and not player.limited:
        station_actions(player,turn,events)
    signature = tuple(color for _, color in available())
    playable = sum(card.kind == "spell" and payment(signature, card.cost) is not None for card in player.hand)
    resources = sum(p.card.mana_count for p in player.board if p.card.mana)
    return resources, spent, played, playable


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


def gundam_turn(player, turn, events, opponent=None):
    draw(player)
    if player.exhausted:
        return 0, 0, 0, 0
    for permanent in player.board:
        permanent.tapped = False
    player.resource = min(10, player.resource + 1)
    player.resource_spent = 0
    player.resource_paid = 0
    played = 0
    while not defeated(player) and not defeated(opponent) and not player.limited:
        activate_gundam(player, opponent, turn, events)
        unpaired = [p for p in player.board if not p.pilot]
        choices = [card for card in player.hand if gundam_can_pay(player, card)
                   and (card.kind == "unit" and card.health > 0 and len(player.board) < 6 or
                        card.kind == "pilot" and unpaired or card.kind == "base" and card.health > player.base_health)]
        choices += gundam_command_choices(player, opponent, "main")
        if not choices:
            break
        card = max(choices, key=lambda c: (c.kind == "pilot" and any(links(p.card, c) for p in unpaired), c.kind == "unit", c.cost, c.power))
        played += 1
        if card.kind == "command":
            play_gundam_command(player, opponent, card, "main", turn, events); continue
        player.hand.remove(card); gundam_pay(player, card.cost)
        events.append("Juega: " + card.name)
        if card.kind == "unit":
            permanent = Permanent(card, turn); player.board.append(permanent)
            trigger_permanent(player, opponent, permanent, "enter", turn, events)
        elif card.kind == "pilot":
            target = max(unpaired, key=lambda p: (links(p.card, card), p.turn == turn, p.power))
            target.pilot = card; target.linked = links(target.card, card)
            trigger_permanent(player, opponent, target, "paired", turn, events)
            if target.linked:
                player.effect_counts["Unidad + piloto · vínculo"] += 1
                events.append(f"Vínculo: {target.card.name} + {card.name}")
                trigger_permanent(player, opponent, target, "linked", turn, events)
        else:
            deploy_base(player, opponent, card, turn, events)
    playable = sum(card.kind == "command" and gundam_can_pay(player, card) for card in player.hand)
    return player.resource + int(player.ex), player.resource_paid, played, playable


def eligible_attackers(player, turn):
    return [p for p in player.board if (p.card.kind == "unit" or p.is_creature) and not p.tapped and p.power > 0 and
            (p.turn < turn or p.has("haste") or p.linked)]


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
            (p.damage >= p.health or p.lethal_touch) and not p.has("indestructible")]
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
        if attacker not in player.board or defeated(player) or defeated(opponent): continue
        attack += attacker.power
        if opponent is None:
            continue
        if player.deck.game == "mtg":
            blockers = [p for p in opponent.board if p.is_creature and not p.tapped and id(p) not in used_blockers and
                        (not attacker.has("flying") or p.has("flying") or p.has("reach"))]
            promising = [p for p in blockers if p.health > attacker.power or p.power >= attacker.health or p.has("deathtouch") or opponent.life <= attacker.power]
            blocker = max(promising, key=lambda p: (p.power >= attacker.health, p.health > attacker.power, p.power), default=None)
            if blocker:
                used_blockers.add(id(blocker)); events.append(f"Combate: {attacker.card.name} / {blocker.card.name}")
            else:
                events.append(f"Daño directo: {attacker.power}")
            magic_combat_damage(player, opponent, attacker, blocker, turn, events)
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
                elif blocker is None:
                    destroyed = gundam_shield_damage(player, opponent, attacker.power, turn, events, direct=True, suppression=attacker.has("suppression"))
                    if destroyed and attacker in player.board:
                        trigger_permanent(player,opponent,attacker,"shield_destroyed",turn,events)
            for side in (player, opponent):
                for permanent in side.board: permanent.battle_ap = 0
        if defeated(opponent) or defeated(player) or player.limited: break
    # Magic combat damage clears at end of turn. Gundam damage persists.
    if player.deck.game == "mtg":
        for side in (player, opponent):
            if side:
                for permanent in side.board:
                    permanent.damage = 0; permanent.lethal_touch = False
    return attack


def take_turn(player, opponent, turn):
    events = []
    previous_played = player.total_played
    player.life_lost = 0
    if opponent: opponent.life_lost = 0
    if player.deck.game == "mtg":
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
    else:
        for permanent in player.board:
            repaired = min(permanent.damage, permanent.magnitude("repair"))
            if repaired:
                permanent.damage -= repaired
                player.effect_counts[f"{permanent.card.name} · repair"] += 1
                events.append(f"Repair {repaired}: {permanent.card.name}")
        for side in (player, opponent):
            if side:
                for permanent in side.board: permanent.turn_ap = 0; permanent.active_target_level = 0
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


def summarize(deck, totals, games, example, virtual_resources):
    aggregate = [{"turn": i + 1, "samples": count, **{key: round(sums[key] / count, 2) if count else None for key in METRICS}}
                 for i, (count, sums) in enumerate(totals["turns"])]
    all_cards = deck.cards + deck.leaders
    coverage = Counter(all_cards)
    unsupported = sum(card.kind == "unknown" or card.aura or bool(card.unmodeled) or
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
            "coverage": [{"name":card.name,"copies":qty,"effects":[effects.describe(a) for a in card.abilities],
                          "keywords":list(card.keywords)+([f"Station ({card.station_threshold} cargas)"] if card.station_threshold else [])+[f"{word} ({threshold}+ cargas)" for threshold,word in card.station_keywords],"unmodeled":list(card.unmodeled) + (["Aura: anexar a objetivo"] if card.aura else [])}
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
        notes.append("Magic: robo, daño, ganancia/pérdida de vida, eliminación, fichas sencillas, maná y aceleración, disparos de entrada/muerte/lanzamiento, Station de naves que se convierten en criaturas y el combo de ganancia/pérdida de vida recíproca. Se modelan palabras clave básicas de combate, un bloqueo por atacante y comandante en 1 contra 1. Quedan pendientes las Auras, cambios de cara, pila de respuestas, costes alternativos, daño de comandante y multijugador.")
    else:
        notes.append("Gundam: recursos y nivel, Main y Action con efectos reconocidos, Burst de escudos destruidos, Deploy, When Paired, Attack, vínculos y habilidades impresas de combate como Repair, Breach, First Strike, High-Maneuver y Suppression. Quedan pendientes las condiciones, pilas de efectos y habilidades específicas no identificadas, así como el sideboard.")
    return {"model": MODEL, "mode": mode, "game": deck["game"], "games": games, "turn_limit": turns, "seed": seed,
            "position": position, "mulligan": mulligan, "fingerprint": fingerprint, "notes": notes,
            "results": [summarize(d, a, games, sample, virtual_resources) for d, a, sample in zip(variants, aggregates, examples)],
            "outcomes": {"first_deck": wins[0], "second_deck": wins[1], "unfinished": wins[None]} if mode == "duel" else None,
            "changes": [{"remove": c["remove"], "add": c["add"], "reason": c["reason"]} for c in changes]}
