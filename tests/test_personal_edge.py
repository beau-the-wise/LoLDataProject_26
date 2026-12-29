"""python -m unittest discover tests       (made-up games only: no data files, no Riot key)"""
import unittest
from unittest import mock

import pandas as pd

from lol_roles import live_lobby
from lol_roles.champ_map import TIER_STEP
from lol_roles.live_lobby import Personal, Scorer, patch_points, record_points
from lol_roles.personal_edge import K_ME, edge, fade, ladder_counts, record, strength_on, with_expected
from lol_roles.pool_review import pick_parts

OLD = ["16.21", "16.22", "16.23", "16.24"]
ROLE = "BOTTOM"


def ladder(rows):
    """[(champion, patch, games, wins)] -> draft_picks rows."""
    out = []
    for champ, patch, n, w in rows:
        out += [{"match_id": f"{champ}-{patch}-{i}", "position": ROLE, "name": champ, "patch": patch, "win": int(i < w)}
                for i in range(n)]
    return pd.DataFrame(out)


def my_games(rows, opp="Jinx"):
    """[(champion, patch, wins, losses)] -> my_games rows."""
    return pd.DataFrame([{"match_id": f"me-{c}-{p}-{i}", "champion": c, "position": ROLE, "patch": p, "win": int(i < w),
                          "lane_opponent": opp} for c, p, w, l in rows for i in range(w + l)])


BEFORE = [("Lucian", p, 300, 141) for p in OLD] + [("Jinx", p, 300, 150) for p in OLD]
BUFF = [("Lucian", "16.25", 1500, 840), ("Jinx", "16.25", 1500, 750)]     # Lucian 47% -> 56%


class Expected(unittest.TestCase):
    def test_no_ladder_games_means_50(self):
        lad = ladder_counts(ladder(BEFORE))
        for patch in ("15.3", "16.4"):       # last season, and this season before the crawl starts
            self.assertEqual(strength_on(*lad, ROLE, "Lucian", patch), 0.5)
        self.assertEqual(strength_on(*lad, ROLE, "Nobody", "16.24"), 0.5)
        self.assertEqual(strength_on({}, [], ROLE, "Lucian", "16.24"), 0.5)

    def test_few_ladder_games_stay_near_50(self):
        lad = ladder_counts(ladder([("Lucian", "16.24", 10, 0)]))
        self.assertAlmostEqual(strength_on(*lad, ROLE, "Lucian", "16.24"), 75 / 160)

    def test_later_patches_never_change_an_earlier_one(self):
        a, b = ladder_counts(ladder(BEFORE)), ladder_counts(ladder(BEFORE + BUFF))
        for p in OLD:
            self.assertEqual(strength_on(*a, ROLE, "Lucian", p), strength_on(*b, ROLE, "Lucian", p))
        self.assertGreater(strength_on(*b, ROLE, "Lucian", "16.25"), strength_on(*b, ROLE, "Lucian", "16.24") + .02)

    def test_seasons_are_not_mixed_and_16_10_follows_16_9(self):
        lad = ladder_counts(ladder([("Lucian", "16.9", 1000, 600), ("Lucian", "16.10", 10, 5)]))
        self.assertGreater(strength_on(*lad, ROLE, "Lucian", "16.10"), 0.55)
        self.assertEqual(strength_on(*lad, ROLE, "Lucian", "17.1"), 0.5)

    def test_own_games_are_left_out_of_the_ladder(self):
        picks = ladder([("Lucian", "16.24", 40, 40)])
        counts, patches = ladder_counts(picks, set(picks["match_id"]))
        self.assertEqual((counts, patches), ({}, []))


class Edge(unittest.TestCase):
    def test_same_as_before_when_the_champion_never_changed(self):
        s = 0.47
        old = ((5 + K_ME * s) / (8 + K_ME) - s)
        self.assertAlmostEqual(edge(5, 8, 8 * s), old)

    def test_no_games(self):
        self.assertEqual(edge(0, 0, 0.0), 0.0)

    def test_old_live_json_still_works(self):
        c = {"my_games": 8, "my_wins": 5, "strength": 0.486}
        self.assertAlmostEqual(record_points(c), 100 * edge(5, 8, 8 * .486))


class Fading(unittest.TestCase):
    def test_half_after_12_patches_and_half_again_across_a_season(self):
        self.assertEqual(fade("16.24", "16.24"), 1.0)
        self.assertAlmostEqual(fade("16.12", "16.24"), 0.5)
        self.assertAlmostEqual(fade("15.24", "16.12"), 0.25)
        self.assertAlmostEqual(fade("16.24", "17.1"), 0.5 * 0.5 ** (1 / 12))    # one patch on, plus the new season
        self.assertEqual(fade("17.1", "16.24"), 1.0)                            # a game newer than the data

    def test_old_games_count_less_and_an_average_record_stays_at_zero(self):
        lad = ({}, [])
        new, old = (edge(*record(with_expected(my_games([("Lucian", p, 5, 3)]), lad, "16.24"))) for p in ("16.24", "15.12"))
        self.assertGreater(new, 3 * old)
        self.assertGreater(old, 0)
        self.assertEqual(edge(*record(with_expected(my_games([("Lucian", "15.12", 4, 4)]), lad, "16.24"))), 0)


