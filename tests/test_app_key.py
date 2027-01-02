"""python -m unittest discover tests       (no Riot calls, and never the real .env)"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lol_roles import app

KEY = "RGAPI-00000000-0000-0000-0000-000000000000"


class SaveKey(unittest.TestCase):
    def save(self, answers):
        with tempfile.TemporaryDirectory() as d:
            env = Path(d) / ".env"
            env.write_text("OTHER=1\nRIOT_API_KEY=old\n", encoding="utf-8")
            with mock.patch.object(app, "ENV", env), mock.patch.object(app.time, "sleep"), \
                    mock.patch.object(app.Lab, "try_key", side_effect=answers) as tried:
                return app.Lab("me").save_key(f" {KEY}\n"), env.read_text(encoding="utf-8"), tried.call_count

    def test_new_key_refused_at_first(self):
        err, env, n = self.save(["expired", "expired", "ok"])
        self.assertEqual((err, n), ("", 3))
        self.assertEqual(env, f"OTHER=1\nRIOT_API_KEY={KEY}\n")

    def test_bad_key_keeps_the_old_one(self):
        err, env, n = self.save(["expired"] * app.KEY_TRIES)
        self.assertIn("still refusing", err)
        self.assertIn("RIOT_API_KEY=old", env)

    def test_offline_does_not_wait(self):
        err, env, n = self.save(["offline"])
        self.assertEqual(n, 1)
        self.assertIn("RIOT_API_KEY=old", env)


if __name__ == "__main__":
    unittest.main()
