#!/usr/bin/env python3
"""ladder_strava.py: put your Ladder strength sets into Strava.

Ladder (joinladder.com) sends a strength session to Strava with only a title,
time and heart rate. This tool reads the CSV made by ladder_export.js and does
one of two things:

  upload    Post each Ladder session to Strava as a NEW Weight Training
            activity with structured sets. Strava shows them as sets, volume
            and a muscle map. Turn off Ladder's own Strava sync first, or
            Strava rejects the upload as a duplicate.
  describe  Keep Ladder's sync and write a readable set list into the
            description of the activity Ladder already posted.

Both are dry runs until you add --apply.

  python3 ladder_strava.py auth                          # once: connect your Strava API app
  python3 ladder_strava.py upload  ladder-strength.csv --since 2026-12-01
  python3 ladder_strava.py upload  ladder-strength.csv --date 2026-12-18 --apply
  python3 ladder_strava.py describe ladder-strength.csv --date 2026-12-18 --apply

Standard library only (Python 3.9+). Your Strava tokens live in
~/.config/ladder-strava/strava.json (readable only by you).
"""
import argparse
import csv
import getpass
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from collections import OrderedDict
from datetime import date, datetime, timedelta
from pathlib import Path

# Strava is moving its API to https://api-v3.strava.com in 2027 (date not announced yet; the old URL
# still works). Set STRAVA_API_BASE / STRAVA_OAUTH_BASE to switch without a code change.
API = os.environ.get("STRAVA_API_BASE", "https://www.strava.com/api/v3").rstrip("/")
OAUTH = os.environ.get("STRAVA_OAUTH_BASE", "https://www.strava.com/oauth").rstrip("/")
CONFIG = Path(os.environ.get("LADDER_STRAVA_CONFIG", Path.home() / ".config/ladder-strava/strava.json"))
START, END = "— Ladder sets —", "— end Ladder sets —"
LB_TO_KG = 0.45359237

# ---------------------------------------------------------------- Strava auth

def load_cfg():
    if not CONFIG.exists():
        sys.exit(f"No Strava config at {CONFIG}. Run: python3 ladder_strava.py auth")
    return json.loads(CONFIG.read_text())


def save_cfg(cfg):
    # Created 0600 from the start (never briefly world-readable), then swapped in atomically.
    CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = CONFIG.with_name(CONFIG.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(cfg, indent=2))
    os.replace(tmp, CONFIG)


CHECK_STRAVA = "check https://www.strava.com/athlete/training before rerunning, or you may get a duplicate"


def wait_for_rate_limit(headers):
    # Strava sends "15-minute,daily" pairs in X-RateLimit-* (all calls) and X-ReadRateLimit-* (reads).
    for p in ("X-RateLimit", "X-ReadRateLimit"):
        try:
            limit = int(headers.get(f"{p}-Limit").split(",")[1])
            usage = int(headers.get(f"{p}-Usage").split(",")[1])
        except (AttributeError, IndexError, ValueError):
            continue
        if usage >= limit:
            sys.exit("Strava's daily API limit is used up (it resets at midnight UTC). "
                     "Rerun then: sessions already done are skipped.")
    # The 15-minute windows reset at :00, :15, :30 and :45.
    wait = 900 - time.time() % 900 + 5
    print(f"   Strava's rate limit was reached; waiting {int(wait // 60) + 1} min for it to reset...", flush=True)
    time.sleep(wait)


def http_json(url, data=None, headers=None, method=None, safe=True, tries=4, cfg=None):
    """safe=False is for a request that must not be sent twice blindly (an upload): only a 429,
    which Strava never acted on, is retried. With cfg, each attempt gets a fresh access token,
    since a rate-limit wait can outlast one."""
    where, fails, waits = url.split("?")[0], 0, 0
    while True:
        h = dict(headers or {})
        if cfg is not None:
            h["Authorization"] = "Bearer " + token(cfg)
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code == 429 and waits < 3:
                waits += 1
                wait_for_rate_limit(e.headers)
                continue
            if e.code >= 500 and safe and fails < tries - 1:
                fails += 1
                time.sleep(5 * fails)
                continue
            if e.code >= 500 and not safe:
                sys.exit(f"Strava {e.code} on {where}. It may have accepted the upload anyway: {CHECK_STRAVA}.")
            sys.exit(f"Strava {e.code} on {where}: {e.read()[:300]!r}")
        except (OSError, http.client.HTTPException) as e:  # DNS, refused, reset, timeout
            if not safe:
                sys.exit(f"Network error on {where} ({e}). The upload may have reached Strava: {CHECK_STRAVA}.")
            if fails >= tries - 1:
                sys.exit(f"Network kept failing on {where}: {e}")
            fails += 1
            time.sleep(5 * fails)


