# Prompt for ChatGPT (paste below the line, then attach the files)

Attach:
1. `C:\Users\david\Videos\Captures\LoL_dash_v1 2026-12-02 21-47-14.mp4` (Power BI walkthrough, ~6 min, 346 MB)
2. `C:\Users\david\Downloads\role-odds-demo.gif` (role checker, 20 frames)
3. A royalty-free smooth jazz track you downloaded yourself (YouTube Audio Library or Pixabay Music; check the licence allows commercial/social use)

---

You are a video editor working in Python (moviepy + ffmpeg). I've attached two screen recordings of a data-analytics portfolio project and one royalty-free smooth jazz track. Make two short demo videos for LinkedIn and a portfolio page.

**Video A: Power BI report, 60–75 seconds.** Source is the MP4 (about 6 minutes, 3 report pages). Keep these moments and cut everything else, especially dead air and the idle stretch around 3:15–4:45:
- 0:00–0:08 page 1, "Chance you get your primary role" (establishing shot)
- 0:30–0:50 rank slicer being clicked (Silver, then Gold)
- about 1:30–1:45 Diamond selected; Top drops to 55% with a wide whisker; tooltip shown
- about 2:00–2:10 page 2, "My champions": 598 games, 48.0% win rate, bar chart with 95% whiskers
- about 2:50–3:15 Solo/Duo filter (499 games), then the date range narrowed (224 games, 50.4%)
- about 4:50–5:05 page 3, "Vs team comps", three charts and the champion × comp matrix
- about 5:40–5:55 clicking the red "Balanced" bar filters the page to 123 games at 35.8%

Speed up mouse travel and waits to 1.5–2x where nothing changes on screen, but keep each result on screen for at least 2 seconds. Use short crossfades (0.3 s) between segments. Before trimming, check each timestamp against the actual footage and adjust to the nearest clean moment.

**Video B: role checker, 25–35 seconds.** Turn the GIF into an MP4: hold each frame about 1.2–1.8 s (longer on frames showing a result), and add a subtle zoom-in on the big percentages.

**Both videos:**
- Music: the jazz track at about −20 dB under the visuals (it's background only), 1 s fade-in, 2 s fade-out, trimmed to the video length.
- Add a 2-second title card at the start: "League Role Lab" / subtitle "Ranked analytics with Python & Power BI" (dark violet background #2A1146, gold text #E0B65A). Add a 2-second end card: "github.com/beau-the-wise/LoLDataProject_26".
- Optional lower-third captions, 3–6 words each, white on a translucent dark bar, timed to each segment (for example "Pick any mix of ranks", "95% intervals on every bar", "Click a bar to filter the page").
- Export 1920×1080 (pad the role checker to 16:9 with the dark background), H.264 MP4, 30 fps, AAC audio, each file under 25 MB. Also export a 1080×1080 square version of Video A for the LinkedIn feed.
- Give me download links for all files plus a list of the cut points you used.
