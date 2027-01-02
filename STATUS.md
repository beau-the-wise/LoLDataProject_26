# Status

*Last updated: 2027-01-01. Update this file at the end of every work session.*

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
- **Scoring calibration & live win-rate tracking (`2026-12-17`, uncommitted):**
  - Calibrated `champ_map.py` (`K_MU = 100`, `K_SYN = 150`, `TIER_MIN_GAMES = 300`, ally bot/support `synergy` in `live.json`) and `live_lobby.py` (personal record `K_ME = 25` for `5+` games, ally synergy, expected pick-rate-weighted ban threats, and `DraftLogger` writing `draft_log.jsonl`).
  - Added `draft_eval.py` (out-of-sample ladder backtest + personal history + `draft_log.jsonl` ↔ `my_games.parquet` win-rate matching) and hooked it into `patch_update.py`.
  - Updated `collect.py` (`--refresh-days 3.0`) and `draft_data.py` (incremental reads) so patch updates pull new-patch games and rebuild fast.
- **Team Draft Prep kit (`2026-12-17`, uncommitted):**
  - Added `team_prep.py`, `team_prep_template.html`, and `team_roster.example.csv` (commercial-safe, Riot-data-only 5-player roster audit, comp sandbox, recommended 5-man comps, and scrim ban playbook under `data/gold/teams/<team>/`).
  - Fixed: `team_prep` crashed on `classify()`'s tuple return; "Mixed" damage champions (Gnar, Jax, Braum) now count
    as both AP and AD, so pools with them are no longer flagged "No AD/AP option".
- **Pilot phase (`2026-12-17`, started):** [`pilot/`](pilot/README.md) holds the plan to test demand before building
  anything paid: free Team Draft Prep reports for 3–5 Clash/collegiate teams or coaches, success criteria, outreach
  and findings-post drafts (`outreach.md`), the feedback survey, a tracker template, and a ladder-only
  `sample_roster.csv` for a public sample report (no player data).
  - Done (2026-12-17): sample report hosted as a private claude.ai artifact for the DMs; findings post's role
    numbers now match `role-odds.html` (two-role players: 63–74% get their primary; `model_roles.csv`'s 70–82%
    includes single-role mains, a different measure).
  - Not done: `team_prep --fetch` on real Riot IDs is untested (key expired 2026-12-17). Hosting `role-odds.html`
    on GitHub Pages, sending the DMs and posting are yours.

## Deadline: ready for the new season by Wed 2027-01-06
Riot: patch 27.1 is scheduled for Jan 6. Season 3 ranked ends Jan 6, 23:59 server time. Ranked is off until Ranked
Rush opens (day not announced), and every visible rank restarts at Iron IV. Riot can move patch dates.

Before Jan 6:
- [x] Weekly ladder crawl: finished 2026-12-27 13:36 and brought in 26.24 (1,272 games so far; 26.23 has 11,330).
      Next one due about Jan 3, just before 27.1. League Lab shows when. SkillCapped's 30 tiers are on 26.24.
- [x] Champion map: seasons aren't mixed. It stays on 26.x until 27.x has 3,000 crawl games, then uses only 27.x
      (done 2026-12-27, simulated with relabelled games; `season_window` in `champ_map.py`).
- [x] Soft tiers early on: tiers and ladder win rates count 25% on day one, rising to 100% at 10,000 new-season games
      (`tier_trust`; live champ select and the pool review both use it). The three numbers are judgement calls.
- [x] Pool slots and the lobby rubric page use the same season window.
- [x] SkillCapped tiers: `sc_tiers` no longer carries last season's tiers into 27.1.
- [x] Ladder crawl: from Jan 6 to Feb 15 it samples last season's Silver-Diamond players, since visible ranks mean little
      right after the reset (`RESET`, `RANKS_SETTLE` in `collect.py`). Saved player IDs only work with the API key that
      fetched them: if the Riot key changes to the personal one, crawl once on it before Jan 6.
