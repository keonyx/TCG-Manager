"""Compile explicitly supported card abilities into deterministic simulation rules.

An unmatched clause is reported as unmodeled. In particular, a spell with an
unrecognized instruction is not cast as if the other instructions were the whole spell.
"""

from dataclasses import dataclass, replace
import re


NUMBER = r"(a|an|one|two|three|four|five|six|seven|eight|nine|ten|\d+)"
WORDS = dict(zip("one two three four five six seven eight nine ten".split(), range(1, 11)))
WORDS.update(a=1, an=1)
MAGIC_KEYWORDS = frozenset({"flying", "reach", "haste", "vigilance", "lifelink", "deathtouch", "first strike",
                            "double strike", "trample", "indestructible", "hexproof"})


@dataclass(frozen=True)
class Ability:
    event: str
    action: str
    amount: int = 0
    extra: int = 0
    target: str = ""
    limit: int = 0
    traits: tuple = ()
    duration: str = ""
    require_charges: int = 0
    condition: str = ""
    mana_cost: str = ""
    tap_cost: bool = False
    sacrifice: str = ""
    life_cost: int = 0


def describe(ability):
    trigger = {"cast":"Al resolver el hechizo", "enter":"Al entrar / Deploy", "dies":"Al morir / Destroyed", "leaves":"Al salir",
               "draw_card":"Al robar", "cast_spell":"Al lanzar instantáneo o conjuro", "cast_noncreature3":"Al lanzar no criatura de valor ≥3",
               "life_gain":"Al ganar vida", "opponent_loss":"Al perder vida el rival", "end_loss4":"Fin de turno con pérdida ≥4 de vida",
               "main":"Main", "action":"Action", "burst":"Burst", "paired":"When Paired", "linked":"When Linked", "attack":"Attack",
               "activate_main":"Activate Main", "shield_destroyed":"Al destruir escudo o base"}.get(ability.event, ability.event)
    action = {"draw":"Robar", "draw_discard":"Robar y descartar", "draw_putback":"Robar y devolver al mazo", "discard_draw":"Descartar y robar",
              "gain_life":"Ganar vida", "lose_life":"Perder vida", "opponent_loses":"El rival pierde vida", "gain_from_loss":"Ganar la vida que pierde el rival",
              "drain_from_gain":"El rival pierde la vida ganada", "damage":"Infligir daño", "destroy":"Destruir", "exile":"Exiliar", "bounce":"Devolver a la mano",
              "rest":"Girar unidad", "ap":"Modificar AP", "counter":"Contador +1/+1", "ramp":"Buscar tierra básica", "treasure":"Crear Tesoro",
              "token":"Crear ficha", "burst_hand":"Añadir a la mano", "burst_deploy":"Desplegar", "shield_to_hand":"Añadir escudo a mano",
              "recover_unit":"Recuperar unidad de trash", "revive_unit":"Desplegar unidad de trash", "ready_resource":"Activar recurso",
              "active_target":"Atacar unidad activa", "token_multicolored":"Crear Robot por cada permanente multicolor",
              "draw_multicolored":"Robar por cada permanente multicolor", "counter_all":"Contadores +1/+1 en criaturas"}.get(ability.action, ability.action)
    trigger={"activated":"Habilidad activada","land_enter":"Landfall","creature_enter":"Al entrar criatura propia","other_creature_enter":"Al entrar otra criatura propia","any_creature_enter":"Al entrar criatura","other_creature_dies":"Al morir otra criatura propia","upkeep":"Mantenimiento","own_end":"Fin del turno propio","cast_noncreature":"Al lanzar no criatura","cast_second":"Segundo hechizo del turno","cast_artifact":"Al lanzar artefacto","end_opponent_loss3":"Fin de turno con pérdida rival ≥3"}.get(ability.event,trigger)
    action={"counter_spell":"Contrarrestar hechizo","destroy_all":"Destruir grupo de permanentes","modal_sweep":"Elegir limpieza de mesa","reanimate":"Regresar del cementerio al campo","recover":"Recuperar del cementerio","recover_top":"Recuperar a la parte superior","blink":"Exiliar y regresar","mill":"Moler cartas","charge":"Contador de carga","pump":"Modificar fuerza/resistencia","cultivate":"Buscar dos tierras básicas","token_lands":"Crear Plantas por tierras","earthbend":"Tierra criatura Earthbend","untap":"Enderezar","impulse_upgrade":"Cambiar Impulse desde trash","gundam_sweep":"Daño a unidades de AP limitado","minerva_filter":"Escudo y selección del mazo","grant_first_strike":"Otorgar First Strike"}.get(ability.action,action)
    amount = f" {ability.amount}" if ability.amount else ""
    extra = f" / {ability.extra}" if ability.extra and ability.action in {"draw_discard","draw_putback","discard_draw"} else ""
    required = f" · {ability.require_charges}+ cargas" if ability.require_charges else ""
    cost = f" · coste {ability.mana_cost or ''}{' {T}' if ability.tap_cost else ''}{' sacrificar' if ability.sacrifice else ''}{' '+str(ability.life_cost)+' vidas' if ability.life_cost else ''}" if ability.event=="activated" else ""
    return f"{trigger} · {action}{amount}{extra}{required}{cost}"


