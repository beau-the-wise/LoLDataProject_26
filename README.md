# League role lab

Two League of Legends analytics projects built on Riot's official API, one Python pipeline and one Power BI report
(`LoL_dash_v1.pbix`):

1. **Role selection:** What share of ranked players queue for each role as primary or secondary, and which roles
   give you the best odds of actually playing what you queue for?
2. **My champions vs. team comps:** On which champions do I win, and against which kinds of team composition?

| Report page | What it shows |
|---|---|
| Role Selection % | Chance of getting your primary role, by role, with 95% intervals and a multi-select rank slicer |
| My champions | My win rate per champion (8+ games) with 95% ranges, plus every champion in a table |
| Vs team comps | My win rate vs. enemy comp class, by my own comp class, vs. enemy damage profile, and champion × enemy comp |

## Headline results (Dec 2026 run)

**Role selection** (1,669 players with 5+ games, 28,938 solo-queue games, Silver–Diamond NA, patches 16.15–16.23):
two-role players get their primary in about **74% of games on ADC**, 69% on Jungle, 66% on Mid and Top, and **63% on
Support**. Autofill is a steady 7–9% of games in every tier. Most tier-to-tier differences fall inside the intervals;
Emerald Jungle and ADC are the clearest exceptions (higher than Silver/Gold).

**My champions** (598 ranked games, Jan 2025 – Dec 2026, 48.0% overall): win rate barely moves with the enemy's comp
class (46–51%, all intervals overlapping). My own team's comp matters more: 55–57% on Dive or Poke teams, 34% with
a lone tank support (Tank support, the only result clearly below 50%) and 38% with a mage support. These two split
the old "Balanced" catch-all (36%), so the weakness is a team with no peel, whichever kind of support it has.

## Design note: Power BI now, Microsoft Fabric-ready by design

This project does **not** write to Microsoft Fabric. The report runs in Power BI Desktop on local CSV files.
That is deliberate: the data is laid out the way a Fabric lakehouse expects (bronze raw JSON → silver cleaned table →
gold star schema), and the report is a standard Power BI semantic model, so it can move to Fabric without a redesign:

1. Upload `data/bronze` to a lakehouse's Files area.
2. Port `build_tables.py`, `mixture.py`, `my_comps.py` and `export_pbi.py` into notebooks that write Delta tables
   instead of parquet/CSV.
3. Point the report's queries at the lakehouse tables (or switch the model to Direct Lake).

