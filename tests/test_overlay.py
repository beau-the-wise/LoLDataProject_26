"""python -m unittest discover tests       (made-up drafts only: no data files, no League client)"""
import unittest

from lol_roles import draft_read, win_odds
from lol_roles.live_lobby import Personal, Scorer

INFO = {"Ornn": ("AP", 1, 1), "Leona": ("AP", 1, 1), "Jinx": ("AD", 0, 0), "Zed": ("AD", 0, 0), "Talon": ("AD", 0, 0),
        "Ahri": ("AP", 0, 0), "Darius": ("AD", 1, 0), "Soraka": ("AP", 0, 0), "Annie": ("AP", 0, 0)}
INFO = {n: {"dmg": d, "front": bool(f), "tank": bool(t), "ranged": False} for n, (d, f, t) in INFO.items()}
KIND = {"Ornn": "Tank", "Leona": "Tank", "Jinx": "Marksman", "Zed": "Assassin", "Talon": "Assassin", "Ahri": "Mage",
        "Darius": "Fighter", "Soraka": "Support", "Annie": "Mage"}
NID = {n: i + 1 for i, n in enumerate(INFO)}
DD = {NID[n]: {"name": n, "archetype": KIND[n], "ap_share": 0.5} for n in INFO}
TYPE = lambda *names: draft_read.team_type(list(names), INFO, NID, DD)


class Read(unittest.TestCase):
    def test_types(self):
        self.assertIsNone(TYPE("Ornn", "Leona")["type"])
        self.assertEqual(TYPE("Ornn", "Leona", "Jinx")["type"], "Engage")
        self.assertEqual(TYPE("Zed", "Talon", "Jinx")["type"], "Dive")
        self.assertIn(TYPE("Ornn", "Ahri", "Darius", "Annie", "Jinx")["type"], draft_read.PLAYBOOK)

    def test_tips_before_and_after_lock(self):
        ours, theirs = TYPE("Zed", "Talon", "Jinx"), TYPE("Ornn", "Leona", "Jinx")
        mix = {"worth_ap": 3.2, "worth_front": 1.4}
        before = draft_read.tips(ours, theirs, ["Ornn", "Leona", "Jinx"], mix, locked=False)
        self.assertEqual([t["kind"] for t in before[:2]], ["measured", "measured"])
        self.assertIn("Pick AP: worth +3.2 over AD", before[0]["text"])
        after = draft_read.tips(ours, theirs, ["Ornn", "Leona", "Jinx"], mix, locked=True)
        self.assertTrue(after and all(t["kind"] == "rule" for t in after))

    def test_all_ad_enemy(self):
        names = ["Zed", "Talon", "Jinx", "Darius"]
        self.assertTrue(any("armor" in t["text"] for t in draft_read.enemy_tips(names, TYPE(*names))))


class Odds(unittest.TestCase):
    def scorer(self):
        champ = lambda r, n, s: {"role": r, "champion": n, "strength": s, "in_pool": False}
        s = Scorer({"ids": {}, "info": INFO, "mix": None, "champs": [champ("BOTTOM", "Jinx", 0.53), champ("BOTTOM", "Annie", 0.47)],
                    "matchups": {"BOTTOM": {"Jinx": {"Annie": [0.56, 50]}, "Annie": {"Jinx": [0.44, 50]}}}}, Personal(""))
        s.odds = {"weights": {"champ": 1.2, "lane": 0.4, "mix": 3.8}}
        return s

    def test_even_draft_is_half(self):
        self.assertEqual(win_odds.chance({"champ": 1, "lane": 1, "mix": 1}, 0, 0, 0), 0.5)
        self.assertEqual(self.scorer().win_chance("BOTTOM", {}, {}, None)(None), 0.5)

    def test_both_sides_add_up(self):
        s = self.scorer()
        mine = s.win_chance("BOTTOM", {}, {"BOTTOM": "Annie"}, None)("Jinx")
        theirs = s.win_chance("BOTTOM", {}, {"BOTTOM": "Jinx"}, None)("Annie")
        self.assertGreater(mine, 0.5)
        self.assertAlmostEqual(mine + theirs, 1.0)

    def test_no_fit_no_odds(self):
        s = self.scorer()
        s.odds = None
        self.assertIsNone(s.win_chance("BOTTOM", {}, {}, None))


class Panel(unittest.TestCase):
    AREA = (0, 0, 1920, 1040)

    def test_docks_beside_then_over(self):
        from lol_roles.overlay import dock
        self.assertEqual(dock((320, 100, 1600, 820), self.AREA, 300, 700), (1604, 100))       # room on the right
        self.assertEqual(dock((640, 100, 1920, 820), self.AREA, 300, 700), (336, 100))        # only on the left
        self.assertEqual(dock((160, 70, 1760, 970), self.AREA, 300, 700), (1460, 70))         # neither: over its edge
        self.assertEqual(dock((320, 100, 1600, 820), self.AREA, 300, 700, 900, 900), (1620, 340))   # stays on screen

    def test_hovered_champion_is_listed(self):
        from lol_roles.overlay import options
        row = lambda n: {"champion": n}
        d = {"picks": [row(n) for n in "ABCDEFG"], "pool": [row("C")], "hover": row("Z")}
        self.assertEqual([x["champion"] for x in options(d, False)], ["A", "B", "C", "D", "Z"])
        self.assertEqual([x["champion"] for x in options(d, True)], ["C", "Z"])


if __name__ == "__main__":
    unittest.main()