- [x] Pool review: break-even uses LP logged since the last ranked reset only (Riot promises much bigger LP gains).
- [x] Buffs and nerfs move a champion's patch points, not my record (2026-12-28, `personal_edge.py`, scoring v3). Each of my
      games is compared with the champion's shrunk ladder win rate as it stood on that game's patch, in every tool. About 570
      of my 643 games are from before the crawl starts (26.15), so they are judged against 50%. My own games are left out of that
      ladder. Simulated Lucian C to OP: patch part up 12 points, my
      record +0.7 before and after (without fading: +3.0 both; the old way: +3.4 -> +2.1).
- [x] My old games fade and tiers count half as much (2026-12-28, my choice): half after 12 patches, last season x0.5 again
      (`FADE_PATCHES`, `FADE_SEASON` in `personal_edge.py`), and 1.5 points a tier step instead of 3 (`TIER_STEP` in
      `champ_map.py`). SkillCapped stays the source of truth for tiers.
- [ ] Save the final Season 3 rank, so rank tracking has a clean "before".

After 27.1: enter SkillCapped's 27.1 tiers, crawl within the first few days, and again weekly.

## Roadmap (next steps, in order)
0. **Run the pilot** ([pilot/README.md](pilot/README.md)): send the offer to 3–5 teams, post the findings piece,
   and decide go / no-go on a paid version after 4 weeks or 5 teams. Apply for a Riot personal/production key early.
1. Play a few games with the new team-mix scoring (2026-12-20) and note where it still disagrees with your read.
   Pool only vs all: now a switch in live champ select (All / Pool only).
2. Each patch: add SkillCapped's tiers to `lol_roles/skillcapped_tiers.csv`, then run
   `python -m lol_roles.patch_update --riot-id "Beau the Wise#NA1"` (crawl, my games, map, rubric).
   Season 17 (27.1) brings new items and runes, so expect big tier shifts.
3. **Pool planner** (scoped 2026-12-20). Phase 1 done: `pool_slots.py` gives every champion in every role a slot
   (main job) and tags; `lol_roles/pool_slots.csv` is yours to edit. Phase 2 done: availability per champion (ban
   rate, pick rate, unavailable at an average draft position) and each slot's cover, from the crawl (26.20-26.23 for
   now; 26.24 after the weekly crawl, so Kayle's ban rate, 2.5% before her OP patch, will rise). Phases 3–4 done: a
   Pool tab in live champ select (session toggles saved to `session_pool.json`, coverage chart, gap suggestions with
   + add); the session list is your pool for live scoring. Phases 5–6 done: a game plan
   (starting order + main/backup per slot) in the Pool tab and the lobby screen; in the draft, same-slot
   replacements when a pool champion is banned or taken, which pool champions bring what the team needs, and an
   All / Pool only switch. Next: play with it and tune `UNAVAIL_W`, the 85% thin cut and the slot lists.
   Current gaps: Top has no tank and a thin counterpick slot (Teemo alone, 21% unavailable), Jungle no assassin,
   Mid no scaling carry or lane bully, Bot no mage.