def number(value):
    return int(value) if value.isdecimal() else WORDS[value]


def normalize(text):
    return " ".join(str(text or "").casefold().replace("’", "'").split())


def strip_reminders(text):
    # Reminder text precedes or follows its keyword. Parentheses in card names and
    # Gundam traits are significant, so remove reminders only in Magic compilation.
    return re.sub(r"\([^()]*\)", "", text).strip()


def magic_body(body, event, name):
    body = normalize(body).rstrip(".")
    body = re.sub(r"^you may ", "", body)
    match = re.fullmatch(r"counter target (spell|instant spell|noncreature spell|creature spell|activated ability, triggered ability, or noncreature spell)", body)
    if match:
        return (Ability(event, "counter_spell", target=match[1]),)
    match = re.fullmatch(r"destroy all (creatures|artifacts and enchantments|artifacts and creatures|nonland permanents)", body)
    if match:
        return (Ability(event, "destroy_all", target=match[1]),)
    match = re.fullmatch(r"return target (creature|artifact or creature|creature or enchantment|permanent|) ?card from your graveyard (to the battlefield|to your hand|on top of your library)", body)
    if match:
        return (Ability(event, {"to the battlefield":"reanimate", "to your hand":"recover", "on top of your library":"recover_top"}[match[2]], target=match[1]),)
    match = re.fullmatch(r"exile (?:another )?target creature you control, then return (?:that card|it) to the battlefield under (?:your|its owner's) control", body)
    if match:
        return (Ability(event, "blink", target="friendly"),)
    match = re.fullmatch(r"(?:that player|each opponent|target opponent) mills? (\d+|that many) cards?", body)
    if match:
        return (Ability(event, "mill", int(match[1]) if match[1].isdigit() else 0, target="opponent"),)
    match = re.fullmatch(r"(?:put a|put (\d+)) charge counters? on (?:this (?:artifact|spacecraft|equipment)|"+re.escape(normalize(name))+r")", body)
    if match:
        return (Ability(event,"charge",int(match[1] or 1),target="source"),)
    match = re.fullmatch(r"(?:this creature|this token|"+re.escape(normalize(name))+r") gets \+(\d+)/\+(\d+) until end of turn", body)
    if match:
        return (Ability(event,"pump",int(match[1]),int(match[2]),target="source"),)
    match = re.fullmatch(r"put a \+1/\+1 counter on (?:"+re.escape(normalize(name))+r"|this (?:creature|permanent|token))", body)
    if match:
        return (Ability(event,"counter",1,target="source"),)
    if body == "search your library for up to two basic land cards, reveal those cards, put one onto the battlefield tapped and the other into your hand, then shuffle":
        return (Ability(event,"cultivate"),)
    if body == "create a 0/1 green plant creature token for each land you control":
        return (Ability(event,"token_lands",extra=0,limit=1,target="plant"),)
    if body == "put a +1/+1 counter on each plant creature you control":
        return (Ability(event,"counter_all",1,target="plant"),)
    match=re.fullmatch(r"earthbend (\d+)",body)
    if match: return (Ability(event,"earthbend",int(match[1]),target="friendly_land"),)
    if body in {"untap this artifact","untap this creature"}: return (Ability(event,"untap",target="source"),)
    if body == "return target basic land card from your graveyard to your hand": return (Ability(event,"recover",target="basic land"),)
    if body == "this artifact deals 1 damage to any target": return (Ability(event,"damage",1,target="any target"),)
    match = re.fullmatch(rf"(?:you )?draw {NUMBER} cards?", body)
    if match:
        return (Ability(event, "draw", number(match[1])),)
    match = re.fullmatch(rf"(?:you )?draw {NUMBER} cards?(?: and (?:you )?lose |\. you lose )(\d+) life", body)
    if match:
        return (Ability(event, "draw", number(match[1])), Ability(event, "lose_life", int(match[2])))
    match = re.fullmatch(rf"(?:you )?draw {NUMBER} cards?, then discard {NUMBER} cards?", body)
    if match:
        return (Ability(event, "draw_discard", number(match[1]), number(match[2])),)
    match = re.fullmatch(rf"draw {NUMBER} cards?, then put {NUMBER} cards? from your hand on top of your library in any order", body)
    if match:
        return (Ability(event, "draw_putback", number(match[1]), number(match[2])),)
    match = re.fullmatch(r"you gain (\d+) life and draw (a|an|one|two|three|\d+) cards?", body)
    if match:
        return (Ability(event, "gain_life", int(match[1])), Ability(event, "draw", number(match[2])))
    match = re.fullmatch(r"(?:you )?gain (\d+) life", body)
    if match:
        return (Ability(event, "gain_life", int(match[1])),)
    match = re.fullmatch(r"(?:you )?lose (\d+) life", body)
    if match:
        return (Ability(event, "lose_life", int(match[1])),)
    match = re.fullmatch(r"(?:target|each) opponent loses (\d+) life(?: and you gain (\d+) life)?", body)
    if match:
        effect = Ability(event, "opponent_loses", int(match[1]))
        return (effect, Ability(event, "gain_life", int(match[2]))) if match[2] else (effect,)
    match = re.fullmatch(r"(?:destroy|exile) (?:up to one )?target (creature|artifact or enchantment|artifact|enchantment)", body)
    if match:
        return (Ability(event, "exile" if body.startswith("exile") else "destroy", target=match[1]),)
    match = re.fullmatch(r"return target creature to its owner's hand", body)
    if match:
        return (Ability(event, "bounce", target="creature"),)
    match = re.fullmatch(r"(?:" + re.escape(normalize(name.split(",")[0])) + r"|" + re.escape(normalize(name)) + r"|this creature|it) deals (\d+) damage to (any target|target creature|each opponent|target opponent)(?: and you gain (\d+) life)?", body)
    if match:
        damage = Ability(event, "damage", int(match[1]), target=match[2])
        return (damage, Ability(event, "gain_life", int(match[3]))) if match[3] else (damage,)
    match = re.fullmatch(rf"put {NUMBER} \+1/\+1 counters? on (this creature|target creature(?: you control)?|up to one target creature you control)(?:\. draw a card)?", body)
    if match:
        counter = Ability(event, "counter", number(match[1]), target="source" if match[2] == "this creature" else "friendly")
        return (counter, Ability(event, "draw", 1)) if body.endswith(". draw a card") else (counter,)
    if body == "put a +1/+1 counter on each creature you control":
        return (Ability(event,"counter_all",1),)
    if body == "create a tapped 2/2 colorless robot artifact creature token for each multicolored permanent you control":
        return (Ability(event,"token_multicolored"),)
    if body == "draw a card for each multicolored permanent you control":
        return (Ability(event,"draw_multicolored"),)
    match = re.fullmatch(r"(?:you may )?search your library for a basic land card, put it onto the battlefield( tapped)?(?:, then shuffle|\. then shuffle)", body)
    if match:
        return (Ability(event, "ramp", extra=int(bool(match[1]))),)
    match = re.fullmatch(rf"create {NUMBER} treasures?(?: tokens?)?", body)
    if match:
        return (Ability(event, "treasure", number(match[1])),)
    match = re.fullmatch(rf"create {NUMBER}( tapped)? (\d+)/(\d+) (?:white|blue|black|red|green|colorless|green and white|red and green) (.+?) creature tokens?", body)
    if match:
        return (Ability(event, "token", number(match[1]), int(match[3]), target=match[5], limit=int(match[4]), duration="tapped" if match[2] else ""),)
    if body == "you gain that much life" and event == "opponent_loss":
        return (Ability(event, "gain_from_loss"),)
    if body == "target opponent loses that much life" and event == "life_gain":
        return (Ability(event, "drain_from_gain"),)
    return ()


