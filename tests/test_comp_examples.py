"""Team comps' example teams: real winning teams, in role order, with the count they claim."""
import unittest

import pandas as pd

from lol_roles.champ_map import ROLES
from lol_roles.comp_traits import IDENTITIES, combinations, example_teams


class ExampleTeams(unittest.TestCase):
    def test_examples_are_real_winners_with_the_right_count(self):
        won = ["Garen", "Vi", "Lux", "Ezreal", "Karma"]
        lost = ["Teemo", "Lee Sin", "Ziggs", "Caitlyn", "Brand"]
        rows = [{"match_id": "m1", "team_id": t, "position": r, "name": n, "win": t == 100}
                for t, team in ((100, won), (200, lost)) for r, n in zip(ROLES, team)]
        out = example_teams(pd.DataFrame(rows[::-1]))
        for plan, by_count in out.items():
            for count, team in by_count.items():
                self.assertEqual([n for n, _ in team], won)
                self.assertEqual(sum(on for _, on in team), count)
                self.assertEqual([on for _, on in team], [n in IDENTITIES[plan][2] for n in won])
        self.assertIn(3, out["poke"])       # Lux, Ezreal, Karma

    def test_combinations_count_repeats_whatever_the_roles(self):
        a = ["Garen", "Vi", "Lux", "Ezreal", "Karma"]
        b = ["Lux", "Vi", "Garen", "Ezreal", "Karma"]       # the same five, two roles swapped
        c = ["Teemo", "Vi", "Lux", "Ezreal", "Karma"]
        rows = [{"match_id": i, "team_id": 100, "position": r, "name": n}
                for i, team in enumerate((a, b, c)) for r, n in zip(ROLES, team)]
        out = combinations(pd.DataFrame(rows))
        self.assertEqual((out["teams"], out["repeated"]), (3, 1))
        self.assertEqual(out["roles"]["TOP"], [])           # nobody reached the minimum picks


if __name__ == "__main__":
    unittest.main()
