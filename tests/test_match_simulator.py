import random
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import match_simulator as sim


class MatchSimulatorTests(unittest.TestCase):
    def deck(self, game, cards, leaders=None):
        return sim.Deck("Test", game, "mtg_commander" if leaders else "mtg_modern" if game == "mtg" else "gun_standard",
                        cards, leaders or [], 10 if game == "gun" else 0, {}, {}, 0)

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


if __name__ == "__main__":
    unittest.main()