4. **Dodge advisor** (agreed 2026-12-21; the missing lobby decision). In champ select: is this draft bad enough
   that the dodge penalty beats playing it? Pieces, in order:
   - *Score → win chance.* **Done 2027-01-01** (`win_odds.py`). Was: calibrate the pick score into a probability (ladder backtest first, then my logged
     drafts), so "EV" is literal. Needs the whole draft (both teams' picks, my pick), not just my pick's rank.
   - *LP context.* The same dodge costs differently at 0 LP and at 60 LP: demotion risk, the LP cushion, games to
     recover. Riot's current dodge penalties (LP and queue lockout, first vs repeat dodge in a day) go in a
     config, checked each season. Note from 2026-12-20: dodging keeps your autofill protection.
   - *MMR vs rank.* LP gained per win and lost per loss shows whether MMR sits above or below the rank, which sets
     what a game is worth. Raw material started 2026-12-21: `live_lobby` writes a `ranked` event (tier, division,
     LP, wins, losses, solo and flex) to `data/bronze/lobby_log/` whenever it changes. Match-v5 has no LP.
   - *Output.* One line in champ select: expected LP if I play vs if I dodge, plus the reason (draft gap, LP spot).
5. **Game review page.** One page per game joining what's already logged: the champ select timeline from
   `lobby_log` (hovers, bans, locks, the tool's top 3 at each step), queued vs assigned role, my pick vs the
   ranking, then the result (grade, KDA, damage and gold shares from `my_games`) and the LP change. Keyed by
   `game_id`. The "fine tooth comb" view.
6. **Queue-again advice.** Win rate by game number in a session, after 1/2/3 losses in a row, and by time of day,
   from `my_games` (match timestamps: add `game_start` to `my_history` / `my_comps` if not kept). A "stop for
   tonight" flag in the lobby when the numbers back it, with the interval shown.
7. **Rank tracking** (idea, 2026-12-27; keep it small until the new season settles). A rank/LP timeline from the
   `ranked` events `live_lobby` already logs (first entry: Silver I, 60 LP, 2026-12-21). Later: what to prioritize
   at each elo, Gold vs Platinum, from the ladder crawl's tendencies by tier.
8. **ARAM Mayhem team analysis** (idea, 2026-12-27): a separate build, after the champ pool work.
9. **League series episode: "How many teams are there?"** (idea, 2026-12-30). Build it before the next ladder crawl
   (due about 2027-01-03), then rerun the numbers on the new data and release around Jan 3-4. The visual is a funnel that
   narrows the total step by step. Numbers so far (patches 26.22-26.24, 173 champions in our champion data):
   - Any 5 of 173 champions: 1,218,218,079.
   - Sensible teams (each champion picked 100+ times in that role): 321,255,171.
   - Ways to build each comp (3+ of 5 on the plan): dive 30,309,188; teamfight 26,785,755; poke 18,722,463;
     protect 4,158,505; split push 2,245,006. A team can count as more than one comp.
   - Then lock in picks: Smolder bot and Nami support leave 180,988 sensible teams, 5,168 of them dive.
   - Hook: of 34,563 real ladder teams, only 15 line-ups of five showed up more than once.
   After the crawl: `python -m lol_roles.comp_traits`, then copy the new numbers from the Team comps page.
10. Possible later work (not started): move to Microsoft Fabric. The data is already laid out for a
   lakehouse; the README's design note lists the three steps.

## Playtest notes (2026-12-19 games, noted 2026-12-20)
**Done 2026-12-20:** picks freeze after lock-in; team-mix scoring reads locked, then hovered, then each open
role's usual pick, and drives the "needs" flags ("Team needs a frontline", "Frontline falls to you",
"Team needs AP damage"). Research behind it (crawl 26.21-26.23, 18,189 games, team win rate):

| Finished team | Effect | Real? |
|---|---|---|
| No AP at all | -6 pts | yes |
| One AP only | -1.5 | borderline (model shrinks it to -0.5) |
| 4+ AD | -4 to -5, with or without a tank | yes |
| 3-4 AP ("AP-heavy") | ~0 | no |
| 0-1 frontline (tank or fighter) | -2 | yes |
| No tank, given a frontline | ~0 | no |
| 2+ stealth champions, yours or theirs | +-1, inside the noise | no |

So "too AD" is the real risk, not "too AP", and a bruiser fronts as well as a tank. The notes below are the
original observations.

- **Too much of one thing invites counter-items (your note, 2026-12-20).** Stack one trait and the enemy buys
  the answer (anti-heal vs healing, armor vs all-AD, control wards vs stealth). Healing measured (40 champions
  with real healing, same games): 0 healers 48.5% (clearly below 50%), 2 healers 51.2% (clearly above),
  **4+ healers 44.8%** (241 teams, 95% range about 38.6-51.0, so suggestive, not proven): some healing helps,
  stacking it may cost. Rare (under 1% of teams), so noted, not scored yet.
  Mobility (your "run-and-gun" idea): no clear effect; if anything more mobility trends slightly down
  (0 mobile 51.3%, 4 mobile 48.0%, both inside the noise). Full chart: `python -m lol_roles.comp_traits`
  -> `data/gold/comp_traits.html` (10 traits, win rate by count, 95% ranges).
  Also measured: poke (1 poke champion is best, 0 slightly worse), hard CC, shields, ranged (0 or 5 ranged
  low, small samples), stealth: none clear. The all-AD penalty is the same "too much of one thing" pattern,
  and it is scored. Later, not now: in-game builds (too many extra dimensions for this stage).
- **"Bot or Top primary, Fill secondary" checked (2026-12-20).** The ~96% "get your primary" for X/Fill is
  overstated. It comes from the model's one-role players, but one-role is mostly a low-demand-role effect
  (52% of Support mains and 41% of Jungle mains play one role 90%+, only 25% of Bot and 12% of Mid mains),
  not a Fill effect, and the group is defined by having few off-role games (circular). Off-role games of
  one-role players land mostly on Mid/Top, not evenly (model splits them 25% each). Off-role costs ~10 pts
  (41.3% vs 51.2%, 322 games). Riot doesn't record queue choices, so X/Fill vs X/Y is untestable on the
  ladder; the fix is logging your own queued roles per game (not done yet). Riot 2026: autofilled players
  are matched against autofilled players in the same position first, and dodging keeps your autofill status.
- **Own team vs enemy comp (your question, 2026-12-20).** Your 600 games: your own team's comp class moves
  your win rate (p = 0.049, borderline), the enemy's does not (p = 0.95). Ladder, leave-one-patch-out on 23k
  games: the per-champion "Enemy has ..." deltas do not come true in unseen games (slope 0.015, 1 = real) except
  "Enemy is AD-heavy" (slope 1.5). Only that and "rest of your team AD-heavy" are still scored and shown
  (`SCORED_SITUATIONS` in live_lobby); the "2+ tanks / 3+ melee / ..." lines are gone. (On the ladder as a
  whole, own-comp and enemy-comp effects are mirror images, so the real question is per champion, as tested.)
- **Per-game numbers and grades (2026-12-20).** Your games now keep KDA, gold earned, kill participation,
  damage and gold share: `data/gold/players/me/recent_games.html`. Riot's match data has no S/A grade and
  mastery's grade list resets, so live_lobby saves the client's end-of-game screen (`data/bronze/eog/`);
  check after your next game (with live_lobby running) that the grade is found.
- **Team plan (identity), built 2026-12-20.** Five plans (dive, poke & siege, protect the carry, teamfight,
  split push), champion lists in `comp_traits.py` IDENTITIES. Measured, same 18k games: being "committed"
  to one plan does not win more by itself (3 of a plan 50.0%, 4 of a plan 49.2%). What matters is which:
  **teamfight keeps paying** (3: 51.7%, 4: 54.6% on 196 teams); **dive turns bad at 4** (48.0%, 5: 33%);
  **poke turns bad at 3** (48.0%); protect and split: flat. Live champ select now has a "Team plan" card
  (what your locked/hovered teammates are building, what one more is worth, strong picks that fit) and each
  pick gets up to +-3 pts for building or over-stacking a plan (step between counts shrunk by K=400 teams).
  Lists are judgement calls: edit them and re-run `python -m lol_roles.comp_traits`.

- **Recommendations keep changing after you lock.** Once your champion is locked, live champ select still
  re-ranks "Your options" as other players pick, as if you still had a choice. Should freeze, or switch to
  a "your locked pick" view (matchup, your record vs them).
- **Flags miss things.** Played Warwick top (it was suggested); the team needed someone tankier and nothing
  flagged it. The "needs" line only says "No tank on your team yet" when there are zero tanks, and the comp
  situations only switch on at 3+ (e.g. 3 of your 4 teammates AP), so smaller imbalances never show. Pinned for later.
- **Read the comp the way you do in lobby: by who's left to pick.** The flags only count locked champions.
  You also read the roles still to come: if support locked Nami and jungle and top locked non-tanks, the
  frontline falls to your lane, so it should say so. Teammates still to pick should count by role and
  hover (an ADC is almost always AD, a support may or may not tank, a hover is a strong hint). Hard to
  configure, but this is the gap that has you overruling the tool; so far it hasn't helped much in lobby.
- **AP/AD balance is weak.** Checked: a team that's AP-heavy (3+ of the other 4 locked) only adds each
  champion's measured win-rate change, and in the crawl that barely favours AD (AD champs +0.4 pts on average;
  on AD-heavy teams AD champs lose about 1.9). With 2 AP teammates nothing happens at all.
