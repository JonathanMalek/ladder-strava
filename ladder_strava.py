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

API = "https://www.strava.com/api/v3"
CONFIG = Path(os.environ.get("LADDER_STRAVA_CONFIG", Path.home() / ".config/ladder-strava/strava.json"))
START, END = "— Ladder sets —", "— end Ladder sets —"
LB_TO_KG = 0.45359237

# ---------------------------------------------------------------- Strava auth

def load_cfg():
    if not CONFIG.exists():
        sys.exit(f"No Strava config at {CONFIG}. Run: python3 ladder_strava.py auth")
    return json.loads(CONFIG.read_text())


def save_cfg(cfg):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=2))
    os.chmod(CONFIG, 0o600)


def http_json(url, data=None, headers=None, method=None, tries=3):
    for i in range(tries):
        req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code in (429,) or e.code >= 500:
                time.sleep(5 * (i + 1))
                continue
            sys.exit(f"Strava {e.code} on {url.split('?')[0]}: {e.read()[:300]!r}")
    sys.exit(f"Strava kept failing on {url.split('?')[0]}")


def token(cfg):
    if cfg.get("expires_at", 0) > time.time() + 60:
        return cfg["access_token"]
    t = http_json("https://www.strava.com/oauth/token", data=urllib.parse.urlencode({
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
    url = "https://www.strava.com/oauth/authorize?" + urllib.parse.urlencode({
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
    t = http_json("https://www.strava.com/oauth/token", data=urllib.parse.urlencode({
        "client_id": cid, "client_secret": secret, "code": q["code"][0],
        "grant_type": "authorization_code"}).encode(), method="POST")
    save_cfg({"client_id": cid, "client_secret": secret, "access_token": t["access_token"],
              "refresh_token": t["refresh_token"], "expires_at": t["expires_at"]})
    print(f"Connected as {t.get('athlete', {}).get('firstname', 'you')}. Saved to {CONFIG}")


def api_get(cfg, path, params=None):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    return http_json(url, headers={"Authorization": "Bearer " + token(cfg)})

# ---------------------------------------------------------------- Ladder CSV

CARDIO = re.compile(r"treadmill|rower|rowing|bike|cycl|elliptical|stair|ski ?erg|walk|jog|\brun", re.I)


def load_sessions(path, days, keep_cardio):
    out = OrderedDict()
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["date"] not in days:
                continue
            if not keep_cardio and CARDIO.search(f"{r['movement']} {r['variant']} {r['equipment']}"):
                continue  # Ladder's cardio finishers: often clicked through, not done
            out.setdefault(r["session_id"], []).append(r)
    return out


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
    # Ladder stamps every set with the session's save time, so there is no set order:
    # group by plan section and movement, sets light to heavy.
    secs = OrderedDict()
    for r in rows:
        secs.setdefault((r["plan_section"] or "").strip(), OrderedDict()).setdefault(movement_name(r), []).append(r)
    lines = [START, f"{rows[0]['plan_workout']} ({rows[0]['plan_type']})"]
    for sec in sorted(secs, key=lambda x: (not x, x.lower())):
        for mv, rs in secs[sec].items():
            lines.append(f"• {mv}: {compress([set_label(r, mode) for r in sorted(rs, key=sort_key(mode))])}")
    return "\n".join(lines + [END])


def merge_description(old, block):
    old = old or ""
    if START in old and END in old:
        pre, post = old.split(START)[0].rstrip(), old.split(END, 1)[1].lstrip()
        return "\n\n".join(p for p in (pre, block, post) if p)
    return (old.rstrip() + "\n\n" + block).strip()


def day_activities(cfg, day):
    d = datetime.strptime(day, "%Y-%m-%d")
    acts = api_get(cfg, "/athlete/activities", {"after": int((d - timedelta(days=1)).timestamp()),
                                                "before": int((d + timedelta(days=2)).timestamp()), "per_page": 50})
    return [a for a in acts if a["start_date_local"][:10] == day]


def ladder_synced(acts, workout):
    kinds = ("WeightTraining", "Workout", "Crossfit", "HighIntensityIntervalTraining")
    same = [a for a in acts if a.get("sport_type", a.get("type")) in kinds
            and not (a.get("external_id") or "").startswith("ladder-")]
    key = (workout or "").split(" ")[0].lower()
    return [a for a in same if key and key in a["name"].lower()] or same


def cmd_describe(a, cfg, sessions):
    for sid, rows in sessions.items():
        day, name = rows[0]["date"], rows[0]["plan_workout"]
        block = format_block(rows, a.weight)
        print(f"\n=== {day} {name}: {len(rows)} sets\n{block}")
        m = ladder_synced(day_activities(cfg, day), name)
        if len(m) != 1:
            print(f"!! {len(m)} candidate Strava activities on {day}; skipped")
            continue
        act = api_get(cfg, f"/activities/{m[0]['id']}")
        print(f"-> https://www.strava.com/activities/{act['id']} '{act['name']}'")
        if a.apply:
            http_json(f"{API}/activities/{act['id']}", method="PUT",
                      data=urllib.parse.urlencode({"description": merge_description(act.get("description"), block)}).encode(),
                      headers={"Authorization": "Bearer " + token(cfg)})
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
    minutes = int(fnum(r0["session_duration_min"]) or 45)
    # Ladder saves the session at the end; start = save time minus the session timer, in this machine's zone
    end_local = datetime.strptime(f"{r0['date']} {r0['time']}", "%Y-%m-%d %H:%M:%S").astimezone()
    start = end_local - timedelta(minutes=minutes)
    sets, unmapped = [], set()
    for r in sorted(rows, key=lambda x: (x["plan_section"], movement_name(x), sort_key(mode)(x))):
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
    up = http_json(f"{API}/uploads", data=b"".join(parts), method="POST",
                   headers={"Authorization": "Bearer " + token(cfg), "Content-Type": f"multipart/form-data; boundary={b}"})
    for _ in range(20):
        if up.get("activity_id") or up.get("error"):
            break
        time.sleep(3)
        up = api_get(cfg, f"/uploads/{up['id']}")
    return up


def cmd_upload(a, cfg, sessions):
    for sid, rows in sessions.items():
        day, name = rows[0]["date"], rows[0]["plan_workout"]
        body, unmapped = build_upload(rows, a.weight)
        print(f"\n=== {day} {name}: {len(body['sets'])} sets" + (f"; not mapped, left out: {', '.join(unmapped)}" if unmapped else ""))
        acts = day_activities(cfg, day)
        if any((x.get("external_id") or "").startswith(f"ladder-{sid}") for x in acts):
            print("   already uploaded; skipped")
            continue
        clash = ladder_synced(acts, name)
        if clash:
            print(f"!! Ladder's sync already posted https://www.strava.com/activities/{clash[0]['id']} "
                  f"'{clash[0]['name']}'. Strava will reject an overlapping upload: delete that one, then rerun.")
            continue
        if not a.apply:
            print("   (dry run; add --apply)")
            continue
        up = post_upload(cfg, body, f"Ladder: {name}", sid)
        if up.get("activity_id"):
            print(f"   https://www.strava.com/activities/{up['activity_id']}")
        else:
            print(f"   upload failed: {up.get('error') or up.get('status')}")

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
        p.add_argument("--keep-cardio", action="store_true", help="include Ladder's cardio finishers")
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
    sessions = load_sessions(a.csv, days, a.keep_cardio)
    if not sessions:
        sys.exit("No Ladder sessions on those dates in that CSV.")
    cfg = load_cfg()
    (cmd_upload if a.cmd == "upload" else cmd_describe)(a, cfg, sessions)


if __name__ == "__main__":
    main()
