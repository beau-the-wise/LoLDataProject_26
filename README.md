# League role lab

**Question 1:** What share of ranked players have each role as their primary / secondary, and
which roles give you the best odds of playing what you queue for?

Riot's API does **not** expose the roles players pick in the lobby. What it does give is
`teamPosition` for every game played. So this project infers each player's primary and secondary
role from their last N solo-queue games (most-played = primary, second-most = secondary).
Read results as "what people end up playing", which is preference after autofill.

## Setup

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # then paste your key into .env
```

Get a development key at https://developer.riotgames.com. It expires every 24 hours.

## Run

```powershell
python -m lol_roles.check_key   # confirms the key in .env works
python -m lol_roles.collect --platform na1 --tiers GOLD PLATINUM EMERALD --players-per-tier 20 --matches 20
python -m lol_roles.build_tables --min-games 10
```

**Speed:** a dev key allows 100 match requests every 2 minutes. That works out to about
**140 players/hour at 20 games each** (21 requests per player), so the default 5-tier × 30-player
run takes a bit over an hour. Runs can be resumed, because already-downloaded
matches are skipped. For bigger samples, apply for a personal/production key.

## Data layout (shaped for a Fabric lakehouse later)

| Layer  | Path | Contents |
|--------|------|----------|
| bronze | `data/bronze/league_entries/`, `player_matches/`, `matches/` | Raw API JSON, untouched |
| silver | `data/silver/player_games.parquet` | One row per player-game: tier, patch, position, champion, win |
| gold   | `data/gold/role_shares.csv` | % of players with each role as primary / secondary, by tier |
| gold   | `data/gold/primary_concentration.csv` | For each role's mains: average share of games on that role, % one-tricks |
| gold   | `data/gold/player_roles.csv` | Per-player primary/secondary and role shares |

Moving to Fabric: upload `data/bronze` to a lakehouse's Files area, then port `build_tables.py`
into a notebook that writes Delta tables instead of parquet/CSV. Power BI reads the gold tables.

## Estimating what players *select* (mixture model)

```powershell
python -m lol_roles.mixture --min-games 5 --boot 200
```

`build_tables` only reports what players ended up playing. `mixture.py` treats each player's
queued (primary, secondary) pair as hidden and fits a model in which each game lands on:
the primary with probability (1−a)·q[primary], the secondary with probability (1−a)·(1−q[primary]),
and any other role with probability a/3 (autofill). It estimates, with 95% bootstrap intervals:

- the share of players queueing each role as primary and as secondary, and each of the 20 pairs
- per primary role, the share of games you actually get on your primary vs. your secondary
- the overall autofill rate

It also fits each tier separately when that tier has at least `--min-tier-players` players (default 60).
`gold/model_odds.json` holds the pooled fit plus each tier's fit, and `role-odds.html` reads it.
Other outputs: `gold/model_roles.csv`, `gold/model_pairs.csv`, `gold/model_fit_check.csv`. The fit check
compares how concentrated players' role mixes actually are with what the fitted model would generate.
If the model is right, the two columns should match.

**Validation:** on simulated players with known truth, about 150 players recovers selection
shares to within roughly ±3–4 points with no meaningful bias, and 600 players to roughly ±1–2.

**Assumptions:**
- Each player keeps the same queue pair across their recent games.
- The chance of getting your primary depends on the primary role, not the secondary.
- A weak prior leans that chance towards 75%, because Riot's matchmaker tries the primary first.
  The prior also decides which role counts as primary when a player's split is near 50/50.

## Power BI (no Fabric needed)

```powershell
python -m lol_roles.export_pbi
```

This writes flat CSVs to `data/gold/powerbi/`. In Power BI Desktop, use **Get data → Text/CSV** for each file
(or **Folder** on that directory), then set these relationships in Model view (all many-to-one, single direction):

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

Sort `dim_role[role]` by `role_order`, `dim_tier[tier]` by `tier_order` and `dim_patch[patch]` by `patch_order`
(Column tools → Sort by column). Format the `_est/_lo/_hi` columns as percentages.

**Multi-select rank slicer.** The model was fitted for every combination of tiers, so a tier slicer should pick the
matching fitted group, not average tiers. Leave `fact_group_*` unrelated to `dim_tier`, put `dim_tier[tier]` in
a slicer, and use these measures:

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

Chance of Primary Low =
VAR k = [Selected Group Key]
RETURN CALCULATE ( AVERAGE ( fact_group_role[get_primary_lo] ), fact_group_role[group_key] = k )

Chance of Primary High =
VAR k = [Selected Group Key]
RETURN CALCULATE ( AVERAGE ( fact_group_role[get_primary_hi] ), fact_group_role[group_key] = k )

Queue Pair Share =
VAR k = [Selected Group Key]
RETURN CALCULATE ( AVERAGE ( fact_group_pair[pair_share_est] ), fact_group_pair[group_key] = k )
```

Put `dim_role[role]` on an axis with `Chance of Primary` (and Low/High as error bars) to get the page's main chart.
Game-level visuals (win rate, champion pools, role mix by patch) come straight from `fact_game`. `dim_player[in_model]`
marks the players with 5+ games that the model used.

## Project 2 (started): my champions vs. team compositions

**Question:** On which champions do I win, and against which kinds of team composition?

1. **Collect** (done as code, not yet run): `python -m lol_roles.my_history --riot-id "Name#TAG"`
   downloads your ranked solo and flex match history through match-v5. Riot keeps about two years of history,
   so this covers about two seasons. op.gg-style sites aren't used, because scraping them breaks their terms.
2. **Classify comps** and 3. **Analyse**: `python -m lol_roles.my_comps`
   - Each champion's archetype is its first Data Dragon tag (Tank, Fighter, Assassin, Mage, Marksman, Support).
     Override any champion in `lol_roles/archetype_overrides.csv`.
   - Each 5-champion team is classed by ordered rules on its archetype counts (`COMP_RULES` in `my_comps.py`):
     Engage (2+ tanks) → Skirmish (3+ fighters) → Dive (2+ assassins, or 3+ assassins/fighters with ≤1 tank)
     → Poke (3+ mages/marksmen, no tank) → Protect the carry (marksman + Support-tagged champion) → Balanced.
     Each team also gets a damage profile (AP-heavy / Mixed / AD-heavy) from Data Dragon's attack/magic ratings.
   - Outputs: `silver/my_games.parquet`; `gold/my_champ_winrates.csv`, `my_wr_by_enemy_comp.csv`,
     `my_wr_by_my_comp.csv`, `my_champ_vs_enemy_comp.csv`; `gold/powerbi/fact_my_game.csv`.
     Win rates carry 95% Wilson intervals. Remakes are dropped.
   - Two years of ranked is often only a few hundred games, so most champion × comp cells are small. Read the
     intervals, not just the point estimates.
4. **Report**: new silver/gold tables plus Power BI pages, reusing the same bronze → silver → gold layout.

## Reading the results for role choice

- **pct_primary** is roughly demand for a role. High-demand roles such as Mid are harder to land as primary.
- **avg_share_on_primary** is how much of their play a role's mains actually get on it. A low
  value means those mains get pushed onto their secondary or autofilled often.
- A good queue pairing combines the role you want most with a role that is under-demanded
  (high avg_share_on_primary, low pct_primary).

## Known biases

- The sample comes from page 1 of each division on the ladder, not a random draw from the whole tier.
- Inferring roles from the last 20 games mixes primary, secondary and autofill games, and duo partners can skew it.
- `teamPosition` is Riot's post-game guess and is occasionally wrong, for example on lane swaps.
