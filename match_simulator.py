"""Reproducible early-game and simplified combat simulations using local decks."""

from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
import random
import re

import deck_optimizer as optimizer
import deck_validation as rules


MODEL = "0.6.0-alpha.1"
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


def compile_card(game, entry):
    card = entry["card"]
    name = entry["name"]
    leader = rules.section(entry) == "commander"
    if not card:
        return Card(name, "unknown", leader=leader)
    if game == "mtg":
        face = rules.front(card)
        type_line = (face.get("type_line") or "").split("—")[0]
        oracle = face.get("oracle_text") or ""
        keywords = set(card.get("keywords") or [])
        produced = "".join(sorted(COLORS.intersection(card.get("produced_mana") or [])))
        if "Land" in type_line:
            return Card(name, "land", mana=produced, tapped=bool(re.search(r"enters(?: the battlefield)? tapped", oracle, re.I)))
        cost = mana_cost(face.get("mana_cost", card.get("mana_cost")))
        # Only one-mana tap abilities with no other activation cost; restrictions on complex
        # effects, tokens, conditional acceleration and alternative spell costs are excluded.
        mana = produced if ("Artifact" in type_line or "Creature" in type_line) and re.search(
            r"^\{T\}: Add (?:\{[WUBRGC]\}|one mana of any (?:color|type))\.?$", oracle, re.M | re.I) else ""
        power, health = integer(face.get("power")), integer(face.get("toughness"))
        kind = "creature" if "Creature" in type_line and power is not None and health else "permanent" if "Artifact" in type_line or "Enchantment" in type_line else "spell"
        return Card(name, kind, cost, power=power or 0, health=health or 0, mana=mana,
                    haste="Haste" in keywords, flying="Flying" in keywords, reach="Reach" in keywords,
                    vigilance="Vigilance" in keywords, leader=leader, unique="Legendary" in type_line)
    kind = str(card.get("type", "")).lower()
    cost, level = integer(card.get("cost")), integer(card.get("lv"))
    traits = card.get("trait") or card.get("traits") or []
    if isinstance(traits, str):
        traits = re.findall(r"\(([^)]+)\)", traits) or [traits]
    return Card(name, kind, cost if level is not None else None, level or 0,
                integer(card.get("ap")) or 0, integer(card.get("hp")) or 0,
                blocker="<Blocker>" in (card.get("effect") or ""),
                link=(card.get("link") or "").casefold(), traits=tuple(str(t).casefold() for t in traits))


@dataclass
class Permanent:
    card: Card
    turn: int
    tapped: bool = False
    damage: int = 0
    pilot: Card = None
    linked: bool = False

    @property
    def power(self):
        return self.card.power + (self.pilot.power if self.pilot else 0)

    @property
    def health(self):
        return self.card.health + (self.pilot.health if self.pilot else 0)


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
    for entry in entries:
        qty = entry["quantity"]
        section = rules.section(entry)
        if qty <= 0 or section not in ("main", "commander"):
            continue
        compiled = compile_card(deck["game"], entry)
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
    resource: int = 0
    ex: bool = False
    first_play: int = 0
    total_played: int = 0
    land_misses: int = 0
    commander_played: bool = False
    exhausted: bool = False
    trace: list = field(default_factory=list)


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
                  first, redraws, [c.name for c in hand], initial_keep, shields=shields, ex=deck.game == "gun" and not first)


def draw(player):
    if player.library:
        player.hand.append(player.library.pop(0))
    else:
        player.exhausted = True
    if player.deck.game == "gun" and not player.library:
        player.exhausted = True


def magic_turn(player, turn, events):
    if turn != 1 or not player.first:
        draw(player)
    if player.exhausted:
        return 0, 0, 0, 0
    for permanent in player.board:
        permanent.tapped = False
        permanent.damage = 0
    lands = [card for card in player.hand if card.kind == "land"]
    if lands:
        current = set().union(*(set(p.card.mana) for p in player.board))
        land = max(lands, key=lambda card: (bool(card.mana), len(set(card.mana) - current), not card.tapped, len(card.mana)))
        player.hand.remove(land)
        player.board.append(Permanent(land, turn, land.tapped))
        events.append("Tierra: " + land.name)
    else:
        player.land_misses += 1

    def available():
        return sorted((p for p in player.board if not p.tapped and p.card.mana and
                       (p.card.kind != "creature" or p.turn < turn or p.card.haste)), key=lambda p: (len(p.card.mana), p.card.mana))

    spent, played = 0, 0
    while True:
        sources = available()
        signature = tuple(p.card.mana for p in sources)
        choices = [(card, payment(signature, card.cost)) for card in player.hand + player.command
                   if card.kind in {"creature", "permanent"} and (not card.unique or not any(p.card.name == card.name for p in player.board))]
        choices = [(card, cost) for card, cost in choices if cost is not None]
        if not choices:
            break
        card, pay = max(choices, key=lambda item: (bool(item[0].mana), len(item[1]), item[0].power, item[0].leader))
        for index in pay:
            sources[index].tapped = True
        (player.command if card.leader else player.hand).remove(card)
        player.board.append(Permanent(card, turn))
        player.commander_played |= card.leader
        events.append("Lanza: " + card.name)
        spent += len(pay); played += 1
    signature = tuple(p.card.mana for p in available())
    playable = sum(card.kind == "spell" and payment(signature, card.cost) is not None for card in player.hand)
    resources = sum(bool(p.card.mana) for p in player.board)
    return resources, spent, played, playable


