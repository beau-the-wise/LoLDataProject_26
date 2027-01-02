# How to use each tool

**Start here: double-click `League Lab.cmd`** in the project folder. It opens every tool below in one window, with a tab
for each, and starts live champ select for you. No terminal needed. Along the top:
- **Update my games:** your newest ranked games, then every page is rebuilt (under a minute).
- **Run ladder crawl:** shows how overdue it is and about how long it takes, then counts down while it runs.
- **Riot key:** green when it works. Paste a new one when it expires (development keys last 24 hours).
- **Open Power BI report:** opens `LoL_dash_v1.pbix` in Power BI Desktop. Click **Refresh** there for your newest games.
- **Overlay: on / off:** the panel beside the League client ([sheet 1a](#1a-champ-select-overlay)).
- **Add desktop icon:** puts League Lab on your desktop.

Close the window when you're done: it shuts down about 10 minutes later. The commands below still work too.

One sheet per tool: what it's for, how to open it, how to update it, and how it's configured.
Run every command in PowerShell from the project folder (`C:\Users\david\LoLDataProject_26`).
If `python` complains about missing packages, run `.\.venv\Scripts\Activate.ps1` first.

| Tool | Open it | Update it |
|---|---|---|
| [Live champ select](#1-live-champ-select) | `python -m lol_roles.live_lobby`, then http://127.0.0.1:8833 | rebuild the champion map |
| [Draft win-rate tracker](#1b-draft-win-rate-tracker) | `python -m lol_roles.draft_eval` | runs at the end of `patch_update` |
| [Champion map](#2-champion-map) | `start data\gold\players\me\me_champ_map.html` | `python -m lol_roles.champ_map` |
| [Pool slots](#2b-pool-slots) | `python -m lol_roles.pool_slots` (prints your pool check) | edit `lol_roles\pool_slots.csv`, re-run |
| [Patch update](#3-patch-update-one-command-per-patch) | — | `python -m lol_roles.patch_update --no-collect` |
| [Lobby rubric (Senna)](#4-lobby-rubric-senna-page) | `start data\gold\players\me\me_lobby_rubric.html` | `python -m lol_roles.lobby` |
| [League dashboard](#5-league-dashboard-my-games) | `start data\gold\players\me\me_league_dashboard.html` | `my_history` → `my_comps` → `player_dash` |
| [Role odds + Power BI](#6-role-odds-and-power-bi) | `start role-odds.html` / `LoL_dash_v1.pbix` | `collect` → `build_tables` → `mixture` → `export_pbi` |
| [Team Draft Prep (coaches / Clash)](#7-team-draft-prep-coaches--clash) | `start data\gold\teams\demo_roster\demo_roster_team_prep.html` | `python -m lol_roles.team_prep --roster <csv> --team <name>` |
| Pilot (free reports for real teams) | [pilot/README.md](pilot/README.md) | log results in `pilot\tracker.csv` |

---

## 1. Live champ select

**What it's for:** reads the League client while you draft and re-ranks your picks and bans as champions lock in.

**Open it** (leave the terminal open; Ctrl+C stops it):
```powershell
python -m lol_roles.live_lobby
```
Then open http://127.0.0.1:8833 in a browser next to League.

**See it without playing a game:**
```powershell
python -m lol_roles.live_lobby --demo                              # scripted ranked draft, you are Bot at B4
python -m lol_roles.live_lobby --demo --cell 0 --role top          # you are Top, first pick (B1)
python -m lol_roles.live_lobby --demo --cell 4 --role utility --speed 2
```
`--cell` is your pick slot (0 = B1, 1 = B2, 2 = B3, 3 = B4, 4 = B5), `--speed` is seconds per draft step.
For every champion in every role with no draft at all, use the champion map (sheet 2).

**Pool tab** (switch at the top right: Draft / Pool): pick the champions you're focusing on this session.
- Choose a role, then click champions in the list on the right (grouped by slot, sorted by tier) to add or remove them.
- **Coverage** shows each slot's cover with its status: ✕ Empty, ! Thin (under 85%: add a backup), ✓ Filled,
  ✓ Backed up (2+ champions, 95%+). Dashed chips count through their second slot. Below it, the tags the pool
  has and lacks.
- **To fill the gaps** suggests up to 3 champions for each empty or thin slot, ranked by tier, ladder win rate,
  your games on it, how many gaps it closes, and how often it's available; **+ add** puts one in.
- **Target size** (top of the tab, per role, default 8, kept in this browser): when a role has more champions,
  **Pool too wide** lists the ones to drop to reach it, picked one at a time so the drops together can't empty
  a slot. It drops first what adds least: lower tier and ladder win rate, few of your games, slot cover it
  doesn't hold up, no trait only it brings. **− remove** takes one out of the session.
- **Click a trait** under "What the pool brings" (e.g. ✕ Shreds tanks) to list only the champions that have it,
  still grouped by slot, so you can add one and remove it again; click it again or **✕ show all** to clear.
- **Missing extras** does the same as "To fill the gaps" for each tag no pool champion has (hover a tag for what it means). Tags are
  extras, not requirements: one that 5 or fewer champions in the role have is dimmed, and usually fine to skip.
- **Save all roles** writes every role whose session list differs from `lol_roles\lobby_pool.csv` into that
  file, so it becomes your long-term pool (the starting point of the next session, and what `lobby.py` and the
  champion map use). Switch roles freely first: the session itself saves every click, for all roles. It asks
  once, listing each role's adds and removes; roles with no session champions are left alone. Kept champions keep
  their `target_share` and `style`; new ones get the role's average share and a style from their slot (edit the
  CSV to change them); each role's shares are then rescaled to add up to 1. Comment lines are kept. The file is
  in git, so a save can be undone.
- **Reset to lobby_pool.csv** puts that role back to its rows in `lol_roles\lobby_pool.csv` (your long-term pool,
  not a built-in default). It asks first, listing the session champions it would remove. **Clear** empties the
  role. Champions added in the Pool tab live only in `session_pool.json` until you add them to `lobby_pool.csv`.
- Saved to `data\gold\players\me\session_pool.json` on every click, so it survives a restart. Draft suggestions
  use it right away: the +1.5 pool bonus and the "From your pool" card follow the session list. A role with no
  session champions falls back to the champion map's pool (10+ games, or a `lobby_pool.csv` row).

**Game plan** (in the Pool tab, and at the top of the lobby screen for your queued role): your session pool in
starting order, with "Start with …" on top. The order uses tier and ladder win rate, blind-pick safety (as if you
pick first), mastery and your record, minus 10 points per share of drafts the champion is banned or taken before
you (`UNAVAIL_W`). "If it's banned or taken" lists each slot's main pick, then its backups.

**During the draft** (Draft tab):
- **All / Pool only** above "Pick now": Pool only lists just your pool champions (it falls back to all when none
  are left). Each row shows the champion's slot.
- **From your pool** shows replacements when a pool champion is banned or taken: the best pick left in the same
  slot, from your pool when there is one (e.g. "Teemo banned → Jayce · Ranged / counterpick").
- It also shows which pool champions bring what the team needs: AP or AD damage, a frontline, something good vs a
  melee-heavy enemy, or a tank shredder vs 2+ enemy tanks. This is display only: the team-mix and situation
  scores already count these.

**Other options:** `--role bottom` for blind/normal games (no assigned role), `--port 8833`, `--lockfile <path>` if League
isn't in `C:\Riot Games\League of Legends`, `--label me`.

**Update it:** it reads `data\gold\players\me\champ_map\live.json`, which the champion map writes. Rebuild the map
(sheet 2 or 3) and restart `live_lobby`.

**How a pick's score is built** (`lol_roles/live_lobby.py`; points add up):

| Part | Points | Setting |
|---|---|---|
| Tier | OP 10.5, S 9, A 7.5, B 6, C 4.5, D 3 | `TIER_STEP = 1.5` in champ_map.py (every tool uses it) |
| Listed by SkillCapped | +1 | in `Scorer.base` |
| Win rate in your role (crawl, shrunk) | +1 per point above 50% (53% → +3) | in `Scorer.base` |
| Small sample (under 300 games, not SkillCapped) | −2 | `TIER_MIN_GAMES` in champ_map.py |
| Blind safety | (blind − 0.85) × 15 × weight; weight 0.3 when your opponent has picked, up to 1.7 when they surely pick after you | `w_blind` |
| Lane matchup (once your opponent locks) | your win rate vs them minus your usual, in points (`K_MU = 100`) | `matchups` in live.json |
| Ally bot/support synergy | half of your shrunk win-rate delta with your locked lane partner (`K_SYN = 150`) | `synergy` in live.json |
| Your pool | +1.5 | `POOL_BONUS` |
| Personal record (5+ games) | your wins minus the wins the ladder had with that champion on the patches you played, ÷ (games + 25); older games count less | `K_ME`, `FADE_PATCHES`, `FADE_SEASON` in `personal_edge.py` |
| Situations already true | measured change, e.g. +2.8 "enemy has 3+ melee" | `active` list |

**When a patch changes a champion:** its new tier and ladder win rate move the first rows of the table. Your record doesn't
move, because each old game is judged against the champion's strength on *that* patch. Example: Lucian ADC (you're 5-3) going
from C to OP adds about 12 points of patch strength, and your record stays at +0.7. The same goes for your record against a
lane opponent, the pool review, the lobby rubric and team prep. Two limits: the ladder crawl starts at 26.15, so your older
games are judged against 50%; and the ladder win rate pools the newest 4 patches of a season equally, so it follows a mid-season
buff slowly. The tier is what reacts at once: enter SkillCapped's tiers after each patch.

**Old games fade:** a game counts half after 12 patches (about six months), and last season's games are halved again. The
win-loss shown is still your full record. SkillCapped stays the source of truth for tiers; a step between tiers is worth 1.5
points (3 until 2026-12-28), so your recent record and the matchup weigh relatively more. Both sizes are judgement calls:
the data couldn't pick a fading speed. To change them, edit the settings above, then rebuild the map and restart `live_lobby`.

Bans: champions in your role (not in your pool) scored by their expected threat (`0.5 × pick_rate × (strength + pool_hurt + tier)`). Enemy roles: each enemy champion gets the role it is most often played in.

### 1a. Champ select overlay

**What it's for:** the live page's key numbers in a slim panel beside the League client, so you don't have to switch windows.
League Lab starts it. It shows up by itself in a role-queue lobby and in champ select, and hides when the game starts, the
client is minimised or another window is in front.

- **In the lobby:** the chance of each role for your queue, your best three queues, and your pool in starting order.
- **While drafting:** the draft's win chance, both teams' types, your options with the odds next to each, and what matters.
- **After you lock:** your pick, the finished read of both teams, and how to play it.

Drag the top bar, or hold Shift or Ctrl and drag anywhere on the panel, to move it (it remembers), **–** folds it, and **All champions / Pool only** switches the list. Gold names
are in your pool. Options keep the live page's order, which also counts your record and comfort, so the top one isn't
always the one with the highest win chance.

**What the percentages mean:** the chance an average ladder team wins with that draft. The small number is the change from a
usual pick in your role. Unknown picks count as what the role usually plays. Your own record isn't in it. Checked on
games it hadn't seen, favourites given 53% won 53%, but drafts decide little: 90% land between 44% and 56%.

**Team types** are the dashboard's comp classes, from 3 known champions on. Gold dots are measured on the ladder; grey dots
are rules of thumb, and the wording is yours to edit (`PLAYBOOK` in `lol_roles/draft_read.py`).

**Without League Lab, or to see it without a game** (two terminals):
```powershell
python -m lol_roles.live_lobby --demo --port 8834
```
```powershell
python -m lol_roles.overlay --demo --port 8834
```

**Update the odds** (the weekly crawl and `patch_update` do this for you; about 30 seconds):
```powershell
python -m lol_roles.win_odds
```

### 1b. Draft win-rate tracker

Every real (non-`--demo`) champ select in `live_lobby` is automatically saved to `data/gold/players/me/draft_log.jsonl` (capturing what was recommended when you locked in, plus the final 5v5 teams).

Run the evaluation anytime (also runs automatically at the end of `patch_update`):
```powershell
python -m lol_roles.draft_eval
```
It reports:
- **Ladder out-of-sample backtest:** trains on earlier crawl patches and tests on the newest patch (`v1` baseline vs `v2` calibrated).
- **Personal history check:** your win rates across `my_games.parquet` by tier.
- **Live draft outcomes:** matches `draft_log.jsonl` against `my_games.parquet` (after `my_history` + `my_comps`) to show your win rate when following **Top 3** vs **Outside Top 3** vs **Pool Top 1**, with 95% Wilson intervals.

Outputs: `data/gold/players/me/draft_outcomes.csv`, `draft_eval_summary.json`, `draft_eval_history.csv`.

To check whether newer patches, or your newer games, should count more (changes nothing; worth a re-run a few patches into a
season), and to run the scoring tests:
```powershell
python -m lol_roles.weight_test
python -m unittest discover tests
```

---

## 2. Champion map

**What it's for:** every champion in every role on one chart for the current patch. Height = tier (SkillCapped
first), left to right = how safe it is to blind pick, rings = your pool. Buttons show the best picks for a need
(tank, AP, enemy has 3+ melee, ...), and the pool panel names what to add.

**Open it:**
```powershell
start data\gold\players\me\me_champ_map.html
```

**Update it** (after new data or new SkillCapped tiers):
```powershell
python -m lol_roles.champ_map
python -m lol_roles.champ_map --patches 3        # use the newest 3 crawl patches instead of 4
```

**How it's configured** (`lol_roles/champ_map.py` unless noted):

| Setting | Value | Meaning |
|---|---|---|
| `lol_roles/skillcapped_tiers.csv` | 30 rows for 26.24 (local only, git-ignored) | SkillCapped tiers, the source of truth. Newest patch in the file is used. Edit with `sc_tiers` (sheet 3) |
| `--patches` | 4 | crawl patches used (26.20–26.23 now) |
| `MIN_GAMES` | 40 | games in a role to appear at all (SkillCapped-listed champions always appear) |
| Data tiers | top 10% S, next to 35% A, 70% B, 90% C, rest D | by shrunk win rate within the role; OP only from SkillCapped |
| `TIER_MIN_GAMES` | 300 | below this a data tier is capped at B (C if losing) |
| `K_BASE` | 150 | win rates are pulled toward 50% by 150 pretend games |
| `BAD_MU` / `K_MU` | 45% / 100 | a lane matchup is "bad" under 45%; each matchup pulled toward the champion's own rate by 100 games |
| `K_SYN` | 150 | bot/support lane synergy pulled toward the champion's own rate by 150 games |
| `K_SIT` | 120 | situation effects pulled toward 0 by 120 games |
| Your pool | 10+ games in the role, or 5+ with a winning record, or a row in `lol_roles/lobby_pool.csv` | |
| `DMG_FIX` | list of champions | AP/AD fixes where Riot's ratings mislead |

Outputs: `data\gold\players\me\champ_map\champions.csv`, `situations.csv`, `live.json`.

---

## 2b. Pool slots

**What it's for:** the job each champion does for its team in each role (its *slot*), so you can see which parts
of a champion pool are covered, which are empty, and which champions overlap. Phase 1 of the pool planner; the
session toggles, coverage chart and live champ select replacements build on it.

**Run it:**
```powershell
python -m lol_roles.pool_slots
```
It prints each role of `lobby_pool.csv` by slot (second slots in brackets) with each champion's **unavailable**
share and the slot's **cover**, flags empty slots and thin ones (cover under 85%: add a backup), and lists the tags
no pool champion has. It runs after the champion map in the daily refresh and in `patch_update`.

**Slots:**

| Role | Slots |
|---|---|
| Top | Tank / frontline, Side lane / split, Early bully / dive, Scaling carry, Ranged / counterpick |
| Jungle | Engage / tank, Early ganker, Assassin / pick, Farming carry |
| Mid | Control mage, Assassin, Roam / engage, Scaling carry, Lane bully / skirmisher |
| Bot | Scaling carry, Lane bully, Utility / long range, Mage bot |
| Support | Engage / catch, Peel tank, Enchanter, Mage / damage |

**Tags** (worked out on every run, can cover several slots): AP, AD, frontline, ranged, blind-pick safe (top 40%
of the role's blind score, 200+ games), good vs melee-heavy teams (+2 pts or more, measured), shreds tanks (hand list).

**Availability** (per champion, any role, newest `--patches` crawl patches, default 4):

| Number | Meaning |
|---|---|
| ban | share of solo-queue games it is banned |
| pick | share of the games it isn't banned in where someone picks it |
| unavailable | ban + (1 − ban) × pick × 0.5: the crawl has no pick order, so half the picks count as before yours (`BEFORE_YOU`) |
| cover (slot) | chance at least one pool champion in the slot (main or second) is available: 1 − product of their unavailable shares |

Thin-slot cut: `THIN_COVER` (0.85) in `pool_slots.py`.

**Change it:** edit `lol_roles\pool_slots.csv`: one row per champion and role, with `slot` (main job) and
`slot2` (optional). Re-running keeps your rows and only adds champions new to a role (`source` = `rule` means
it came from the champion's class: worth a look). `--reset` rewrites the file from the defaults in
`pool_slots.py`. Slot names and labels are `SLOTS` in `pool_slots.py`.

Output: `data\gold\pool_slots.json`, which live champ select's Pool tab reads on every visit (sheet 1).

---

## 3. Patch update (one command per patch)

**What it's for:** refreshes everything in order when Riot ships a patch.

**Each patch (and each SkillCapped update video):**
1. Check what's new. This reports a new Riot patch and any SkillCapped tier-list video posted since you last
   entered tiers, with the exact command to run next:
```powershell
python -m lol_roles.patch_update --check
```
2. Watch the video and enter only what moved. On a new patch, the previous patch's tiers copy forward the first
   time you enter it. Use the video's date with `--date`:
```powershell
python -m lol_roles.sc_tiers 26.25 "jungle Kindred A" "bot Kai'Sa C" "sup Rell S" --date 2026-12-21
```
   Roles: top, jungle/jg, mid, bot/adc, support/sup. Tiers: OP, S, A, B, C, D. Names are forgiving (kaisa, mf, mundo,
   cho), and the command prints any name it corrected; an unknown name stops with suggestions. Or paste the video's
   transcript into Claude and ask for the `sc_tiers` command.
3. Rebuild:
```powershell
python -m lol_roles.patch_update --no-collect                     # rebuild map + rubric from data you have
python -m lol_roles.patch_update --riot-id "Beau the Wise#NA1"    # also download new games (needs a key)
```

**Tier helpers:**
```powershell
python -m lol_roles.sc_tiers 26.24                       # list a patch's SkillCapped tiers
python -m lol_roles.sc_tiers 26.24 --remove "top Darius" # drop a row (champion falls back to its data tier)
python -m lol_roles.sc_tiers --videos                    # SkillCapped's latest tier-list videos with links
```
The new-video check reads SkillCapped's public YouTube upload feed (no login or key). Their full tier grid is
members-only, so only the tiers they name in the video get entered; every other champion uses its data tier.

**What the full run does:** Data Dragon refresh → SkillCapped check → `collect` → `draft_data` → `my_history` →
`my_comps` → `champ_map` → `lobby` → `draft_eval`. A failed step stops the run.

**Riot key:** downloads need a key from https://developer.riotgames.com pasted into `.env` as `RIOT_API_KEY=...`.
Development keys expire every 24 hours. `--no-collect` needs no key.

---

## 4. Lobby rubric (Senna page)

**What it's for:** a champ-select page built around your bot/support pool: bans, picks and pivots, where you type
picks in by hand. Live champ select (sheet 1) now does this automatically for every role.

**Open it:** `start data\gold\players\me\me_lobby_rubric.html`

**Update it:**
```powershell
python -m lol_roles.draft_data      # after new crawl data
python -m lol_roles.lobby           # options: --tier-patches 3 --recent-games 40 --spotlight Senna
```

**Configured by:** `lol_roles/lobby_pool.csv` (your pool and target play shares per champion) and
`lol_roles/tier_overrides.csv` (hand-set tiers on top of the data).

---

## 5. League dashboard (my games)

**What it's for:** your own win rates by champion, position, team comp, game length and lane opponent.

**Open it:** `start data\gold\players\me\me_league_dashboard.html`

**Update it** (needs a Riot key; only new games download):
```powershell
python -m lol_roles.my_history  --label me --riot-id "Beau the Wise#NA1"
python -m lol_roles.my_comps    --label me
python -m lol_roles.player_dash --label me --title "Beau's League Lab" --spotlight Senna
```
**Recent games** (its own tab in League Lab): totals and highlights of your last 40 games, then every one of them. `my_comps`
rebuilds it; `python -m lol_roles.recent_games` redraws it alone.

Configured by: `lol_roles/archetype_overrides.csv` (champion class fixes for the comp rules).

---

## 6. Role odds and Power BI

**What it's for:** your chances of getting your primary role, by role and rank, and the Power BI report.

**Open it:** `start role-odds.html`, or open `LoL_dash_v1.pbix` in Power BI Desktop and click Refresh.

**Update it** (needs a Riot key):
```powershell
python -m lol_roles.collect
python -m lol_roles.build_tables --min-games 5
python -m lol_roles.mixture --boot 200          # keep --jobs at the default 4
python -m lol_roles.export_pbi
```

---

## 7. Team draft prep (coaches / Clash)

**What it's for:** a commercial-safe, 5-player roster audit and scrim/Clash draft prep kit (no paid third-party tiers). Combines all 5 players' pools, flags blind/AP/tank/depth gaps, recommends pool additions, ranks 5-man team comps, and identifies priority bans + opponent ban-magnets.

**Setup:** copy `lol_roles/team_roster.example.csv` and set each role's `player`, `label` (from `my_history` + `my_comps`), and optional `;`-separated `pool`.

**Run it:**
```powershell
python -m lol_roles.team_prep --roster path\to\roster.csv --team spring_split --title "Spring Split — Draft Prep"
```
Outputs: `data\gold\teams\<team>\<team>_team_prep.html`, `roster_pools.csv`, `recommended_comps.csv`, `ban_targets.csv`.
