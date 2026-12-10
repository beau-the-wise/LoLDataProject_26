# Status

*Last updated: 2026-12-11. Update this file at the end of every work session.*

## What this is
**League role lab**: League of Legends analytics on Riot's official API, a Python pipeline
(bronze raw JSON → silver → gold) and a Power BI report (`LoL_dash_v1.pbix`). Public on GitHub as
`beau-the-wise/LoLDataProject_26`. Four parts:
1. **Role selection**: which roles give you the best odds of playing what you queue for (mixture model).
2. **My champions vs. team comps**: win rates by champion and by team/enemy composition, plus the
   same dashboard for another player (several accounts).
3. **Lobby rubric**: bans, picks and pivots for a champion pool, as one offline HTML page for champ select.
4. **Champion map**: every champion in every role on one chart per patch, with SkillCapped's tier list as the
   source of truth, blind safety, AP/AD, situations and gaps in my pool (`champ_map.py`, `patch_update.py`).

## Where things stand
- **`main`** (pushed, public on GitHub, 2026-12-10): all three parts, including the split
  "Balanced" comps, the player dashboards' code and the lobby rubric (merged from `split-balanced-comp`).
- **`main`** also has the champion map (merged from `champ-map` and pushed 2026-12-11): `patch_update.py`
  (one command per patch) and `live_lobby.py` + `live_template.html` (live champ select from the League client's
  local API, tested with `--demo` only so far; first real draft is the real test).
  `lol_roles/skillcapped_tiers.csv` is git-ignored (SkillCapped's list is members-only); the repo has a header-only
  `skillcapped_tiers.example.csv`. My local copy holds the 24 tiers named aloud in their 26.24 video.
- Player dashboards (`*_league_dashboard.html`) carry account names and are git-ignored on purpose:
  my own stats may be public, other people's data is not.
- **Untracked:** `lol_roles/role_queue_odds/` (an `index.html` + `model_odds.json` from 2026-12-04),
  not in git yet.

## Roadmap (next steps, in order)
1. Decide whether `lol_roles/role_queue_odds/` belongs in the repo (commit it) or is a scratch output
   (add it to `.gitignore`).
2. Each patch: add SkillCapped's tiers to `lol_roles/skillcapped_tiers.csv`, then run
   `python -m lol_roles.patch_update --riot-id "Beau the Wise#NA1"` (crawl, my games, map, rubric).
   Season 17 (27.1) brings new items and runes, so expect big tier shifts.
3. Possible later work (not started): move to Microsoft Fabric. The data is already laid out for a
   lakehouse; the README's design note lists the three steps.

## Open decisions
- Keep or ignore `lol_roles/role_queue_odds/`? (see Roadmap 1)

## How to run (PowerShell, project root)
```powershell
.\.venv\Scripts\Activate.ps1
python -m lol_roles.check_key                     # Riot development keys expire every 24 hours
python -m lol_roles.collect
python -m lol_roles.build_tables --min-games 5
python -m lol_roles.mixture --boot 200
python -m lol_roles.export_pbi
python -m lol_roles.draft_data
python -m lol_roles.lobby
python -m lol_roles.champ_map                     # or all of the above per patch: python -m lol_roles.patch_update
```
Full setup and what each step does: [README.md](README.md).