def gundam_turn(player, turn, events):
    draw(player)
    if player.exhausted:
        return 0, 0, 0, 0
    for permanent in player.board:
        permanent.tapped = False
    player.resource = min(10, player.resource + 1)
    budget = player.resource + int(player.ex)
    spent, played = 0, 0
    while True:
        unpaired = [p for p in player.board if not p.pilot]
        choices = [card for card in player.hand if card.cost is not None and card.level <= player.resource + int(player.ex) and card.cost <= budget - spent
                   and (card.kind == "unit" and card.health > 0 and len(player.board) < 6 or
                        card.kind == "pilot" and unpaired or card.kind == "base" and card.health > player.base_health)]
        if not choices:
            break
        card = max(choices, key=lambda c: (c.kind == "pilot" and any(links(p.card, c) for p in unpaired), c.kind == "unit", c.cost, c.power))
        player.hand.remove(card)
        spent += card.cost; played += 1
        if card.kind == "unit":
            player.board.append(Permanent(card, turn))
        elif card.kind == "pilot":
            target = max(unpaired, key=lambda p: (links(p.card, card), p.turn == turn, p.power))
            target.pilot = card; target.linked = links(target.card, card)
        else:
            player.base_health = card.health
        events.append("Juega: " + card.name)
        if player.ex and spent > player.resource:
            # EX resource is removed after it is used; it cannot refresh next turn.
            player.ex = False
    playable = sum(card.kind == "command" and card.cost is not None and card.level <= player.resource + int(player.ex) and card.cost <= budget - spent for card in player.hand)
    return player.resource + int(player.ex), spent, played, playable


def eligible_attackers(player, turn):
    return [p for p in player.board if p.card.kind in {"unit", "creature"} and not p.tapped and p.power > 0 and
            (p.turn < turn or p.card.haste or p.linked)]


def remove_dead(player):
    dead = [p for p in player.board if p.card.kind in {"unit", "creature"} and p.damage >= p.health]
    for permanent in dead:
        player.board.remove(permanent)
        if permanent.card.leader:
            player.command.append(Card(**{**permanent.card.__dict__, "cost": (permanent.card.cost[0] + 2, permanent.card.cost[1])}))


def combat(player, opponent, turn, events):
    attack = 0
    used_blockers = set()
    for attacker in eligible_attackers(player, turn):
        if attacker not in player.board:
            continue
        if not attacker.card.vigilance:
            attacker.tapped = True
        attack += attacker.power
        if opponent is None:
            continue
        if player.deck.game == "mtg":
            blockers = [p for p in opponent.board if p.card.kind == "creature" and not p.tapped and id(p) not in used_blockers and
                        (not attacker.card.flying or p.card.flying or p.card.reach)]
            promising = [p for p in blockers if p.health > attacker.power or p.power >= attacker.health or opponent.life <= attacker.power]
            blocker = max(promising, key=lambda p: (p.power >= attacker.health, p.health > attacker.power, p.power), default=None)
        else:
            targets = [p for p in opponent.board if p.tapped and attacker.power >= p.health - p.damage]
            guards = [p for p in opponent.board if p.card.blocker and not p.tapped]
            blocker = max(targets, key=lambda p: p.power, default=None)
            if blocker is None and guards:
                blocker = max(guards, key=lambda p: (p.health - p.damage > attacker.power, p.power))
                blocker.tapped = True
        if blocker:
            used_blockers.add(id(blocker))
            attacker.damage += blocker.power; blocker.damage += attacker.power
            events.append(f"Combate: {attacker.card.name} / {blocker.card.name}")
            remove_dead(player); remove_dead(opponent)
        elif player.deck.game == "mtg":
            opponent.life -= attacker.power
            events.append(f"Daño directo: {attacker.power}")
            if opponent.life <= 0:
                break
        elif opponent.base_health > 0:
            opponent.base_health = max(0, opponent.base_health - attacker.power)
            events.append("Ataca la base")
        elif opponent.shields:
            opponent.shields.pop()
            events.append("Destruye un escudo")
        else:
            opponent.life = 0
            break
    # Magic combat damage clears at end of turn. Gundam damage persists.
    if player.deck.game == "mtg":
        for side in (player, opponent):
            if side:
                for permanent in side.board:
                    permanent.damage = 0
    return attack