def token(cfg):
    if cfg.get("expires_at", 0) > time.time() + 60:
        return cfg["access_token"]
    t = http_json(f"{OAUTH}/token", data=urllib.parse.urlencode({
        "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
        "grant_type": "refresh_token", "refresh_token": cfg["refresh_token"]}).encode(), method="POST")
    cfg.update(access_token=t["access_token"], refresh_token=t["refresh_token"], expires_at=t["expires_at"])
    save_cfg(cfg)
    return cfg["access_token"]


def cmd_auth(_):
    print("1. Go to https://www.strava.com/settings/api and create an API application.")
    print("   Set 'Authorization Callback Domain' to: localhost")
    cid = input("2. Client ID: ").strip()
    secret = getpass.getpass("   Client Secret (hidden): ").strip()
    url = f"{OAUTH}/authorize?" + urllib.parse.urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": "http://localhost",
        "approval_prompt": "force", "scope": "read,activity:read_all,activity:write"})
    print(f"3. Opening Strava; click Authorize. If no browser opens, use this link:\n\n   {url}\n")
    webbrowser.open(url)
    print("   Your browser then shows an error page at http://localhost/?...code=... That's expected.")
    back = input("4. Paste that whole address here: ").strip()
    q = urllib.parse.parse_qs(urllib.parse.urlparse(back).query)
    if "code" not in q:
        sys.exit("No code in that address. Try again.")
    if "activity:write" not in q.get("scope", [""])[0]:
        sys.exit("Strava didn't grant activity:write. Re-run and leave every box ticked.")
    t = http_json(f"{OAUTH}/token", data=urllib.parse.urlencode({
        "client_id": cid, "client_secret": secret, "code": q["code"][0],
        "grant_type": "authorization_code"}).encode(), method="POST")
    save_cfg({"client_id": cid, "client_secret": secret, "access_token": t["access_token"],
              "refresh_token": t["refresh_token"], "expires_at": t["expires_at"]})
    print(f"Connected as {t.get('athlete', {}).get('firstname', 'you')}. Saved to {CONFIG}")


def api_get(cfg, path, params=None):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    return http_json(url, cfg=cfg)

# ---------------------------------------------------------------- Ladder CSV

# Optional (--skip-cardio): Ladder's cardio finishers, for people who mark them done without doing them. Whole words only, never a set with a
# weight logged, and never a strength move that happens to contain one of these words
# (Farmer's Walk, Walking Lunge, Monster Walk, Bear Crawl...).
CARDIO = re.compile(r"\b(treadmill|rower|rowing machine|row ?erg|bike|biking|cycling|spin|elliptical|"
                    r"stair ?(climber|master|mill)|ski ?erg|walk|walking|jog|jogging|run|running)\b", re.I)
NOT_CARDIO = re.compile(r"lunge|carry|farmer|suitcase|crunch|plank|crawl|squat|lateral|monster|band|"
                        r"duck|bear|crab|wall|lift|press|curl|hold", re.I)


def is_cardio(r):
    text = f"{r['movement']} {r['variant']} {r['equipment']}"
    return not fnum(r["weight_lb_logged"]) and bool(CARDIO.search(text)) and not NOT_CARDIO.search(text)


def load_sessions(path, days, skip_cardio=False):
    """Returns {session_id: rows} and {session_id: names of the cardio movements left out}."""
    out, cardio = OrderedDict(), {}
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["date"] not in days:
                continue
            if skip_cardio and is_cardio(r):
                cardio.setdefault(r["session_id"], set()).add(movement_name(r))
                continue
            out.setdefault(r["session_id"], []).append(r)
    return out, cardio