def magic_abilities(oracle, name, kind, station_threshold=0):
    abilities, unsupported, keywords, station_keywords = [], [], set(), []
    if normalize(oracle) == "choose one — • destroy all creatures. • destroy all artifacts and enchantments.":
        return (Ability("cast", "modal_sweep"),), (), keywords, ()
    required = 0
    short = normalize(name.split(",")[0])
    for raw in (oracle or "").splitlines():
        text = normalize(strip_reminders(raw))
        if not text:
            continue
        if text in {"flash", "this spell can't be countered."}:
            continue
        if text == "prowess":
            abilities.append(Ability("cast_noncreature", "pump",1,1,target="source")); continue
        discount=re.fullmatch(r"(artifact|creature|noncreature|white|blue|black|red|green) spells you cast cost \{(\d+)\} less to cast\.",text)
        if discount:
            abilities.append(Ability("static","discount",int(discount[2]),target=discount[1])); continue
        static={"lands you control have \"{t}: add one mana of any color.\"":"rainbow_lands",
                "if you would gain life, you gain twice that much life instead.":"double_life",
                "your opponents can't gain life.":"prevent_gain"}
        if text in static:
            abilities.append(Ability("static",static[text])); continue
        if text == "if you control a commander, you may cast this spell without paying its mana cost.":
            continue
        if text == "as an additional cost to cast this spell, sacrifice a legendary creature or pay {2}.":
            continue
        if station_threshold and text == "station":
            continue
        threshold = re.fullmatch(r"(\d+)\+",text)
        if station_threshold and threshold:
            required=int(threshold[1]); continue
        words = {word.strip() for word in text.split(",")}
        if words and words <= MAGIC_KEYWORDS:
            if required:
                station_keywords.extend((required,word) for word in sorted(words))
            else:
                keywords.update(words)
            continue
        if re.fullmatch(r"\{t\}: add (?:\{[wubrgc]\}(?:\{[wubrgc]\}|(?: or \{[wubrgc]\})+)?|one mana of any (?:color|type)(?: in your commander's color identity)?)\.?", text):
            continue  # The simulator's mana-payment engine already handles this ability.
        if text == "this land enters tapped." or text == "this land enters the battlefield tapped.":
            continue
        if text in {"enchant land","enchant creature"}:
            continue
        if text == 'enchanted land has "{t}: add one mana of any color."':
            abilities.append(Ability("static","aura_rainbow")); continue
        if text == "enchanted creature can't attack or block.":
            abilities.append(Ability("static","aura_pacify")); continue
        # Explicit costs and recognized bodies only; mana abilities remain off the stack.
        activated=re.fullmatch(r"((?:\{[\dwubrgc]+\})+)?(?:, )?(\{t\})?(?:, )?(?:pay (\d+) life, )?(?:sacrifice (this (?:land|artifact|creature|enchantment)|a creature))?: (.+?)(?:\. activate only as a sorcery\.)?",text)
        if activated:
            compiled=magic_body(activated[5],"activated",name)
            if len(compiled)==1 and (activated[1] or activated[2] or activated[4]):
                abilities.extend(replace(a,mana_cost=(activated[1] or "").upper(),tap_cost=bool(activated[2]),sacrifice=activated[4] or "",life_cost=int(activated[3] or 0),require_charges=required) for a in compiled)
                continue
        # Ability words are descriptive; the following event carries the rules.
        text = re.sub(r"^(?:landfall|eukrasia|magecraft|shiva's aid|royal guard|revolt) — ", "", text)
        for prefix, event in ((r"whenever an opponent loses life, ", "opponent_loss"),
                              (r"whenever you gain life, ", "life_gain"),
                              (r"whenever you draw a card, ", "draw_card"),
                              (r"whenever you cast a noncreature spell, ", "cast_noncreature"),
                              (r"whenever you cast your second spell each turn, ", "cast_second"),
                              (r"whenever you cast an artifact spell, ", "cast_artifact"),
                              (r"whenever a land you control enters, ", "land_enter"),
                              (r"whenever a creature you control enters, ", "creature_enter"),
                              (r"whenever another creature you control enters, ", "other_creature_enter"),
                              (r"whenever a creature enters, ", "any_creature_enter"),
                              (r"whenever another creature you control dies, ", "other_creature_dies"),
                              (r"at the beginning of your upkeep, ", "upkeep"),
                              (r"at the beginning of your end step, ", "own_end"),
                              (r"(?:magecraft — )?whenever you cast(?: or copy)? an instant or sorcery spell, ", "cast_spell"),
                              (r"whenever you cast a noncreature spell with mana value 3 or greater, ", "cast_noncreature3"),
                              (rf"when(?:ever)? (?:this (?:creature|permanent|artifact|enchantment|land|spacecraft|aura)|{re.escape(short)}|{re.escape(normalize(name))}) enters(?: the battlefield)?, ", "enter"),
                              (rf"when (?:this (?:creature|permanent|artifact)|{re.escape(short)}|{re.escape(normalize(name))}) dies, ", "dies"),
                              (rf"whenever (?:this (?:creature|spacecraft)|{re.escape(normalize(name))}) attacks, ", "attack"),
                              (r"when this creature leaves the battlefield, ", "leaves"),
                              (r"at the beginning of each end step, if an opponent lost 3 or more life this turn, ", "end_opponent_loss3"),
                              (r"at the beginning of each end step, if a player lost 4 or more life this turn, ", "end_loss4")):
            found = re.match(prefix, text)
            if found:
                compiled = magic_body(text[found.end():], event, name)
                break
        else:
            compiled = magic_body(text, "cast", name) if kind == "spell" else ()
        if not compiled and kind == "spell" and not text.startswith(("choose ", "•", "if ")):
            clauses = [magic_body(clause, "cast", name) for clause in re.split(r"\. +", text.rstrip("."))]
            if clauses and all(clauses):
                compiled = tuple(a for clause in clauses for a in clause)
        if compiled:
            abilities.extend(replace(a,require_charges=required) for a in compiled)
        else:
            unsupported.append(raw)
    # A spell must have all its instructions represented, even if some paragraphs
    # were independently recognizable. Permanents can retain independent triggers.
    if kind == "spell" and unsupported:
        abilities = []
    return tuple(abilities), tuple(unsupported), keywords, tuple(station_keywords)