## Setup

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # then paste your key into .env
python -m lol_roles.check_key # confirms the key works
```

Get a development key at https://developer.riotgames.com. It expires every 24 hours. `.env` and `data/` are
git-ignored, so the key and the downloaded data never go into the repository.

## Project 1: role selection

### Run

```powershell
python -m lol_roles.collect                       # ladder + recent solo-queue games, Silver-Diamond, NA
python -m lol_roles.build_tables --min-games 5    # silver parquet + "what people play" gold tables
python -m lol_roles.mixture --boot 200            # estimates what people queue for (see below)
python -m lol_roles.export_pbi                    # flat tables for Power BI
```

`collect` defaults: `--platform na1 --tiers SILVER GOLD PLATINUM EMERALD DIAMOND --players-per-tier 30 --matches 20`.

**Speed:** a dev key allows 100 match requests every 2 minutes, about **140 players/hour at 20 games each**
(21 requests per player). Runs resume where they stopped, because already-downloaded matches are skipped.
For bigger samples, apply for a personal/production key.

### Why a model is needed

Riot's API does **not** expose the roles players pick in the lobby. It gives `teamPosition` for every game played,
which is what people *end up* playing after autofill and secondary-role games. `build_tables` reports that directly
(most-played role = "primary"). `mixture.py` goes further and estimates what players actually *queue for*.

### Estimating what players select (mixture model)

`mixture.py` treats each player's queued (primary, secondary) pair as hidden and fits an EM mixture model in which
each game lands on the primary with probability (1−a)·q[primary], the secondary with probability (1−a)·(1−q[primary]),
and any other role with probability a/3 (autofill). With 95% bootstrap intervals, it estimates:

- the share of players queueing each role as primary and as secondary, and each of the 20 pairs
- per primary role, the share of games you actually get on your primary
- the overall autofill rate

It fits every combination of tiers that have at least `--min-tier-players` players (default 60), so the report's rank
slicer can pick any mix of ranks. Fits run in parallel on `--jobs` processes (default 4; more can run out of memory).

Outputs: `gold/model_odds.json` (every fitted group; `role-odds.html` reads it), `gold/model_roles.csv`,
`gold/model_pairs.csv` and `gold/model_fit_check.csv`. The fit check compares how concentrated players' role mixes
really are with what the fitted model would generate; if the model is right, the two columns match.

**Reading the printout:** the pooled `games_on_it_when_primary` column includes one-role mains, who always get their
role. The per-tier table and the Power BI report use two-role players only, so compare like with like.

**Validation:** on simulated players with known truth, about 150 players recovers selection shares to within
roughly ±3–4 points with no meaningful bias, and 600 players to roughly ±1–2.

**Assumptions:**
- Each player keeps the same queue pair across their recent games.
- The chance of getting your primary depends on the primary role, not the secondary.
- A weak prior leans that chance towards 75%, because Riot's matchmaker tries the primary first.
  The prior also decides which role counts as primary when a player's split is near 50/50.

### Reading the "what people play" tables

- `role_shares.csv` → **pct_most_played** is roughly demand for a role, by tier.
- `primary_concentration.csv` → **play_concentration** is how much of their play a role's mains actually get on it.
  A low value means those mains get pushed onto their secondary or autofilled often.
- A good queue pairing combines the role you want most with an under-demanded role
  (high play_concentration, low pct_most_played). The model's `get_primary` estimates answer this more directly.

### Known biases

- The sample comes from page 1 of each division on the ladder, not a random draw from the whole tier.
- Inferring roles from the last 20 games mixes primary, secondary and autofill games, and duo partners can skew it.
- `teamPosition` is Riot's post-game guess and is occasionally wrong, for example on lane swaps.

## Project 2: my champions vs. team compositions

```powershell
python -m lol_roles.my_history --riot-id "Name#TAG"   # your ranked solo + flex history via match-v5
python -m lol_roles.my_comps                          # classify comps, win rates, and the Power BI table
```

- **Collect:** `my_history` downloads every ranked solo and flex match Riot still returns for your account
  (roughly the last two years; this run reached back to Jan 2025). Re-running only downloads new games.
  op.gg-style sites aren't used, because scraping them breaks their terms.
- **Classify comps:** each champion's archetype is its first Data Dragon tag (Tank, Fighter, Assassin, Mage,
  Marksman, Support); override any champion in `lol_roles/archetype_overrides.csv`. Each 5-champion team is classed by
  ordered rules on its archetype counts (`COMP_RULES` in `my_comps.py`), first match wins:
  Engage (2+ tanks) → Skirmish (3+ fighters) → Dive (2+ assassins, or 3+ assassins/fighters with ≤1 tank)
  → Poke (3+ mages/marksmen, no tank) → Protect the carry (marksman + Support-tagged champion). Teams that match
  none of these (formerly one "Balanced" class) are split by the archetype of their UTILITY player: Tank support
  (a lone engage support, since 2+ tanks is Engage), Mage support, or Other balanced.
  Each team also gets a damage profile (AP-heavy / Mixed / AD-heavy) from Data Dragon's attack/magic ratings.
- **Analyse:** win rate by champion, by champion × enemy comp and by your own comp, each with a 95% Wilson interval.
  Remakes (early surrender or under 5 minutes) are dropped.
- **Outputs:** `silver/my_games.parquet`; `gold/my_champ_winrates.csv`, `my_wr_by_enemy_comp.csv`,
  `my_wr_by_my_comp.csv`, `my_champ_vs_enemy_comp.csv`; `gold/powerbi/fact_my_game.csv`.
- **Caveat:** two years of ranked is only a few hundred games, so most champion × comp cells are small. Read the
  intervals, not just the point estimates.

## Project 2b: the same analysis for someone else (several accounts)

`--label` keeps another player's data completely separate from yours, so your own tables and
`LoL_dash_v1.pbix` are never overwritten. One label can hold several accounts; they're analysed per account and
combined.

```powershell
python -m lol_roles.my_history --label brother --riot-id "Account One#NA1" "Account Two#NA1" "Account Three#NA1"
python -m lol_roles.my_comps   --label brother
python -m lol_roles.player_dash --label brother --title "Brother's League Lab" --spotlight Akali

