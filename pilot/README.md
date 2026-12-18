# Pilot: does anyone want the Team Draft Prep report?

The next phase, before any paid product: give the Team Draft Prep report (`lol_roles/team_prep.py`) to
**3–5 real teams or coaches for free**, in exchange for honest feedback, and post one free findings piece
to see whether the analysis pulls people in. Build billing, hosting or multi-user features only if this phase
says to.

## What counts as a yes
Run the pilot for **4 weeks** or **5 teams**, whichever comes first. Then:

| Result | Meaning | Next |
|---|---|---|
| 2+ teams ask for a second report without being prompted, **or** 2+ say they'd pay $25+/month (survey Q7–Q8) | real demand | apply for a Riot production key, then build the paid version |
| Teams like it but no one asks for more / no one would pay | nice-to-have | keep it as a portfolio piece and a free tool (Path C/D) |
| Teams don't open it, or can't act on it | wrong product | look at what they *did* ask about in the calls |

Write the result in `STATUS.md` either way.

## Who to approach
1. **Clash teams**: r/ClashTournaments-style Discord servers, your own friends' stacks.
2. **Collegiate (CLoL) and amateur rosters**: college esports Discords; captains and student coaches do draft prep
   by hand in spreadsheets.
3. **Coaches selling sessions** (Metafy, Discord coaching servers): the report is prep they'd otherwise do by hand.

Start with people you already know; one warm yes beats ten cold DMs. Templates: [outreach.md](outreach.md).

## The offer (free pilot)
- One Team Draft Prep report for their 5-player roster: pool audit, gaps, recommended 5-man comps, ban playbook,
  and (if they name an opponent) scouting.
- Delivered as a single HTML file within 48 hours.
- In return: a 15-minute call or the 9-question survey ([feedback_survey.md](feedback_survey.md)) after their next
  match.

Show this sample before asking for anything. It uses ladder data only, no player histories:
```powershell
python -m lol_roles.team_prep --roster pilot/sample_roster.csv --team public_sample --title "Sample Clash Team: Draft Prep"
start data\gold\teams\public_sample\public_sample_team_prep.html
```
A hosted copy of this sample exists as a private claude.ai artifact ("Sample Clash Team: Draft Prep"); share it
from its page on claude.ai and put that link in the DMs. Rebuild and re-upload it when the crawl moves to a new patch.

## Running one team
1. **Get consent.** Every player whose Riot ID goes in the roster agrees to it. Their match history is public
   through Riot's API, but the report is about them.
2. **Intake** (in the DM or a form): each player's role, Riot ID(s) (main + alts), and the 3–5 champions they plan
   to play. Optional: the opponent's five Riot IDs for scouting.
3. **Roster file:** copy `lol_roles/team_roster.example.csv` to `data\gold\teams\<team>\roster.csv` (git-ignored,
   since `data/` is) and fill it in, one row per role, Riot IDs in `riot_ids` separated by `;`.
4. **Build** (check the key first; development keys expire every 24 hours):
   ```powershell
   python -m lol_roles.check_key
   python -m lol_roles.team_prep --roster data\gold\teams\<team>\roster.csv --team <team> --fetch --title "<Team>: Draft Prep"
   ```
   Add `--vs data\gold\teams\<team>\opponent.csv` for scouting.
5. **Read it before you send it.** Check the gaps and comps make sense for those players; drop anything
   that would embarrass you in front of a coach.
6. **Send** `data\gold\teams\<team>\<team>_team_prep.html`. Log it in `pilot\tracker.csv`.
7. **Follow up** 2–3 days after their match with the survey.

Keep your tracker in `pilot\tracker.csv` (git-ignored: it holds contacts). Copy the header from
[tracker.example.csv](tracker.example.csv).

## Rules that hold even while it's free
- **Riot API key:** a development key is for prototyping. Before the pilot grows past a handful of friendly teams,
  register the product on the Riot Developer Portal and apply for a personal or production key; approval takes
  time, so apply early. Don't charge anyone on a development key.
- **No SkillCapped data** in anything you send: `team_prep` uses only the ladder crawl and players' own histories.
  Keep it that way.
- **Other people's data stays private:** reports go only to the team they're about. Never post one publicly; use
  the public sample instead.
- **Don't promise wins.** The report tells you where a pool is thin, not that following it wins games. The
  backtest (`draft_eval`) shows how small the champion-strength edge is, and saying so builds trust.

## The free findings post
One post, built from numbers already in the pipeline, to test whether the analysis itself draws interest:
draft in [outreach.md](outreach.md#findings-post-rsummonerschool). Measure upvotes, comments, and how many people
ask "can you do this for my team?". That last number is the one that matters.
