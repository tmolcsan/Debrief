# Debrief — your daily news, minus the noise

Every morning (by 6:30am NZ time) and again around midday, Debrief:
1. Gathers the past week's coverage for each of your topics from Google News and trusted outlet feeds.
2. Excludes Fox News, and never links you to a hard paywall when a free outlet has the same story.
3. Groups articles about the same story and ranks each one by **how many outlets are reporting it**, **top-story placement**, **source quality** and **fit to your topic**.
4. Uses a free AI model to judge importance, remove off-topic items (e.g. Brisbane Broncos) and write a 2–3 sentence summary.
5. Publishes the result to your private-link web app and your iPhone widget.

The app then applies **your reading habits**: the articles you open and your 👍 / 👎 taps. Only stories above the importance bar are shown, and a quiet topic simply says *"Nothing significant reported in this period."*

**Cost: $0.** It uses GitHub (free account), GitHub Pages, GitHub Actions, GitHub Models (free AI) and the Scriptable app (free).

---

## One-time setup (about 15 minutes, can be done on iPhone)

### 1. Put the code on GitHub
1. Create a free account at github.com if you don't have one.
2. Create a **new public repository** called `debrief`.
3. Upload the contents of this folder to it, or ask Claude to push it for you.
   > Public is required for free GitHub Pages. Your topics will be visible to anyone who finds the repo, but nothing personal is stored there. Saved stories, learning and settings stay on your phone.

### 2. Turn on the website
Repo → **Settings → Pages** → *Source: Deploy from a branch* → Branch **main**, folder **/docs** → Save.
Your app's address will be `https://YOUR-USERNAME.github.io/debrief/`.

### 3. Turn on the news updates
1. Repo → **Settings → Actions → General** → *Workflow permissions* → **Read and write permissions** → Save.
2. Repo → **Actions** tab → enable workflows if prompted → **Refresh news** → **Run workflow**. The first run takes 3–8 minutes.

### 4. Add the app to your Home Screen
In Safari, open your app address → Share → **Add to Home Screen**.

### 5. Add the widget
1. Install **Scriptable** (free) from the App Store.
2. In Scriptable, tap **+**, paste the contents of `widget/Debrief-widget.js`, change the `APP_URL` line to your address, and name the script *Debrief*.
3. Long-press the Home Screen (or the Today View on the page to the left) → **Edit** → **Add Widget** → Scriptable → **Medium** or **Large** → tap the new widget → *Script: Debrief*, *When Interacting: Run Script*.
   Tap a headline to open that article. Tap the widget header to open the app.

### 6. (Optional) Edit topics from inside the app
Settings → *Edit topics & search terms* needs a GitHub token. To create one: github.com → Settings → Developer settings → **Fine-grained tokens** → Generate. Limit it to the `debrief` repository with **Contents: Read and write** and **Actions: Read and write** permissions. Paste the token into the app once; it is stored only on your phone.
You can also edit `config/topics.json` directly on github.com.

---

## Everyday use
- **Open the app.** Choose **Past day**, **Past 2 days** or **Past week**. The app highlights the best option based on when you last opened it.
- **Read article →** opens the original source.
- 🔖 saves the story for later, ⇪ shares it, 👍 asks for more like this, 👎 hides the story and shows you less like it.
- **Settings** lets you turn topics on and off, choose fixed or importance-based section order, set strict or balanced selectivity, set the maximum stories per topic (1–5), and reset learning.

## How "important" is decided
| Signal | Where |
|---|---|
| Number of independent outlets covering the story | server |
| Google top-stories placement | server |
| Trusted / preferred outlets, NZ boost for data centres | server |
| AI editor rating, 0–10, strict scale (routine results, rumours, opinion and listicles score low) | server |
| Articles you open, 👍 / 👎 by topic and keyword | your phone |

The default bar is **6/10**. For the broad "top stories only" topics (Premier League, NBA, NFL, golf, tech) it is **7/10**.

## Free-tier notes and fallbacks
- **AI:** By default this uses GitHub Models (free, with daily rate limits). About 20–40 calls a day are needed, well within the free limits. Summaries already written are cached and reused.
- If GitHub Models is ever unavailable, the update still runs in **basic mode**: rankings are still based on outlet coverage, and the summary comes from the article's own description. The app shows a small note when this happens.
- **Alternative AI (also free):** create a key at aistudio.google.com. Add it as a repository secret named `GEMINI_API_KEY` (Settings → Secrets and variables → Actions), then set `"ai_provider": "gemini"` in `config/topics.json`.
- **Sharing with someone else:** they can *fork* the repo and follow the same steps to get their own topics.

## Files
```
config/topics.json      your topics, searches, blocked/paywalled/preferred outlets
pipeline/build.py       the news collector, ranker and summariser (Python standard library only)
.github/workflows/      the schedule (16:15 and 22:45 UTC = ~5am and ~midday NZ)
docs/                   the web app (served by GitHub Pages) + data/briefing.json
widget/                 Scriptable widget
tests/test_pipeline.py  offline tests: python3 tests/test_pipeline.py
```