def take_turn(player, opponent, turn):
    events = []
    if player.deck.game == "mtg":
        resources, spent, played, playable = magic_turn(player, turn, events)
    else:
        resources, spent, played, playable = gundam_turn(player, turn, events)
    if played and not player.first_play:
        player.first_play = turn
    player.total_played += played
    attack = 0 if player.exhausted else combat(player, opponent, turn, events)
    units = [p for p in player.board if p.card.kind in {"unit", "creature"}]
    if len(player.hand) > (7 if player.deck.game == "mtg" else 10):
        del player.hand[7 if player.deck.game == "mtg" else 10:]
    defense = player.life if player.deck.game == "mtg" else len(player.shields)
    record = {"turn": turn, "resources": resources, "spent": spent, "played": played, "hand": len(player.hand),
              "board": len(units), "power": sum(p.power for p in units), "linked": sum(p.linked for p in units),
              "attack": attack, "defense": defense, "playable": playable, "events": events}
    player.trace.append(record)


def run_match(decks, seed, turns, first, mulligan, duel):
    players = [prepare(deck, random.Random(seed + i if duel else seed), first if i == 0 or not duel else not first, mulligan) for i, deck in enumerate(decks)]
    order = players if first or not duel else list(reversed(players))
    winner = None
    for turn in range(1, turns + 1):
        for player in order:
            if player.exhausted:
                continue
            opponent = next((p for p in players if p is not player), None) if duel else None
            take_turn(player, opponent, turn)
            if duel and (player.exhausted or opponent.life <= 0):
                winner = players.index(opponent if player.exhausted else player)
                break
        if winner is not None:
            break
    return players, winner


def summarize(deck, totals, games, example, virtual_resources):
    aggregate = [{"turn": i + 1, "samples": count, **{key: round(sums[key] / count, 2) if count else None for key in METRICS}}
                 for i, (count, sums) in enumerate(totals["turns"])]
    unsupported = sum(card.kind in {"spell", "command", "unknown"} or card.kind == "land" and not card.mana or
                      card.kind != "land" and card.cost is None for card in deck.cards + deck.leaders)
    return {"name": deck.name, "validation": deck.validation, "profile": deck.profile, "unidentified": deck.unidentified,
            "unsupported_copies": unsupported,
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
                   "commander": 0, "missed": 0, "attack": 0, "turns": [(0, Counter()) for _ in range(turns)]} for _ in variants]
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
            for row in player.trace:
                at = row["turn"] - 1
                count, sums = total["turns"][at]
                sums.update({key: row[key] for key in METRICS}); total["turns"][at] = (count + 1, sums)
            if index == 0:
                examples.append({"first": player.first, "opening": player.opening, "mulligans": player.mulligans, "trace": player.trace})
    notes = ["Modelo experimental: simula desarrollo de recursos y combate básico con decisiones automáticas reproducibles. No ejecuta el texto completo de las cartas, combos, efectos disparados ni respuestas del rival.",
             "Los porcentajes describen únicamente esta simulación. Las partidas sin vencedor al límite se cuentan como inconclusas y no como empates reglamentarios."]
    if deck["game"] == "mtg":
        notes.append("Magic: mana de colores, un descenso de tierra por turno, permanentes, criaturas, bloqueo único, habilidades básicas de combate y zona de comandante 1 contra 1. Se omiten daño de comandante, multi-bloqueo, costes alternativos, efectos de hechizos y Commander multijugador. Mulligan automático opcional de una vez con regla London.")
    else:
        notes.append("Gundam: 5 cartas iniciales, 6 escudos, base EX, recursos por turno, recurso EX del segundo jugador, unidades, pilotos, vínculos y bloqueo básico. Se omiten efectos de comandos, Burst, habilidades de carta, reglas especiales y sideboard.")
    return {"model": MODEL, "mode": mode, "game": deck["game"], "games": games, "turn_limit": turns, "seed": seed,
            "position": position, "mulligan": mulligan, "fingerprint": fingerprint, "notes": notes,
            "results": [summarize(d, a, games, sample, virtual_resources) for d, a, sample in zip(variants, aggregates, examples)],
            "outcomes": {"first_deck": wins[0], "second_deck": wins[1], "unfinished": wins[None]} if mode == "duel" else None,
            "changes": [{"remove": c["remove"], "add": c["add"], "reason": c["reason"]} for c in changes]}