GUNDAM_TIMINGS = {"main":"main", "action":"action", "burst":"burst", "deploy":"enter",
                  "when paired":"paired", "when linked":"linked", "attack":"attack", "destroyed":"dies"}


def gundam_body(text, event):
    text = normalize(text).rstrip(".")
    if text == 'if you deploy this unit from your trash, choose 1 enemy unit that is lv.3 or lower. destroy it':
        return Ability(event,"destroy",target="enemy:level",limit=3,condition="from_trash")
    if text == '②, return this unit to the bottom of its owner\'s deck：choose 1 unit card with "impulse gundam" in its card name that is lv.4 or higher from your trash. deploy it':
        return Ability(event,"impulse_upgrade",amount=2,limit=4,target="impulse gundam")
    if text == "if there are 5 or more purple cards in your trash, deal 2 damage to all units with 5 or less ap":
        return Ability(event,"gundam_sweep",2,limit=5,condition="purple_trash5")
    if text == "add 1 of your shields to your hand. then, if it is your turn, look at the top 2 cards of your deck and return 1 to the top. place the remaining card into your trash":
        return Ability(event,"minerva_filter",1)
    if text == "rest this base：choose 1 friendly unit. it gets ap+1 during this turn":
        return Ability(event,"ap",1,target="friendly",duration="turn",condition="rest_base")
    if text == "choose 1 enemy unit that is battling one of your units that is lv.5 or higher. it gets ap-3 during this battle":
        return Ability(event,"ap",-3,target="enemy",duration="battle",condition="battle_level5")
    if text == "choose 1 of your (zaft) units with 5 or more ap. it gains <first strike> during this turn":
        return Ability(event,"grant_first_strike",target="friendly",limit=5,traits=("zaft",))
    recover = re.fullmatch(r'choose 1 \(([^)]+)\) unit card without "([^"]+)" in its card name from your trash\. add it to your hand', text)
    if recover:
        return Ability(event, "recover_unit", target=recover[2], traits=(recover[1],))
    revive = re.fullmatch(r"choose 1 unit card that is lv\.(\d+) or lower from your trash\. pay its cost to deploy it", text)
    if revive:
        return Ability(event, "revive_unit", limit=int(revive[1]))
    ready = re.fullmatch(r"if this is a \(([^)]+)\) unit, choose 1 of your resources\. set it as active", text)
    if ready:
        return Ability(event, "ready_resource", amount=1, traits=(ready[1],))
    active_target = re.fullmatch(r"during this turn, this unit may choose an active enemy unit that is lv\.(\d+) or lower as its attack target", text)
    if active_target:
        return Ability(event, "active_target", limit=int(active_target[1]))
    traits = ()
    condition = re.match(r"if you have another ((?:\([^()]+\)/?)+) unit in play, ", text)
    if condition:
        traits = tuple(re.findall(r"\(([^)]+)\)", condition[1]))
        text = text[condition.end():]
    match = re.fullmatch(r"draw (\d+)(?:\. then, discard (\d+))?", text)
    if match:
        return Ability(event, "draw_discard" if match[2] else "draw", int(match[1]), int(match[2] or 0), traits=traits)
    match = re.fullmatch(r"discard (\d+)\. if you do, draw (\d+)", text)
    if match:
        return Ability(event, "discard_draw", int(match[1]), int(match[2]), traits=traits)
    if event == "burst" and text == "add this card to your hand":
        return Ability(event, "burst_hand")
    if event == "burst" and text == "deploy this card":
        return Ability(event, "burst_deploy")
    if text == "add 1 of your shields to your hand":
        return Ability(event, "shield_to_hand", 1)
    match = re.fullmatch(r"choose 1 (damaged |active )?enemy unit(?: that is lv\.(\d+) or lower| with (\d+) or less (ap|hp))?\. (.+)", text)
    if match:
        target = "damaged" if match[1] == "damaged " else "active" if match[1] == "active " else "enemy"
        limit = int(match[2] or match[3] or 0)
        restriction = "level" if match[2] else match[4] or ""
        target = target + (":" + restriction if restriction else "")
        instruction = match[5]
        damage = re.fullmatch(r"deal (\d+) damage to it", instruction)
        if damage:
            return Ability(event, "damage", int(damage[1]), target=target, limit=limit, traits=traits)
        if instruction == "destroy it":
            return Ability(event, "destroy", target=target, limit=limit, traits=traits)
        if instruction == "rest it":
            return Ability(event, "rest", target=target, limit=limit, traits=traits)
        ap = re.fullmatch(r"it gets ap([+-]\d+) during this (turn|battle)", instruction)
        if ap:
            return Ability(event, "ap", int(ap[1]), target=target, limit=limit, traits=traits, duration=ap[2])
    match = re.fullmatch(r"choose 1(?: to (\d+))? enemy units? that (?:is|are) lv\.(\d+) or lower\. return (?:it|them) to (?:its owner's hand|their owners' hands)", text)
    if match:
        return Ability(event, "bounce", int(match[1] or 1), target="enemy:level", limit=int(match[2]), traits=traits)
    return None


