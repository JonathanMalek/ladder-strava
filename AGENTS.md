# AGENTS.md: running ladder-strava for your user

You are helping one person move **their own** Ladder (joinladder.com) strength workouts into **their own** Strava account. The README is for the person; this file is for you.

The flow has three steps: export from Ladder in the browser, then dry run, then apply.

Assume the person may not be a programmer. Explain each thing they must do themselves in plain words, one step at a time, and do everything else for them.

## 0. Setup (first time only)

1. Get the code, for example with `git clone https://github.com/JonathanMalek/ladder-strava`, or by downloading the ZIP and unpacking it. Put it somewhere sensible, such as `~/ladder-strava`.
2. Check that `python3 --version` is 3.9 or newer. On a Mac without Python, point the person to <https://www.python.org/downloads/> or run `xcode-select --install`. Ask before installing anything.
3. If `~/.config/ladder-strava/strava.json` doesn't exist, go through step 2 below with them before the first upload.
4. Ask which mode they want. `upload` is recommended, and it needs Ladder's own Strava sync turned off, in the Ladder app under connected apps. Also ask whether they mark Ladder's cardio finishers done without doing them; if so, use `--skip-cardio`.

## Ground rules

- **Keep the data local.** Ladder data goes from the person's browser to files on their computer, and from there only to their own Strava account. Never send it, or any token, anywhere else: no pastebins, gists, uploads or third-party services. Don't add network calls to other hosts.

- **Never handle credentials.**
  - The Ladder export reads the session token inside the page. Never return it, print it, log it, or save it.
  - The Strava Client Secret is typed by the person into `python3 ladder_strava.py auth`, which hides it. Never ask for it in chat, and never type it yourself.
  - Never click "Sign in with Apple" or any other sign-in button. The person signs in to Ladder and authorizes Strava themselves.
- **Dry run first, always.** `ladder_strava.py` writes nothing without `--apply`. Show the person the dry run output: sessions, set counts, unmapped movements, and any clashes. Get a clear yes before you add `--apply`.
- **Be gentle with Ladder.** Its API is private and undocumented.
  - Don't change the export's concurrency (2) or its pauses.
  - Don't loop the export or schedule it.
  - Prefer date-ranged pulls to full history.
  - On any 401 or 403, stop and ask the person to sign in again.
  - If endpoints return 404 or change shape, stop. Don't probe for new endpoints.
- **Ask before each browser download.** Moving the CSV out of the page needs a download, or your reading it from the page (see below).
- **Strava can't delete activities through its API.** If something needs deleting, give the person the link and they delete it in Strava.

## 1. Export from Ladder (browser)

You need a browser tool that can run JavaScript in a page, such as Claude in Chrome's JavaScript tool. Use the person's real browser profile, because that's where they're signed in.

1. Open `https://www.joinladder.com/app` in a tab. If it redirects to `/app/auth`, the person isn't signed in. Ask them to sign in, then continue.
2. In that tab, run the options and the full contents of `ladder_export.js` in one call:
   ```js
   window.__LADDER_OPTS = { first: '2026-12-14', last: '2026-12-21', download: true };
   /* ...contents of ladder_export.js... */
   ```
   - It returns `'started'` and runs in the background.
   - For "since my last sync", start one day before the last date you exported.
   - Leave out `first` and `last` for all history. That takes a few minutes.
3. Poll every ~10 seconds until `status` is `done` or starts with `ERROR`:
   ```js
   JSON.stringify({ s: __ladder.status, d: __ladder.done, t: __ladder.total, sum: __ladder.summary })
   ```
4. Sanity-check `summary`. `errors` should be 0, and `sessions` should match what the person expects. Zero sessions is a result worth reporting: stop there.
5. **Get the CSV out.**
   - With `download: true`, `ladder-strength.csv` and `ladder-full.csv` land in the person's Downloads folder. Ask first, then use the file from there.
   - With `download: false`, read `__ladder.csvStrength` from the page in slices and write it to a file where `ladder_strava.py` runs. Use this for small ranges only.
   - Some browser tools block output that looks like a query string or a cookie. If yours does, use the download.