class TierStep(unittest.TestCase):
    def test_steps_are_equal_and_b_is_neutral(self):
        pts = [patch_points({"tier": t, "tier_src": "data", "strength": .5}) for t in ("OP", "S", "A", "B", "C", "D")]
        self.assertEqual([a - b for a, b in zip(pts, pts[1:])], [TIER_STEP] * 5)
        for trust in (0.25, 1.0):
            self.assertEqual(patch_points({"tier": "B", "tier_src": "data", "strength": .5}, trust), pts[3])


def scorer(rows, tier, games):
    """live champ select's scorer on a two-champion ladder, with Lucian at `tier`."""
    lad = ladder_counts(ladder(rows))
    now = lad[1][-1]
    mine = with_expected(games, lad, "16.24")    # same fading before and after: only the buff differs
    champs = []
    for name in ("Lucian", "Jinx"):
        g = mine[mine["champion"] == name]
        champs.append({"champion": name, "role": ROLE, "tier": tier if name == "Lucian" else "B", "tier_src": "SkillCapped",
                       "strength": strength_on(*lad, ROLE, name, now), "blind": .85, "in_pool": False, "sits": {},
                       "my_games": len(g), "my_wins": int(g["win"].sum()), "my_edge": 100 * edge(*record(g)) if len(g) else 0.0,
                       "wr_raw": .5, "dmg": "AD", "tank": False, "pick_rate": .1, "games": 1200})
    L = {"ids": {"1": "Lucian", "2": "Jinx"}, "champs": champs, "info": {}, "matchups": {}, "situations": {},
         "role_share": {"Jinx": {ROLE: 1.0}}}
    me = Personal("")
    me.champ_vs_opp = {(ROLE, "Lucian", "Jinx"): (len(mine), int(mine["win"].sum()))}
    me.opp_record = {(ROLE, "Lucian", "Jinx"): record(mine)}
    with mock.patch.object(live_lobby, "load_slots", return_value=None), \
            mock.patch.object(live_lobby, "load_ddragon", side_effect=OSError):
        return Scorer(L, me)


SESSION = {"localPlayerCellId": 0, "myTeam": [{"cellId": 0, "assignedPosition": "bottom"}],
           "actions": [[{"actorCellId": 5, "type": "pick", "completed": True, "championId": 2}],
                       [{"actorCellId": 0, "type": "pick", "completed": False, "championId": 0}]]}


class LucianBuff(unittest.TestCase):
    """C tier at 47% to OP at 56%, my 5-3 record from before the buff, laning against Jinx."""

    def setUp(self):
        games = my_games([("Lucian", "16.21", 2, 1), ("Lucian", "16.23", 3, 2)])
        self.a, self.b = scorer(BEFORE, "C", games), scorer(BEFORE + BUFF, "OP", games)
        self.ca, self.cb = (s.by_role[ROLE]["Lucian"] for s in (self.a, self.b))

    def test_patch_part_rises(self):
        self.assertGreater(patch_points(self.cb), patch_points(self.ca) + 4 * TIER_STEP)   # 4 tiers, plus the win rate

    def test_my_edge_does_not_move(self):
        self.assertAlmostEqual(record_points(self.ca), record_points(self.cb))
        self.assertGreater(record_points(self.cb), 0)
        old = lambda c: 100 * ((5 + K_ME * c["strength"]) / (8 + K_ME) - c["strength"])
        self.assertLess(old(self.cb), old(self.ca) - .5)      # what the old formula did

    def test_live_score_rises_by_exactly_the_patch_part(self):
        x, y = (next(p for p in s.evaluate(SESSION, None)["picks"] if p["champion"] == "Lucian") for s in (self.a, self.b))
        self.assertTrue(any("you vs Jinx" in w for w in x["why"]))     # the lane-opponent record is in play too
        self.assertAlmostEqual(y["score"] - x["score"], patch_points(self.cb) - patch_points(self.ca), delta=.011)

    def test_pool_review_agrees_with_live_champ_select(self):
        for c in (self.ca, self.cb):
            parts = pick_parts(c, c["my_wins"], c["my_games"], c["my_edge"] / 100)
            self.assertAlmostEqual(parts["pts_you"], record_points(c))
            self.assertAlmostEqual(parts["pts_patch"], patch_points(c))

    def test_a_nerf_does_not_flatter_me(self):
        nerf = scorer(BEFORE + [("Lucian", "16.25", 1500, 600)], "D", my_games([("Lucian", "16.23", 3, 5)]))
        self.assertLess(record_points(nerf.by_role[ROLE]["Lucian"]), 0)

    def test_games_after_the_buff_face_the_higher_bar(self):
        lad = ladder_counts(ladder(BEFORE + BUFF))
        e = with_expected(my_games([("Lucian", "16.24", 1, 0), ("Lucian", "16.25", 1, 0)]), lad, "16.25")["expected"]
        self.assertGreater(e[1], e[0])


if __name__ == "__main__":
    unittest.main()