# The same dashboard for me (your own unlabelled tables stay as LoL_dash_v1.pbix expects)
python -m lol_roles.my_history  --label me --riot-id "Beau the Wise#NA1"
python -m lol_roles.my_comps    --label me
python -m lol_roles.player_dash --label me --title "Beau's League Lab" --spotlight Senna
```

- **Checking the Riot IDs:** `my_history` prints `! Name#TAG: no account found` for any ID it can't resolve and
  carries on with the rest. Fix the spelling and re-run; finished downloads are kept. Spaces around `#` are ignored
  and capitalisation doesn't matter. `my_comps` then prints each account's top champions, which is a quick way to
  confirm which account is which.
- **Adding an account later:** re-run `my_history --label brother --riot-id "New Name#NA1"` (only that ID), then
  `my_comps` and `player_dash` again. Every account file in the label's folder is included.
- **Time:** roughly 1.2 s per new match on a dev key, so about 10–15 minutes per account with two years of
  history. Matches already downloaded (for example games you played together) are skipped.
- **Extra columns** for labelled players: `account`, `kills`, `deaths`, `assists`, `cs`, `cs_per_min`,
  `damage_per_min`, `gold_per_min`, `vision_score`, and `lane_opponent` (the enemy in the same `teamPosition`).
  Extra tables: `wr_by_account.csv`, `wr_by_position.csv`, `champ_by_position.csv`, `account_champ_position.csv`.
- **Outputs:** `data/silver/players/<label>/my_games.parquet`, `data/gold/players/<label>/*.csv`,
  `data/gold/players/<label>/powerbi/fact_my_game.csv`, and the dashboard
  `data/gold/players/<label>/<label>_league_dashboard.html`. All of it is under `data/`, so none of it is committed.

**The HTML dashboard** is one file with the data built in. It opens in any browser with no internet connection,
Python or Power BI, so you can just send it. It has filters for account, position, queue and time range, and
sections for key takeaways (win rate by deaths and by game length, best/hardest lane matchups, comp leans), accounts, win rate by position, one champion compared across two lanes (Top vs Mid by default, with
KDA, CS, damage, gold, vision and most-faced lane opponents), champions, team comps (vs enemy comp, own comp,
enemy damage profile, champion × enemy comp) and recent games.

**A Power BI copy of your report:** the player's `fact_my_game.csv` keeps your file's columns in the same order and
adds the extra columns at the end.

1. Open `LoL_dash_v1.pbix` and **File → Save as** `LoL_dash_<label>.pbix`. From here on, work only in the copy.
2. **Transform data → Data source settings → Change Source** for `fact_my_game`, and point it at
   `data/gold/players/<label>/powerbi/fact_my_game.csv`.
3. To get the new columns, open the query's **Source** step in Power Query. If it has `Columns=19`, change it to
   `Columns=29`, or delete that option, then **Close & Apply**.