- **Comfort picks over meta picks.** Garen is strong but you fed against him; Warwick felt off. Plan: watch a
  SkillCapped tier video, then put the picks you're comfortable with in `lol_roles/lobby_pool.csv` (TOP) and
  their tiers in `lol_roles/skillcapped_tiers.csv`. Answered 2026-12-20: live champ select has an
  All / Pool only switch, and the Pool tab sets the session pool.

## Playtest notes (2026-12-21 games, reviewed same day)
- **End-of-game grade: fixed.** The end-of-game screen (`/lol-end-of-game/v1/eog-stats-block`) has no grade at
  all. The grade comes with the champion mastery notification for the game (`/lol-champion-mastery/v1/notifications`,
  `playerGrade`; `memberGrades` lists premades too). `save_eog` now stores it as `playerGrade` in the saved
  file, and tops up a file without one on a later check, even after the screen is closed. `find_grade` reads it
  first. Backfilled the Kayle game (S). The two Fizz games' grades are lost: the client only keeps the latest
  notification. `save_eog` also drops the post-game chat login fields (`mucJwtDto`, `multiUserChatId`,
  `multiUserChatPassword`); they were removed from the files already saved.
- **No frontline, Kayle over Malphite: the model was roughly right.** Last pick top, Brand/Annie/Quinn/MF
  locked, no frontliner. I picked Kayle and won 10/6/16. Checked on the crawl (16.21-16.23, 36,383 teams): teams
  with no frontline win 47.5%, with one 49.0%, with two 50.5%. Jointly that's 0 frontline -3.6 pts (only 2% of
  teams, +-3.7) and 1 frontline -1.9, so the first frontliner is worth about +1.7 at most and the second one is what
  matters. No-frontline teams with 4 ranged won 51% (311 teams). So a run-and-gun team can skip the lone tank.
  The bug: the old single "0-1 frontline" term made a lone frontliner worth exactly 0 *by construction*. Now
  `champ_map.MIX_TERMS` has a nested `front0` term on top of `front01`. Refit over 26.20-26.23: `front01` -1.74,
  `front0` -0.44 (shrunk while noisy). Replayed, Malphite/Ornn now get +0.4 over Kayle/Teemo in that draft,
  still behind Teemo and Kayle on record and mastery. No "Frontline falls to you" flag (needs +1.0), which
  fits the data. The draft log shows Kayle ranked #1 once Akali locked.
