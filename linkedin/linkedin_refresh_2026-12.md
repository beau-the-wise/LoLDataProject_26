# LinkedIn refresh: League Role Lab (Dec 2026)

## Projects entry (edit the existing one)

**Title**
League Role Lab: ranked analytics to live draft assistant (Python, Power BI)

**Dates:** Dec 2026 – Present

**Description**

Analytics on League of Legends ranked data from Riot's official API, grown from two reports into a draft-day toolkit.

1) Role selection: Riot doesn't publish which roles players queue for, only what they end up playing. An EM mixture model with bootstrap 95% intervals estimates queued roles from 28,938 games across 1,669 Silver–Diamond players. ADC players land their primary in ~74% of games vs ~63% for Support; autofill is a steady 7–9% in every tier.

2) My champions vs. team comps: every team in 598 of my ranked games classified into comp archetypes, win rates with Wilson intervals. My own team's comp mattered far more than the enemy's; the weak spot was a team with no peel.

3) Lobby rubric: one offline page for champ select that ranks bans (P(enemy picks it) × my win-rate drop), picks from my pool (patch win rate, my record, synergy, matchups, comp fit) and a blind-pick penalty scaled by pick slot. Small samples are shrunk to priors so a 4-0 record can't top a list.

4) Champion map: every champion in every role on one chart per patch. Height = tier (expert tier list first, data tiers as fallback), left-to-right = blind-pick safety, plus "what does this game need?" filters and a pool-gap check that names the champion to add.

5) Live champ select (in testing): reads the League client's local API once a second and re-ranks picks and bans as champions lock in. Local only: no Riot servers, no API key, no player names.

One command refreshes everything each patch. Built as a bronze → silver → gold pipeline in Python feeding a Power BI star schema (DAX, rank slicer), structured to be Microsoft Fabric-ready.

**Skills to add:** Statistical modeling, Data visualization, REST APIs, Bayesian shrinkage (or "Statistics"), HTML/JavaScript

---

## Optional feed post

I kept going on League Role Lab.

It started as a question Riot's data doesn't answer directly (which roles do players actually queue for?) and turned into the tool I now open every game:

• A champion map: every champion in every role on one chart per patch, tier vs. how safe it is to pick blind
• A lobby rubric that ranks my bans and picks by expected win-rate points, not vibes
• A live champ-select page that reads the League client locally and re-ranks as picks lock in

Same pipeline underneath (Riot API → Python bronze/silver/gold → Power BI), same rule throughout: shrink small samples hard, show the interval, and don't let a 4-0 record top a list.

Code: github.com/beau-the-wise/LoLDataProject_26

#DataAnalytics #Python #PowerBI #LeagueOfLegends
