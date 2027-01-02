"""python -m unittest discover tests       (made-up games only)"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from lol_roles import recent_games as rg


def games(results, **cols):
    """Oldest first: "W" or "L" each."""
    n = len(results)
    base = {"match_id": [f"NA1_{i + 8}" for i in range(n)], "win": [r == "W" for r in results], "champion": ["Jinx"] * n,
            "game_date": [f"2026-12-{i % 28 + 1:02d}" for i in range(n)], "queue": ["Flex"] * n, "position": ["BOTTOM"] * n,
            "kills": [5] * n, "deaths": [4] * n, "assists": [5] * n, "kda": [2.5] * n, "grade": [""] * n, "gold_earned": [9000] * n,
            "duration_min": [30.0] * n, "vision_score": [10] * n}
    base |= {k: [0.5] * n for k in ("kill_participation", "damage_share", "gold_share", "gold_per_min", "cs_per_min")}
    return pd.DataFrame(base | cols)


class Recent(unittest.TestCase):
    def test_newest_by_number_not_text(self):
        self.assertEqual(rg.newest_first(games("LLLL"))["match_id"].tolist(), ["NA1_11", "NA1_10", "NA1_9", "NA1_8"])

    def test_totals_split_new_from_old(self):
        df = rg.newest_first(games("LLLLWWWL", deaths=[9] * 4 + [1, 1, 1, 8]))
        t = {what: (num, before) for num, what, before in rg.totals(df.head(4), df.iloc[4:])}
        self.assertEqual(t["75% wins"], ("3-1", "0% before"))
        self.assertEqual(t["100% wins with under 5 deaths"], ("3-0", ""))
        self.assertEqual(t["0% wins with 5+ deaths"], ("0-1", "0% before"))

    def test_streak(self):
        self.assertEqual(len(rg.best_streak(rg.newest_first(games("WWLWWWL")))), 3)
        self.assertEqual(len(rg.best_streak(games("LL"))), 0)

    def test_page_with_few_games_or_none(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(rg.Art, "_picture", return_value=None):
            out = Path(d) / "p.html"
            for results in ("W", "L", "LWWWL"):
                rg.write_recent(games(results), out)
                self.assertIn(f"Your last {len(results)} games", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