4. Add an `account` slicer and a `position` slicer to the My champions and Vs team comps pages. The existing
   measures work unchanged. For the lane comparison, put a matrix on a new page: rows `champion`, columns
   `position`, values `My Games` / `My Win Rate` / `My WR Low` / `My WR High`, with a champion slicer.

To open a `.pbix`, your brother needs Power BI Desktop (free, Windows). The HTML file has no such requirement.

### Pool review: ranked ready vs needs work, and your sessions

```powershell
python -m lol_roles.my_history  --label me --riot-id "Beau the Wise#NA1"   # new games
python -m lol_roles.my_comps    --label me
python -m lol_roles.pool_review                                            # add --since-days 90 for recent form
```

Open `data/gold/players/me/pool_review.html`. It opens on your top pick, then the **champion constellation**: your pool as
portraits grouped by the verdicts below (size = games played, ring = win rate, hover or tap for the rest), then
**Highlights**. The full tables fold out under the cards. Champion art comes from Riot's Data Dragon, downloaded once to
`data/bronze/ddragon/art/` and saved inside the page (`pool_art.py`), so it works offline.

Each champion and role lands in **Ranked ready** (under 5.5 deaths a game
and winning at least your break-even rate), **Close**, **Needs work** (6.5+ deaths a game) or **Too few games** (under 15).
Picks with 5-14 games and a winning record show as **Keep playing**: signals to pursue in ranked, not proof yet.
The bar moves with you: once 3 picks are ranked ready it steps to 5 / 6 deaths, then 4 / 5, and stays there.
Break-even comes from the LP changes `live_lobby` logs, or an assumed +20/-20 until 5 wins and 5 losses are logged.
**Your progress** shows your first logged rank and your rank now, results before and since the project, and how often
you took live champ select's advice, with each draft's changing top 3 up to your lock-in. **What to pick** ranks your champions per role by live champ select's points (patch strength + blind-pick
safety + your record against the ladder's on the patches you played, which counts more as you play more and fades with age) and labels each one Blind pick, Either or Counterpick.
A losing record over 30+ games shows as Work on it first, whatever the tier.
Below that: win rate by deaths, by game number in a session, after losses in a row and by weekday, then every session.
The daily refresh runs it too.

## Project 3: lobby rubric (bans, picks and pivots for your pool)

```powershell
python -m lol_roles.draft_data     # all 10 picks + bans of every downloaded game -> silver/draft_*.parquet
python -m lol_roles.lobby          # rubric for --label me; --spotlight Senna by default
```

Open `data/gold/players/me/me_lobby_rubric.html` in champ select (one file, works offline). Pick your assigned role,
your side (Blue = first pick) and your pick slot (B1 = 1st; R1–R2 = 2nd–3rd; B2–B3; R3–R4; B4–B5; R5 = 10th). Set your
teammates' roles, then type bans and picks as they lock in. Enemy roles fill in from each champion's usual position. It ranks:

- **Bans** for the champion you plan to play (Senna support and Senna ADC each get their own list): win-rate points
  saved per game = P(champion on the enemy team) × your champion's win-rate drop when it is.
- **Picks** from your pool (`lol_roles/lobby_pool.csv`): base win rate on the newest patches + your own record +
  lane-partner synergy + matchups vs enemy picks + comp fit (frontline / enemy engage, dive, poke) + a variety bonus
  for champions you've played under their `target_share` + a blind-pick penalty scaled by the chance that an enemy
  bot laner picks after your slot (100% at B1 with nothing revealed, 0% at R5).
- **Pick order:** early slots get a "ban for the champion you'll blind-pick" tip; late slots get "Whole pool" bans
  (average ban value across your pool), since you can dodge bad matchups when you pick. It also says whether your
  lane partner picks before or after you. Riot's match data has no pick order, so this part is reasoning, not fitted data.
- **Tier list:** data-driven S–D per role from the newest `--tier-patches` patches (default 3), refreshed every run.
  Hand-set tiers (from a current tier-list video, say) go in `lol_roles/tier_overrides.csv`.