- **Role-odds data point:** queued Mid/Fill, got Top (Kayle game). Riot's match data doesn't record queued roles.
  **Done same day:** `live_lobby` now records the whole process. `draft_log.jsonl` records gain `queued`,
  `queue_id`, `assigned`, `got` (primary / secondary / fill / autofill) and `game_id` (joins to `NA1_<gameId>`).
  `data/bronze/lobby_log/<date>.jsonl` is an event log written only on change: lobby queue choices and party,
  queue search and ready check, game phase (dodges, game start) and every champ select change (hovers, bans,
  locks, trades, swaps) with the tool's top 3 at that moment. Chat logins and tokens are stripped. About 70 KB a
  draft. `draft_eval` prints "Queue outcomes": what you got by queued pair, and two named roles vs the model's
  odds. Needs live_lobby open *in the lobby* before queueing, since the queued roles are read there.
  Soundness, for later: the role odds are a population model (`mixture.py`) inferred from roles played, never
  from roles queued. It's a reasonable estimate with intervals, not a measurement of me. Fill is the weakest
  part ("flex" players include people who change roles). My own logged drafts are a direct check, but they
  separate only big gaps: about 30 drafts per queued pair pins a rate to roughly +-15 pts.
- **Fill out of the main views (2026-12-21).** Live page "Best queue for you" now ranks the 20 named pairs only
  (with Fill in, Bot/Fill came out #1 on the inflated Fill estimate). A queue with Fill shows under the ranking,
  unranked, with its gap to #1 (Mid/Fill 40.7% vs Bot/Support 47.3% for me now). "Your role odds" shows a
  note, not bars, for a Fill queue. The odds stay in the data, and `RolePlanner.RANK_FILL = True` restores the
  old ranking. My solo/duo record by role: Bot 190-200, Support 25-25, Top 12-17, Jungle 7-11, Mid 1-1. So
  named secondaries beat Fill for me while I learn Mid.
- **Role win rates in "Best queue for you" (2026-12-21).** The math was as designed, (wins + 50 × start) ÷
  (games + 50), but the starting point was wrong for Support (33-34) and Top (27-28). Ladder "rare" (<15% of a
  10-20 game window) means 1-3 autofilled games (-9.6 pts), while my share is over 598 games. Now a role with 30+
  of my games starts from the "some" drop (-3.4): Support 44.9% -> 47.5%, Top 44.3% -> 47.3%. Mid (4-4) and
  Jungle (8-14) stay low on little data. The crawl can't measure how much players differ off-role (20 games each
  at most), so K = 50 stays a judgment call. The footnote now shows the formula.

