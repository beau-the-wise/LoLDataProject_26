# Outreach drafts

Edit these in your own voice before sending. Fill the `<...>` parts. Every number below comes from the pipeline as of
2026-12-17 (sources in brackets); rerun the step and update the number if you post later.

---

## DM to a Clash captain or friend's stack

> Hey <name>, I've been building a League draft tool on Riot's API and I'm looking for a few teams to try a free
> draft-prep report before your next Clash.
>
> You send me each player's Riot ID and the champs they plan to play; I send back one page with:
> - where each player's pool is thin (no safe blind pick, no AP option, one ban away from empty)
> - the strongest 5-man comps you can actually build from your pools
> - which bans hurt your pools most, and which of your champs the other team will likely ban
>
> Here's a sample on made-up pools: <link or attach public_sample_team_prep.html>
>
> Free. All I ask is 10 minutes of honest feedback after you play. Interested?

## DM to a collegiate captain / student coach

> Hi <name>, I saw <school> plays in <league>. I've built a draft-prep tool on Riot's official API (Python
> pipeline, ~20k ranked games a patch) and I'm running a free pilot with a few rosters this split.
>
> For your starting five it produces a pool audit per role (blind safety, damage type, frontline, meta depth), ranked
> 5-man comps from the champions your players actually play, a ban playbook, and optional scouting of an opponent's
> five.
>
> Sample report: <link>. If it'd save you prep time, I'd do one for your roster before your next match in exchange for a
> short call afterwards on what was useful and what wasn't.

## DM to a coach (Metafy / Discord)

> Hi <name>, quick one: do you do champion-pool or draft prep for your students' teams by hand? I've built a tool that
> turns 5 Riot IDs into a one-page pool audit + comp and ban plan (sample: <link>). I'm looking for 2–3 coaches to
> try it free on a real client and tell me whether it saves time or misses what you actually look at.

---

## Findings post (r/summonerschool)

**Title:** I tracked 598 of my ranked games and backtested 20k ladder games: picking "meta" champions barely moves win rate

> I've been building a League analytics pipeline on Riot's API (NA, Silver–Diamond ranked solo queue) and a few
> results surprised me enough to share.
>
> **1. A champion's recent strength barely predicts who wins the lane.**
> I scored every pick using the last three patches (26.20–26.22): the champion's win rate in that role, the lane
> matchup, and bot-lane duo synergy, all shrunk toward 50% so small samples can't dominate. Then I tested it on the
> next patch (26.23, 10,581 games, not used to build the scores).
> - The higher-scored champion in a lane was on the winning team **51%** of the time.
> - The top quarter of picks won **51.5%**; the bottom quarter **48.9%**. That's a **2.6-point** spread between the
>   best and worst quarter of picks. [draft_eval ladder backtest]
>
> **2. In my own games, tier didn't matter at all.**
> 598 of my ranked games: picks rated OP/S/A won **47.8%** (95% CI 41.7–54.0%, 249 games); B/C/D picks won
> **48.1%** (42.9–53.4%, 349 games). [draft_eval personal history] One player, so take it as one data point, but
> it's what pushed me to look at the team level instead.
>
> **3. Queueing two roles, you get your primary about two games in three.** Riot doesn't record which roles you
> queued for, so I fitted a mixture model to 1,669 Silver–Diamond players' role histories (28,328 games). For players
> who queue a primary and a secondary, the primary lands in **74%** of games for ADC, **66–69%** for Top, Jungle
> and Mid, and **63%** for Support; about **8%** of games are autofill. [mixture model, 95% bootstrap intervals in
> the link] Interactive version, where you pick your pair: <role-odds link>
>
> **What I take from it:** at this level, the champion is a small lever. What seemed to matter more in my data was
> the team's comp (my worst spot was a team with no peel) and not having a pool that two bans can empty.
>
> Happy to answer questions about the method. If you run a Clash team and want this done on your five players'
> pools, DM me; I'm doing a few for free while I test it.

Before posting: host `role-odds.html` (GitHub Pages on the public repo works) and put the link in. Check the
subreddit's rules on self-promotion; if the last paragraph breaks them, cut it and answer DMs only.

---

## LinkedIn post

> I ran an out-of-sample test on my League of Legends draft model and the result was humbling.
>
> Scores built on three patches of ranked games (champion strength, lane matchup, duo synergy, all shrunk toward a
> prior) picked the lane winner on the next patch 51% of the time. The best quarter of picks beat the worst quarter
> by 2.6 percentage points.
>
> That's a small edge, and I'd rather know it than report the in-sample number. It changed what I built next: a
> team-level report (pool gaps, comps, ban plan for five players) instead of a better champion ranking.
>
> Python (bronze → silver → gold on Riot's API), Wilson intervals, an EM mixture model, Power BI. Repo: <link>
>
> I'm now testing the team report with a few Clash and collegiate rosters. If you coach or captain one, I'd like
> to hear from you.

Point 3 uses the same numbers as `role-odds.html` and the LinkedIn draft (`get_primary` in
`data/gold/model_odds.json`, two-role players). `data/gold/model_roles.csv`'s `games_on_it_when_primary` column is a
different measure: it includes mains who only ever play their role (70–82%), so don't quote it next to the page.