def gundam_abilities(raw):
    abilities, unsupported, keywords = [], [], set()
    burst_reuse = False
    for line in (raw or "").splitlines():
        text = normalize(line)
        if text in ("", "-", "—"):
            continue
        keyword = re.match(r"^<(blocker|first strike|high-maneuver|suppression|repair \d+|breach \d+)>\s*(?:\(.*\))?$", text)
        if keyword:
            keywords.add(keyword[1]); continue
        if text.startswith("(") and text.endswith(")"):
            continue
        # Only explicitly modeled timings or the exact once-per-turn trait ability.
        leading = re.match(r"^(?:【[^】]+】/?\s*)+", text)
        if not leading:
            conditional = {"while this unit has 5 or more ap, it gains <blocker>.":"ap5:blocker", "while this unit has 5 or more ap, it gains <breach 3>.":"ap5:breach 3",
                           "while a friendly base in play, this unit gains <suppression>.":"base:suppression",
                           "while a rested enemy unit is in play, this unit gains <suppression>.":"rested_enemy:suppression",
                           "this unit can't choose the enemy player as its attack target.":"unit_only",
                           "when this unit receives effect damage from an enemy, reduce it by 3.":"reduce_effect 3"}
            if text in conditional:
                keywords.add(conditional[text]); continue
            prefix="when this unit destroys an enemy shield area card with damage, "
            if text.startswith(prefix):
                ability=gundam_body(text[len(prefix):],"shield_destroyed")
                if ability:
                    abilities.append(ability); continue
            unsupported.append(line); continue
        body = text[leading.end():].strip()
        header = re.findall(r"【([^】]+)】", leading.group())
        if header==["pilot"] and re.fullmatch(r"\[[^\]]+\]",body):
            continue  # Alternate Pilot name and stats are stored on the card.
        if header == ["burst"] and body in {"activate this card's 【main】.", "activate this card's 【action】."}:
            burst_reuse = "main" if "【main】" in body else "action"
            continue
        if header == ["activate･main", "once per turn"] or header == ["activate・main", "once per turn"]:
            ability = gundam_body(body, "activate_main")
            if ability and ability.traits:
                abilities.append(ability); continue
        if header in (["activate･main"],["activate・main"]):
            ability=gundam_body(body,"activate_main")
            if ability:
                abilities.append(ability); continue
        if any(tag not in GUNDAM_TIMINGS for tag in header):
            unsupported.append(line); continue
        compiled = [gundam_body(body, GUNDAM_TIMINGS[tag]) for tag in header]
        if compiled and all(compiled):
            abilities.extend(compiled)
        else:
            unsupported.append(line)
    if burst_reuse:
        found = [ability for ability in abilities if ability.event == burst_reuse]
        if found:
            for ability in found:
                abilities.append(replace(ability,event="burst"))
        else:
            unsupported.append("Burst: efecto principal o de acción aún no modelado")
    return tuple(abilities), tuple(unsupported), keywords