## Champ select overlay and draft win chance (2027-01-01)
- `overlay.py`: an always-on-top panel beside the client (role odds and best queues in the lobby; win chance, team types, options
  with odds and tips in champ select). Tested with the demo, a stand-in client window and a replay of my logged drafts. Used
  in one real draft (dodged); hiding when a real game starts is not confirmed yet.
- `win_odds.py`: the "score to win chance" step of the dodge advisor (roadmap 4). Logistic fit on champion strength, lane and
  team mix, each game described by the 4 patches before it; 23,251 games, 26.20-26.24. Beats a coin flip by 1.7 +-0.9 per
  1,000 games. Said 52.9% / won 52.7%, said 54.9% / won 54.0%, said 58.4% / won 56.9%. Team plans added nothing, so they're out.
  Shown next to the ranking, not used in it. `draft_log.jsonl` now keeps `draft_odds`, so my own drafts can check it later.
- `draft_read.py`: team types (my_comps' classes from 3 champions on) and tips. Playstyle tips are judgement calls, not measured.

## Recent games page (2027-01-01)
- Totals for the last 40 games (each next to the same number for all earlier games) and six highlight cards now sit above the
  table. Code: `recent_games.py` (moved out of `my_comps.py`), tests in `test_recent_games.py`. Dates there are UTC, so a
  late-evening game can show the next day.

## Pool review redesign (2026-12-30)
- Champion art, a top-pick banner, a champion constellation (portraits grouped by Ranked ready / Keep playing / Close /
  Needs work; size = games, ring = win rate) and Highlights now come before the numbers. Tables fold out under the cards. Code:
  `pool_art.py`, tests in `test_pool_art.py`. Verdicts and scoring didn't change.

## Champion map portraits (2026-12-30)
- The dots are now champion faces: ring = AP / AD / mixed, square = tank, glow = my pool, bigger = more of my games. Tiers
  get room by how much they show, the 90-100% blind-safe end is stretched, and overlapping faces are nudged apart. Hover gives a
  summary; the list and champion card have faces too. Tiers and scores didn't change. The page is about 7 MB because the icons are inside it.

## Dashboard opener (2026-12-30)
- My dashboard opens on every game as a dot, by deaths (wins up, losses down), over my most-played champion's art. The
  headline (72% with under 5 deaths, 35% with 5+) follows the filters and only appears when the two 95% ranges don't
  overlap. Key takeaways is unchanged apart from champion faces. Shared with other players' dashboards on their next rebuild.

## Team comps opener (2026-12-30)
- The page opens on a playable draft: click a champion to swap AD for AP and see the ladder win rate for that many AP champions
  (0 AP: 43.2%). Then "Draft rules that hold up", only results clear of 50%, then "Five ways to build a team" (each plan's
  win rate by count, with a real winning ladder team at each count), then the
  combinations (ways to build each comp, possible vs drafted share, and a counter you can lock champions into), then the
  15 charts as before.
- `comp_traits --page-only` redraws the page without touching `comp_traits.json`, which live champ select scores from. Refreshed 2026-12-30
  to patches 26.22-26.24 (17,281 games, 1,272 of them on 26.24). Replayed on 12,720 picks from 26.24, live scoring's plan
  points moved 0.12 on average, under 0.5 for 96% of picks, 1.35 at most.

## Playtest notes (2026-12-29 game, to review)
- **Playing well in a lost game: `5708048498`** (Smolder bot, loss, 5/5/3, 29 min, grade A). Cataloged only,
  nothing analyzed or changed. Not in `my_games` yet when noted; the end-of-game file is saved in `data/bronze/eog/`.
  - *My read:* a good example of me doing well. 0/0/0 all through early lane, then I took on their 10-0 mid laner and
    got a max-bounty trade. We lost after their team snowballed, and my later deaths felt like the result of a game
    that was already lost.
  - *End-of-game screen:* their Akali mid finished 28/3/4, our Aurelion Sol mid 5/19/2. My team had 15 kills and 48 deaths. I had
    the most gold on my team (12,710) and was in on 8 of the 15 kills. It has no timings, so 0/0/0, the bounty and when
    I died need the match timeline.
  - *Idea to review:* could the model allow for this, so deaths in an already lost game count less against me than
    deaths while it was still winnable?

## Weighting tests (2026-12-28, `python -m lol_roles.weight_test`)
Tested on games the estimate hadn't seen. Adopted as judgement calls: fading and the half-size tier step. Not adopted: the rest.
- **Newer patches counting more: no.** It looks better at first, but only because it makes predictions more cautious. With
  each version at its own best shrinkage, equal weights over 4 patches did better than every decay tried (13,777 matches,
  26.22-26.24; x0.8 a patch: -0.15 per 1,000 matches, 95% -0.28 to -0.01). Using only the newest patch for champions
  that clearly changed (z above 2) was worse too. All of this is mid-season; a season start may differ, so re-run it in 27.x.
- **Fading my old games: can't tell.** 493 of my games, each predicted from earlier ones, fading by patch distance (half after
  3, 6 or 12 patches) and/or halving last season: at today's `K_ME` every range includes 0 (12 patches plus last season x0.5:
  +0.4 per 1,000, 95% -1.4 to +2.1). Harmless, unproven; adopted because I want my record to be current.
