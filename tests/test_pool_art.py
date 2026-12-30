"""The pool review's art: page still builds offline, and constellation portraits never overlap."""
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from lol_roles import pool_art


class PoolArt(unittest.TestCase):
    def test_portraits_do_not_overlap(self):
        radii = [62, 61, 51, 40, 34, 31, 24, 24]
        spots = pool_art.pack(radii, 22)
        for i in range(len(radii)):
            for j in range(i):
                self.assertGreaterEqual(math.dist(spots[i], spots[j]), radii[i] + radii[j] + 22 - 1e-6)

    def test_offline_leaves_plain_cards_and_asks_once(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(pool_art, "BRONZE", Path(d)), \
                mock.patch.object(pool_art.requests, "get", side_effect=requests.ConnectionError) as get:
            art = pool_art.Art()
            art.ids = {"Jinx": "Jinx", "Miss Fortune": "MissFortune"}
            self.assertIn("Miss Fortune", pool_art.card(art, "Miss Fortune", "ADC", "1", "x"))
            art.cls("Jinx")
            self.assertEqual(get.call_count, 1)
            self.assertEqual(art.icons(["Jinx", "Nobody"]), {})   # the champion map then draws plain dots
            self.assertNotIn("data:image", art.styles())

    def test_next_step_reads_as_something_to_do(self):
        step = lambda fix: pool_art.next_step({"fix": fix}, 0.515, 5.5)
        self.assertEqual(step("deaths and win rate"), "Get deaths under 5.5 and win over 51.5%")
        self.assertEqual(step("1 more games to judge"), "1 more game to a verdict")
        self.assertEqual(step(""), "Take it to ranked")


if __name__ == "__main__":
    unittest.main()