All small samples are shrunk towards sensible priors, so a 4-0 record can't top a list. The pieces are added, so read the
score as a ranking, not a promise. Senna ADC has only a few hundred games in the sample, so her ADC numbers lean
on general champion strength. Re-run `collect`, `draft_data` and `lobby` each patch.

## Project 4: champion map (every role, every patch, SkillCapped as the source of truth)

```powershell
python -m lol_roles.patch_update --check                          # new patch out? SkillCapped tiers in yet?
python -m lol_roles.patch_update --riot-id "Beau the Wise#NA1"    # full refresh: crawl, your games, map, rubric
python -m lol_roles.patch_update --no-collect                     # rebuild the pages from local data only
python -m lol_roles.champ_map                                     # just the map
```

Open `data/gold/players/me/me_champ_map.html` (one file, works offline). One chart per role:

- **Height = tier.** SkillCapped's tier when `lol_roles/skillcapped_tiers.csv` lists the champion (brown tier
  badges), otherwise a data tier from the crawl's win-rate percentile. OP is SkillCapped's only; data tiers stop at S,
  and champions under 200 games in the role are capped at B. Higher within a band = higher crawl win rate.
- **Left to right = blind safety:** the share of the champion's games *not* spent in lane matchups it wins under
  45% of the time. Right = safe to pick first; left = counterpick only.
- **Dots:** colour = AP / AD / Mixed, square = tank (primary class Tank), ring = your pool (10+ games in the role,
  5+ with a winning record, or a row in `lobby_pool.csv`), size = your games.
- **"What does this game need?" chips:** blind pick, tank, AP, AD, and ten measured situations (enemy has 3+ melee,
  enemy is AP-heavy, your team has no other tank, ...). Situation chips add each champion's win-rate change in that
  situation (shrunk hard towards 0) and ring it green or red; the list ranks the best picks for that need.
- **Your pool panel** checks the role for a blind pick, an OP/S pick, a tank, an AP and an AD option and a counterpick,
  and names the best champion to add for each gap. Click any champion for tiers, your record, matchups and situations.

**Each patch:** `patch_update --check` flags any SkillCapped tier-list video newer than the tiers you've entered
(from their public YouTube feed). Enter what moved with
`python -m lol_roles.sc_tiers 26.25 "jungle Kindred A" "bot Kai'Sa C" --date <video date>`: a new patch carries the
previous patch's tiers forward, champion names are checked against Data Dragon, and any name it corrects is printed.
It writes `lol_roles/skillcapped_tiers.csv`, which is git-ignored because their list is members-only (it creates the
file the first time; `skillcapped_tiers.example.csv` shows the format). Then run `patch_update`. Only the tiers they
name get entered; other champions fall back to data tiers. Step-by-step: [HOW_TO_USE.md](HOW_TO_USE.md). Riot's API
calls 2026 patches 16.x; the map shows the client's 26.x. Outputs: `data/gold/players/<label>/champ_map/champions.csv`,
`situations.csv` and `live.json` (for live champ select).

### Live champ select (reads the League client while you draft)

```powershell
python -m lol_roles.live_lobby          # then open http://127.0.0.1:8833 beside the client
python -m lol_roles.live_lobby --demo   # replay a scripted ranked draft, no client needed
```

The League client runs a local HTTPS API (the "LCU" API that Porofessor, Mobalytics and Blitz read); its port and
password sit in the `lockfile` in the League install folder while the client is open. `live_lobby` polls
`/lol-champ-select/v1/session` on 127.0.0.1 once a second: no Riot servers, no API key, no player names. As picks
and bans lock in, the page shows your role and pick slot, the timer, ban suggestions while bans are open (strong in
your lane and worst for your pool), the top picks with their reasons, your best pool picks, and both teams with each
enemy champion's likely role. Scores add up: tier (SkillCapped first) and win rate, blind safety weighted by the
chance your lane opponent still picks after you, the real matchup once they lock, +1.5 for your pool, and measured
situation effects that are already true. Use `--role` in blind/normal drafts where the client assigns no role, and
`--lockfile` if League is installed somewhere other than `C:\Riot Games\League of Legends`.