- **My record counting more: no.** `K_ME` 10 instead of 25 predicted worse (-2.8, 95% -5.2 to -0.3). Leaving my record out
  predicted better (+3.6, 95% +0.1 to +6.8): my champion records vary no more than luck would make them.
- **A tier step looks overpriced.** The score gave 3 points a step (now 1.5). On the ladder a step was worth +0.4 win-rate points for data
  tiers on the next patch (95% +0.2 to +0.6; 192,224 picks) and +1.5 for SkillCapped's 26.24 tiers on 26.24 (95% -0.9 to +3.7;
  1,728 picks, so 3 isn't ruled out).
- **Can't be tested yet:** my record against SkillCapped's tiers. Their tiers exist here only for 26.24 and I have 37 games on
  it. Keep each patch's rows in `skillcapped_tiers.csv` so it can be.

## Open decisions
- **Ladder win rates look too bold.** Shrinking them by 2,400 games instead of `K_BASE` 150 predicted better (+2.9 per 1,000
  matches, 95% +1.3 to +4.6). It would make the win-rate points smaller, so tiers would matter relatively more, and it
  touches every tool. Not changed.
- `lol_roles/role_queue_odds/` (an `index.html` + `model_odds.json` from 2026-12-04) is committed as of 2026-12-20.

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
python -m lol_roles.draft_eval                    # backtest + live draft win-rate tracking
python -m lol_roles.team_prep                     # 5-player coach / Clash draft prep report
```
Full setup and what each step does: [README.md](README.md).