The strength CSV has one row per set. Its columns include `date`, `time`, `movement`, `variant`, `equipment`, `reps`, `weight_lb_logged`, `time_s`, `plan_workout`, `plan_type`, `plan_section`, `session_duration_min`, `session_kcal`, `session_id` and `entry_ord` (Ladder's set order, following the plan). Warm-ups and stretches are already removed. `ladder-full.csv` keeps everything and marks the removed rows in `stretch_warmup_reason`.

## 2. Connect Strava (once per person)

If `~/.config/ladder-strava/strava.json` doesn't exist, the person needs to run `python3 ladder_strava.py auth` in their own terminal (see the README). You can open https://www.strava.com/settings/api for them and explain the steps. Don't run `auth` for them: it asks for the secret.

`LADDER_STRAVA_CONFIG` overrides the token file's location.

## 3. Send to Strava

Ask which mode they want, unless they've already said.

- **`upload`** posts each session as a new Weight Training activity with structured sets.
  - It needs Ladder's own Strava sync turned off.
  - If Ladder already synced a session, the dry run prints a "delete it" link. Strava rejects overlapping uploads, so the person deletes that activity first, then you rerun.
  - Sessions already uploaded are skipped, so reruns are safe.
- **`describe`** keeps Ladder's sync and writes a set list into the description of Ladder's activity. It replaces its own block on rerun and keeps the person's other text.

Run it like this:

```
python3 ladder_strava.py upload ladder-strength.csv --since 2026-12-14          # dry run
python3 ladder_strava.py upload ladder-strength.csv --since 2026-12-14 --apply  # after a yes
```

Options:

- `--date YYYY-MM-DD` or `--since YYYY-MM-DD` picks the sessions.
- `STRAVA_API_BASE` and `STRAVA_OAUTH_BASE` (environment variables) override Strava's URLs, for Strava's announced 2027 move to `https://api-v3.strava.com`. Don't set them until Strava says the new URL is live.
- `--skip-cardio` leaves out Ladder's cardio finishers (unweighted rower, treadmill, bike, walk, jog, run). It's off by default: Ladder only logs a finisher if the person marked it done. Use it only if the person says they click through finishers without doing them.
- `--weight per-hand` is for people who log one dumbbell's weight. The default, `logged`, uses exactly what they typed in Ladder. Ask if you're unsure how they log.

When it's done, report what was uploaded or updated, with the Strava links it printed. Also report which sets were left out as unmapped or as cardio.

- If an upload says it is still processing, or a run stops with a network error or a 5xx on an upload, don't rerun yet. Give the person https://www.strava.com/athlete/training and ask them to check whether the activity appeared. A rerun before it shows up makes a duplicate.
- If Strava's rate limit is reached, the tool waits up to 15 minutes for the window to reset by itself. For a long `--since` run, use a command timeout over 15 minutes, or run it in the background. If you kill it mid-wait, nothing is lost: a rerun skips what's done. If the daily limit is used up, it stops: rerun the next day.
- `describe` writes only to an activity whose name contains the workout's first word. If there isn't exactly one, it skips the session and lists what it left alone.

## Fixing unmapped movements

The dry run lists movements it couldn't map. To fix one, add an entry to `exercise_map.json`:

```json
{ "match": "zercher squat", "strava": "ZERCHER_SQUAT", "group": "legs" }
```

- `match` is a case-insensitive regex, tested against `"variant movement equipment"`.
- The first match wins. Put specific patterns above general ones, for example `lat pulldown.*neutral` before `lat pulldown`.
- `strava` must be an exact value from Strava's list. It's on https://developers.strava.com/docs/uploads/, under *JSON - Strength Training → Supported Exercises*. An invalid value fails the upload, so check it.
- After editing, rerun the dry run and confirm the movement now maps.