## Data layout (medallion: bronze → silver → gold)

| Layer  | Path | Contents |
|--------|------|----------|
| bronze | `data/bronze/league_entries/`, `player_matches/`, `matches/` | Raw API JSON, untouched |
| bronze | `data/bronze/my_history/`, `ddragon/` | My match-id list; cached Data Dragon champion data |
| bronze | `data/bronze/players/<label>/<platform>/` | One match-id list per account of a labelled player |
| silver | `data/silver/player_games.parquet` | One row per player-game: tier, patch, position, champion, win |
| silver | `data/silver/my_games.parquet` | One row per game I played, with both teams' comp classes |
| gold   | `data/gold/*.csv`, `model_odds.json` | Role shares, model estimates, my win-rate tables |
| gold   | `data/gold/powerbi/` | Flat star-schema tables the Power BI report reads |

## Power BI report

`LoL_dash_v1.pbix` reads every table from `data/gold/powerbi/`. After re-running the pipeline, open it and click
**Refresh**. If the project lives in a different folder, repoint the sources first: **Transform data → Data source
settings → Change Source**, giving each table its own `.csv` file (not the folder).

**Model.** Relationships (many-to-one, single direction):

| From (many) | To (one) |
|---|---|
| `fact_game[player_key]` | `dim_player[player_key]` |
| `fact_game[role_code]` | `dim_role[role_code]` |
| `fact_game[tier_code]` | `dim_tier[tier_code]` |
| `fact_game[patch]` | `dim_patch[patch]` |
| `fact_group_role[role_code]` | `dim_role[role_code]` |
| `fact_group_role[group_key]` | `dim_rank_group[group_key]` |
| `fact_group_pair[group_key]` | `dim_rank_group[group_key]` |
| `fact_group_pair[primary_role_code]` | `dim_role[role_code]` |

`fact_my_game` (Project 2) stands alone. Its comp and damage columns sort by hidden `*_order` columns so classes
appear in rule order.

**Multi-select rank slicer (Role Selection %).** The model was fitted for every combination of tiers, so the tier
slicer picks the matching fitted group instead of averaging tiers:

```DAX
Selected Group Key =
VAR picked = VALUES ( dim_tier )   -- whole rows, so tier_order is available for sorting
RETURN
    IF (
        NOT ISFILTERED ( dim_tier ) || COUNTROWS ( picked ) = COUNTROWS ( ALL ( dim_tier ) ),
        "ALL",
        CONCATENATEX ( picked, dim_tier[tier_code], "+", dim_tier[tier_order], ASC )
    )

Chance of Primary =
VAR k = [Selected Group Key]
RETURN CALCULATE ( AVERAGE ( fact_group_role[get_primary_est] ), fact_group_role[group_key] = k )
```

`Chance of Primary Low` / `High` do the same with `get_primary_lo` / `get_primary_hi` and drive the error bars.

**Win-rate measures (My champions, Vs team comps).** `My Games`, `My Wins`, `My Win Rate`, and a 95% Wilson interval:

```DAX
My WR Low =
VAR n = [My Games]
VAR p = [My Win Rate]
VAR z = 1.96
RETURN IF ( n > 0, ( p + z*z / ( 2*n ) - z * SQRT ( p * ( 1 - p ) / n + z*z / ( 4*n*n ) ) ) / ( 1 + z*z / n ) )
```

`My WR High` uses `+` in place of the `-` before `z * SQRT`. `Champ Win Rate` shows only champions with 8+ games, and
`Cell Win Rate` shows matrix cells with 5+ games. `Win Rate Color` turns a bar green when its whole interval is above
50%, red when it is entirely below, and gold otherwise.
