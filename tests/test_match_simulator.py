import random
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import match_simulator as sim
import simulator_effects as effects


class MatchSimulatorTests(unittest.TestCase):
    def deck(self, game, cards, leaders=None):
        return sim.Deck("Test", game, "mtg_commander" if leaders else "mtg_modern" if game == "mtg" else "gun_standard",
                        cards, leaders or [], 10 if game == "gun" else 0, {}, {}, 0)

    def magic_card(self,name,type_line,text,cost="{U}",**extra):
        return sim.compile_card("mtg",{"name":name,"board":"Main Deck","card":{"type_line":type_line,"mana_cost":cost,"oracle_text":text,**extra}})

    def test_magic_stack_counter_war_and_cast_trigger(self):
        island=sim.Card("Island","land",mana="U")
        draw=self.magic_card("Insight","Sorcery","Draw two cards.")
        counter=self.magic_card("Counterspell","Instant","Counter target spell.")
        veto=self.magic_card("Veto","Instant","This spell can't be countered.\nCounter target noncreature spell.")
        trigger=self.magic_card("Mage","Creature","Whenever you cast a noncreature spell, draw a card.",power="1",toughness="1")
        deck=self.deck("mtg",[island]*60)
        p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        p.hand=[draw,counter]; q.hand=[veto]
        p.board=[sim.Permanent(island,0),sim.Permanent(island,0),sim.Permanent(trigger,0)]
        q.board=[sim.Permanent(island,0)]
        events=[]; stack=sim.magic_window(p,q,2,events)
        slots,pay=sim.magic_payment(p,draw,2); stack.cast(p,q,draw,slots,pay); stack.run()
        self.assertIn(draw,p.graveyard); self.assertIn(veto,q.graveyard); self.assertIn(counter,p.hand)
        self.assertEqual(p.effect_draws,1) # Cast trigger survives countering the spell.
        self.assertEqual(q.stack_counts["countered"],1)
        self.assertFalse(stack.items)

    def test_simultaneous_triggers_follow_active_nonactive_order(self):
        land=sim.Card("Island","land",mana="U")
        a=self.magic_card("Active","Enchantment","Whenever a creature enters, draw a card.")
        b=self.magic_card("Standby","Enchantment","Whenever a creature enters, draw a card.")
        deck=self.deck("mtg",[land]*60)
        p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        p.board=[sim.Permanent(a,1)]; q.board=[sim.Permanent(b,1)]
        events=[]; stack=sim.magic_window(p,q,2,events,False)
        sim.enter_magic(q,p,sim.Permanent(sim.Card("Flash creature","creature",power=1,health=1),2),2,events)
        stack.run()
        self.assertLess(events.index("Pila −: Standby"),events.index("Pila −: Active"))
        self.assertEqual((p.effect_draws,q.effect_draws),(1,1))

    def test_magic_stack_target_does_not_retarget_after_blink(self):
        land=sim.Card("Island","land",mana="U")
        kill=self.magic_card("Kill","Instant","Destroy target creature.")
        blink=self.magic_card("Blink","Instant","Exile target creature you control, then return that card to the battlefield under your control.")
        unit=sim.Card("Unit","creature",power=3,health=3)
        small=sim.Card("Small","creature",power=1,health=1)
        deck=self.deck("mtg",[land]*60)
        p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        p.hand=[kill]; q.hand=[blink]
        p.board=[sim.Permanent(land,0)]; original=sim.Permanent(unit,0)
        q.board=[sim.Permanent(land,0),original,sim.Permanent(small,0)]
        stack=sim.magic_window(p,q,2,[])
        slots,pay=sim.magic_payment(p,kill,2); stack.cast(p,q,kill,slots,pay); stack.run()
        self.assertNotIn(original,q.board)
        self.assertEqual({x.card.name for x in q.board if x.is_creature},{"Small","Unit"})
        self.assertEqual(p.stack_counts["invalid_targets"],1)

    def test_magic_activation_cost_and_countering_an_ability(self):
        island=sim.Card("Island","land",mana="U")
        station=self.magic_card("Blasting Station","Artifact","{T}, Sacrifice a creature: This artifact deals 1 damage to any target.\nWhenever a creature enters, you may untap this artifact.")
        counter=self.magic_card("Louisoix's Sacrifice","Instant","As an additional cost to cast this spell, sacrifice a legendary creature or pay {2}.\nCounter target activated ability, triggered ability, or noncreature spell.")
        deck=self.deck("mtg",[island]*60)
        p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        token=sim.Permanent(sim.Card("Token","creature",power=1,health=1,token=True),1)
        p.board=[sim.Permanent(station,1),token]; p.hand=[]
        q.board=[sim.Permanent(island,1) for _ in range(3)]; q.hand=[counter]
        stack=sim.magic_window(p,q,2,[])
        self.assertEqual(sim.activate_magic(p,q,2,[],stack),0)
        self.assertNotIn(token,p.board); self.assertTrue(p.board[0].tapped)
        self.assertEqual(q.life,20); self.assertEqual(q.stack_counts["abilities_countered"],1)
        self.assertTrue(all(land.tapped for land in q.board))

    def test_earthbend_land_returns_tapped_after_death(self):
        land=sim.Card("Forest","land",mana="G",basic_land=True)
        bend=self.magic_card("Earthbending Lesson","Sorcery","Earthbend 2.")
        deck=self.deck("mtg",[land]*60)
        p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        original=sim.Permanent(land,1); p.board=[original]
        stack=sim.magic_window(p,q,2,[],False)
        stack.push(p,q,bend,bend.abilities,spell=True); stack.run()
        self.assertTrue(original.is_creature and original.has("haste")); self.assertEqual(original.power,2)
        sim.send_to_graveyard(p,q,original,2,[]); self.assertFalse(p.board)
        stack.run(); self.assertEqual(p.board[0].card,land); self.assertTrue(p.board[0].tapped); self.assertFalse(p.board[0].is_creature)

    def test_magic_landfall_and_life_gain_trigger_chain(self):
        land=sim.Card("Forest","land",mana="G",basic_land=True)
        cultivate=self.magic_card("Cultivate","Sorcery","Search your library for up to two basic land cards, reveal those cards, put one onto the battlefield tapped and the other into your hand, then shuffle.")
        omnath=self.magic_card("Omnath, Locus of Rage","Legendary Creature","Landfall — Whenever a land you control enters, create a 5/5 red and green Elemental creature token.",power="5",toughness="5")
        ajani=self.magic_card("Ajani's Welcome","Enchantment","Whenever a creature you control enters, you gain 1 life.")
        aerith=self.magic_card("Aerith Gainsborough","Creature","Whenever you gain life, put a +1/+1 counter on Aerith Gainsborough.",power="2",toughness="2")
        deck=self.deck("mtg",[land]*60)
        p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        p.board=[sim.Permanent(omnath,0),sim.Permanent(ajani,0),sim.Permanent(aerith,0)]; p.hand=[cultivate]
        stack=sim.magic_window(p,q,2,[],False); stack.push(p,q,cultivate,cultivate.abilities,spell=True); p.hand.remove(cultivate); stack.run()
        self.assertTrue(any(x.card.token and x.card.power==5 for x in p.board))
        self.assertEqual(p.board[2].counters,1)
        self.assertEqual(p.combo_counts["ajani_aerith"],1)
        self.assertEqual(p.combo_counts["cultivate_omnath"],1)

    def test_gundam_impulse_upgrade_deploys_sword_without_paying_unit_cost(self):
        upgrade,unknown,_=effects.gundam_abilities('【Activate･Main】②, return this Unit to the bottom of its owner\'s deck：Choose 1 Unit card with "Impulse Gundam" in its card name that is Lv.4 or higher from your trash. Deploy it.')
        sword,remaining,_=effects.gundam_abilities('【Deploy】If you deploy this Unit from your trash, choose 1 enemy Unit that is Lv.3 or lower. Destroy it.')
        self.assertFalse(unknown or remaining)
        impulse=sim.Card("Impulse Gundam","unit",2,3,3,3,abilities=upgrade)
        sword=sim.Card("Sword Impulse Gundam","unit",2,4,4,2,abilities=sword)
        enemy=sim.Card("Enemy","unit",1,3,1,3)
        deck=self.deck("gun",[enemy]*50); p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        p.board=[sim.Permanent(impulse,1)]; q.board=[sim.Permanent(enemy,1)]; p.resource=3; p.graveyard=[sword]
        sim.activate_gundam(p,q,3,[])
        self.assertEqual(p.resource_spent,2); self.assertEqual(p.library[-1],impulse)
        self.assertEqual(p.board[0].card,sword); self.assertFalse(q.board)
        self.assertEqual(p.combo_counts["impulse_sword"],1)

    def test_gundam_alternate_command_pilot_matches_printed_name(self):
        command=sim.compile_card("gun",{"name":"A Wind Against Fires","board":"Mainboard","card":{"type":"COMMAND","lv":5,"cost":1,"ap":1,"hp":2,"effect":"【Action】Choose 1 enemy Unit that is battling one of your Units that is Lv.5 or higher. It gets AP-3 during this battle.\n【Pilot】[Zechs Merquise]"}})
        unit=sim.Card("Unit","unit",3,5,4,4,link="[zechs merquise]")
        filler=sim.Card("Filler","unknown")
        deck=self.deck("gun",[filler]*50); p=sim.prepare(deck,random.Random(1),True,False)
        p.board=[sim.Permanent(unit,1)]; p.hand=[command]; p.resource=4
        sim.gundam_turn(p,2,[])
        self.assertTrue(p.board[0].linked); self.assertEqual(p.board[0].power,5)
        self.assertEqual(p.combo_counts["command_pilot_link:Unit:A Wind Against Fires"],1)

    def test_aura_attaches_and_leaves_when_enchanted_creature_dies(self):
        land=sim.Card("Plains","land",mana="W")
        aura=self.magic_card("Pacify","Enchantment — Aura","Enchant creature\nEnchanted creature can't attack or block.",cost="{W}")
        creature=sim.Card("Creature","creature",power=3,health=3)
        deck=self.deck("mtg",[land]*60)
        p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        p.board=[sim.Permanent(land,1)]; p.hand=[aura]; target=sim.Permanent(creature,1); q.board=[target]
        stack=sim.magic_window(p,q,2,[],False)
        slots,pay=sim.magic_payment(p,aura,2); stack.cast(p,q,aura,slots,pay); stack.run()
        self.assertTrue(target.has("pacified")); self.assertFalse(sim.eligible_attackers(q,2))
        sim.send_to_graveyard(q,p,target,2,[])
        self.assertIn(aura,p.graveyard); self.assertFalse(any(x.card==aura for x in p.board))

    def test_mana_payment_uses_each_source_once(self):
        self.assertIsNone(sim.payment(("UW", "R"), sim.mana_cost("{U}{W}")))
        self.assertIsNone(sim.payment(("U", "U"), sim.mana_cost("{C}{U}")))
        self.assertEqual(set(sim.payment(("UW", "W", "C"), sim.mana_cost("{1}{W/U}{U}"))), {0, 1, 2})
        self.assertIsNone(sim.mana_cost("{X}{G}"))
        self.assertEqual(sim.payment((), sim.mana_cost("{0}")), ())

    def test_magic_draw_position_and_commander(self):
        island = sim.Card("Island", "land", mana="U")
        creature = sim.Card("Leader", "creature", sim.mana_cost("{U}"), power=2, health=2, leader=True)
        deck = self.deck("mtg", [island] * 99, [creature])
        players, winner = sim.run_match([deck, deck], 1, 3, True, False, True)
        first, second = players
        self.assertIsNone(winner)
        self.assertEqual(first.trace[0]["hand"], 6)
        self.assertEqual(second.trace[0]["hand"], 7)
        self.assertTrue(first.commander_played)
        self.assertEqual(first.trace[0]["attack"], 0)
        self.assertEqual(first.trace[0]["spent"], 1)

    def test_gundam_preparation_and_one_use_ex_resource(self):
        unit = sim.Card("Unit", "unit", 2, level=2, power=2, health=3)
        deck = self.deck("gun", [unit] * 50)
        first = sim.prepare(deck, random.Random(5), True, False)
        second = sim.prepare(deck, random.Random(5), False, False)
        self.assertEqual((len(first.hand), len(first.shields), len(first.library)), (5, 6, 39))
        self.assertFalse(first.ex)
        self.assertTrue(second.ex)
        first_result = sim.gundam_turn(first, 1, [])
        second_result = sim.gundam_turn(second, 1, [])
        self.assertEqual(first_result[2], 0)
        self.assertEqual(second_result[1:3], (2, 1))
        self.assertFalse(second.ex)
        self.assertEqual(len(second.library), 38)

    def test_gundam_pilot_link_enables_immediate_attack(self):
        unit = sim.Card("Unit", "unit", 1, level=1, power=2, health=2, link="[pilot]")
        pilot = sim.Card("Pilot", "pilot", 1, level=1, power=1, health=0)
        deck = self.deck("gun", [unit] * 50)
        player = sim.prepare(deck, random.Random(1), False, False)
        player.hand = [unit, pilot]
        player.library = [sim.Card("Other", "command", 5, level=5)] * 20
        sim.gundam_turn(player, 1, [])
        self.assertEqual(len(player.board), 1)
        self.assertTrue(player.board[0].linked)
        self.assertEqual(player.board[0].power, 3)
        self.assertEqual(sim.combat(player, None, 1, []), 3)

    def test_gundam_base_and_shield_protect_before_defeat(self):
        unit = sim.Card("Unit", "unit", 1, level=1, power=4, health=4)
        deck = self.deck("gun", [unit] * 50)
        player = sim.prepare(deck, random.Random(2), True, False)
        opponent = sim.prepare(deck, random.Random(3), False, False)
        player.board = [sim.Permanent(unit, 1)]
        sim.combat(player, opponent, 2, [])
        self.assertEqual(opponent.base_health, 0)
        self.assertEqual(len(opponent.shields), 6)
        for remaining in range(5, -1, -1):
            player.board[0].tapped = False
            sim.combat(player, opponent, 3, [])
            self.assertEqual(len(opponent.shields), remaining)
            self.assertGreater(opponent.life, 0)
        player.board[0].tapped = False
        sim.combat(player, opponent, 4, [])
        self.assertEqual(opponent.life, 0)

    def test_duel_has_independent_shuffles_and_deterministic_trace(self):
        land = sim.Card("Island", "land", mana="U")
        spell = sim.Card("Unit", "creature", sim.mana_cost("{U}"), power=2, health=2)
        deck = self.deck("mtg", [land] * 24 + [spell] * 36)
        first, winner = sim.run_match([deck, deck], 123, 5, True, True, True)
        second, repeated = sim.run_match([deck, deck], 123, 5, True, True, True)
        self.assertEqual(winner, repeated)
        self.assertEqual([p.trace for p in first], [p.trace for p in second])
        self.assertNotEqual(first[0].opening, first[1].opening)

    def test_magic_reciprocal_life_combo_resolves_and_stops_at_lethal(self):
        a=sim.Card("Gain", "permanent", abilities=(effects.Ability("opponent_loss","gain_from_loss"),))
        b=sim.Card("Drain", "permanent", abilities=(effects.Ability("life_gain","drain_from_gain"),))
        deck=self.deck("mtg",[sim.Card("Island","land",mana="U")] * 60)
        player=sim.prepare(deck,random.Random(1),True,False); opponent=sim.prepare(deck,random.Random(2),False,False)
        player.board=[sim.Permanent(a,1),sim.Permanent(b,1)]
        sim.track_combo(player); events=[]
        sim.change_life(player,opponent,opponent,-1,events)
        self.assertTrue(player.combo_assembled); self.assertTrue(player.combo_triggered)
        self.assertEqual(opponent.life,0); self.assertEqual(player.life,39)
        self.assertFalse(player.limited)
        self.assertEqual(sum(player.effect_counts.values()),38)

    def test_separate_life_triggers_do_not_count_as_reciprocal_combo(self):
        a=sim.Card("Gain","permanent",abilities=(effects.Ability("opponent_loss","gain_from_loss"),))
        b=sim.Card("Drain","permanent",abilities=(effects.Ability("life_gain","drain_from_gain"),))
        deck=self.deck("mtg",[sim.Card("Island","land",mana="U")]*60)
        p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        p.board=[sim.Permanent(a,1)]; sim.change_life(p,q,q,-1,[])
        p.board=[sim.Permanent(b,2)]; sim.change_life(p,q,p,1,[])
        self.assertFalse(p.combo_assembled); self.assertFalse(p.combo_triggered)

    def test_magic_draw_spell_and_two_mana_artifact(self):
        ring=sim.compile_card("mtg",{"name":"Mana Ring","board":"Main Deck","card":{"type_line":"Artifact","mana_cost":"{1}","oracle_text":"{T}: Add {C}{C}.","produced_mana":["C"]}})
        draw=sim.compile_card("mtg",{"name":"Insight","board":"Main Deck","card":{"type_line":"Sorcery","mana_cost":"{2}","oracle_text":"Draw two cards."}})
        self.assertEqual(ring.mana_count,2)
        self.assertFalse(draw.unmodeled)
        island=sim.Card("Island","land",mana="U")
        deck=self.deck("mtg",[island]*60); player=sim.prepare(deck,random.Random(1),True,False)
        player.hand=[island,ring,draw]
        _,spent,played,_=sim.magic_turn(player,1,[])
        self.assertEqual((spent,played),(3,2))
        self.assertEqual(player.effect_draws,2)
        self.assertIn(draw,player.graveyard)

    def test_magic_partial_spell_is_not_cast(self):
        card=sim.compile_card("mtg",{"name":"Mixed","board":"Main Deck","card":{"type_line":"Sorcery","mana_cost":"{1}","oracle_text":"Draw two cards.\nSacrifice a creature."}})
        self.assertFalse(card.abilities); self.assertTrue(card.unmodeled)

    def test_station_requires_counters_and_gates_keywords_and_attack_effects(self):
        ship=sim.compile_card("mtg",{"name":"Space Station","board":"Commander","card":{"type_line":"Legendary Artifact — Spacecraft","power":"7","toughness":"15","colors":["W","U"],"mana_cost":"{2}",
            "oracle_text":"When Space Station enters, create a tapped 2/2 colorless Robot artifact creature token for each multicolored permanent you control.\nStation (Tap another creature you control: Put charge counters equal to its power on this Spacecraft. Station only as a sorcery. It's an artifact creature at 3+.)\n3+\nFlying\nWhenever Space Station attacks, draw a card for each multicolored permanent you control."}})
        deck=self.deck("mtg",[sim.Card("Island","land",mana="U")]*99,[ship]); p=sim.prepare(deck,random.Random(1),True,False)
        station=sim.Permanent(ship,1); crew=sim.Permanent(sim.Card("Crew","creature",power=3,health=3),2)
        p.board=[station,crew]; self.assertFalse(station.is_creature); self.assertFalse(station.has("flying"))
        sim.trigger_permanent(p,None,station,"enter",1,[])
        self.assertEqual(len(p.board),3)
        self.assertTrue(p.board[-1].tapped)
        sim.trigger_permanent(p,None,station,"attack",1,[]); self.assertEqual(p.effect_draws,0)
        sim.station_actions(p,2,[]); self.assertEqual(station.charges,3); self.assertTrue(crew.tapped)
        self.assertTrue(station.is_creature); self.assertTrue(station.has("flying"))
        sim.trigger_permanent(p,None,station,"attack",2,[]); self.assertEqual(p.effect_draws,1)

    def test_magic_first_strike_deathtouch_and_lifelink(self):
        attacker=sim.Card("Attacker","creature",power=2,health=2,keywords=("first strike","deathtouch","lifelink"))
        blocker=sim.Card("Blocker","creature",power=5,health=5)
        deck=self.deck("mtg",[sim.Card("Island","land",mana="U")]*60)
        p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        p.board=[sim.Permanent(attacker,1)]; q.board=[sim.Permanent(blocker,1)]
        sim.combat(p,q,2,[])
        self.assertEqual(len(p.board),1); self.assertFalse(q.board)
        self.assertEqual(p.life,22)

    def test_gundam_burst_and_pairing_with_damage(self):
        compiled,unknown,_=effects.gundam_abilities("【Burst】Add this card to your hand.\n【When Paired】Choose 1 enemy Unit that is Lv.5 or lower. Rest it.")
        self.assertFalse(unknown)
        pilot=sim.Card("Pilot","pilot",1,1,power=1,abilities=compiled)
        unit=sim.Card("Unit","unit",1,1,power=2,health=3,link="[pilot]")
        deck=self.deck("gun",[unit]*50); p=sim.prepare(deck,random.Random(1),True,False); q=sim.prepare(deck,random.Random(2),False,False)
        q.base_health=0; q.shields=[pilot]
        sim.gundam_shield_damage(p,q,2,2,[])
        self.assertIn(pilot,q.hand); self.assertNotIn(pilot,q.graveyard)
        p.board=[sim.Permanent(unit,1)]; q.board=[sim.Permanent(unit,1)]
        p.hand=[pilot]; p.library=[sim.Card("Other","unknown")]*20
        sim.gundam_turn(p,2,[],q)
        self.assertTrue(p.board[0].linked); self.assertTrue(q.board[0].tapped)

    def test_gundam_revive_pays_both_costs_and_recovers_own_trait(self):
        compiled,unknown,_=effects.gundam_abilities("【Main】Choose 1 Unit card that is Lv.5 or lower from your trash. Pay its cost to deploy it.")
        self.assertFalse(unknown)
        command=sim.Card("Revive","command",1,1,abilities=compiled)
        unit=sim.Card("Unit","unit",2,2,power=2,health=3,traits=("minerva squad",))
        deck=self.deck("gun",[unit]*50); p=sim.prepare(deck,random.Random(1),True,False)
        p.resource=3; p.hand=[command]; p.graveyard=[unit]
        self.assertEqual(sim.gundam_command_choices(p,None,"main"),[command])
        sim.play_gundam_command(p,None,command,"main",3,[])
        self.assertEqual((p.resource_paid,len(p.board)),(3,1)); self.assertNotIn(unit,p.graveyard)
        p.graveyard.append(unit)
        recover=effects.Ability("dies","recover_unit",target="force impulse gundam",traits=("minerva squad",))
        destroyed=sim.Card("Force Impulse Gundam","unit",1,1,health=1,abilities=(recover,))
        p.board.append(sim.Permanent(destroyed,1,damage=1))
        sim.remove_dead(p,None,3,[])
        self.assertIn(unit,p.hand); self.assertNotIn(unit,p.graveyard)


if __name__ == "__main__":
    unittest.main()
