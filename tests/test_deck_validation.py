import unittest

import deck_validation as rules


def magic(name, type_line="Creature — Wizard", colors=(), text="", keywords=(), **extra):
    return dict(name=name, type_line=type_line, color_identity=list(colors), oracle_text=text,
                keywords=list(keywords), legalities={"commander": "legal", "modern": "legal"}, **extra)


def gundam(number, color, card_type="UNIT", **extra):
    return dict(cardNumber=number, color=color, type=card_type, **extra)


def report(game, fmt, cards):
    rows, metadata = [], {}
    for index, (data, qty, board) in enumerate(cards):
        rows.append(dict(printing_id=index, quantity=qty, board=board,
                         card_name=data.get("name", data.get("cardNumber", "Pendiente")),
                         collector_number=str(index), set_code="TEST",
                         catalog_status="matched" if data else "pending"))
        metadata[index] = (data, "2026-12-25")
    return rules.validate_deck({"game": game, "format": fmt}, rows, metadata)


class DeckValidationTests(unittest.TestCase):
    def test_commander_spacecraft_and_basic_land(self):
        leader = magic("Ship", "Legendary Artifact — Spacecraft", "U", power="4", toughness="4")
        basic = magic("Island", "Basic Land — Island", "U")
        result = report("mtg", "mtg_commander", [(leader, 1, "Commander"), (basic, 99, "Main Deck")])
        self.assertEqual(result["status"], "valid")

    def test_commander_duplicate_printings_and_color(self):
        leader = magic("Leader", "Legendary Creature — Wizard", "U")
        basic = magic("Island", "Basic Land — Island", "U")
        spell = magic("Spell", colors="R")
        result = report("mtg", "mtg_commander", [(leader, 1, "Commander"), (basic, 97, "Main Deck"),
                        (spell, 1, "Main Deck"), (spell, 1, "Main Deck")])
        self.assertEqual(result["status"], "invalid")
        self.assertTrue(any("2 copias" in error for error in result["errors"]))
        self.assertTrue(any("identidad" in error for error in result["errors"]))

    def test_commander_pair_and_explicit_copy_exception(self):
        a = magic("A", "Legendary Creature — Wizard", "U", text="Partner", keywords=["Partner"])
        b = magic("B", "Legendary Creature — Wizard", "R", text="Partner", keywords=["Partner"])
        rats = magic("Rats", text="A deck can have any number of cards named Rats.")
        result = report("mtg", "mtg_commander", [(a, 1, "Commander"), (b, 1, "Commander"), (rats, 98, "Main Deck")])
        self.assertEqual(result["status"], "valid")

    def test_named_partners_cannot_mix_with_generic_partner(self):
        a = magic("A", "Legendary Creature — Wizard", "U", text="Partner with C", keywords=["Partner", "Partner with"])
        b = magic("B", "Legendary Creature — Wizard", "R", text="Partner", keywords=["Partner"])
        c = magic("C", "Legendary Creature — Wizard", "R", text="Partner with A", keywords=["Partner", "Partner with"])
        self.assertFalse(rules.commander_pair(a, b))
        self.assertTrue(rules.commander_pair(a, c))

    def test_constructed_sideboard_and_legality(self):
        land = magic("Island", "Basic Land — Island", "U")
        spell = magic("Spell")
        spell["legalities"]["modern"] = "banned"
        result = report("mtg", "mtg_modern", [(land, 56, "Main Deck"), (spell, 4, "Main Deck"),
                        (spell, 1, "Sideboard"), (land, 15, "Sideboard")])
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(len(result["errors"]), 3)

    def test_unknown_printing_requires_review(self):
        land = magic("Island", "Basic Land — Island", "U")
        result = report("mtg", "mtg_modern", [(land, 59, "Main Deck"), ({}, 1, "Main Deck")])
        self.assertEqual(result["status"], "review")

    def test_gundam_counts_variants_resources_and_restrictions(self):
        resource = gundam("R-001", "Colorless", "RESOURCE")
        unit = gundam("ST02-016", "Blue", "BASE")
        entries = [(unit, 2, "Mainboard"), (unit, 1, "Mainboard"),
                   (gundam("GD01-020", "Green"), 1, "Mainboard"), (resource, 9, "Resource Deck")]
        result = report("gun", "gun_standard", entries)
        self.assertEqual(result["status"], "invalid")
        self.assertTrue(any("máximo 2" in error for error in result["errors"]))
        self.assertTrue(any("máximo 0" in error for error in result["errors"]))
        self.assertTrue(any("Recursos: 9" in error for error in result["errors"]))

    def test_gundam_valid_and_exclusive_cards(self):
        units = [(gundam(f"GD99-{index:03}", "Blue"), 4, "Mainboard") for index in range(12)]
        entries = units + [(gundam("ST01-010", "Blue"), 2, "Mainboard"),
                           (gundam("R-001", "Colorless", "RESOURCE"), 10, "Resource Deck")]
        self.assertEqual(report("gun", "gun_standard", entries)["status"], "valid")
        entries[-2] = (gundam("ST01-010", "Blue"), 1, "Mainboard")
        entries.append((gundam("ST05-010", "Red"), 1, "Mainboard"))
        result = report("gun", "gun_standard", entries)
        self.assertTrue(any("Combinación restringida" in error for error in result["errors"]))

    def test_gundam_bo3_sideboard_copies_combined(self):
        entries = [(gundam("GD99-001", "Blue"), 4, "Mainboard"),
                   (gundam("GD99-001", "Blue"), 1, "Sideboard")]
        result = report("gun", "gun_bo3", entries)
        self.assertTrue(any("5 copias" in error for error in result["errors"]))


if __name__ == "__main__":
    unittest.main()