def print_cardio(cardio, sid):
    if cardio.get(sid):
        print(f"   left out as cardio (--skip-cardio): {', '.join(sorted(cardio[sid]))}")


def fnum(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def show(x):
    return "" if x is None else (str(int(x)) if x == int(x) else f"{x:g}")


def weight_lb(r, mode):
    # "logged" = exactly what you typed in Ladder. "per-hand" = ladder_export.js's halved value
    # for two-dumbbell/kettlebell moves (Ladder suggests the combined total).
    return fnum(r["weight_per_hand_lb"] if mode == "per-hand" and r["weight_per_hand_lb"] else r["weight_lb_logged"])


def movement_name(r):
    return (r["variant"] or r["movement"]).split(" | ")[0].strip()


def sort_key(mode):
    return lambda r: (weight_lb(r, mode) or 0, fnum(r["reps"]) or 0, -(fnum(r["time_s"]) or 0))


def in_order(rows, mode):
    """Sets in the order Ladder lists them (entry_ord follows the plan: block, then set), when the CSV
    has that column. Older CSVs fall back to section, movement, then light to heavy."""
    if all(fnum(r.get("entry_ord")) is not None for r in rows):
        return sorted(rows, key=lambda r: fnum(r["entry_ord"]))
    return sorted(rows, key=lambda x: (x["plan_section"], movement_name(x), sort_key(mode)(x)))

# ---------------------------------------------------------------- describe

def set_label(r, mode):
    reps, t, lb = fnum(r["reps"]), fnum(r["time_s"]), weight_lb(r, mode)
    work = show(reps) if reps else (f"{show(t)}s" if t else "")
    load = f"{show(lb)} lb" if lb else ""
    return f"{work} @ {load}" if work and load else (work or load or "done")


def compress(labels):
    out, prev, n = [], None, 0
    for l in labels + [None]:
        if l == prev:
            n += 1
            continue
        if prev is not None:
            out.append(f"{prev} ×{n}" if n > 1 else prev)
        prev, n = l, 1
    return ", ".join(out)


def format_block(rows, mode):
    # Grouped by plan section and movement, in Ladder's order (see in_order).
    secs = OrderedDict()
    for r in in_order(rows, mode):
        secs.setdefault((r["plan_section"] or "").strip(), OrderedDict()).setdefault(movement_name(r), []).append(r)
    lines = [START, f"{rows[0]['plan_workout']} ({rows[0]['plan_type']})"]
    ordered = all(fnum(r.get("entry_ord")) is not None for r in rows)
    for sec in (secs if ordered else sorted(secs, key=lambda x: (not x, x.lower()))):
        for mv, rs in secs[sec].items():
            lines.append(f"• {mv}: {compress([set_label(r, mode) for r in (rs if ordered else sorted(rs, key=sort_key(mode)))])}")
    return "\n".join(lines + [END])


def merge_description(old, block):
    old = old or ""
    if START in old and END in old:
        pre, post = old.split(START)[0].rstrip(), old.split(END, 1)[1].lstrip()
        return "\n\n".join(p for p in (pre, block, post) if p)
    return (old.rstrip() + "\n\n" + block).strip()


def fetch_activities(cfg, dates):
    """Every activity from the day before the first date to the day after the last: one paged
    listing for the whole run, not one call per session, to stay inside Strava's rate limits."""
    after = int((datetime.fromisoformat(min(dates)) - timedelta(days=1)).timestamp())
    before = int((datetime.fromisoformat(max(dates)) + timedelta(days=2)).timestamp())
    out, page = [], 1
    while True:
        batch = api_get(cfg, "/athlete/activities", {"after": after, "before": before, "per_page": 200, "page": page})
        out += batch
        if len(batch) < 200:
            return out
        page += 1


def session_window(rows):
    """(start, end, minutes) in this machine's zone. Ladder saves a session when it ends, so
    start = save time minus the session timer; a session saved after midnight starts the day before."""
    r0 = rows[0]
    minutes = int(fnum(r0["session_duration_min"]) or 45)
    end = datetime.strptime(f"{r0['date']} {r0['time']}", "%Y-%m-%d %H:%M:%S").astimezone()
    return end - timedelta(minutes=minutes), end, minutes


def link(a):
    return f"https://www.strava.com/activities/{a['id']} '{a['name']}'"


def uploaded_by_us(acts, sid):
    return [a for a in acts if (a.get("external_id") or "").startswith(f"ladder-{sid}-")]


def overlaps(a, start, end):
    s = datetime.fromisoformat(a["start_date"].replace("Z", "+00:00"))
    return s < end and s + timedelta(seconds=a.get("elapsed_time") or 0) > start


def ladder_candidates(acts, rows):
    """Strength activities on the session's date (or the date it started), not uploaded by this tool.
    Returns (named, others): `named` have the workout's first word in their name, so they look like
    Ladder's own sync. `others` don't, and are never treated as Ladder's."""
    start, _, _ = session_window(rows)
    dates = {rows[0]["date"], start.date().isoformat()}
    kinds = ("WeightTraining", "Workout", "Crossfit", "HighIntensityIntervalTraining")
    same = [a for a in acts if a["start_date_local"][:10] in dates
            and a.get("sport_type", a.get("type")) in kinds
            and not (a.get("external_id") or "").startswith("ladder-")]
    key = (rows[0]["plan_workout"] or "").split(" ")[0].lower()
    named = [a for a in same if key and key in a["name"].lower()]
    return named, [a for a in same if a not in named]


def cmd_describe(a, cfg, sessions, cardio):
    acts = fetch_activities(cfg, [rows[0]["date"] for rows in sessions.values()])
    for sid, rows in sessions.items():
        day, name = rows[0]["date"], rows[0]["plan_workout"]
        block = format_block(rows, a.weight)
        print(f"\n=== {day} {name}: {len(rows)} sets\n{block}")
        print_cardio(cardio, sid)
        named, others = ladder_candidates(acts, rows)
        if len(named) != 1:
            print(f"!! {len(named)} Strava activities on {day} have '{name.split(' ')[0]}' in their name, "
                  "so I can't tell which one Ladder posted; skipped")
            for x in named + others:
                print(f"   not touched: {link(x)}")
            continue
        act = api_get(cfg, f"/activities/{named[0]['id']}")
        print(f"-> https://www.strava.com/activities/{act['id']} '{act['name']}'")
        if a.apply:
            http_json(f"{API}/activities/{act['id']}", method="PUT",
                      data=urllib.parse.urlencode({"description": merge_description(act.get("description"), block)}).encode(),
                      cfg=cfg)
            print("   description updated")
        else:
            print("   (dry run; add --apply)")

# ---------------------------------------------------------------- upload

MAP_FILE = Path(os.environ.get("LADDER_STRAVA_MAP", Path(__file__).resolve().parent / "exercise_map.json"))


def load_exercise_map(path=MAP_FILE):
    """Ladder movement -> Strava exercise_type, from exercise_map.json (first match wins)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [(re.compile(m["match"], re.I), m["strava"]) for m in data["map"]]


EXERCISE_MAP = load_exercise_map()


def exercise_type(r):
    name = f"{r['variant']} {r['movement']} {r['equipment']}".lower()
    return next((ex for pat, ex in EXERCISE_MAP if pat.search(name)), None)


def build_upload(rows, mode):
    r0 = rows[0]
    start, _, minutes = session_window(rows)
    sets, unmapped = [], set()
    for r in in_order(rows, mode):
        ex = exercise_type(r)
        if not ex:
            unmapped.add(movement_name(r))
            continue
        st = {"exercise_type": ex}
        if fnum(r["reps"]):
            st["repetitions"] = int(fnum(r["reps"]))
        if weight_lb(r, mode):
            st["weight"] = round(weight_lb(r, mode) * LB_TO_KG, 2)
        if fnum(r["time_s"]):
            st["duration"] = int(fnum(r["time_s"]))
        sets.append(st)
    start_utc = (start - start.utcoffset()).replace(tzinfo=None)
    body = {"version": "1.0", "start_time": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "utc_offset": int(start.utcoffset().total_seconds()), "elapsed_time": minutes * 60,
            "creator": {"name": "Ladder (ladder_strava.py)"}, "sets": sets}
    if fnum(r0["session_kcal"]):
        body["total_calories"] = int(fnum(r0["session_kcal"]))
    return body, sorted(unmapped)


def post_upload(cfg, body, name, sid):
    b = uuid.uuid4().hex
    # Strava dedupes on external_id even after you delete an activity, so add a timestamp
    fields = {"data_type": "json", "sport_type": "WeightTraining", "name": name,
              "external_id": f"ladder-{sid}-{int(time.time())}.json"}
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{fields["external_id"]}"\r\n'
                 f'Content-Type: application/json\r\n\r\n'.encode() + json.dumps(body).encode() + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    up = http_json(f"{API}/uploads", data=b"".join(parts), method="POST", safe=False,
                   cfg=cfg, headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    # Strava says processing averages under 2 s and asks for polls at most once a second.
    delay, deadline = 1, time.time() + 180
    while not (up.get("activity_id") or up.get("error")) and time.time() < deadline:
        time.sleep(delay)
        delay = min(delay * 2, 15)
        up = api_get(cfg, f"/uploads/{up['id']}")
    return up


def cmd_upload(a, cfg, sessions, cardio):
    acts = fetch_activities(cfg, [rows[0]["date"] for rows in sessions.values()])
    for sid, rows in sessions.items():
        day, name = rows[0]["date"], rows[0]["plan_workout"]
        body, unmapped = build_upload(rows, a.weight)
        print(f"\n=== {day} {name}: {len(body['sets'])} sets" + (f"; not mapped, left out: {', '.join(unmapped)}" if unmapped else ""))
        print_cardio(cardio, sid)
        done = uploaded_by_us(acts, sid)
        if done:
            print(f"   already uploaded: {link(done[0])}; skipped")
            continue
        if not body["sets"]:
            print("   no mapped sets, so nothing to upload; skipped")
            continue
        named, others = ladder_candidates(acts, rows)
        if named:
            print(f"!! Ladder's sync seems to have posted {link(named[0])}, since its name has "
                  f"'{name.split(' ')[0]}' in it. Strava rejects an overlapping upload: if that is Ladder's, "
                  "delete it, then rerun.")
            continue
        start, end, _ = session_window(rows)
        for x in others:
            if overlaps(x, start, end):
                print(f"   note: {link(x)} overlaps this session's time; Strava may reject the upload because of it")
        if not a.apply:
            print("   (dry run; add --apply)")
            continue
        up = post_upload(cfg, body, f"Ladder: {name}", sid)
        if up.get("activity_id"):
            print(f"   https://www.strava.com/activities/{up['activity_id']}")
        elif up.get("error"):
            print(f"   upload failed: {re.sub(r'<[^>]+>', '', up['error']).strip()}")
        else:
            print(f"   still processing at Strava after 3 minutes (upload {up['id']}). It may still appear: "
                  f"{CHECK_STRAVA}.")

# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth", help="connect your Strava API app (once)")
    for c in ("upload", "describe"):
        p = sub.add_parser(c)
        p.add_argument("csv", help="strength CSV from ladder_export.js")
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--date", help="YYYY-MM-DD")
        g.add_argument("--since", help="YYYY-MM-DD through today")
        p.add_argument("--apply", action="store_true", help="write to Strava (default: dry run)")
        p.add_argument("--skip-cardio", action="store_true",
                       help="leave out unweighted cardio finishers (rower, treadmill, bike, walk, jog, run)")
        p.add_argument("--weight", choices=("logged", "per-hand"), default="logged",
                       help="logged = the number you typed in Ladder (default)")
    a = ap.parse_args()
    if a.cmd == "auth":
        return cmd_auth(a)
    if a.since:
        d0 = date.fromisoformat(a.since)
        days = {(d0 + timedelta(days=i)).isoformat() for i in range((date.today() - d0).days + 1)}
    else:
        days = {a.date}
    sessions, cardio = load_sessions(a.csv, days, a.skip_cardio)
    if not sessions:
        sys.exit("No Ladder sessions on those dates in that CSV.")
    cfg = load_cfg()
    (cmd_upload if a.cmd == "upload" else cmd_describe)(a, cfg, sessions, cardio)


if __name__ == "__main__":
    main()
