# ladder-strava

Ladder (joinladder.com) has no export and sends Strava only a title, a time and your heart rate. This repo gets your own sets, reps and weights out of Ladder and into Strava, so Strava shows sets, total volume and its muscle map.

It's built to be run by an AI agent that can drive your browser and run commands on your computer, such as Claude with Claude in Chrome. [AGENTS.md](AGENTS.md) tells the agent how to do it safely.

## Your data stays yours

Everything runs on your own computer, with your own accounts. Nobody else is in the middle, including the author of this repo.

- **Ladder:** your browser reads your journal from Ladder, signed in as you, the same way the Ladder website does. The data goes into a CSV file on your computer.
- **Strava:** the script on your computer sends your sets to Strava using **your own** Strava API app and sign-in. The tokens stay in a file on your computer that only you can read.
- **Nothing else:** there's no server, no shared app, no analytics and no tracking. The code only contacts Ladder and Strava, and you can check that yourself: it's two short files.
- **Your AI agent:** the agent you use reads the CSV and the dry-run output while it works, so that information is handled under your agent provider's terms, as with anything else you ask it to do.

This project isn't affiliated with Ladder or Strava. Use it with your own accounts only.

## Easy start (no coding needed)

**You'll need:**
- an AI agent that can use your web browser and run commands on your computer, such as Claude (the desktop app or Claude Code) with Claude in Chrome
- a Ladder account, signed in at <https://www.joinladder.com/app> in that browser
- a Strava account. Strava says its API now needs a subscription.

**Copy this prompt into your agent:**

> Please help me send my Ladder strength workouts to Strava using https://github.com/JonathanMalek/ladder-strava. Download it, read its AGENTS.md, and follow it exactly. Walk me through anything I need to do myself one step at a time, such as connecting Strava. Start with my most recent Ladder workout, show me what you'd upload before you change anything in Strava, and wait for my OK.

**After a workout, just say:**

> Send today's Ladder workout to Strava.

The agent does the work. You only sign in, approve a few steps, and say yes to the upload. The first time, it walks you through connecting Strava, which takes about five minutes. After that, each workout takes about a minute.

| File | What it is |
|---|---|
| `ladder_export.js` | Runs inside your signed-in Ladder tab and exports your journal as CSV. |
| `ladder_strava.py` | Reads that CSV and sends the sets to Strava. Needs Python 3.9+, nothing to install. |
| `exercise_map.json` | Maps Ladder movements to Strava exercise types. Edit it to add or fix movements. |
| `AGENTS.md` | Instructions for your agent. |

**It only reads your own data**, with your own Ladder sign-in. It uses the private API the Ladder web app itself uses. That API isn't documented or supported, so it could change or break at any time. The export pauses between calls; please don't loop it or schedule it.

## What you do yourself (details)

1. **Sign in to Ladder** at <https://www.joinladder.com/app> in the browser your agent uses.
2. **Connect Strava, once.**
   1. Create an API app at <https://www.strava.com/settings/api>, with the callback domain set to `localhost`.
   2. In a terminal, run `python3 ladder_strava.py auth`. It asks for the Client ID and Secret (the secret is hidden as you type), then opens Strava.
   3. Click Authorize, and paste back the `http://localhost/?code=…` address you land on. It will look like an error page; that's expected.
   4. Tokens are saved to `~/.config/ladder-strava/strava.json`, readable only by you. Your agent never sees the secret.
3. **Approve each download** of the CSV, if your agent asks.
4. **Choose a mode**:
   - **upload (recommended)** posts each Ladder session as a new Weight Training activity with real structured sets. Turn off Ladder's own Strava sync first, because Strava rejects an upload that overlaps an activity that already exists. You lose Ladder's heart rate graph.
   - **describe** keeps Ladder's sync and writes a readable set list into the description of the activity Ladder posted.

Your agent shows you a dry run before it writes anything to Strava.

## Running it without an agent

1. **Export.**
   1. Open the Chrome console on your signed-in Ladder tab.
   2. Optionally set `window.__LADDER_OPTS = {first:'2026-12-01'}`.
   3. Paste `ladder_export.js` and press Enter. Chrome may ask you to type `allow pasting` first.
   4. `ladder-strength.csv` and `ladder-full.csv` land in Downloads.
2. **Connect Strava** as above.
3. **Send.** Every command is a dry run until you add `--apply`.
   ```
   python3 ladder_strava.py upload   ~/Downloads/ladder-strength.csv --since 2026-12-01 [--apply]
   python3 ladder_strava.py describe ~/Downloads/ladder-strength.csv --date 2026-12-18 [--apply]
   ```

Options:

- `--skip-cardio` leaves out Ladder's cardio finishers: unweighted rower, treadmill, bike, walk, jog and run sets. Off by default; the simplest approach is not to mark a finisher done in Ladder if you skip it. Use this flag if you tend to click through them anyway. Strength moves such as Farmer's Walk and Walking Lunge are never left out, and the dry run lists whatever was.
- `--weight per-hand` halves two-dumbbell weights. One-weight moves (goblet squat, swing, pullover, single-arm work) and single-kettlebell moves stay as logged. The default uses exactly the number you entered in Ladder.

A description block looks like this:

```
— Ladder sets —
DOUBLE WIDE (Back)
• Chest Supported Row: 8 @ 70 lb, 8 @ 110 lb ×2, 9 @ 110 lb
— end Ladder sets —
```

## Strava API notes

- Strava's support FAQ says API access now needs a Strava subscription. Check that your account can create an API app before you start.
- Strava is moving its API to `https://api-v3.strava.com` in early 2027. The date isn't announced yet, and the current URL keeps working until then. When it is announced, set `STRAVA_API_BASE` (and `STRAVA_OAUTH_BASE`, if Strava moves the sign-in URLs too) to switch without waiting for a new version of this repo.

## Known gaps

- **The mapping is close, not exact.** Strava tags every set with one of its own exercise types. Ladder has hundreds of variants, so `exercise_map.json` maps each to the nearest type. For example, "Lateral Raise - Egyptian" becomes a generic lateral raise. The map covers about 99% of 18 months of one user's sets. Unmapped movements are listed and left out of the upload. Add an entry to fix one; pull requests are welcome.
- **Set order follows Ladder's plan.** Sets go in the order the workout lists them, block by block. CSVs exported before v0.2.0 lack the `entry_ord` column, so their sets are ordered by section and movement, light to heavy.
- **Start time is estimated.** It's the save time minus the session timer, in your computer's time zone.
- **Where sets show.** The Strava website shows sets, volume and the muscle map. The per-set detail is in the mobile app.

## License

MIT. See [LICENSE](LICENSE). Provided as is, with no warranty.
