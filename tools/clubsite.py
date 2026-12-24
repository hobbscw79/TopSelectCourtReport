#!/usr/bin/env python3
"""
Club-wide tournament site (any club): every team's schedule, live results and brackets.

  python3 clubsite.py scan  [config]          # read every event's registration list -> data/registrations.json
  python3 clubsite.py build [config] <out>    # write the whole static site into <out> (GitHub Pages root)

Config (club.json) holds everything club-specific: name match, titles, logo, colors, extra coach schedules.
Results pages reuse tournament.py (fetch / render_phone / render_bracket).
Data source: OTTO EVENT / SportWrench public API (eventslegacy.ottoevent.ai/api/esw).
"""
import concurrent.futures as cf, datetime, html, json, os, re, shutil, sys, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import tournament as T  # noqa: E402
import notify as N  # noqa: E402
import rankings as RK  # noqa: E402

API = "https://eventslegacy.ottoevent.ai/api/esw"
esc = T.esc


def get(path, timeout=30):
    with urllib.request.urlopen(API + path, timeout=timeout) as r:
        return json.loads(r.read().decode())


def load_cfg(path=None):
    p = path or os.path.join(HERE, "club.json")
    c = json.load(open(p))
    c["_dir"] = os.path.dirname(os.path.abspath(p))
    return c


def data_dir(cfg):
    d = os.path.join(cfg["_dir"], "data"); os.makedirs(d, exist_ok=True)
    return d


def today(cfg):
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=cfg.get("timezone_offset_hours", -5)))).date()


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def iso(s):
    s = s or ""
    if re.match(r"\d{2}/\d{2}/\d{4}", s):
        return datetime.datetime.strptime(s[:10], "%m/%d/%Y").date().isoformat()
    return s[:10]


def is_club(cfg, team, club):
    n = f"{team or ''} | {club or ''}".lower()
    return any(m.lower() in n for m in cfg["club_match"])


# ------------------------------------------------------------------ scan registrations
def ticket_url(inf):
    """Spectator tickets, built the way the tournament site builds its own Tickets button."""
    if not inf or not inf.get("tickets_published"):
        return ""
    if inf.get("allow_point_of_sales") and inf.get("point_of_sales_id"):
        return f'https://tickets.ottoevent.ai/sell/point-of-sales/{inf["point_of_sales_id"]}/purchase-tickets'
    if inf.get("tickets_code"):
        return f'https://tickets.ottoevent.ai/#/events/{inf["tickets_code"]}'
    return ""


def scan(cfg):
    events = get("/events", timeout=60)
    lo, hi = cfg["season_start"], cfg["season_end"]
    evs = [e for e in events if lo <= iso(e.get("date_start")) <= hi]

    def one(e):
        try:
            return e, get(f"/club/event/{e['event_id']}/divisions_list")
        except Exception:
            return e, None
    found, ev_meta = [], {}
    with cf.ThreadPoolExecutor(12) as ex:
        for e, d in ex.map(one, evs):
            if not isinstance(d, dict):
                continue
            for dv in d.get("divisions", []):
                for t in dv.get("teams", []):
                    if is_club(cfg, t.get("team_name"), t.get("club_name")):
                        found.append({"eid": e["event_id"], "division_id": dv["division_id"], "division": dv["division_name"],
                                      "team": T.clean(t["team_name"]), "status": t.get("accepted_status_icon") or ""})
                        ev_meta[e["event_id"]] = e

    def info(eid):
        try:
            return eid, get(f"/{eid}")
        except Exception:
            return eid, {}
    with cf.ThreadPoolExecutor(8) as ex:
        infos = dict(ex.map(info, list(ev_meta)))
    out_events = {}
    for eid, e in ev_meta.items():
        inf = infos.get(eid) or {}
        locs = inf.get("locations") or []
        if isinstance(locs, str):
            try:
                locs = json.loads(locs.replace("'", '"'))
            except Exception:
                locs = []
        key = str(inf.get("id") or eid)
        out_events[key] = {"key": key, "api_id": None if str(eid).isdigit() else eid, "list_id": eid,
                           "short": e.get("name"), "name": e.get("long_name") or e.get("name"),
                           "start": iso(e.get("date_start")), "end": iso(e.get("date_end")),
                           "city": e.get("city") or "", "state": e.get("state") or "", "address": e.get("address") or "",
                           "venue": (locs[0].get("location_name") if locs else "") or "", "website": e.get("website") or "",
                           "published": bool(e.get("schedule_published")), "tickets": ticket_url(inf)}
    entries = []
    for f in found:
        e = ev_meta[f["eid"]]; inf = infos.get(f["eid"]) or {}
        f["event"] = str(inf.get("id") or f.pop("eid")); f.pop("eid", None)
        entries.append(f)
    p = os.path.join(data_dir(cfg), "registrations.json")
    old = json.load(open(p)) if os.path.exists(p) else {"events": {}, "entries": []}
    # keep finished events that dropped off the list; replace everything we just saw
    seen = set(out_events)
    keep_e = {k: v for k, v in old["events"].items() if k not in seen and v["end"] < today(cfg).isoformat()}
    keep_n = [x for x in old["entries"] if x["event"] in keep_e]
    data = {"scanned": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "events": {**keep_e, **out_events},
            "entries": keep_n + sorted(entries, key=lambda x: (x["event"], x["team"]))}
    json.dump(data, open(p, "w"), indent=1, sort_keys=True)
    print(f"scanned {len(evs)} events: {len(entries)} {cfg['short_name']} entries in {len(out_events)} events, {len({x['team'] for x in entries})} teams")


# ------------------------------------------------------------------ model
def team_short(cfg, name):
    s = name
    for m in cfg["club_match"]:
        s = re.sub(re.escape(m), "", s, flags=re.I)
    return s.strip(" -") or name


def team_age(name):
    m = re.search(r"\b(\d{1,2})(?:U)?\b", name)
    return int(m.group(1)) if m else 99


def model(cfg):
    reg = json.load(open(os.path.join(data_dir(cfg), "registrations.json")))
    ev = reg["events"]
    teams = {}
    for x in reg["entries"]:
        e = ev.get(x["event"])
        if not e:
            continue
        t = {"key": f'{e["key"]}-{x["division_id"]}', "event": e["key"], "api_id": e.get("api_id"), "division_id": str(x["division_id"]),
             "division": x["division"], "status": x["status"], "name": e["name"], "short": e["short"], "start": e["start"], "end": e["end"],
             "venue": e["venue"], "address": e["address"], "city": e["city"], "state": e["state"], "website": e["website"],
             "tickets": e.get("tickets") or "", "slug": slugify(f'{e["short"]}-{x["division"]}')}
        span = (datetime.date.fromisoformat(e["end"]) - datetime.date.fromisoformat(e["start"])).days
        days = (cfg.get("league_days") or {}).get(e["short"]) or ({d: f"Day {i + 1}" for i, d in enumerate(e.get("days") or [])} if span > 4 else None)
        if span > 4 and days:
            # a league meets on separate days: one entry per day, so "live", "next up" and match-day updates follow the real dates
            for i, (day, lab) in enumerate(sorted(days.items())):
                tt = dict(t, start=day, end=day, league=lab, league_last=i == len(days) - 1, key=f'{t["key"]}-{day}',
                          name=f'{e["name"]} · {lab}', slug=slugify(f'{e["short"]}-{x["division"]}-{lab}'))
                teams.setdefault(x["team"], []).append(tt)
            continue
        if span > 4:
            t["league"] = "League"; t["date_label"] = f'League · {dates(t)} · dates to be announced'
        teams.setdefault(x["team"], []).append(t)
    # coach schedules (PDF) fill in events that aren't on the registration lists yet
    for team, fn in (cfg.get("coach_schedules") or {}).items():
        p = os.path.join(cfg["_dir"], fn)
        if not os.path.exists(p):
            continue
        cs = json.load(open(p))
        lst = teams.setdefault(team, [])
        for c in cs["tournaments"]:
            match = None
            for t in lst:
                d = abs((datetime.date.fromisoformat(t["start"]) - datetime.date.fromisoformat(c["start"])).days)
                if (d == 0 if t.get("league") else d <= 1) or ("national" in c["name"].lower() and ("national" in t["name"].lower() or "wave" in t["short"].lower())):
                    match = t; break
            if match:
                match["legacy_slug"] = c["slug"]
                for k in ("result", "record"):
                    if c.get(k):
                        match[k] = c[k]
                continue
            lst.append({"key": "coach-" + c["slug"], "event": None, "api_id": None, "division_id": None, "division": c.get("division") or "",
                        "status": "coach", "name": c["name"], "short": c.get("short") or c["name"], "start": c["start"], "end": c["end"],
                        "venue": c.get("venue") or "", "address": c.get("address") or "", "city": c.get("city") or "", "state": c.get("state") or "",
                        "website": "", "slug": c["slug"], "legacy_slug": c["slug"], "date_label": c.get("date_label"), "loc_note": c.get("loc_note"),
                        "result": c.get("result"), "record": c.get("record")})
    mp = os.path.join(cfg["_dir"], "manual_events.json")
    for m in (json.load(open(mp)).get("events", []) if os.path.exists(mp) else []):
        lst = teams.setdefault(m["team"], [])
        if any(t["start"] == m["start"] and t.get("event") for t in lst):
            continue  # on an OTTO entry list that weekend: that wins
        lst[:] = [t for t in lst if not (t.get("status") == "coach" and t["start"] == m["start"])]
        lst.append({"key": "manual-" + slugify(f'{m["name"]}-{m["start"]}'), "event": None, "api_id": None, "division_id": None,
                    "division": m.get("division") or "", "status": "manual", "name": m["name"], "short": m.get("short") or m["name"],
                    "start": m["start"], "end": m.get("end") or m["start"], "venue": m.get("venue") or "", "address": m.get("address") or "",
                    "city": m.get("city") or "", "state": m.get("state") or "", "website": m.get("website") or "",
                    "tickets": m.get("tickets") or "", "tickets_host": "" if m.get("tickets") else (m.get("website") or ""),
                    "ext_url": m.get("link") or "", "ext_name": m.get("system") or "AES", "slug": slugify(f'{m.get("short") or m["name"]}-{m["start"]}'),
                    "result": m.get("result"), "record": m.get("record"), "checked": m.get("checked"), "next": m.get("next"), "watch": m.get("watch") or "", "replays": [r for r in (m.get("replays") or []) if str(r.get("url", "")).startswith("https://")]})
    out = []
    for name, ts in teams.items():
        ts.sort(key=lambda t: (t["start"], t["name"]))
        seen = set()
        for t in ts:  # unique slugs per team
            while t["slug"] in seen:
                t["slug"] += "-2"
            seen.add(t["slug"])
        out.append({"name": name, "short": team_short(cfg, name), "slug": slugify(team_short(cfg, name)), "age": team_age(name), "tournaments": ts})
    out.sort(key=lambda t: (t["age"], t["short"]))
    return out, reg


def status(cfg, t):
    d = today(cfg).isoformat()
    if t.get("league") == "League" and t["start"] < d <= t["end"]:
        return "upcoming"
    return "live" if t["start"] <= d <= t["end"] else ("upcoming" if d < t["start"] else "past")


def dates(t):
    if t.get("date_label"):
        return t["date_label"]
    s, e = datetime.date.fromisoformat(t["start"]), datetime.date.fromisoformat(t["end"])
    if s == e:
        return s.strftime("%a, %b %-d, %Y")
    if s.month == e.month:
        return f'{s.strftime("%b %-d")}–{e.strftime("%-d, %Y")}'
    return f'{s.strftime("%b %-d")}–{e.strftime("%b %-d, %Y")}'


def nice(name):
    """Event name for tight spaces: no year, no sponsor/sanction tags."""
    n = re.sub(r"^\d{4}\s+", "", name or "")
    n = re.sub(r"\s+-\s+(AAU|USAV)\b.*$", "", n)
    return n


def maps(t):
    q = ", ".join(x for x in (t.get("venue"), t.get("address"), t.get("city"), t.get("state")) if x)
    return "https://www.google.com/maps/search/?api=1&query=" + urllib.parse.quote(q)


def place(t):
    return ", ".join(x for x in (t.get("venue"), t.get("city"), t.get("state")) if x)


# ------------------------------------------------------------------ live results (only near game days)
def resolve_api_ids(cfg, reg):
    """Unpublished events are listed by number; once published they get a 9-character id. Map them by name + date."""
    need = {k: e for k, e in reg["events"].items() if not e.get("api_id")}
    if not need:
        return
    try:
        events = get("/events", timeout=60)
    except Exception:
        return
    for k, e in need.items():
        for x in events:
            if not str(x["event_id"]).isdigit() and x.get("name") == e["short"] and iso(x.get("date_start")) == e["start"]:
                e["api_id"] = x["event_id"]; break


def result_text(rank):
    if not rank:
        return ""
    if rank == 1:
        return "Champions"
    suf = "th" if 10 <= rank % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(rank % 10, "th")
    return f"{rank}{suf} place"


# ------------------------------------------------------------------ page parts
def css(cfg):
    th = cfg["theme"]
    return (":root{color-scheme:dark;--bg:%(bg)s;--card:%(card)s;--line:%(line)s;--ink:%(ink)s;--mut:%(mut)s;--gold:%(accent)s;--live:%(live)s}" % th) + """
*{box-sizing:border-box;min-width:0}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Inter,system-ui,sans-serif}
h1,h2,h3{font-family:'Space Grotesk',sans-serif;margin:0;line-height:1.1}a{color:var(--gold)}main{max-width:640px;margin:0 auto;padding:0 16px 40px}
header{background:var(--card);border-bottom:3px solid var(--gold);padding:22px 16px;padding-top:max(22px,env(safe-area-inset-top))}header>div{max-width:640px;margin:0 auto}
header p{margin:0;color:var(--gold);font-weight:700;font-size:13px}header h1{font-size:30px;margin:4px 0 6px}
.brand{display:flex;gap:14px;align-items:center}.clogo{width:68px;height:68px;flex:none;border-radius:14px;background:#fff;object-fit:contain;padding:4px}
.stats{display:flex;gap:18px;flex-wrap:wrap;color:var(--mut);font-size:14px;margin-top:10px}.stats b{color:var(--ink);font-size:20px;font-family:'Space Grotesk',sans-serif;display:block}
section{margin-top:24px}h2{font-size:22px;margin-bottom:10px}.empty{color:var(--mut)}
.t{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px;margin-bottom:12px}.t.big{border:2px solid var(--gold)}
.t.tap{position:relative;cursor:pointer}.t.tap:active{border-color:var(--gold)}.t .main::after{content:"";position:absolute;inset:0;border-radius:16px}.acts a:not(.main){position:relative;z-index:1}
.top{display:flex;justify-content:space-between;gap:10px;align-items:flex-start}h3{font-size:19px}.when{margin:6px 0 0;font-weight:700}.where{margin:4px 0 0;color:var(--mut);font-size:14px}
.b{flex:none;font-size:12px;font-weight:700;padding:3px 10px;border-radius:99px;color:#0E1A2B}.live{background:var(--live)}.up{background:#8FB8E8}.gold{background:var(--gold)}.done{background:#C9D3DF}.pend{background:var(--line);color:var(--mut)}
.res{margin:10px 0 0;color:var(--mut)}.acts{margin:12px 0 0;display:flex;gap:16px;align-items:center;flex-wrap:wrap}.acts a{min-height:44px;display:inline-flex;align-items:center}
.nextm{display:block;margin-bottom:4px;color:var(--ink);font-weight:700;font-size:16px}.note{margin:6px 0 0;color:var(--mut);font-size:13px;font-style:italic}.acts a.tixb{padding:0 14px;border-radius:10px;border:2px solid var(--gold);color:var(--gold);font-weight:700;text-decoration:none;background:rgba(242,193,78,.08)}
a.watchb.minew{display:flex;justify-content:center;align-items:center;min-height:44px;margin:8px 0 14px;border-radius:12px;background:#E5484D;color:#fff;font-weight:700;text-decoration:none}.acts a.ghb{display:inline-flex;align-items:center;gap:7px;min-height:44px;padding:0 16px;border-radius:10px;border:1px solid rgba(216,225,236,.28)!important;background:rgba(255,255,255,.04);color:#EEF2F7!important;font-weight:700;text-decoration:none;align-self:auto}.acts a.ghb:active{border-color:var(--gold)!important}.ghb i.pin{width:10px;height:10px;border:2.5px solid var(--gold);border-radius:50% 50% 50% 0;transform:rotate(-45deg);margin:-2px 2px 0 0;flex:none}.acts a.btn.watchb,a.btn.watchb{display:inline-flex;align-items:center;justify-content:center;gap:8px;background:#E5484D!important;background-image:none!important;color:#fff!important;border:0!important;white-space:nowrap;box-shadow:0 6px 16px rgba(229,72,77,.22)}.watchb i.pl{width:0;height:0;border-style:solid;border-width:6px 0 6px 10px;border-color:transparent transparent transparent currentColor;flex:none}a.btn.big.watchb{display:flex;margin-bottom:10px}.tix-soon{display:inline-flex;align-items:center;min-height:40px;padding:0 12px;border-radius:10px;border:1px dashed #5B6F8C;color:var(--ink);font-size:14px;font-weight:600;background:rgba(255,255,255,.03)}
.btn{background:var(--gold);color:#0E1A2B!important;font-weight:700;text-decoration:none;padding:0 16px;border-radius:10px}
select{width:100%;min-height:48px;font:16px Inter,system-ui,sans-serif;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:0 12px}select:focus,a:focus,button:focus{outline:2px solid var(--gold);outline-offset:2px}
.pick{margin-top:20px;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px}.pick label{display:block;font-weight:600;margin-bottom:8px}
.age{margin-top:18px}.age h3{font-size:15px;color:var(--mut);text-transform:uppercase;letter-spacing:.08em;margin-bottom:8px}
.chips{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.chip{display:flex;flex-direction:column;justify-content:center;min-height:64px;padding:10px 14px;background:var(--card);border:1px solid var(--line);border-radius:14px;color:var(--ink);text-decoration:none}
.chip b{font-family:'Space Grotesk',sans-serif;font-size:17px}.chip small{color:var(--mut);font-size:12px}.chip{justify-content:flex-start}.chip .nx{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:2.9em;line-height:1.45}.chip .nd{color:var(--ink);opacity:.85;font-weight:600;margin-top:2px}.mine-card .nx{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.mine-card .nd{font-weight:700;margin-top:2px}.chip.mine{border-color:var(--gold)}.chip.live{border-color:var(--live)}
.mine-card{display:flex;gap:14px;align-items:center;margin-top:10px;padding:16px;background:var(--gold);color:#0E1A2B;border-radius:18px;text-decoration:none}.mine-card b{display:block;font-family:'Space Grotesk',sans-serif;font-size:22px}.mine-card small{display:block;font-size:14px}.mine-card .go{margin-left:auto;font-size:28px;font-weight:700}
.wk .tm{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}.wk .tm a{display:inline-flex;align-items:center;min-height:40px;padding:0 12px;border-radius:99px;border:1px solid var(--line);color:var(--ink);text-decoration:none;font-weight:600;font-size:14px;position:relative;z-index:1}
.star{flex:none;align-self:flex-start;margin-left:auto;width:44px;height:44px;display:inline-flex;align-items:center;justify-content:center;padding:0;border:0;border-radius:50%;background:transparent;color:var(--mut);font:400 26px/1 Inter,system-ui,sans-serif;cursor:pointer;opacity:.75}.star[aria-pressed=true]{color:var(--gold);opacity:1}.star:focus:not(:focus-visible){outline:none}
.inst{margin-top:16px;background:var(--card);border:1px dashed var(--gold);border-radius:16px;padding:14px}.inst p{margin:4px 0 0;color:var(--mut);font-size:14px}.inst button{margin-top:10px;min-height:44px;padding:0 18px;border:0;border-radius:10px;background:var(--gold);color:#0E1A2B;font:700 16px Inter,system-ui,sans-serif}
.foot{margin-top:28px;color:var(--mut);font-size:13px}.rkbox{display:grid;gap:6px;margin-top:14px;max-width:440px}.rkl{display:grid;grid-template-columns:1fr auto;align-items:baseline;column-gap:10px;row-gap:1px;padding:8px 12px;border:1px solid var(--line);border-radius:12px;background:var(--bg)}
.rkn{color:var(--ink);font-size:14px;font-weight:600}.rkv{white-space:nowrap;text-align:right}.rkl b{font:700 20px 'Space Grotesk',sans-serif}.rko{color:var(--mut);font-size:14px}
.rkl em{font-style:normal;font-size:13px;font-weight:700}.rkl em.rup{color:#5BD69A}.rkl em.rdn{color:#FF8A80}.rkl small{grid-column:1/-1;color:var(--mut);font-size:12px}a.rkl{color:inherit;text-decoration:none}a.rkl:active{border-color:var(--gold)}.rkgo{color:var(--gold);font-weight:700;margin-left:4px}.apill{display:inline-flex;align-items:center;min-height:36px;margin-top:12px;padding:0 12px;border-radius:99px;border:1px solid var(--line);background:transparent;color:var(--mut);font:600 13px Inter,system-ui,sans-serif;cursor:pointer}.apill[hidden]{display:none}
.arow{display:inline-flex;align-items:center;gap:8px;margin-top:10px;color:var(--mut);font-weight:600;font-size:13px}.arow[hidden]{display:none}
.sw{flex:none;position:relative;width:38px;height:22px;border:0;border-radius:99px;background:#3A4F6E;cursor:pointer;padding:0;transition:background .2s}.sw::before{content:"";position:absolute;inset:-11px -4px}.sw i{position:absolute;top:2px;left:2px;width:18px;height:18px;border-radius:50%;background:#fff;transition:left .2s}
.sw[aria-checked=true]{background:var(--gold)}.sw[aria-checked=true] i{left:18px}.sw:disabled{opacity:.45;cursor:default}
.anote{margin:6px 0 0;max-width:420px;color:var(--mut);font-size:12.5px}.anote[hidden]{display:none}
@media (prefers-reduced-motion:reduce){*{transition:none!important;scroll-behavior:auto!important}}
@media (min-width:960px){main,header>div{max-width:1200px}main{padding:0 32px 48px}header{padding-left:32px;padding-right:32px}
.cols{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:36px;align-items:start}.cols.even{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
.chips{grid-template-columns:repeat(3,minmax(0,1fr))}header h1{font-size:36px}.clogo{width:84px;height:84px}}"""


def analytics(cfg):
    """Visitor counts (GoatCounter: no cookies, no personal data) plus taps on tickets, directions, AES, bracket, My teams; app opens vs browser."""
    code = (cfg.get("goatcounter_code") or "").strip()
    if not code:
        return ""
    return (f'<script data-goatcounter="https://{code}.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>'
            "<script>(function(){function ev(n,t){var g=window.goatcounter;if(g&&g.count){g.count({path:'event/'+n,title:t||document.title,event:true})}}"
            "addEventListener('load',function(){if(!(matchMedia('(display-mode: standalone)').matches||navigator.standalone))return;try{if(sessionStorage.getItem('appOpen'))return;sessionStorage.setItem('appOpen','1')}catch(e){}setTimeout(function(){ev('app-open')},1500)});"
            "addEventListener('load',function(){setTimeout(function(){var g=window.goatcounter;if(!(g&&g.count))return;try{if(localStorage.getItem('tsFirstSeen'))return;localStorage.setItem('tsFirstSeen',String(Date.now()))}catch(e){return}ev('new-device')},2000)});"
            "document.addEventListener('click',function(e){var a=e.target.closest('a,button');if(!a)return;var h=a.getAttribute('href')||'',c=a.className||'',id=a.id||'';"
            "if(/tixb/.test(c)||a.closest('.tix'))ev('tickets');else if(/watchb/.test(c))ev('watch-live');else if(/google\\.com\\/maps/.test(h))ev('directions');else if(/advancedeventsystems/.test(h))ev('aes-link');"
            "else if(/bview/.test(c))ev('bracket-open');else if(id==='star')ev('my-teams-tap');else if(id==='instbtn')ev('install-tap');else if(/mine-card/.test(c))ev('my-team-card')},true)})();</script>")


FONTS = '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&family=Space+Grotesk:wght@600;700&display=swap">'


def app_head(cfg, prefix, tm=None):
    """prefix = path back to the site root. With a team, the home-screen tile (name, icon, start page) is that team's."""
    if tm:
        tp = f'{prefix}teams/{tm["slug"]}/'
        man, ico, title = f"{tp}manifest.webmanifest", f"{tp}icons/", app_name(cfg, tm)
    else:
        man, ico, title = f"{prefix}manifest.webmanifest", f"{prefix}icons/", cfg["short_name"]
    return (f'<!--app-head--><link rel="manifest" id="man" href="{man}"><meta name="theme-color" content="{cfg["theme"]["bg"]}">'
            f'<link rel="apple-touch-icon" id="ati" href="{ico}icon-180.png"><link rel="icon" href="{ico}icon-192.png">'
            f'<meta name="apple-mobile-web-app-capable" content="yes"><meta name="mobile-web-app-capable" content="yes">'
            f'<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"><meta name="apple-mobile-web-app-title" id="amt" content="{esc(title)}">'
            f'<script>if("serviceWorker" in navigator)addEventListener("load",()=>navigator.serviceWorker.register("{prefix}sw.js").catch(()=>{{}}))</script><!--/app-head-->')


def app_name(cfg, tm):
    """Home-screen label under the icon: always the club name (the team shows on the icon's band)."""
    return cfg.get("app_label") or cfg["short_name"]


INSTALL = """<div class="inst" id="inst" hidden><b>Get the app</b><p id="instmsg">Add this to your home screen for one-tap access to schedules and live results.</p><button id="instbtn" hidden>Install</button></div>
<script>{const box=document.getElementById('inst'),msg=document.getElementById('instmsg'),btn=document.getElementById('instbtn');
const sa=matchMedia('(display-mode: standalone)').matches||navigator.standalone;
const who=msg.dataset.team;if(who)msg.textContent='Add '+who+' to your home screen for one-tap access to schedules and live results.';
if(!sa){if((/iphone|ipad|ipod/i.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1))){msg.textContent=(who?'Add '+who+': ':'')+'tap the Share button in Safari, then "Add to Home Screen".';box.hidden=false}
let ev;addEventListener('beforeinstallprompt',e=>{e.preventDefault();ev=e;btn.hidden=false;box.hidden=false});
btn.addEventListener('click',async()=>{if(!ev)return;ev.prompt();await ev.userChoice;box.hidden=true})}}</script>"""


def disclaimer(cfg):
    return ('<!--disc--><div class="disc" style="max-width:1200px;margin:22px auto 26px;padding:12px 16px;border-top:1px solid #253B5C;'
              'color:#AEBCCE;font:500 12.5px/1.5 Inter,system-ui,sans-serif;text-align:center"><b style="color:#F3F0E8">Please note:</b> '
              'tournament dates, locations, match times and court assignments can change, sometimes on short notice. '
              'Always confirm with the official tournament site and your coach. '
              f'{esc(cfg["site_title"])} is an unofficial parent-run guide and is not affiliated with the tournament operators.</div><!--/disc-->')


def add_disclaimer(cfg, html_page):
    html_page = re.sub(r"<!--disc-->.*?<!--/disc-->", "", html_page, flags=re.S)
    return html_page.replace("</body>", disclaimer(cfg) + "</body>", 1)


def notice(cfg):
    """Temporary banner (e.g. a new web address), shown until cfg notice.until."""
    n = cfg.get("notice") or {}
    if not n.get("text") or (n.get("until") and today(cfg).isoformat() > n["until"]):
        return ""
    return ('<div class="notice" style="margin:16px 0 0;padding:12px 14px;border-radius:12px;background:rgba(242,193,78,.12);border:1px solid var(--gold);'
            f'color:var(--ink);font-size:15px;line-height:1.4">{n["text"]}</div>')


ALERTROW = ('<div class="arow" id="arow" hidden><span>🔔 Alerts</span>'
            '<button class="sw" id="aswitch" role="switch" aria-checked="false" aria-label="Alerts for this team"><i></i></button></div>'
            '<p class="anote" id="anote" hidden></p>')


def push_js(cfg):
    """OneSignal web push. Each team page has an on/off switch; the teams switched on (localStorage alertTeams) are OneSignal tags <slug>=1 that tools/notify.py targets."""
    app = (cfg.get("onesignal_app_id") or "").strip()
    if not app:
        return ""
    return ('<!--push--><script src="https://cdn.onesignal.com/sdks/web/v16/OneSignalSDK.page.js" defer></script><script>'
            "window.OneSignalDeferred=window.OneSignalDeferred||[];"
            "OneSignalDeferred.push(async function(OS){await OS.init({appId:" + json.dumps(app) + ",serviceWorkerPath:'push/onesignal/OneSignalSDKWorker.js',serviceWorkerParam:{scope:'/push/onesignal/'},"
            "notifyButton:{enable:false}});window.tsOS=OS;try{OS.User.PushSubscription.addEventListener('change',function(){tsAlertsSync();tsAlertsUI()})}catch(e){}tsAlertsSync();tsAlertsUI();setTimeout(tsAlertsSync,4000)});"
            "function tsMy(){var a=[];try{a=JSON.parse(localStorage.getItem('myTeams')||'[]')}catch(e){}if(!Array.isArray(a))a=[];if(!a.length){try{var o=localStorage.getItem('myTeam');if(o)a=[o]}catch(e){}}return a}"
            "function tsOn(){var OS=window.tsOS;return !!(OS&&OS.User&&OS.User.PushSubscription.optedIn&&window.Notification&&Notification.permission==='granted')}"
            # teams with alerts on; parents who turned alerts on before the switches existed keep their My teams
            "function tsAT(){var a=null;try{a=JSON.parse(localStorage.getItem('alertTeams'))}catch(e){}if(!Array.isArray(a)){a=tsOn()?tsMy():[];try{localStorage.setItem('alertTeams',JSON.stringify(a))}catch(e){}}return a}"
            "function tsSetAT(a){try{localStorage.setItem('alertTeams',JSON.stringify(a))}catch(e){}}"
            "window.tsAlertsSync=async function(){var OS=window.tsOS;if(!tsOn())return;var want=tsAT(),cur={};try{cur=(await OS.User.getTags())||{}}catch(e){}"
            "var rm=Object.keys(cur).filter(function(k){return cur[k]==='1'&&want.indexOf(k)<0}),add={},n=0;want.forEach(function(k){add[k]='1';n++});"
            "try{if(rm.length)await OS.User.removeTags(rm);if(n)await OS.User.addTags(add)}catch(e){}};"
            "window.tsAlertsUI=function(){var row=document.getElementById('arow');if(!row)return;var sw=document.getElementById('aswitch'),note=document.getElementById('anote'),me=window.tsAlertTeam;"
            "var ios=(/iphone|ipad|ipod/i.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1)),sa=matchMedia('(display-mode: standalone)').matches||navigator.standalone;"
            "function say(t){note.textContent=t||'';note.hidden=!t}"
            "if(ios&&!sa){row.hidden=false;sw.disabled=true;sw.setAttribute('aria-checked','false');say('On iPhone and iPad, alerts work from the home-screen app: tap Share, then \"Add to Home Screen\", and open it from there.');return}"
            "if(!('Notification' in window)||!('serviceWorker' in navigator)){row.hidden=true;say('');return}"
            "if(!window.tsOS){row.hidden=true;return}"
            "row.hidden=false;sw.disabled=false;var on=(tsOn()||Notification.permission==='granted')&&tsAT().indexOf(me)>=0;sw.setAttribute('aria-checked',on?'true':'false');"
            "if(Notification.permission==='denied')say(ios?'Alerts are turned off for this app. On iPhone: Settings, then Notifications, then Top Select, turn on Allow Notifications, then come back and turn the switch on. If Top Select is not in that list, delete this app icon, add it to your Home Screen again from Safari and tap Allow when asked.':"
            "'Alerts are blocked for this site. Allow notifications for it in your browser settings (the lock or settings icon by the address), then turn the switch on.');"
            "else say(on?'Schedule, tickets and court changes':'')};"
            "document.addEventListener('click',async function(e){if(!e.target.closest||!e.target.closest('#aswitch'))return;var OS=window.tsOS,me=window.tsAlertTeam;if(!OS||!me)return;"
            "var a=tsAT(),on=tsOn()&&a.indexOf(me)>=0;"
            # the switch moves at once; OneSignal catches up in the background and the UI re-checks a few times
            "var sw=document.getElementById('aswitch');function later(){[400,1200,2500,5000].forEach(function(t){setTimeout(tsAlertsUI,t)})}"
            "if(on){tsSetAT(a.filter(function(x){return x!==me}));sw.setAttribute('aria-checked','false');tsAlertsUI();tsAlertsSync();later();return}"
            "sw.setAttribute('aria-checked','true');"
            "var ask=null;try{ask=Notification.permission==='granted'?null:Notification.requestPermission()}catch(x){}"
            "if(a.indexOf(me)<0){a.push(me);tsSetAT(a)}"
            "try{if(ask)await ask;if(Notification.permission==='granted'){if(!OS.User.PushSubscription.optedIn)await OS.User.PushSubscription.optIn();for(var i=0;i<20&&!tsOn();i++)await new Promise(function(r){setTimeout(r,250)})}}catch(x){}"
            "if(!tsOn()&&Notification.permission!=='granted')tsSetAT(tsAT().filter(function(x){return x!==me}));"
            "tsAlertsUI();tsAlertsSync();later();var g=window.goatcounter;if(tsOn()&&g&&g.count)g.count({path:'event/alerts-on',title:document.title,event:true})});"
            "addEventListener('load',function(){tsAlertsUI()});"
            "function tsClearBadge(){try{if(navigator.clearAppBadge)navigator.clearAppBadge().catch(function(){});if(window.caches)caches.delete('ts-badge')}catch(e){}}"
            "tsClearBadge();document.addEventListener('visibilitychange',function(){if(document.visibilityState==='visible')tsClearBadge()});"
            "</script><!--/push-->")


POLISH = "<!--polish--><style>body{background:radial-gradient(1100px 520px at 50% -160px,#1A2F52 0%,rgba(14,26,43,0) 72%) no-repeat,var(--bg);-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale}h1,h2,h3,h4{letter-spacing:-.018em}body>header{position:relative;background:linear-gradient(180deg,#182B4B 0%,#12213A 100%);border-bottom:0;box-shadow:0 18px 36px -26px rgba(0,0,0,.9)}body>header::after{content:\"\";position:absolute;left:0;right:0;bottom:0;height:2px;background:linear-gradient(90deg,rgba(242,193,78,0),#F2C14E 18%,#F7D98A 50%,#F2C14E 82%,rgba(242,193,78,0))}body>header p:not(.anote){text-transform:uppercase;letter-spacing:.16em;font-size:11.5px}body>header h1{font-weight:700}body>header p.ssn{margin:2px 0 0}.clogo{box-shadow:0 0 0 1px rgba(242,193,78,.45),0 10px 24px -12px rgba(0,0,0,.85)}.stats{gap:22px}.stats span{font-size:11px;letter-spacing:.12em;text-transform:uppercase}.stats b{font-size:22px;letter-spacing:-.01em;text-transform:none;margin-bottom:1px}main section:not(.c):not(.final)>h2{display:flex;align-items:center;gap:12px;font:700 12px/1 Inter,system-ui,sans-serif;letter-spacing:.18em;text-transform:uppercase;color:#C9B07A;margin:6px 0 14px}main section:not(.c):not(.final)>h2::after{content:\"\";flex:1;height:1px;background:linear-gradient(90deg,rgba(242,193,78,.35),rgba(242,193,78,0))}article.t,.pick,.inst,section.c,.hero,.ml,.card,.final,.bview,.chip,.wk{background:linear-gradient(180deg,rgba(255,255,255,.04),rgba(255,255,255,0) 60%),var(--card);box-shadow:inset 0 1px 0 rgba(255,255,255,.05),0 14px 28px -20px rgba(0,0,0,.85)}article.t:not(.big),.pick,section.c:not(.pendbox),.hero,.ml,.card,.chip:not(.mine):not(.live){border-color:rgba(255,255,255,.07)}article.t,.pick,.inst,section.c,.hero,.ml,.card,.final,.bview{border-radius:18px}.t.big{border:1px solid rgba(242,193,78,.75);box-shadow:inset 0 1px 0 rgba(255,255,255,.06),0 0 0 3px rgba(242,193,78,.08),0 18px 34px -20px rgba(0,0,0,.9)}.chip{border-radius:14px;transition:border-color .15s,transform .15s}.chip:active{transform:scale(.98)}.chip b{letter-spacing:-.01em}.age h3{font-family:Inter,system-ui,sans-serif;font-size:11.5px;letter-spacing:.18em;color:#C9B07A}.btn,.sn a,.inst button{background:linear-gradient(180deg,#F7D374 0%,#EDB93F 100%)!important;box-shadow:inset 0 1px 0 rgba(255,255,255,.45),0 6px 14px -8px rgba(242,193,78,.7);border-radius:12px;letter-spacing:.01em}.mine-card{background:linear-gradient(135deg,#F8D77E 0%,#EDB93F 100%);box-shadow:inset 0 1px 0 rgba(255,255,255,.5),0 16px 30px -18px rgba(242,193,78,.75);border-radius:20px}.next{background:linear-gradient(135deg,#F8D77E 0%,#EDB93F 100%);box-shadow:inset 0 1px 0 rgba(255,255,255,.5),0 16px 30px -18px rgba(242,193,78,.7)}.t .b,.res .b{font-size:10.5px;letter-spacing:.1em;text-transform:uppercase;padding:4px 10px}.t .b.up{background:rgba(143,184,232,.12);color:#B9D3F2;box-shadow:inset 0 0 0 1px rgba(143,184,232,.4)}.t .b.pend{background:rgba(255,255,255,.05);box-shadow:inset 0 0 0 1px rgba(255,255,255,.12)}.acts a:not(.btn):not(.tixb):not(.ghb){color:#D8E1EC;font-weight:600;text-decoration:none;border-bottom:1px solid rgba(242,193,78,.45);min-height:0;padding:2px 0;align-self:center}.tix-soon{border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.03);color:#B8C5D6;font-size:13px;font-weight:600}.acts a.tixb{background:rgba(242,193,78,.1);border-width:1px}.when{letter-spacing:-.005em}.sn{background:rgba(11,21,36,.8)!important;-webkit-backdrop-filter:saturate(1.5) blur(16px);backdrop-filter:saturate(1.5) blur(16px);border-bottom:1px solid rgba(255,255,255,.06)!important}.sn select,select{background-color:rgba(255,255,255,.04)!important;border-color:rgba(255,255,255,.1)!important;border-radius:12px}.rkl{border-color:rgba(255,255,255,.08);border-radius:14px;background:rgba(0,0,0,.18)}.bview{border:1px solid rgba(242,193,78,.6)}summary{letter-spacing:-.015em}.foot{color:#8C9BB0}::selection{background:rgba(242,193,78,.35)}@media (min-width:720px) and (max-width:959px){main,body>header>div,.sn>div,.tix div,.tix a{max-width:none!important}main{padding-left:24px!important;padding-right:24px!important}body>header,.sn,.tix{padding-left:24px!important;padding-right:24px!important}.cols{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:24px;align-items:start}.dcols{display:block}.cols.even{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.dB>section:first-child,.dB>details:first-child{margin-top:22px}body>header h1{font-size:34px}.clogo{width:76px;height:76px}.rkbox,.arow,.anote{max-width:520px}.rt td,.rt th{font-size:16px}}</style><!--/polish-->"


I18N_HEAD = ("<!--i18n--><script>(function(){var l=(navigator.languages&&navigator.languages[0])||navigator.language||'';"
             "if(/^es\\b/i.test(l)){document.documentElement.classList.add('i18n-wait');setTimeout(function(){document.documentElement.classList.remove('i18n-wait')},2500)}})()</script>"
             "<style>html.i18n-wait body{visibility:hidden}</style><script src=\"/i18n.js\" defer></script><!--/i18n-->")


PTR = ("<!--ptr--><div id=\"tsptr\" aria-live=\"polite\" style=\"position:fixed;top:0;left:0;right:0;height:0;overflow:hidden;z-index:60;display:flex;align-items:flex-end;justify-content:center;"
       "background:var(--bg,#0E1A2B);color:var(--gold,#F2C14E);font:700 14px Inter,system-ui,sans-serif;padding-top:env(safe-area-inset-top)\"><span style=\"padding:0 0 12px;display:flex;align-items:center;gap:8px\">"
       "<i style=\"width:16px;height:16px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;display:inline-block\"></i><b id=\"tsptrt\">Pull to refresh</b></span></div>"
       "<style>#tsptr.spin i{animation:tsspin .8s linear infinite}@keyframes tsspin{to{transform:rotate(360deg)}}</style><script>(function(){"
       # coming back to a page (Back button / app switch) always shows the latest: stars, My teams, scores
       "addEventListener('pageshow',function(e){if(e.persisted)location.reload()});"
       # pull down to refresh inside the home-screen app (Safari's own pull-to-refresh isn't there)
       "if(!(matchMedia('(display-mode: standalone)').matches||navigator.standalone))return;"
       "var P=document.getElementById('tsptr'),T=document.getElementById('tsptrt'),I=P.querySelector('i'),y0=null,h=0,GO=64;"
       "function set(v){h=v;P.style.height=v+'px';I.style.transform='rotate('+(v*4)+'deg)';T.textContent=v>=GO?'Release to refresh':'Pull to refresh'}"
       "addEventListener('touchstart',function(e){if(scrollY<=0&&e.touches.length===1&&!e.target.closest('.sc,.bview,select,input')){y0=e.touches[0].clientY;h=0}else y0=null},{passive:true});"
       "addEventListener('touchmove',function(e){if(y0===null)return;var d=e.touches[0].clientY-y0;if(d<=0||scrollY>0){if(h)set(0);return}set(Math.min(100,d*.5))},{passive:true});"
       "addEventListener('touchend',function(){if(y0===null)return;y0=null;if(h>=GO){P.classList.add('spin');P.style.height='56px';T.textContent='Refreshing…';location.reload();return}"
       "P.style.transition='height .2s';set(0);setTimeout(function(){P.style.transition=''},250)})})()</script><!--/ptr-->")


# Tapping an alert opens the app on its page with ?crn=<alert>; show the alert in a pop-up, then tidy the address.
NOTE_JS = ("<!--crn--><script>(function(){var q=new URLSearchParams(location.search),c=q.get('crn');if(!c)return;var n;"
           "try{c=c.replace(/-/g,'+').replace(/_/g,'/');while(c.length%4)c+='=';n=JSON.parse(decodeURIComponent(escape(atob(c))))}catch(e){return}"
           "q.delete('crn');try{history.replaceState(null,'',location.pathname+(q.toString()?'?'+q:'')+location.hash)}catch(e){}"
           "var es=/^es\\b/i.test((navigator.languages&&navigator.languages[0])||navigator.language||'');"
           "var K={posted:['Schedule posted','Calendario publicado','📅'],court:['Court change','Cambio de cancha','📍'],time:['Time change','Cambio de horario','⏰'],"
           "tickets:['Tickets on sale','Entradas a la venta','🎟️'],rank:['Florida ranking','Ranking de Florida','🏆'],test:['Test alert','Alerta de prueba','🔔']}[n.k]||['Alert','Alerta','🔔'];"
           "var X={court:['Courts and times can still change. Check the tournament site to confirm.','Las canchas y horarios aún pueden cambiar. Confirma en el sitio del torneo.'],"
           "time:['Courts and times can still change. Check the tournament site to confirm.','Las canchas y horarios aún pueden cambiar. Confirma en el sitio del torneo.'],"
           "posted:['Your team\u2019s matches are below.','Los partidos de tu equipo están abajo.'],rank:['From the weekly Florida Region ranking report.','Del informe semanal de rankings de la Región de Florida.'],"
           "tickets:['Buy spectator tickets on the event\u2019s ticket site.','Compra entradas en el sitio de venta del evento.']}[n.k];"
           "function e(s){return String(s||'').replace(/[&<>\"]/g,function(x){return{'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;'}[x]})}"
           "var w='';try{var d=new Date(n.s);if(!isNaN(d))w=d.toLocaleString(es?'es':'en-US',{weekday:'short',hour:'numeric',minute:'2-digit'})}catch(x){}"
           "var o=document.createElement('div');o.id='crn';o.setAttribute('role','dialog');o.setAttribute('aria-modal','true');"
           "o.innerHTML='<div class=\"crnb\"><div class=\"crnk\"><span>'+K[2]+'</span>'+e(K[es?1:0])+(w?'<i>'+e(w)+'</i>':'')+'</div><h2>'+e(n.t)+'</h2><p>'+e(es&&n.be?n.be:n.b)+'</p>'"
           "+(X?'<p class=\"crnx\">'+e(X[es?1:0])+'</p>':'')+(n.a?'<a class=\"crna\" href=\"'+e(n.a)+'\" target=\"_blank\" rel=\"noopener\">'+(es?'Comprar entradas':'Buy tickets')+'</a>':'')"
           "+'<button type=\"button\">'+(es?(n.a?'Cerrar':'Entendido'):(n.a?'Close':'Got it'))+'</button></div>';"
           "function shut(){o.classList.remove('on');setTimeout(function(){o.remove()},250)}"
           "o.addEventListener('click',function(ev){if(ev.target===o||ev.target.tagName==='BUTTON')shut()});"
           "function go(){document.body.appendChild(o);requestAnimationFrame(function(){o.classList.add('on')});var b=o.querySelector('.crna')||o.querySelector('button');b&&b.focus({preventScroll:true})}"
           "document.body?go():addEventListener('DOMContentLoaded',go)})()</script>"
           "<style>#crn{position:fixed;inset:0;z-index:80;background:rgba(5,10,18,.62);display:flex;align-items:flex-end;justify-content:center;opacity:0;transition:opacity .22s;"
           "-webkit-backdrop-filter:blur(3px);backdrop-filter:blur(3px)}#crn.on{opacity:1}"
           ".crnb{width:100%;max-width:520px;background:var(--card,#16263D);border:1px solid var(--line,#2A3F5C);border-top:3px solid var(--gold,#F2C14E);border-radius:20px 20px 0 0;"
           "padding:20px 20px calc(20px + env(safe-area-inset-bottom));transform:translateY(30px);transition:transform .25s;font-family:Inter,system-ui,sans-serif;color:var(--ink,#EEF2F7)}"
           "#crn.on .crnb{transform:none}@media(min-width:720px){#crn{align-items:center}.crnb{border-radius:20px}}"
           ".crnk{display:flex;align-items:center;gap:8px;color:var(--gold,#F2C14E);font-weight:700;font-size:12px;letter-spacing:.08em;text-transform:uppercase}"
           ".crnk i{margin-left:auto;font-style:normal;color:var(--mut,#9FB0C6);letter-spacing:0;text-transform:none;font-weight:600}"
           ".crnb h2{font-size:21px;margin:10px 0 8px}.crnb p{margin:0 0 10px;font-size:16px;line-height:1.45}.crnb p.crnx{color:var(--mut,#9FB0C6);font-size:13px;font-style:italic}"
           ".crnb .crna,.crnb button{display:block;width:100%;box-sizing:border-box;text-align:center;margin-top:10px;padding:13px;border-radius:12px;font:700 16px Inter,system-ui,sans-serif;text-decoration:none;cursor:pointer}"
           ".crnb .crna{background:var(--gold,#F2C14E);color:#0E1A2B;border:0}.crnb button{background:transparent;color:var(--ink,#EEF2F7);border:1px solid var(--line,#2A3F5C)}"
           ".crnb .crna+button{margin-top:8px}</style><!--/crn-->")


# Map buttons open the phone's own map app: Android hands the address to the default maps app (geo:),
# iPhone/iPad asks once (Apple Maps, Google Maps or Waze) and remembers; computers keep Google Maps on the web.
MAP_JS = ("<script>(function(){var ua=navigator.userAgent,and=/Android/i.test(ua),ios=/iPhone|iPad|iPod/.test(ua)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);"
          "if(!and&&!ios)return;var es=/^es\\b/i.test((navigator.languages&&navigator.languages[0])||navigator.language||'');"
          "var A={apple:['Apple Maps',function(q){return 'https://maps.apple.com/?q='+q}],google:['Google Maps',function(q){return 'https://www.google.com/maps/search/?api=1&query='+q}],"
          "waze:['Waze',function(q){return 'https://waze.com/ul?q='+q+'&navigate=yes'}]};"
          "function get(){try{return localStorage.getItem('crMap')}catch(e){}}function put(v){try{v?localStorage.setItem('crMap',v):localStorage.removeItem('crMap')}catch(e){}}"
          "function q(a){var m=/[?&]query=([^&#]*)/.exec(a.getAttribute('href')||'');return m?m[1]:''}"
          "function sheet(qq){var o=document.createElement('div');o.id='crmap';var cur=get();"
          "o.innerHTML='<div class=\"crmb\"><h2>'+(es?'Abrir con':'Open in')+'</h2>'+Object.keys(A).map(function(k){return '<button type=\"button\" data-k=\"'+k+'\"'+(k===cur?' class=\"on\"':'')+'>'+A[k][0]+'</button>'}).join('')"
          "+'<label><input type=\"checkbox\" checked> '+(es?'Recordar mi elección':'Remember my choice')+'</label><button type=\"button\" class=\"x\">'+(es?'Cancelar':'Cancel')+'</button></div>';"
          "document.body.appendChild(o);requestAnimationFrame(function(){o.classList.add('on')});"
          "o.addEventListener('click',function(e){var b=e.target.closest('button');if(e.target===o||(b&&b.classList.contains('x'))){o.remove();return}"
          "if(b&&b.dataset.k){if(o.querySelector('input').checked)put(b.dataset.k);o.remove();tag();if(qq)location.href=A[b.dataset.k][1](qq)}})}"
          "function tag(){var k=get();[].forEach.call(document.querySelectorAll('.crmc'),function(x){x.remove()});if(!k||!A[k])return;"
          "var a=document.querySelector('a[href*=\"google.com/maps/search\"]');if(!a)return;var c=document.createElement('button');c.type='button';c.className='crmc';"
          "c.textContent=(es?'App de mapas: ':'Map app: ')+A[k][0]+' · '+(es?'cambiar':'change');a.insertAdjacentElement('afterend',c)}"
          "document.addEventListener('click',function(e){var c=e.target.closest('.crmc');if(c){e.preventDefault();sheet('');return}"
          "var a=e.target.closest('a[href*=\"google.com/maps/search\"]');if(!a)return;var qq=q(a);if(!qq)return;e.preventDefault();"
          "if(and){location.href='geo:0,0?q='+qq;return}var k=get();if(k&&A[k])location.href=A[k][1](qq);else sheet(qq)},true);"
          "if(ios)(document.readyState==='loading'?addEventListener('DOMContentLoaded',tag):tag())})()</script>"
          "<style>#crmap{position:fixed;inset:0;z-index:81;background:rgba(5,10,18,.62);display:flex;align-items:flex-end;justify-content:center;opacity:0;transition:opacity .2s}#crmap.on{opacity:1}"
          ".crmb{width:100%;max-width:520px;background:var(--card,#16263D);border-top:3px solid var(--gold,#F2C14E);border-radius:20px 20px 0 0;padding:20px 20px calc(20px + env(safe-area-inset-bottom));font-family:Inter,system-ui,sans-serif;color:var(--ink,#EEF2F7)}"
          ".crmb h2{font-size:19px;margin:0 0 12px}.crmb button{display:block;width:100%;margin-top:8px;padding:13px;border-radius:12px;font:700 16px Inter,system-ui,sans-serif;background:transparent;color:var(--ink,#EEF2F7);border:1px solid var(--line,#2A3F5C);cursor:pointer}"
          ".crmb button.on{border-color:var(--gold,#F2C14E);color:var(--gold,#F2C14E)}.crmb label{display:flex;align-items:center;gap:8px;margin:14px 2px 4px;color:var(--mut,#9FB0C6);font-size:14px}.crmb label input{width:18px;height:18px;accent-color:var(--gold,#F2C14E)}"
          ".crmb button.x{border:0;color:var(--mut,#9FB0C6)}"
          ".crmc{display:block;margin:6px 0 0;padding:0;background:none;border:0;color:var(--mut,#9FB0C6);font:500 12px Inter,system-ui,sans-serif;text-decoration:underline;cursor:pointer;position:relative;z-index:1}</style>")
NOTE_JS = NOTE_JS.replace("<!--/crn-->", MAP_JS + "<!--/crn-->")


def add_i18n(html_page):
    """Spanish when the phone is set to Spanish (tools/i18n.js); safe to call again on a page that has it."""
    html_page = re.sub(r"<!--i18n-->.*?<!--/i18n-->", "", html_page, flags=re.S)
    html_page = re.sub(r"<!--polish-->.*?<!--/polish-->", "", html_page, flags=re.S)
    if "<x-dc>" not in html_page:  # not on the wide bracket graphic, which has its own look
        html_page = html_page.replace("</head>", POLISH + "</head>", 1)
    return html_page.replace("</head>", I18N_HEAD + "</head>", 1)


def page(cfg, title, prefix, body, desc="", extra_head="", tm=None):
    body = body.replace("<main>", "<main>" + notice(cfg), 1)
    img = (cfg.get("site_url") or "").rstrip("/") + "/icons/share.png"
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{esc(title)}</title><meta property="og:title" content="{esc(title)}"><meta property="og:site_name" content="{esc(cfg["site_title"])}">'
            f'<meta property="og:type" content="website"><meta property="og:image" content="{esc(img)}"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630"><meta name="twitter:card" content="summary_large_image">'
            + (f'<meta name="description" content="{esc(desc)}"><meta property="og:description" content="{esc(desc)}">' if desc else "")
            + f'{app_head(cfg, prefix, tm)}{FONTS}<style>{css(cfg)}</style>{extra_head}{POLISH}{I18N_HEAD}</head><body>\n{body}\n{disclaimer(cfg)}<!--stats-->{analytics(cfg)}<!--/stats-->{push_js(cfg)}{PTR}{NOTE_JS}</body></html>')


def replays_html(t):
    """Completed matches with a recording on the streaming site, newest first (from the AES check)."""
    rs = t.get("replays") or []
    if not rs:
        return ""
    li = "".join(f'<li><span>{esc(r.get("label") or "Match")}</span><a class="watchb" href="{esc(r["url"])}" target="_blank" rel="noopener">&#9654; Watch</a></li>'
                 for r in reversed(rs))
    return (f'<section class="c" id="replays"><h2>Watch past matches</h2><ul class="rpl">{li}</ul>'
            '<p class="note">Recordings are on the streaming site and may need its subscription.</p></section>'
            '<style>.rpl li{align-items:center;gap:12px}.rpl li span{font-weight:600}.rpl a.watchb{flex:none;display:inline-flex;align-items:center;min-height:40px;padding:0 14px;border-radius:10px;background:#E5484D;color:#fff;font-weight:700;text-decoration:none;white-space:nowrap}</style>')


def card(cfg, t, href, big=False):
    st = status(cfg, t)
    badge = {"live": '<span class="b live">Live now</span>', "upcoming": '<span class="b up">Upcoming</span>', "past": ""}[st]
    if t.get("status") == "pending" and st == "upcoming":
        badge = '<span class="b pend">Entry pending</span>'
    res = ""
    if st == "past" and t.get("result"):
        res = f'<p class="res"><span class="b {"gold" if t["result"].lower().startswith("champion") else "done"}">{esc(t["result"])}</span> {esc(t.get("record", ""))}</p>'
    elif st == "past" and t.get("record"):
        res = f'<p class="res">Record {esc(t["record"])}</p>'
    elif st == "live" and (t.get("record") or t.get("next")):
        nx = f'<span class="nextm">Next: {esc(t["next"])}</span>' if t.get("next") else ""
        rec = f'So far: {esc(t["record"])}' if t.get("record") else ""
        res = f'<p class="res">{nx}{rec}{(" · checked " + esc(t["checked"])) if t.get("checked") else ""}</p>'
    label = ("Live results" if st == "live" else "Results & bracket") if t.get("page") else "Details"
    link = f'<a class="btn main" href="{esc(href)}">{label}</a>'
    where = place(t)
    mp = f'<a class="ghb" href="{esc(maps(t))}"><i class="pin" aria-hidden="true"></i>Map</a>' if where and "TBD" not in where else ""
    if t.get("ext_url"):
        mp += f'<a class="ghb" href="{esc(t["ext_url"])}">Results on {esc(t["ext_name"])} &#8599;</a>'
    if st == "live" and t.get("watch"):
        mp = f'<a class="btn watchb" href="{esc(t["watch"])}" target="_blank" rel="noopener"><i class="pl" aria-hidden="true"></i>Watch live</a>' + mp
    if t.get("replays") and not (st == "live" and t.get("watch")):
        mp = f'<a class="btn watchb" href="{esc(href)}#replays"><i class="pl" aria-hidden="true"></i>Replays ({len(t["replays"])})</a>' + mp
    if st != "past" and t.get("tickets"):
        mp += f'<a class="tixb" href="{esc(t["tickets"])}">🎟 Buy tickets</a>'
    elif st != "past" and t.get("tickets_host"):
        mp += f'<a class="tixb" href="{esc(t["tickets_host"])}">🎟 Tickets &amp; info</a>'
    elif st != "past" and t.get("event"):
        mp += '<span class="tix-soon">🎟 Tickets not on sale yet</span>'
    return (f'<article id="{esc(t["slug"])}" class="t tap{" big" if big else ""}"><div class="top"><h3>{esc(t["name"])}</h3>{badge}</div>'
            f'<p class="when">{esc(" · ".join(x for x in (dates(t), t.get("division")) if x))}</p>'
            f'<p class="where">{esc(where)}{("<br>" + esc(t["address"])) if t.get("address") else ""}</p>'
            f'{("<p class=note>" + esc(t["loc_note"]) + "</p>") if t.get("loc_note") and st != "past" else ""}{res}<p class="acts">{link}{mp}</p></article>')


# ------------------------------------------------------------------ club home
MYJS = "const myGet=()=>{let a=[];try{a=JSON.parse(localStorage.getItem('myTeams')||'[]')}catch(e){}if(!Array.isArray(a))a=[];if(!a.length){try{const o=localStorage.getItem('myTeam');if(o)a=[o]}catch(e){}}return a};const mySet=a=>{try{localStorage.setItem('myTeams',JSON.stringify(a));localStorage.removeItem('myTeam')}catch(e){}};"


def active(cfg, tm):
    """A team is listed while it has a tournament ahead, or played one in the last 30 days (so nobody vanishes right after the season)."""
    cut = (today(cfg) - datetime.timedelta(days=cfg.get("inactive_after_days", 30))).isoformat()
    return any(t["end"] >= cut for t in tm["tournaments"])


def two_line(cfg, title):
    """Club name on top, the rest (Court Report, or the team) underneath."""
    club = cfg["short_name"]
    if title.lower().startswith(club.lower() + " "):
        return f'<span style="display:block">{esc(title[:len(club)])}</span><span style="display:block">{esc(title[len(club) + 1:])}</span>'
    return esc(title)


def club_hub(cfg, teams):
    teams = [tm for tm in teams if active(cfg, tm)]
    d = today(cfg); wk = (d + datetime.timedelta(days=6)).isoformat(); di = d.isoformat()
    # this weekend: every event a team plays in during the next 7 days (or now)
    groups = {}
    for tm in teams:
        for t in tm["tournaments"]:
            if t["end"] >= di and t["start"] <= wk:
                g = groups.setdefault(t.get("event") or t["slug"], {"t": t, "teams": []})
                g["teams"].append((tm, t))
    wk_html = ""
    for g in sorted(groups.values(), key=lambda g: g["t"]["start"]):
        t = g["t"]; st = status(cfg, t)
        chips = "".join(f'<a href="teams/{esc(tm["slug"])}/{esc(tt["slug"])}/">{esc(tm["short"])}</a>' for tm, tt in sorted(g["teams"], key=lambda x: (x[0]["age"], x[0]["short"])))
        wk_html += (f'<article class="t wk"><div class="top"><h3>{esc(t["name"])}</h3>{"<span class=\"b live\">Live now</span>" if st == "live" else ""}</div>'
                    f'<p class="when">{esc(dates(t))} · {len(g["teams"])} team{"s" if len(g["teams"]) != 1 else ""}</p><p class="where">{esc(place(t))}</p><div class="tm">{chips}</div></article>')
    wk_sec = f'<section><h2>{"Playing this week" if groups else "This week"}</h2>{wk_html or "<p class=empty>No tournaments in the next 7 days.</p>"}</section>'
    ages = {}
    summary = {}
    for tm in teams:
        ages.setdefault(tm["age"], []).append(tm)
        nxt = next((t for t in tm["tournaments"] if t["end"] >= di), None)
        live = nxt and status(cfg, nxt) == "live"
        summary[tm["slug"]] = {"n": tm["short"], "a": app_name(cfg, tm), "s": (("Live now: " if live else "Next: ") + nice(nxt["name"])) if nxt else "Season complete",
                               "d": dates(nxt) if nxt else "", "w": (nxt.get("watch") or "") if live else ""}
        tm["_next"] = summary[tm["slug"]]["s"]; tm["_nextd"] = summary[tm["slug"]]["d"]; tm["_live"] = live
    agesec = "".join(f'<div class="age"><h3>{a}U</h3><div class="chips">'
                     + "".join(f'<a class="chip{" live" if tm["_live"] else ""}" data-t="{esc(tm["slug"])}" href="teams/{esc(tm["slug"])}/"><b>{esc(tm["short"])}</b><small class="nx">{esc(tm["_next"])}</small><small class="nd">{esc(tm["_nextd"])}</small></a>' for tm in lst)
                     + '</div></div>' for a, lst in sorted(ages.items()))
    n_ev = len({t.get("event") or t["slug"] for tm in teams for t in tm["tournaments"]})
    body = f"""<header><div><div class="brand"><img class="clogo" src="icons/club-logo.png" alt="{esc(cfg['short_name'])} logo" width="68" height="68"><div><h1>{two_line(cfg, cfg['site_title'])}</h1><p class="ssn">{esc(cfg['season'])} season</p></div></div>
<div class="stats"><span><b>{len(teams)}</b>teams</span><span><b>{n_ev}</b>tournaments</span></div></div></header>
<main><div class="cols"><div>
<section id="mine" hidden><h2 id="mineh">My teams</h2><div id="minel"></div></section>
{INSTALL}
{wk_sec}
</div><div>
<section><h2>Teams</h2><p style="margin:0 0 10px"><a href="rankings/" style="font-weight:700">Florida rankings ›</a></p><p class="empty" id="pickhint">Pick your team. Tap ☆ on a team page to add it to My teams; add as many as you follow.</p>{agesec}</section>
</div></div>
<p class="foot">Schedules come from each tournament's registration list and update daily; results update about every 20 minutes during play. Updated {{UPDATED}}.</p>
</main>
<script>{{const S={json.dumps(summary)};const myGet=()=>{{let a=[];try{{a=JSON.parse(localStorage.getItem('myTeams')||'[]')}}catch(e){{}}if(!Array.isArray(a))a=[];if(!a.length){{try{{const o=localStorage.getItem('myTeam');if(o)a=[o]}}catch(e){{}}}}return a}};const mySet=a=>{{try{{localStorage.setItem('myTeams',JSON.stringify(a));localStorage.removeItem('myTeam')}}catch(e){{}}}};
const my=myGet().filter(x=>S[x]);
if(my.length){{const L=document.getElementById('minel');document.getElementById('mineh').textContent=my.length>1?'My teams':'My team';
my.forEach(m=>{{const a=document.createElement('a');a.className='mine-card';a.href='teams/'+m+'/';a.innerHTML='<div><b></b><small class="nx"></small><small class="nd"></small></div><span class="go" aria-hidden="true">&#8250;</span>';
a.querySelector('b').textContent=S[m].n;a.querySelector('.nx').textContent=S[m].s;a.querySelector('.nd').textContent=S[m].d;L.appendChild(a);if(S[m].w){{const w=document.createElement('a');w.className='watchb minew';w.href=S[m].w;w.target='_blank';w.rel='noopener';w.textContent='\u25B6 Watch '+S[m].n+' live';L.appendChild(w)}}document.querySelectorAll('.chip[data-t="'+m+'"]').forEach(x=>x.classList.add('mine'))}});
document.getElementById('mine').hidden=false;document.getElementById('pickhint').hidden=true;
const im=document.getElementById('instmsg'),ios=(/iphone|ipad|ipod/i.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1));
if(my.length===1){{const m=my[0],tp='teams/'+m+'/';document.getElementById('man').href=tp+'manifest.webmanifest';document.getElementById('ati').href=tp+'icons/icon-180.png';document.getElementById('amt').content=S[m].a;
 if(im)im.textContent=ios?'Add '+S[m].n+': tap the Share button in Safari, then "Add to Home Screen".':'Add '+S[m].n+' to your home screen for one-tap access to schedules and live results.'}}
else if(im)im.textContent=ios?'Add the club app (opens to My teams): tap the Share button in Safari, then "Add to Home Screen".':'Add the club app to your home screen; it opens to My teams.'}}}}</script>"""
    return page(cfg, cfg["site_title"], "", body, f'Schedules, courts and live results for every {cfg["short_name"]} team, {cfg["season"]} season.')


# ------------------------------------------------------------------ team home
def team_options(cfg, tm, current, prefix):
    groups = {"live": [], "past": [], "upcoming": []}
    for t in tm["tournaments"]:
        groups[status(cfg, t)].append(t)
    groups["past"].reverse()
    out = [f'<option value="{prefix or "./"}"{" selected" if current is None else ""}>{esc(tm["short"])} home</option>']
    for key, label in (("live", "Live"), ("past", "Completed"), ("upcoming", "Upcoming")):
        if groups[key]:
            out.append(f'<optgroup label="{label}">')
            for t in groups[key]:
                lab = " · ".join(x for x in (t.get("short"), t.get("division"), dates(t)) if x)
                out.append(f'<option value="{esc(prefix + t["slug"])}/"{" selected" if current == t["slug"] else ""}>{esc(lab)}</option>')
            out.append("</optgroup>")
    return "".join(out)


def rank_stat(cfg, tm):
    """Rankings under the team's stats, one line each: Florida Region (weekly report) and national (AES check)."""
    try:
        r = RK.for_team(cfg, tm["name"])
    except Exception:
        r = None
    a, adate = None, ""
    ap = os.path.join(cfg["_dir"], "aes_rankings.json")   # written by the weekly AES rankings check (owner's Chrome)
    if os.path.exists(ap):
        try:
            aj = json.load(open(ap)); a = (aj.get("teams") or {}).get(tm["name"]); adate = aj.get("date") or ""
        except Exception:
            a = None

    def line(label, rank, of="", extra="", note="", href=""):
        tag = f'a class="rkl" href="{esc(href)}"' if href else 'div class="rkl"'
        return (f'<{tag}><span class="rkn">{esc(label)}</span><span class="rkv"><b>{rank}</b>'
                + (f' <span class="rko">of {of}</span>' if of else "") + (f' {extra}' if extra else "") + (' <span class="rkgo">›</span>' if href else "") + '</span>'
                + (f'<small>{esc(note)}</small>' if note else "") + f'</{tag.split()[0]}>')
    rows = []
    if r:
        ch = r.get("change")
        arrow = (f'<em class="rup">▲{ch}</em>' if ch and ch > 0 else f'<em class="rdn">▼{-ch}</em>' if ch and ch < 0 else "")
        note = " · ".join(x for x in (f'{r["bid"]} bid' if r.get("bid") else "", _md(r["date"])) if x)
        rows.append(line(f'Florida {r["age"]}U', f'#{r["rank"]}', r["of"], arrow, note, f'../../rankings/?t={r.get("code", "")}'))
    if a and a.get("rank"):
        rows.append(line(f'National ({a.get("list") or "USAV"})', f'#{a["rank"]}', a.get("of") or "", "", _md(adate)))
    if not rows:
        rp = os.path.join(data_dir(cfg), "rankings.json")
        if os.path.exists(rp) and not json.load(open(rp)).get("report"):
            rows.append(line("Florida ranking", "—", note="First report in January"))
    return f'<div class="rkbox">{"".join(rows)}</div>' if rows else ""


def club_ranks(cfg, teams, rows):
    """The club's own teams, grouped by age, each with its Florida rank (or a dash until it shows up in a report)."""
    groups = {}
    for tm in teams:
        if not active(cfg, tm):
            continue
        r = None
        try:
            r = RK.for_team(cfg, tm["name"])
        except Exception:
            pass
        age = (r or {}).get("age") or (team_age(tm["name"]) if team_age(tm["name"]) < 99 else None)
        if age:
            groups.setdefault(int(age), []).append((tm, r))
    out = []
    for a in sorted(groups):
        items = sorted(groups[a], key=lambda x: ((x[1] or {}).get("rank") or 9999, x[0]["name"]))
        lis = []
        for tm, r in items:
            if r:
                ch = r.get("change") or 0
                arrow = f' <em class="rup">▲{ch}</em>' if ch > 0 else (f' <em class="rdn">▼{-ch}</em>' if ch < 0 else "")
                val = f'<a class="crk" href="?t={esc(r["code"])}"><b>#{r["rank"]}</b> of {r["of"]}{arrow} ›</a>' + (f'<span class="bid">{esc(r["bid"])}</span>' if r.get("bid") else "")
            else:
                val = f'<span class="crk none">{"Not ranked" if rows else "—"}</span>'
            lis.append(f'<li><a class="cn" href="../teams/{esc(tm["slug"])}/">{esc(tm["name"])}</a><span class="cv">{val}</span></li>')
        out.append(f'<div class="cag"><h3>{a}U</h3><ul>{"".join(lis)}</ul></div>')
    note = "" if rows else '<p class="rnote" style="margin-top:4px">Ranks fill in with the first Florida Region report, usually in mid-January.</p>'
    return (f'<section class="crs" data-a="club"><h2>{esc(cfg["short_name"])} by age group</h2>{note}{"".join(out)}</section>') if out else ""


def rankings_page(cfg, teams=()):
    """Full Florida Region girls rankings, one tab per age; ?t=<team code> opens that team's age and scrolls to it."""
    rp = os.path.join(data_dir(cfg), "rankings.json")
    j = json.load(open(rp)) if os.path.exists(rp) else {}
    rows = j.get("all") or []
    match = [m.lower() for m in cfg["club_match"]]
    prev = j.get("prev_codes") or {}
    ages = sorted({r["age"] for r in rows})
    tabs = (f'<button class="rtab" data-a="club" aria-pressed="false">{esc(cfg["short_name"])}</button>' if rows else "") + "".join(f'<button class="rtab" data-a="{a}" aria-pressed="false">{a}U</button>' for a in ages)
    mine = club_ranks(cfg, teams, rows)
    tables = []
    for a in ages:
        trs = []
        for r in sorted((x for x in rows if x["age"] == a), key=lambda x: x["rank"]):
            ours = any(m in r["name"].lower() for m in match)
            was = prev.get(r["code"]); ch = (was - r["rank"]) if was else 0
            arrow = f'<em class="rup">▲{ch}</em>' if ch > 0 else (f'<em class="rdn">▼{-ch}</em>' if ch < 0 else "")
            trs.append(f'<tr id="{esc(r["code"])}"{" class=ours" if ours else ""}><td class="rn">{r["rank"]}</td><td>{esc(r["name"])}'
                       + (f' <span class="bid">{esc(r["bid"])}</span>' if r.get("bid") else "") + f'</td><td class="rc">{arrow}</td></tr>')
        tables.append(f'<table class="rt" data-a="{a}" hidden><thead><tr><th>#</th><th>Team</th><th></th></tr></thead><tbody>{"".join(trs)}</tbody></table>')
    when = _md(j.get("date") or "")
    head = (f'<header><div><p>USA Volleyball Florida Region · girls</p><h1>Florida rankings</h1>'
            f'<small style="color:var(--mut)">{"Report " + esc(when) + " · " + str(len(rows)) + " teams" if rows else "First report in January"}</small></div></header>')
    body = (nav(cfg, "../", "Club") + head + '<style>.rtabs{display:flex;gap:6px;overflow-x:auto;padding:14px 0 6px;position:sticky;top:64px;background:var(--bg);z-index:5}'
            '.rtab{flex:none;min-height:40px;padding:0 14px;border-radius:99px;border:1px solid var(--line);background:var(--card);color:var(--ink);font:700 15px Inter,sans-serif}'
            '.rtab[aria-pressed=true]{background:var(--gold);color:#0E1A2B;border-color:var(--gold)}.rt{width:100%;border-collapse:collapse;margin-top:6px}'
            '.rt td,.rt th{padding:10px 6px;border-top:1px solid var(--line);text-align:left;font-size:15px}.rt th{color:var(--mut);font-size:12.5px;font-weight:600}'
            '.rn{width:44px;font-variant-numeric:tabular-nums;color:var(--mut)}.rc{width:44px;text-align:right}.rt em{font-style:normal;font-size:13px;font-weight:700}'
            '.rt em.rup{color:#5BD69A}.rt em.rdn{color:#FF8A80}.rt tr.ours td{color:var(--gold);font-weight:700}.rt tr.me td{background:rgba(242,193,78,.16)}'
            '.bid{display:inline-block;margin-left:6px;padding:1px 8px;border-radius:99px;background:var(--line);color:var(--ink);font-size:11.5px;font-weight:700}'
            '.rnote{color:var(--mut);font-size:13px;margin-top:18px}.crs h2{margin:16px 0 2px}.cag h3{margin:16px 0 4px;color:var(--gold);font-size:15px}'
            '.cag ul{list-style:none;margin:0;padding:0}.cag li{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:11px 0;border-top:1px solid var(--line);font-size:15px}'
            '.cag .cn{color:var(--ink);text-decoration:none;font-weight:600}.cv{display:flex;align-items:center;gap:4px;white-space:nowrap}.crk{color:var(--ink);text-decoration:none}.crk.none{color:var(--mut)}'
            '.crk em{font-style:normal;font-size:13px;font-weight:700}.crk em.rup{color:#5BD69A}.crk em.rdn{color:#FF8A80}</style>'
            f'<main>{"" if rows else mine}<div class="rtabs" id="rtabs"{"" if rows else " hidden"}>{tabs}</div>{mine if rows else ""}{"".join(tables) or "<p class=rnote>Full age-group tables appear here once the report is out. This page fills in automatically.</p>"}'
            + (f'<p class="rnote">From the Florida Region of USA Volleyball weekly ranking report (<a href="{esc(j.get("report") or "")}">official PDF</a>). Top Select teams in gold; ▲▼ = change since the previous report.</p>' if rows else "")
            + '</main><script>(function(){var q=new URLSearchParams(location.search).get("t")||"",bs=[].slice.call(document.querySelectorAll(".rtab")),ts=[].slice.call(document.querySelectorAll(".rt"));'
            'ts=ts.concat([].slice.call(document.querySelectorAll(".rtabs~.crs")));function show(a){bs.forEach(function(b){b.setAttribute("aria-pressed",b.dataset.a==a)});ts.forEach(function(t){t.hidden=t.dataset.a!=a})}'
            'bs.forEach(function(b){b.addEventListener("click",function(){show(b.dataset.a);scrollTo(0,0)})});'
            'var row=q&&document.getElementById(q);if(row){show(row.closest("table").dataset.a);row.classList.add("me");setTimeout(function(){row.scrollIntoView({block:"center"})},60)}'
            'else if(bs.length)show(bs[0].dataset.a)})()</script>')
    return page(cfg, f'Florida rankings · {cfg["site_title"]}', "../", body, "Florida Region (USA Volleyball) girls rankings, every age group.")


def _md(d):
    """'7/6' -> 'Jul 6' (US month/day from the report's file name)."""
    m = re.match(r"(\d{1,2})/(\d{1,2})$", d or "")
    return datetime.date(2000, int(m.group(1)), int(m.group(2))).strftime("%b %-d") if m else (d or "")


def team_hub(cfg, tm, all_teams):
    ts = tm["tournaments"]
    live = [t for t in ts if status(cfg, t) == "live"]; up = [t for t in ts if status(cfg, t) == "upcoming"]; past = [t for t in ts if status(cfg, t) == "past"][::-1]
    w = l = 0
    for t in past + live:
        r = re.match(r"(\d+)-(\d+)", t.get("record") or "")
        if r:
            w += int(r.group(1)); l += int(r.group(2))
    titles = sum(1 for t in past if (t.get("result") or "").lower().startswith("champion"))
    feature = live[0] if live else (up[0] if up else None)
    fsec = f'<section><h2>{"Live" if live else "Next up"}</h2>{card(cfg, feature, feature["slug"] + "/", True)}</section>' if feature else ""
    pastsec = f'<section><h2>Completed</h2>{"".join(card(cfg, t, t["slug"] + "/") for t in past)}</section>' if past else ""
    rest = [t for t in up if t is not feature]
    upsec = f'<section><h2>Upcoming</h2>{"".join(card(cfg, t, t["slug"] + "/") for t in rest)}</section>' if rest else ("" if feature else '<section><h2>Upcoming</h2><p class="empty">Nothing on the schedule yet.</p></section>')
    tsel = "".join(f'<option value="../{esc(x["slug"])}/"{" selected" if x is tm else ""}>{esc(x["short"])}</option>' for x in all_teams if x is tm or active(cfg, x))
    body = f"""{nav(cfg, "../../", "Club", f'<label for="tm">Team</label><select id="tm">{tsel}</select>')}
<header><div><div class="brand"><img class="clogo" src="../../icons/club-logo.png" alt="" width="68" height="68"><div><h1>{esc(tm['short'])}</h1><p class="ssn">{esc(cfg['season'])} season</p></div><button class="star" id="star" aria-pressed="false" aria-label="Add to My teams" title="Add to My teams">☆</button></div>
<div class="stats"><span><b>{len(past) + len(live)}</b>played</span><span><b>{w}–{l}</b>match record</span><span><b>{titles}</b>{"title" if titles == 1 else "titles"}</span><span><b>{len(up)}</b>upcoming</span></div>{rank_stat(cfg, tm)}
{ALERTROW if cfg.get("onesignal_app_id") else ""}</div></header>
<main>
{INSTALL.replace('<p id="instmsg"', f'<p id="instmsg" data-team="{esc(tm["short"])}"')}
<div class="cols even"><div>
<div class="pick"><label for="tsel">Pick a tournament</label><select id="tsel">{team_options(cfg, tm, None, "")}</select></div>
{fsec}{upsec}</div><div>{pastsec}</div></div>
<p class="foot">Schedules come from each tournament's registration list; results update about every 20 minutes during play. Updated {{UPDATED}}.</p>
</main>
<script>{{const go=s=>s.addEventListener('change',()=>location.href=s.value);go(document.getElementById('tsel'));go(document.getElementById('tm'));
""" + MYJS + f"""const b=document.getElementById('star'),me={json.dumps(tm['slug'])};
const show=()=>{{const on=myGet().includes(me);b.setAttribute('aria-pressed',on);b.textContent=on?'★':'☆';b.setAttribute('aria-label',on?'In My teams (tap to remove)':'Add to My teams');b.title=b.getAttribute('aria-label')}};show();
window.tsAlertTeam=me;document.addEventListener('myteams',show);
b.addEventListener('click',()=>{{let a=myGet();a=a.includes(me)?a.filter(x=>x!==me):a.concat(me);mySet(a);show()}})}}</script>"""
    return page(cfg, f'{tm["name"]} · {cfg["season"]}', "../../", body, f'{tm["name"]}: schedule, locations and live tournament results.', tm=tm)


NAV_CSS = (".sn{position:sticky;top:0;z-index:50;background:#0B1524;border-bottom:1px solid #253B5C;padding:10px 16px;padding-top:max(10px,env(safe-area-inset-top))}.sn>div{max-width:640px;margin:0 auto;display:flex;gap:10px;align-items:center}"
           ".sn a{display:inline-flex;align-items:center;gap:6px;min-height:44px;padding:0 14px;border-radius:10px;background:#F2C14E;color:#0E1A2B;font:700 15px Inter,system-ui,sans-serif;text-decoration:none;white-space:nowrap;flex:none}.sn label{position:absolute;left:-9999px}"
           "@media (min-width:960px){.sn{padding-left:32px;padding-right:32px}.sn>div{max-width:1200px}.sn select{max-width:520px}}"
           ".sn select{flex:1;width:auto;min-height:44px;font:16px Inter,system-ui,sans-serif;color:#F3F0E8;background:#16263D;border:1px solid #253B5C;border-radius:10px;padding:0 10px}")


def nav(cfg, home_href, home_label, extra=""):
    return f'<!--season-nav--><style>{NAV_CSS}</style><nav class="sn" aria-label="Navigation"><div><a href="{home_href}">&#8592; {esc(home_label)}</a>{extra}</div></nav><!--/season-nav-->'


def inject_nav(cfg, html_page, tm, t):
    html_page = re.sub(r"<!--season-nav-->.*?<!--/season-nav-->", "", html_page, flags=re.S)
    html_page = re.sub(r"<!--stats-->.*?<!--/stats-->", "", html_page, flags=re.S)
    if "</body>" in html_page and analytics(cfg):
        html_page = html_page.replace("</body>", f"<!--stats-->{analytics(cfg)}<!--/stats--></body>", 1)
    html_page = re.sub(r"<!--push-->.*?<!--/push-->", "", html_page, flags=re.S)
    if push_js(cfg) and "</body>" in html_page:
        html_page = html_page.replace("</body>", push_js(cfg) + "</body>", 1)
    html_page = add_disclaimer(cfg, html_page)
    html_page = re.sub(r"<!--ptr-->.*?<!--/ptr-->", "", html_page, flags=re.S).replace("</body>", PTR + "</body>", 1)
    html_page = re.sub(r"<!--crn-->.*?<!--/crn-->", "", html_page, flags=re.S).replace("</body>", NOTE_JS + "</body>", 1)
    html_page = add_i18n(html_page)
    html_page = re.sub(r"<!--app-head-->.*?<!--/app-head-->", "", html_page, flags=re.S)
    ttl = " · ".join(x for x in (tm["name"], t.get("short"), t.get("division")) if x)
    html_page = re.sub(r"<title>.*?</title>", f"<title>{esc(ttl)}</title>", html_page, count=1, flags=re.S)
    html_page = re.sub(r'<meta property="og:title"[^>]*>', "", html_page)
    html_page = html_page.replace("</head>", f'{app_head(cfg, "../../../", tm)}<meta property="og:title" content="{esc(ttl)}"></head>', 1)
    sel = f'<label for="tsel">Tournament</label><select id="tsel">{team_options(cfg, tm, t["slug"], "../")}</select>'
    js = "<script>{const s=document.getElementById('tsel');if(s)s.addEventListener('change',()=>{location.href=s.value})}</script>"
    if status(cfg, t) != "past" and t.get("event") and not t.get("tickets"):
        js += ('<div class="tix"><style>.tix{background:#16263D;border-bottom:1px solid #253B5C;padding:10px 16px}.tix div{display:flex;gap:12px;align-items:center;max-width:640px;margin:0 auto;padding:10px 14px;'
               'border:1px dashed #5B6F8C;border-radius:12px;color:#F3F0E8;font:600 15px/1.35 Inter,system-ui,sans-serif}.tix b{font-size:26px;line-height:1}.tix small{display:block;color:#AEBCCE;font-weight:500;font-size:13px}'
               '@media (min-width:960px){.tix div{max-width:1200px}}</style><div><b aria-hidden="true">🎟</b><span>Spectator tickets: not on sale yet<small>A Buy tickets button appears here as soon as sales open.</small></span></div></div>')
    if status(cfg, t) != "past" and (t.get("tickets") or t.get("tickets_host")):
        url = t.get("tickets") or t["tickets_host"]
        lab = "Buy spectator tickets" if t.get("tickets") else "Spectator tickets &amp; event info"
        js += (f'<div class="tix"><style>.tix{{background:#16263D;border-bottom:1px solid #253B5C;padding:10px 16px}}.tix a{{display:flex;justify-content:center;align-items:center;gap:10px;'
               f'max-width:640px;margin:0 auto;min-height:52px;border-radius:12px;background:#F2C14E;color:#0E1A2B;font:700 17px Inter,system-ui,sans-serif;text-decoration:none;box-shadow:0 2px 10px rgba(242,193,78,.25)}}'
               f'.tix a b{{font-size:24px;line-height:1}}@media (min-width:960px){{.tix a{{max-width:1200px}}}}</style><a href="{esc(url)}"><b aria-hidden="true">🎟</b>{lab} &#8599;</a></div>')
    return html_page.replace("<body>", "<body>" + nav(cfg, "../", tm["short"], sel).replace("<!--/season-nav-->", js + "<!--/season-nav-->"), 1)


def pending_page(cfg, tm, t):
    st = status(cfg, t)
    where = place(t)
    rows = [("Dates", dates(t)), ("Division", t.get("division") or "Posted with the schedule"), ("Venue", where or "To be announced")]
    if t.get("address"):
        rows.append(("Address", t["address"]))
    if t.get("status") == "pending":
        rows.append(("Entry", "Pending acceptance"))
    if t.get("ext_url") and (t.get("result") or t.get("record")):
        rows.append(("Finish" if st == "past" else "So far", " · ".join(x for x in (t.get("result") if st == "past" else "", t.get("record")) if x)))
    if t.get("ext_url") and st == "live" and t.get("next"):
        rows.insert(0, ("Next match", t["next"] + (f' (checked {t["checked"]})' if t.get("checked") else "")))
    info = "".join(f'<div class="r"><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>' for k, v in rows)
    note = f'<p class="note">{esc(t["loc_note"])}</p>' if t.get("loc_note") else ""
    btns = (f'<a class="btn" href="{esc(maps(t))}">Directions</a>' if where and "TBD" not in where else "") + (f'<a class="lnk" href="{esc(t["website"])}">Event website</a>' if t.get("website") else "")
    badge = "" if t.get("date_label") else (f'<span class="b up" id="cd" hidden></span><script>{{const s=new Date("{t["start"]}T00:00"),e=new Date("{t["end"]}T23:59"),n=new Date(),'
                                            f'd=Math.ceil((s-new Date(n.toDateString()))/864e5),b=document.getElementById("cd");'
                                            f'b.textContent=n>e?"Finished":n>=s?"Today":d===1?"Tomorrow":"In "+d+" days";b.hidden=false}}</script>')
    ext = ""
    if t.get("ext_url"):
        head = f'Schedule & results on {t["ext_name"]}'
        msg = (f'This tournament runs on {t["ext_name"]}, a different tournament system. Pools, courts, match times and live results are on its site; '
               f'tap the button below. This page always links to it.')
        ext = (f'<a class="btn big watchb" href="{esc(t["watch"])}" target="_blank" rel="noopener"><i class="pl" aria-hidden="true"></i>Watch this match live</a>' if st == "live" and t.get("watch") else "")
        ext += f'<a class="btn big" href="{esc(t["ext_url"])}">{"Results" if st == "past" else "Schedule & results"} on {esc(t["ext_name"])} &#8599;</a>'
    elif st == "past":
        head, msg = "No results here", "This tournament's results weren't available from the tournament site."
    else:
        head, msg = "Schedule pending", ("Pools, courts and match times haven't been posted yet. They usually come out a few days before the tournament, "
                                         "and this page switches to live results as soon as they do, with our first match time and court at the top.")
    steps = "".join(f'<li><span>{a}</span><span class="p">Pending</span></li>' for a in ("Schedule", "Pools & courts", "Match times", "Results")) if st != "past" and not ext else ""
    body = f"""<header><div><p>{esc(tm['name'])}</p><h1>{esc(t['name'])}</h1><small style="color:var(--mut)">{esc(dates(t))}</small><br>{badge}</div></header>
<style>.pendbox{{border:2px dashed var(--gold)!important}}.pendbox p{{margin:0;color:var(--mut)}}.c{{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px}}
dl{{margin:0}}.r{{display:flex;gap:12px;padding:10px 0;border-top:1px solid var(--line)}}.r:first-child{{border-top:0}}dt{{width:90px;flex:none;color:var(--mut);font-size:14px}}dd{{margin:0;font-weight:600}}
.lnk{{min-height:44px;display:inline-flex;align-items:center}}ul{{list-style:none;margin:0;padding:0}}li{{display:flex;justify-content:space-between;padding:10px 0;border-top:1px solid var(--line)}}li:first-child{{border-top:0}}
.btn.big{{display:flex;justify-content:center;align-items:center;min-height:52px;margin-top:14px;font-size:17px}}.p{{font-size:13px;font-weight:700;padding:2px 10px;border-radius:99px;background:var(--line);color:var(--mut)}}.c .btn{{display:inline-flex;align-items:center;min-height:44px}}#cd{{display:inline-block;margin-top:8px}}</style>
<main><div class="cols even"><div>
<section class="c pendbox"><h2>{head}</h2><p>{msg}</p>{ext}</section>
{replays_html(t)}
{"<section class=c><h2>What's posted</h2><ul>" + steps + "</ul></section>" if steps else ""}
</div><div>
<section class="c"><h2>Details</h2><dl>{info}</dl>{note}<p class="acts">{btns}</p></section>
</div></div>
</main>"""
    return page(cfg, t["name"], "../../../", body, tm=tm)


def redirect(to):
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta http-equiv="refresh" content="0; url={esc(to)}">'
            f'<link rel="canonical" href="{esc(to)}"><title>Moved</title></head><body><a href="{esc(to)}">This page moved. Tap here.</a>'
            f'<script>location.replace({json.dumps(to)}+location.hash)</script></body></html>')


# ------------------------------------------------------------------ app files
def write_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path) and open(path, "rb").read() == data:
        return False
    open(path, "wb").write(data)
    return True


def icon_png(cfg, size, label=None, maskable=False):
    """Club logo on white; with a label, a band along the bottom in the club colors (like a jersey number tag)."""
    import io
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    th = cfg["theme"]
    src = Image.open(os.path.join(cfg["_dir"], cfg["logo"])).convert("RGBA")
    bg = Image.new("RGBA", src.size, "white"); bg.alpha_composite(src)
    box = ImageOps.invert(bg.convert("L")).point(lambda v: 255 if v > 18 else 0).getbbox()
    mark = src.crop(box) if box else src
    im = Image.new("RGB", (size, size), "white")
    safe = 0.12 if maskable else 0.06                    # maskable icons get cropped to a circle: keep inside the middle
    band_h = int(size * (0.30 if label else 0))
    area_w = int(size * (1 - 2 * safe)); area_h = int((size - band_h) * (1 - 2 * safe) - (size * 0.02 if label else 0))
    sc = min(area_w / mark.width, area_h / mark.height)
    m = mark.resize((max(1, int(mark.width * sc)), max(1, int(mark.height * sc))), Image.LANCZOS)  # grow or shrink to fill the space
    top = int(size * safe) + ((size - band_h - int(size * safe) * 2) - m.height) // 2
    im.paste(m, ((size - m.width) // 2, max(int(size * safe), top)), m)
    if label:
        dr = ImageDraw.Draw(im)
        dr.rectangle([0, size - band_h, size, size], fill=th["bg"])
        fp = os.path.join(cfg["_dir"], "fonts", "DejaVuSans-Bold.ttf")
        text = label.upper()
        maxw = size * (1 - 2 * (safe + 0.04)); fs = int(band_h * 0.5)
        while True:
            f = ImageFont.truetype(fp, fs) if os.path.exists(fp) else ImageFont.load_default(fs)
            w = dr.textlength(text, font=f)
            if w <= maxw or fs <= 8:
                break
            fs -= 1
        bb = dr.textbbox((0, 0), text, font=f)
        y = size - band_h + (band_h * (1 - (0.6 if maskable else 1)) / 2 if maskable else 0) + ((band_h * (0.6 if maskable else 1)) - (bb[3] - bb[1])) / 2 - bb[1]
        dr.text(((size - w) / 2, y), text, font=f, fill=th["accent"])
    buf = io.BytesIO(); im.save(buf, "PNG")
    return buf.getvalue()


def share_png(cfg):
    """Link-preview picture (1200x630): club logo + site title, in the club colors."""
    import io
    from PIL import Image, ImageDraw, ImageFont
    th = cfg["theme"]; W, H = 1200, 630
    im = Image.new("RGB", (W, H), th["bg"]); dr = ImageDraw.Draw(im)
    dr.rectangle([0, H - 14, W, H], fill=th["accent"])
    card = Image.open(io.BytesIO(icon_png(cfg, 380))).convert("RGB")
    im.paste(card, (80, (H - 380) // 2 - 7))
    fp = os.path.join(cfg["_dir"], "fonts", "DejaVuSans-Bold.ttf")
    words = cfg["site_title"].split(); lines = [" ".join(words[:2]), " ".join(words[2:])] if len(words) > 2 else [cfg["site_title"]]
    f = ImageFont.truetype(fp, 76); f2 = ImageFont.truetype(fp, 30)
    y = 200
    for ln in lines:
        dr.text((510, y), ln, font=f, fill=th["ink"]); y += 92
    dr.text((512, y + 18), "Schedules · courts · live results", font=f2, fill=th["accent"])
    buf = io.BytesIO(); im.save(buf, "PNG")
    return buf.getvalue()


def team_app_files(cfg, out, tm):
    """Each team gets its own home-screen app: name, icon and start page are that team's."""
    d = os.path.join(out, "teams", tm["slug"])
    try:
        for size, mk, name in ((180, False, "icon-180.png"), (192, False, "icon-192.png"), (512, False, "icon-512.png"), (512, True, "maskable-512.png")):
            write_bytes(os.path.join(d, "icons", name), icon_png(cfg, size, tm["short"], mk))
    except Exception as e:
        print("team icon skipped:", tm["short"], e)
    th = cfg["theme"]
    man = {"id": f'teams/{tm["slug"]}/', "name": tm["name"], "short_name": app_name(cfg, tm), "description": f'{tm["name"]}: schedule and live tournament results',
           "start_url": "./", "scope": "../../", "display": "standalone", "background_color": th["bg"], "theme_color": th["bg"],
           "icons": [{"src": "icons/icon-192.png", "sizes": "192x192", "type": "image/png"}, {"src": "icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
                     {"src": "icons/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]}
    write_bytes(os.path.join(d, "manifest.webmanifest"), json.dumps(man, indent=1).encode())


def app_files(cfg, out, teams=None):
    os.makedirs(os.path.join(out, "icons"), exist_ok=True)
    logo = os.path.join(cfg["_dir"], cfg["logo"])
    shutil.copy(logo, os.path.join(out, "icons", "club-logo.png"))
    try:
        from PIL import Image
        src = Image.open(logo).convert("RGBA")
        for size, pad, name in ((180, 0.08, "icon-180.png"), (192, 0.08, "icon-192.png"), (512, 0.08, "icon-512.png"), (512, 0.2, "maskable-512.png")):
            im = Image.new("RGB", (size, size), "white")
            s = src.copy(); s.thumbnail((int(size * (1 - 2 * pad)),) * 2)
            im.paste(s, ((size - s.width) // 2, (size - s.height) // 2), s)
            im.save(os.path.join(out, "icons", name))
    except Exception as e:
        print("icon build skipped:", e)
    try:
        write_bytes(os.path.join(out, "icons", "share.png"), share_png(cfg))
    except Exception as e:
        print("share image skipped:", e)
    th = cfg["theme"]
    for tm in teams or []:
        team_app_files(cfg, out, tm)
    json.dump({"name": cfg["site_title"], "short_name": cfg["short_name"], "description": f'{cfg["season"]} schedules and live tournament results',
               "start_url": "./", "scope": "./", "display": "standalone", "background_color": th["bg"], "theme_color": th["bg"],
               "icons": [{"src": "icons/icon-192.png", "sizes": "192x192", "type": "image/png"}, {"src": "icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
                         {"src": "icons/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]},
              open(os.path.join(out, "manifest.webmanifest"), "w"), indent=1)
    if (cfg.get("onesignal_app_id") or "").strip():  # OneSignal's own worker, in its own folder (the site's app worker keeps the root)
        write_bytes(os.path.join(out, "push", "onesignal", "OneSignalSDKWorker.js"), (
            "importScripts('https://cdn.onesignal.com/sdks/web/v16/OneSignalSDK.sw.js');\n"
            "// App-icon badge: count alerts since the app was last opened (the page clears it).\n"
            "self.addEventListener('push',function(e){e.waitUntil((async function(){var n=1;"
            "try{var c=await caches.open('ts-badge');var r=await c.match('/badge-count');n=(r?(parseInt(await r.text(),10)||0):0)+1;await c.put('/badge-count',new Response(String(n)))}catch(x){}"
            "try{var nav=self.navigator;if(nav&&nav.setAppBadge)await nav.setAppBadge(n);else if(self.registration&&self.registration.setAppBadge)await self.registration.setAppBadge(n)}catch(x){}})())});\n"
            "self.addEventListener('install',function(){self.skipWaiting()});self.addEventListener('activate',function(e){e.waitUntil(self.clients.claim())});\n").encode())
    open(os.path.join(out, "sw.js"), "w").write("""const C='club-v2';
self.addEventListener('install',e=>{self.skipWaiting();e.waitUntil(caches.open(C).then(c=>c.addAll(['./','./manifest.webmanifest','./icons/icon-192.png'])))});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim()))});
self.addEventListener('fetch',e=>{const r=e.request;if(r.method!=='GET'||new URL(r.url).origin!==location.origin)return;
e.respondWith(fetch(r,{cache:'no-store'}).then(res=>{const cp=res.clone();caches.open(C).then(c=>c.put(r,cp));return res}).catch(()=>caches.match(r).then(m=>m||caches.match('./'))))});
""")
    open(os.path.join(out, ".nojekyll"), "w").write("")
    write_bytes(os.path.join(out, "i18n.js"), open(os.path.join(HERE, "i18n.js"), "rb").read())
    if cfg.get("custom_domain"):
        write_bytes(os.path.join(out, "CNAME"), (cfg["custom_domain"].strip() + "\n").encode())


# ------------------------------------------------------------------ build
DEFAULT_THEME = {"bg": "#0E1A2B", "card": "#16263D", "line": "#253B5C", "ink": "#F3F0E8", "mut": "#AEBCCE", "accent": "#F2C14E", "live": "#FF8A3D"}
RETHEME = None  # (compiled pattern, mapping) when the club's colors differ from the navy/gold the pages were drawn in


def _rgb(h):
    h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _hex(c):
    return "#%02X%02X%02X" % tuple(max(0, min(255, round(x))) for x in c)


def _mix(a, b, t):
    """t=0 -> a, t=1 -> b"""
    a, b = _rgb(a), _rgb(b); return _hex(tuple(a[i] + (b[i] - a[i]) * t for i in range(3)))


def set_theme(cfg):
    """Pages are written in the default navy/gold; for another club, swap every one of those colors for the club's own."""
    global RETHEME
    th = dict(DEFAULT_THEME, **(cfg.get("theme") or {}))
    if all(th[k].upper() == DEFAULT_THEME[k].upper() for k in DEFAULT_THEME):
        RETHEME = None; return
    bg, card, line, ink, mut, ac = th["bg"], th["card"], th["line"], th["ink"], th["mut"], th["accent"]
    m = {"#0E1A2B": bg, "#16263D": card, "#253B5C": line, "#F3F0E8": ink, "#AEBCCE": mut, "#F2C14E": ac, "#FF8A3D": th["live"],
         "#F7D374": _mix(ac, "#FFFFFF", .22), "#F8D77E": _mix(ac, "#FFFFFF", .28), "#F7D98A": _mix(ac, "#FFFFFF", .35), "#FFD97A": _mix(ac, "#FFFFFF", .3),
         "#EDB93F": _mix(ac, "#000000", .08), "#C9B07A": _mix(ac, mut, .45), "#FFF6DA": _mix(ac, "#FFFFFF", .85), "#5A4A12": _mix(ac, "#000000", .65),
         "#3B3216": _mix(ac, "#000000", .75), "#5a4b1e": _mix(ac, "#000000", .65),
         "#182B4B": _mix(card, "#FFFFFF", .03), "#17294A": _mix(card, "#FFFFFF", .03), "#1A2F52": _mix(card, "#FFFFFF", .05), "#1C3357": _mix(card, "#FFFFFF", .06),
         "#1E3352": _mix(card, ac, .12), "#12213A": _mix(bg, card, .5), "#0B1524": _mix(bg, "#000000", .2), "#0F1F35": _mix(bg, card, .3),
         "#1A2C46": _mix(card, line, .3), "#22385A": _mix(line, card, .3), "#3B5B86": _mix(line, mut, .3), "#5B6F8C": _mix(line, mut, .5), "#3A4F6E": _mix(line, mut, .25)}
    r, g, b = _rgb(ac); br, bgg, bb = _rgb(bg); dr, dg, db = _rgb(_mix(bg, "#000000", .2))
    m["rgba(242,193,78,"] = f"rgba({r},{g},{b},"; m["rgba(14,26,43,"] = f"rgba({br},{bgg},{bb},"; m["rgba(11,21,36,"] = f"rgba({dr},{dg},{db},"
    m = {k.upper() if k.startswith("#") else k: v for k, v in m.items()}
    pat = re.compile("|".join(re.escape(k) for k in sorted(m, key=len, reverse=True)), re.I)
    RETHEME = (pat, m)


def retheme(text):
    if not RETHEME or not text:
        return text
    pat, m = RETHEME
    return pat.sub(lambda x: m.get(x.group(0).upper()) or m.get(x.group(0).lower()) or m.get(x.group(0)) or x.group(0), text)


STAMP = re.compile(r"Updated [A-Z][a-z]{2}[^<]*?(?:am|pm)")


def write(path, text):
    """Write only when something other than the 'Updated …' stamp changed (keeps commits quiet)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if path.endswith(".html"):
        text = retheme(text)
    if os.path.exists(path):
        old = open(path).read()
        if STAMP.sub("", old) == STAMP.sub("", text) and old.replace("{UPDATED}", "") == old:
            return False
    open(path, "w").write(text)
    return True


def build(cfg, out, force_results=False):
    set_theme(cfg)
    teams, reg = model(cfg)
    resolve_api_ids(cfg, reg)
    T.FOCUS_CLUB = cfg["club_match"][0]
    alerts = N.Alerts(cfg)
    tix_by_event = {}
    d = today(cfg)
    rp = os.path.join(data_dir(cfg), "results.json")
    results = json.load(open(rp)) if os.path.exists(rp) else {}
    stamp = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=cfg.get("timezone_offset_hours", -5)))).strftime("%b %-d, %-I:%M %p").replace("AM", "am").replace("PM", "pm")
    uris = T.logo_data_uris()
    cache = {}
    changed = 0
    live_now = False
    fails = []
    for tm in teams:
        for t in tm["tournaments"]:
            e = reg["events"].get(t.get("event") or "", {})
            t["api_id"] = e.get("api_id") or t.get("api_id")
            if t["end"] >= d.isoformat():
                if t.get("ext_url"):
                    alerts.aes(tm, t)
                if t.get("tickets") and active(cfg, tm):
                    g = tix_by_event.setdefault(t.get("event") or t["key"], [nice(t["name"].split(" · ")[0]), [], t["tickets"]])
                    g[1].append(tm["slug"])
            r = results.get(f'{t["key"]}|{tm["name"]}')
            if r:
                t.update({k: v for k, v in r.items() if k in ("result", "record", "page") and v})
            near = (datetime.date.fromisoformat(t["start"]) - datetime.timedelta(days=5)) <= d <= (datetime.date.fromisoformat(t["end"]) + datetime.timedelta(days=1))
            want = t["api_id"] and t.get("division_id") and (near or force_results or (d > datetime.date.fromisoformat(t["end"]) and not (r or {}).get("done")))
            folder = os.path.join(out, "teams", tm["slug"], t["slug"])
            if want:
                k = (t["api_id"], t["division_id"])
                if k not in cache:
                    try:
                        cache[k] = T.fetch({"event": t["api_id"], "division": t["division_id"], "overrides": (cfg.get("results_overrides") or {}).get(f"{t['api_id']}-{t['division_id']}", {})})
                    except Exception as ex:
                        print("  fetch failed", t["name"], t["division"], ex); cache[k] = None; fails.append(f'{t["short"]} {t["division"]}')
                data = cache[k]
                if data and data["rounds"]:
                    t["page"] = True
                    if d <= datetime.date.fromisoformat(t["end"]):
                        try:
                            alerts.otto(tm, t, data)
                        except Exception as ex:
                            print("  alert check failed", t["name"], ex)
                    live_now = live_now or status(cfg, t) == "live"
                    me = tm["name"].lower()
                    over = (data["done"] and not t.get("league")) or d > datetime.date.fromisoformat(t["end"]) + datetime.timedelta(days=1)
                    final_ok = over and (not t.get("league") or t.get("league_last"))
                    rank = next((x["rank"] for x in data["final"] if x["name"].lower() == me), None) if final_ok else None
                    rec = next((x["rec"] for x in data["final"] if x["name"].lower() == me and x["rank"]), None) if final_ok else None
                    day = t["start"] if t.get("league") else None
                    if over and not rec:  # leagues often have no official ranks: count our own matches
                        ms = [m for its in data["rounds"].values() for it in its for m in it["matches"] if m["win"] and me in (m["t1"].lower(), m["t2"].lower())
                              and (not day or datetime.datetime.fromtimestamp(m["dt"] / 1000, datetime.timezone.utc).date().isoformat() == day)]
                        ww = sum(1 for m in ms if (m["t1"] if m["win"] == 1 else m["t2"]).lower() == me)
                        rec = f"{ww}-{len(ms) - ww}" if ms else ""
                    if over:
                        t["result"] = t.get("result") or result_text(rank); t["record"] = t.get("record") or rec or ""
                        results[f'{t["key"]}|{tm["name"]}'] = {"done": True, "page": True, "result": t["result"], "record": t["record"]}
                    changed += write(os.path.join(folder, "index.html"), inject_nav(cfg, T.render_phone(data, tm["name"], uris), tm, t))
                    changed += write(os.path.join(folder, "bracket", "index.html"), add_i18n(add_disclaimer(cfg, T.render_bracket(data, tm["name"], uris))).replace("</body>", analytics(cfg) + "</body>", 1))
                    continue
            if t.get("page") and os.path.exists(os.path.join(folder, "index.html")):
                p = os.path.join(folder, "index.html")  # keep the finished results page, refresh its menu
                changed += write(p, inject_nav(cfg, open(p).read(), tm, t))
                bp = os.path.join(folder, "bracket", "index.html")
                if os.path.exists(bp):
                    changed += write(bp, add_i18n(open(bp).read()))
                continue
            t["page"] = False
            changed += write(os.path.join(folder, "index.html"), inject_nav(cfg, pending_page(cfg, tm, t), tm, t))
    # pages for tournaments a team is no longer entered in (withdrawn, renamed, split league): forward them to the team page
    for tm in teams:
        td = os.path.join(out, "teams", tm["slug"])
        keep = {t["slug"] for t in tm["tournaments"]} | {"icons"}
        for sub in (os.listdir(td) if os.path.isdir(td) else []):
            if os.path.isdir(os.path.join(td, sub)) and sub not in keep:
                shutil.rmtree(os.path.join(td, sub))
                changed += write(os.path.join(td, sub, "index.html"), redirect("../"))
    # hubs
    for tm in teams:
        changed += write(os.path.join(out, "teams", tm["slug"], "index.html"), team_hub(cfg, tm, teams).replace("{UPDATED}", stamp))
    changed += write(os.path.join(out, "index.html"), club_hub(cfg, teams).replace("{UPDATED}", stamp))
    # old links (the first site was one team at the root): forward them
    lt = next((x for x in teams if x["name"] == cfg.get("legacy_root_team")), None)
    if lt:
        for t in lt["tournaments"]:
            if t.get("legacy_slug") and t["legacy_slug"] != "teams":
                write(os.path.join(out, t["legacy_slug"], "index.html"), redirect(f'../teams/{lt["slug"]}/{t["slug"]}/'))
                if os.path.isdir(os.path.join(out, t["legacy_slug"], "bracket")):
                    write(os.path.join(out, t["legacy_slug"], "bracket", "index.html"), redirect(f'../../teams/{lt["slug"]}/{t["slug"]}/bracket/'))
    changed += write(os.path.join(out, "rankings", "index.html"), rankings_page(cfg, teams))
    alerts.tickets({k: tuple(v) for k, v in tix_by_event.items()})
    for tm in teams:
        if active(cfg, tm):
            try:
                alerts.rank(tm, RK.for_team(cfg, tm["name"]), cfg.get("timezone_offset_hours", -5))
            except Exception as ex:
                print("  rank alert check failed", tm["name"], ex)
    alerts.save()
    app_files(cfg, out, teams)
    write(os.path.join(out, "status.json"), json.dumps(site_status(cfg, teams, reg, live_now, fails), indent=1, sort_keys=True))
    write(os.path.join(out, "admin", "index.html"), admin_page(cfg))
    json.dump(results, open(rp, "w"), indent=1, sort_keys=True)
    json.dump({"teams": [{"name": x["name"], "slug": x["slug"], "tournaments": [{k: t.get(k) for k in ("slug", "name", "start", "end", "division", "result", "record", "page")} for t in x["tournaments"]]} for x in teams]},
              open(os.path.join(out, "season.json"), "w"), indent=1)
    print(f"built {len(teams)} teams, {sum(len(x['tournaments']) for x in teams)} tournament pages; {changed} files changed; live now: {live_now}")
    return live_now


def site_status(cfg, teams, reg, live_now, fails):
    """Health snapshot for the admin page. Only fields that change when something real changes (keeps the bot's commits quiet)."""
    d = today(cfg).isoformat()
    act = [tm for tm in teams if active(cfg, tm)]
    otto_ok, otto_err = True, ""
    probe = next((e for e in sorted(reg["events"].values(), key=lambda e: e["start"]) if e["end"] >= d), None)
    try:
        get(f'/{probe.get("api_id") or probe["list_id"]}' if probe else "/events", timeout=20)
    except Exception as ex:
        otto_ok, otto_err = False, str(ex)[:160]
    otto, aes = {}, {}
    for tm in act:
        for t in tm["tournaments"]:
            if t["end"] < d:
                continue
            if t.get("event"):
                e = reg["events"].get(t["event"], {})
                g = otto.setdefault(t["event"], {"name": nice(t["name"].split(" · ")[0]), "start": e.get("start", t["start"]), "end": e.get("end", t["end"]),
                                                   "teams": 0, "schedule": bool(e.get("published") or e.get("api_id")), "tickets": bool(e.get("tickets")), "live": False})
                g.setdefault("_t", set()).add(tm["name"]); g["teams"] = len(g["_t"]); g["live"] = g["live"] or status(cfg, t) == "live"
            elif t.get("ext_url"):
                g = aes.setdefault(t["ext_url"], {"name": nice(t["name"]), "start": t["start"], "end": t["end"], "teams": 0, "with_record": 0, "live": False})
                g["teams"] += 1; g["with_record"] += 1 if (t.get("record") or t.get("next") or t.get("result")) else 0
                g["live"] = g["live"] or status(cfg, t) == "live"
    by = lambda x: [{k: v for k, v in g.items() if k != "_t"} for g in sorted(x.values(), key=lambda g: (g["start"], g["name"]))]
    return {"site_title": cfg["site_title"], "registrations_scanned": reg.get("scanned"), "teams_active": len(act), "teams_total": len(teams),
            "team_list": [{"slug": tm["slug"], "name": tm["short"]} for tm in act],
            "rankings": (lambda j: {"date": j.get("date"), "season": j.get("season"), "ours": len(j.get("teams") or {})})(
                json.load(open(os.path.join(data_dir(cfg), "rankings.json"))) if os.path.exists(os.path.join(data_dir(cfg), "rankings.json")) else {}),
            "live_now": bool(live_now), "otto": {"ok": otto_ok, "error": otto_err, "failed_fetches": sorted(set(fails)), "upcoming": by(otto)},
            "aes": {"upcoming": by(aes)}}


ADMIN_LOCK = r'''<style>
#lock{position:fixed;inset:0;z-index:50;background:var(--bg);display:flex;align-items:center;justify-content:center;padding:24px}
#lock form{width:100%;max-width:360px;background:var(--card);border:1px solid var(--line);border-radius:18px;padding:22px}
#lock h1{font-size:22px;margin-bottom:4px}#lock p{color:var(--mut);font-size:14px;margin:0 0 14px}
#lock input[type=password]{width:100%;min-height:48px;padding:0 12px;border-radius:12px;border:1px solid var(--line);background:var(--bg);color:var(--ink);font:16px Inter,sans-serif;margin-bottom:10px}
#lock label.rm{display:flex;gap:8px;align-items:center;color:var(--mut);font-size:14px;margin-bottom:14px}#lock button{width:100%}
#lockerr{color:var(--bad);font-size:13px;min-height:18px;margin:8px 0 0}
body.locked main,body.locked header{visibility:hidden}
.bars{display:grid;gap:7px}.bar{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 10px;font-size:14px}.bar i{grid-column:1/-1;height:6px;border-radius:99px;background:var(--line);overflow:hidden}.bar i b{display:block;height:100%;background:var(--gold);border-radius:99px}
.bar span:last-of-type{color:var(--mut);font-variant-numeric:tabular-nums}
.hrs{display:grid;grid-template-columns:repeat(24,1fr);gap:2px;align-items:end;height:90px}.hrs i{background:var(--gold);border-radius:3px 3px 0 0;min-height:2px;opacity:.85}
.hl{display:flex;justify-content:space-between;color:var(--mut);font-size:11px;margin-top:4px}
.wk{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;margin-top:12px;text-align:center;font-size:12px;color:var(--mut)}.wk b{display:block;color:var(--ink);font-size:15px}
</style>
<div id="lock"><form id="lockf" autocomplete="on"><h1>Court Report admin</h1><p>Enter the admin password.</p>
<input type="text" name="username" value="admin" autocomplete="username" hidden>
<input type="password" id="pw" autocomplete="current-password" placeholder="Password" required>
<label class="rm"><input type="checkbox" id="rem" checked> Remember on this device</label><button type="submit">Unlock</button><p id="lockerr"></p></form></div>'''

ADMIN_SECTIONS = r'''<section class="wide" id="det" hidden><h2>Visitors, last 30 days</h2><p class="note" id="detnote" style="margin:0 0 10px"></p>
<div class="tiles" id="dettiles"></div></section>
<section id="s-dev" hidden><h2>Devices</h2><div class="bars" id="b-sys"></div><h2 style="margin-top:16px">Browsers</h2><div class="bars" id="b-br"></div></section>
<section id="s-ref" hidden><h2>Where visitors came from</h2><div class="bars" id="b-ref"></div><p class="note">“(none)” = typed in, a home-screen app, or a texted link that didn't pass a source.</p></section>
<section id="s-loc" hidden><h2>Location (state)</h2><div class="bars" id="b-st"></div><h2 style="margin-top:16px">Country</h2><div class="bars" id="b-loc"></div><p class="note">GoatCounter records state or country only, never a town or address.</p></section>
<section id="s-lang" hidden><h2>Language</h2><div class="bars" id="b-lang"></div><h2 style="margin-top:16px">Screen</h2><div class="bars" id="b-size"></div></section>
<section class="wide" id="s-time" hidden><h2>Busy times</h2><div class="hrs" id="hrs"></div><div class="hl"><span>12a</span><span>6a</span><span>12p</span><span>6p</span><span>11p</span></div><div class="wk" id="wk"></div></section>
<section class="wide" id="s-pages" hidden><h2>Most viewed pages</h2><div class="bars" id="b-pages"></div></section>
<section class="wide" id="s-alerts" hidden><h2>Alerts delivered</h2><div id="alerts"></div></section>'''

ADMIN_JS = r'''<script>
(function(){const B=document.body;B.classList.add('locked');const L=document.getElementById('lock'),F=document.getElementById('lockf'),PW=document.getElementById('pw'),ER=document.getElementById('lockerr');
const ub=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
async function dec(e,pw){const k0=await crypto.subtle.importKey('raw',new TextEncoder().encode(pw),'PBKDF2',false,['deriveKey']);
const k=await crypto.subtle.deriveKey({name:'PBKDF2',salt:ub(e.salt),iterations:e.iter,hash:'SHA-256'},k0,{name:'AES-GCM',length:256},false,['decrypt']);
return JSON.parse(new TextDecoder().decode(await crypto.subtle.decrypt({name:'AES-GCM',iv:ub(e.iv)},k,ub(e.data))))}
async function getEnc(){try{const r=await fetch('stats.enc.json?'+Date.now(),{cache:'no-store'});if(!r.ok)return null;return await r.json()}catch(e){return null}}
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function bars(id,list,lab){const el=document.getElementById(id);list=(list||[]).filter(x=>x.count>0);if(!list.length){el.innerHTML='<p class="note" style="margin:0">No data yet.</p>';return}
const tot=list.reduce((a,b)=>a+b.count,0),mx=Math.max(...list.map(x=>x.count));
el.innerHTML=list.slice(0,10).map(x=>`<div class="bar"><span>${esc(lab?lab(x):x.name)}</span><span>${x.count.toLocaleString()} · ${Math.round(x.count*100/tot)}%</span><i><b style="width:${Math.max(3,x.count*100/mx)}%"></b></i></div>`).join('')}
function show(id){document.getElementById(id).hidden=false}
function render(s){const tz=t=>new Date(t).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
document.getElementById('detnote').textContent='Updated '+tz(s.generated)+' · refreshes about once an hour'+(s.note?' · '+s.note:'');
const pv=(s.pages||[]).filter(p=>!p.event).reduce((a,p)=>a+p.count,0),ev=(s.pages||[]).filter(p=>p.event);
const evc=n=>(ev.find(p=>p.path==='event/'+n)||{}).count||0;
const sys=s.systems||[],mob=sys.filter(x=>/ios|android/i.test(x.name)).reduce((a,b)=>a+b.count,0),allsys=sys.reduce((a,b)=>a+b.count,0);
const es=(s.languages||[]).filter(x=>/^es|spanish/i.test(x.id||x.name)).reduce((a,b)=>a+b.count,0),alll=(s.languages||[]).reduce((a,b)=>a+b.count,0);
const t=[[s.total_30d??'—','Visits'],[pv||'—','Page views (top pages)'],[allsys?Math.round(mob*100/allsys)+'%':'—','On phones'],[alll?Math.round(es*100/alll)+'%':'—','Spanish-language'],
[evc('new-device'),'New devices'],[evc('app-open'),'Home-screen app opens'],[evc('alerts-on'),'Alerts turned on'],[evc('tickets'),'Ticket taps']];
document.getElementById('dettiles').innerHTML=t.map(x=>`<div class="tile"><b>${typeof x[0]==='number'?x[0].toLocaleString():x[0]}</b><small>${x[1]}</small></div>`).join('');show('det');
if(s.systems){bars('b-sys',s.systems);bars('b-br',s.browsers);show('s-dev')}
if(s.toprefs){bars('b-ref',s.toprefs,x=>x.name||'(none)');show('s-ref')}
if(s.locations){bars('b-st',s.us_states||[]);bars('b-loc',s.locations);show('s-loc')}
if(s.languages||s.sizes){bars('b-lang',s.languages||[]);bars('b-size',s.sizes||[]);show('s-lang')}
if(s.hours){const mx=Math.max(1,...s.hours);document.getElementById('hrs').innerHTML=s.hours.map((n,h)=>`<i title="${h}:00 · ${n}" style="height:${n*100/mx}%"></i>`).join('');
const dn=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];document.getElementById('wk').innerHTML=(s.weekdays||[]).map((n,i)=>`<div><b>${n}</b>${dn[i]}</div>`).join('');show('s-time')}
if(s.pages){bars('b-pages',s.pages.filter(p=>!p.event).map(p=>({name:(p.title||p.path).replace(/ · .*Court Report$/,'')+'  '+p.path,count:p.count})));show('s-pages')}
if(s.alerts&&s.alerts.length){document.getElementById('alerts').innerHTML='<table><tr><th>When</th><th>Alert</th><th class=n>Reached</th><th class=n>Tapped</th></tr>'+s.alerts.map(a=>`<tr><td>${a.at?tz(typeof a.at==='number'?a.at*1000:a.at):''}</td><td>${esc(a.text)}</td><td class=n>${a.sent}</td><td class=n>${a.opened}</td></tr>`).join('')+'</table>';show('s-alerts')}}
async function unlock(pw,remember){const e=await getEnc();
if(!e){if(pw){B.classList.remove('locked');L.remove();return true}return false}
try{const s=await dec(e,pw);if(remember)try{localStorage.setItem('crAdminPw',pw)}catch(x){}B.classList.remove('locked');L.remove();window.tsStats=s;render(s);window.tsRender=()=>getEnc().then(x=>x&&dec(x,pw).then(y=>{window.tsStats=y;render(y)}));return true}
catch(x){try{localStorage.removeItem('crAdminPw')}catch(y){}return false}}
F.addEventListener('submit',async ev=>{ev.preventDefault();ER.textContent='Checking…';if(!(await unlock(PW.value,document.getElementById('rem').checked))){ER.textContent='That password didn’t work.';PW.select()}});
let saved=null;try{saved=localStorage.getItem('crAdminPw')}catch(e){}if(saved)unlock(saved,true);else PW.focus();
setInterval(()=>{if(window.tsRender)window.tsRender()},5*60e3)})();
</script>'''


ADMIN_DRILL = r'''<style>
.tile{cursor:pointer;position:relative}.tile:active{border-color:var(--gold)}.tile::after{content:"›";position:absolute;right:10px;top:8px;color:var(--mut);font-size:16px}
#teams tr[data-p]{cursor:pointer}#teams tr[data-p]:active td{color:var(--gold)}
#dd{position:fixed;inset:0;z-index:40;background:rgba(5,10,18,.72);display:flex;align-items:flex-end;justify-content:center}#dd[hidden]{display:none}
#dd .sh{width:100%;max-width:560px;max-height:90vh;overflow:auto;background:var(--card);border:1px solid var(--line);border-bottom:0;border-radius:22px 22px 0 0;padding:18px 18px calc(22px + env(safe-area-inset-bottom))}
@media(min-width:700px){#dd{align-items:center}#dd .sh{border-radius:22px;border-bottom:1px solid var(--line)}}
#dd .hd{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}#dd h2{margin:0;font-size:20px}#dd .x{flex:none;width:40px;height:40px;min-height:40px;padding:0;border-radius:50%;background:transparent;border:1px solid var(--line);color:var(--ink);font-size:20px}
#dd .ex{color:var(--mut);font-size:14px;margin:6px 0 14px}.nums{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:16px}.nums div{background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:8px 10px}.nums b{display:block;font:700 22px 'Space Grotesk',sans-serif}.nums small{color:var(--mut);font-size:12px}
.ch{display:grid;gap:2px;align-items:end;height:120px;margin-top:6px}.ch i{background:var(--gold);border-radius:3px 3px 0 0;min-height:2px;position:relative}.ch i.we{opacity:.65}.ch i.td{background:#fff}
.chl{display:flex;justify-content:space-between;color:var(--mut);font-size:11px;margin-top:4px}#dd h3{font-size:13px;letter-spacing:.12em;text-transform:uppercase;color:var(--mut);margin:18px 0 4px}
.tip{color:var(--mut);font-size:12px;min-height:16px;margin-top:4px}
</style>
<div id="dd" hidden role="dialog" aria-modal="true"><div class="sh"><div class="hd"><h2 id="ddt"></h2><button class="x" id="ddx" aria-label="Close">×</button></div><p class="ex" id="dde"></p><div id="ddb"></div></div></div>
<script>
(function(){
const INFO={
'TOTAL':['Visits','A visit is one person using the site in one sitting. If the same parent comes back a few hours later, that counts as another visit. "Today" runs from midnight Eastern.'],
'event/new-device':['New devices','The first time a phone, tablet or computer opens the site. A rough count of new people; a parent on a phone and a laptop counts twice. Counting started Dec 16.'],
'event/app-open':['Home-screen app opens','Times someone opened the site from the icon on their home screen (once per sitting). A sign families treat it as an app.'],
'event/my-teams-tap':['My teams taps','Taps on the ☆ star that adds or removes a team from My teams.'],
'event/tickets':['Ticket taps','Taps on a spectator ticket button or link.'],
'event/aes-link':['AES link taps','Taps that open an AES tournament page (for events not run on OTTO).'],'event/watch-live':['Watch live taps','Taps on a Watch live button for a match stream.'],
'event/directions':['Directions taps','Taps on a map or directions link to a venue.'],
'event/bracket-open':['Bracket opens','Times the full pool and bracket view was opened.'],
'event/install-tap':['Install taps','Taps on the Install button (Android and desktop Chrome). iPhone installs happen through the Share menu and are not counted here.'],
'event/my-team-card':['My team card taps','Taps on a gold My team card on the club home page to jump to that team.'],
'event/alerts-on':['Alerts turned on','Times a phone switched on alerts for a team.']};
const LIVE={'Visits today':'TOTAL','Visits, last 7 days':'TOTAL','Visits, all time':'TOTAL','New devices (since Dec 16)':'event/new-device','Home-screen app opens':'event/app-open','My teams taps':'event/my-teams-tap','Ticket taps':'event/tickets','AES link taps':'event/aes-link','Directions taps':'event/directions','Bracket opens':'event/bracket-open','Install taps':'event/install-tap','My team card taps':'event/my-team-card','Visits':'TOTAL','New devices':'event/new-device','Alerts turned on':'event/alerts-on'};
const BRK={'On phones':['systems','Devices','Share of visits from phones and tablets (iPhone/iPad and Android) in the last 30 days.'],'Spanish-language':['languages','Language','Share of visits from browsers set to Spanish (the site switches to Spanish for them automatically).'],'Page views (top pages)':['pages','Most viewed pages','Page views across the most viewed pages in the last 30 days.']};
const D=document.getElementById('dd'),T=document.getElementById('ddt'),E=document.getElementById('dde'),B=document.getElementById('ddb');
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const iso=d=>d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
function days(n){const out=[],t=new Date();for(let i=n-1;i>=0;i--){const d=new Date(t);d.setDate(t.getDate()-i);out.push(d)}return out}
function chart(vals,labels,hi){const mx=Math.max(1,...vals.map(v=>v||0));return `<div class="ch" style="grid-template-columns:repeat(${vals.length},1fr)">`+vals.map((v,i)=>`<i class="${hi&&hi[i]||''}" data-t="${esc(labels[i])}: ${v||0}" style="height:${(v||0)*100/mx}%"></i>`).join('')+'</div>'}
function wire(){B.querySelectorAll('.ch').forEach(c=>{const tip=c.nextElementSibling&&c.nextElementSibling.nextElementSibling;c.addEventListener('click',e=>{const t=e.target.closest('i');if(t&&tip)tip.textContent=t.dataset.t})})}
function open(){D.hidden=false;document.body.style.overflow='hidden'}function close(){D.hidden=true;document.body.style.overflow=''}
document.getElementById('ddx').addEventListener('click',close);D.addEventListener('click',e=>{if(e.target===D)close()});addEventListener('keydown',e=>{if(e.key==='Escape')close()});
function series(key){const s=window.tsStats;return s&&s.series?(s.series[key]||{}):null}
function showKey(key,title){const s=window.tsStats,[t,ex]=INFO[key]||[title||key,''];T.textContent=title||t;E.textContent=ex||'';
 const se=series(key);if(!se){B.innerHTML='<p class="note">Details appear once the admin password is set and the stats refresh (about every 15 minutes).</p>';open();return}
 const ds=days(30),v=ds.map(d=>se[iso(d)]||0),sum=a=>a.reduce((x,y)=>x+y,0);
 let h=`<div class="nums"><div><b>${(se[s.today]||0).toLocaleString()}</b><small>Today</small></div><div><b>${sum(v.slice(-7)).toLocaleString()}</b><small>Last 7 days</small></div><div><b>${sum(v).toLocaleString()}</b><small>Last 30 days</small></div></div>`;
 const hr=(s.hourly_today||{})[key];
 if(hr&&hr.some(x=>x)){h+=`<h3>Today by hour</h3>`+chart(hr,hr.map((_,i)=>(i%12||12)+(i<12?' am':' pm')))+`<div class="chl"><span>12a</span><span>6a</span><span>12p</span><span>6p</span><span>11p</span></div><div class="tip">Tap a bar for the number.</div>`}
 h+=`<h3>Last 30 days</h3>`+chart(v,ds.map(d=>d.toLocaleDateString([], {weekday:'short',month:'short',day:'numeric'})),ds.map((d,i)=>i===ds.length-1?'td':(d.getDay()%6===0?'we':'')))+`<div class="chl"><span>${ds[0].toLocaleDateString([], {month:'short',day:'numeric'})}</span><span>Today</span></div><div class="tip">Tap a bar for the number. Lighter bars = weekends.</div>`;
 if(key==='TOTAL'&&s.pages){const top=s.pages.filter(p=>!p.event).slice(0,8);h+=`<h3>Top pages, last 30 days</h3><div class="bars">`+top.map(p=>`<div class="bar"><span>${esc((p.title||p.path).replace(/ · .*$/,''))}</span><span>${p.count.toLocaleString()}</span></div>`).join('')+'</div>'}
 B.innerHTML=h;wire();open()}
function showBrk(lab){const s=window.tsStats,[k,t,ex]=BRK[lab];T.textContent=t;E.textContent=ex;
 if(!s||!s[k]){B.innerHTML='<p class="note">Details appear once the stats refresh.</p>';open();return}
 const list=k==='pages'?s.pages.filter(p=>!p.event).map(p=>({name:(p.title||p.path).replace(/ · .*$/,'')+'  '+p.path,count:p.count})):s[k];
 const tot=list.reduce((a,b)=>a+b.count,0)||1,mx=Math.max(1,...list.map(x=>x.count));
 B.innerHTML='<div class="bars">'+list.slice(0,15).map(x=>`<div class="bar"><span>${esc(x.name)}</span><span>${x.count.toLocaleString()} · ${Math.round(x.count*100/tot)}%</span><i><b style="width:${Math.max(3,x.count*100/mx)}%"></b></i></div>`).join('')+'</div>';open()}
document.addEventListener('click',e=>{const tile=e.target.closest('.tile');if(tile){const lab=(tile.querySelector('small')||{}).textContent||'';if(LIVE[lab])return showKey(LIVE[lab],lab);if(BRK[lab])return showBrk(lab)}
 const tr=e.target.closest('#teams tr[data-p]');if(tr){INFO[tr.dataset.p]=[tr.dataset.n+' page views','Visits to this team\'s page, including its tournament pages’ home. Today runs from midnight Eastern.'];showKey(tr.dataset.p,tr.dataset.n)}});
// team rows: tag them with their page path once the table is drawn
new MutationObserver(()=>{const rows=document.querySelectorAll('#teams tr');if(!rows.length||!window.tsTeamList)return;rows.forEach(r=>{const td=r.querySelector('td');if(!td||r.dataset.p)return;const t=window.tsTeamList.find(x=>x.name===td.textContent);if(t){r.dataset.p='/teams/'+t.slug+'/';r.dataset.n=t.name}})}).observe(document.getElementById('teams'),{childList:true,subtree:true});
fetch('../status.json?'+Date.now(),{cache:'no-store'}).then(r=>r.json()).then(j=>{window.tsTeamList=j.team_list;document.getElementById('teams').dispatchEvent(new Event('x'))}).catch(()=>{});
// "Visits today" from Eastern midnight once the private stats are unlocked (GoatCounter's live counter counts from midnight UTC)
setInterval(()=>{const s=window.tsStats;if(!s||!s.series)return;document.querySelectorAll('#vis .tile').forEach(t=>{const l=t.querySelector('small');if(l&&l.textContent==='Visits today'){const b=t.querySelector('b'),n=(s.series.TOTAL||{})[s.today];if(n!=null&&b.textContent!==n.toLocaleString())b.textContent=n.toLocaleString()}})},1500);
})();
</script>'''


def admin_page(cfg):
    """Owner dashboard (not linked anywhere, not counted in stats): visitors, site health, OTTO and AES status."""
    th = cfg["theme"]
    repo = cfg.get("github_repo", "")
    gc = (cfg.get("goatcounter_code") or "").strip()
    html_out = ("""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Admin · %(title)s</title><link rel="icon" href="../icons/icon-192.png"><link rel="apple-touch-icon" href="../icons/icon-180.png">
<meta name="apple-mobile-web-app-title" content="Court Report Admin"><meta name="theme-color" content="%(bg)s">
""" % {"title": esc(cfg["site_title"]), "bg": th["bg"]} + FONTS + """<style>
:root{color-scheme:dark;--bg:%(bg)s;--card:%(card)s;--line:%(line)s;--ink:%(ink)s;--mut:%(mut)s;--gold:%(accent)s;--live:%(live)s;--ok:#5BD69A;--bad:#FF6B6B}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 Inter,system-ui,sans-serif}
header{background:var(--card);border-bottom:3px solid var(--gold);padding:18px 16px;padding-top:max(18px,env(safe-area-inset-top))}header div{max-width:1100px;margin:0 auto;display:flex;justify-content:space-between;align-items:center;gap:12px}
h1,h2{font-family:'Space Grotesk',sans-serif;margin:0}h1{font-size:24px}h2{font-size:17px;margin-bottom:10px}header p{margin:2px 0 0;color:var(--mut);font-size:13px}
button{min-height:44px;padding:0 16px;border:0;border-radius:10px;background:var(--gold);color:#0E1A2B;font:700 15px Inter,sans-serif}
main{max-width:1100px;margin:0 auto;padding:16px 16px 48px;display:grid;gap:14px}@media(min-width:900px){main{grid-template-columns:1fr 1fr}.wide{grid-column:1/-1}}
section{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px}
.tiles{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}@media(min-width:600px){.tiles{grid-template-columns:repeat(4,minmax(0,1fr))}}
.tile{background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:10px 12px}.tile b{display:block;font:700 26px 'Space Grotesk',sans-serif;font-variant-numeric:tabular-nums}.tile small{color:var(--mut);font-size:12.5px}
.row{display:flex;justify-content:space-between;gap:10px;padding:9px 0;border-top:1px solid var(--line)}.row:first-of-type{border-top:0}.row span:last-child{text-align:right;color:var(--mut)}
.dot{display:inline-block;flex:none;width:10px;height:10px;border-radius:50%%;margin-right:8px;background:var(--mut)}.ok{background:var(--ok)}.bad{background:var(--bad)}.warn{background:var(--gold)}.lv{background:var(--live)}
.st{display:flex;align-items:center;font-weight:600}.note{color:var(--mut);font-size:13px;margin:10px 0 0}a{color:var(--gold)}
table{width:100%%;border-collapse:collapse;font-size:14px}td,th{padding:7px 4px;border-top:1px solid var(--line);text-align:left}th{color:var(--mut);font-weight:600;font-size:12.5px}td.n{text-align:right;font-variant-numeric:tabular-nums}
.ptr{position:fixed;top:0;left:0;right:0;height:0;overflow:hidden;z-index:20;display:flex;align-items:flex-end;justify-content:center;background:var(--bg);color:var(--gold);font:700 14px Inter,sans-serif}
.ptr span{padding:0 0 12px;display:flex;align-items:center;gap:8px}.ptr i{width:16px;height:16px;border:2px solid var(--gold);border-right-color:transparent;border-radius:50%%;display:inline-block}.ptr.spin i{animation:sp .8s linear infinite}@keyframes sp{to{transform:rotate(360deg)}}
</style></head><body>
<div class="ptr" id="ptr" aria-live="polite"><span><i></i><b id="ptrt">Pull to refresh</b></span></div>
<header><div><div><h1>Court Report admin</h1><p id="upd">Loading…</p></div><button id="rf">Refresh</button></div></header>
<main>
<section><h2>Site health</h2><div id="health"></div></section>
<section><h2>Connections</h2><div id="conn"></div></section>
<section class="wide"><h2>Visitors</h2><div class="tiles" id="vis"></div><p class="note" id="visnote"></p></section>
<section><h2>OTTO tournaments ahead</h2><div id="otto"></div></section>
<section><h2>AES tournaments ahead</h2><div id="aes"></div></section>
<section class="wide"><h2>Views by team</h2><div id="teams"><p class="note">Loading…</p></div></section>
</main>
<script>
const REPO=%(repo)s, GC=%(gc)s, DASH=GC?'https://'+GC+'.goatcounter.com/':'';
const $=id=>document.getElementById(id);
const ago=t=>{if(!t)return'—';const m=Math.round((Date.now()-new Date(t))/6e4);return m<1?'just now':m<60?m+' min ago':m<1440?Math.round(m/60)+' h ago':Math.round(m/1440)+' d ago'};
const fd=s=>new Date(s+'T12:00').toLocaleDateString(undefined,{month:'short',day:'numeric'});
const row=(dot,l,r)=>`<div class="row"><span class="st"><i class="dot ${dot}"></i>${l}</span><span>${r}</span></div>`;
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const today=()=>{const d=new Date();return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')};
async function gcount(path,q){if(!GC)return null;try{const r=await fetch('https://'+GC+'.goatcounter.com/counter/'+encodeURIComponent(path)+'.json'+(q||'?start=2025-01-01')+'&_='+Math.floor(Date.now()/60000));if(r.status===404)return 0;if(!r.ok)return null;const j=await r.json();return parseInt(String(j.count).replace(/\\D/g,''))||0}catch(e){return null}}
const fmt=n=>n===null?'—':n.toLocaleString();
async function visitors(){
 const t=today(),wk=new Date(Date.now()-6*864e5).toISOString().slice(0,10);
 const items=[['Visits today','TOTAL','?start='+t],['Visits, last 7 days','TOTAL','?start='+wk],['Visits, all time','TOTAL',''],['New devices (since Dec 16)','event/new-device',''],
  ['Home-screen app opens','event/app-open',''],['My teams taps','event/my-teams-tap',''],['Ticket taps','event/tickets',''],['AES link taps','event/aes-link',''],['Watch live taps','event/watch-live',''],
  ['Directions taps','event/directions',''],['Bracket opens','event/bracket-open',''],['Install taps','event/install-tap',''],['My team card taps','event/my-team-card','']];
 const v=await Promise.all(items.map(i=>gcount(i[1],i[2])));
 $('vis').innerHTML=items.map((i,k)=>`<div class="tile"><b>${fmt(v[k])}</b><small>${i[0]}</small></div>`).join('');
 $('visnote').innerHTML=v.every(x=>x===null)?'Visitor numbers need one GoatCounter setting: Settings → "Allow adding visitor counts on your website". '+(DASH?`<a href="${DASH}">Open GoatCounter</a>`:''):
  `“Visits” = one person in one sitting. “New devices” ≈ different people (a parent on phone + laptop counts twice). Full detail: <a href="${DASH}">GoatCounter dashboard</a>.`;
 return v;
}
async function gh(path){const r=await fetch('https://api.github.com/repos/'+REPO+path,{headers:{Accept:'application/vnd.github+json'}});if(!r.ok)throw new Error('GitHub '+r.status);return r.json()}
async function load(){
 $('upd').textContent='Loading…';
 let st=null;try{st=await (await fetch('../status.json?'+Date.now(),{cache:'no-store'})).json()}catch(e){}
 visitors();
 // health
 let h='',c='';
 try{const runs=(await gh('/actions/workflows/update.yml/runs?per_page=20')).workflow_runs||[];
  const last=runs[0],ok=runs.filter(r=>r.conclusion==='success').length,bad=runs.filter(r=>r.conclusion==='failure').length;
  const lastok=runs.find(r=>r.conclusion==='success');
  const stale=lastok?(Date.now()-new Date(lastok.updated_at))/6e4>45:true;
  h+=row(bad?'bad':stale?'warn':'ok','Automatic updates',last?(last.status!=='completed'?'running now':(last.conclusion==='success'?'last OK ':'last FAILED ')+ago(last.updated_at)):'—');
  h+=row(bad?'bad':'ok','Last 20 update runs',`${ok} OK${bad?', '+bad+' failed':''}`);
  const pg=(await gh('/actions/runs?per_page=10')).workflow_runs.find(r=>r.name==='pages build and deployment');
  if(pg)h+=row(pg.conclusion==='success'?'ok':pg.status!=='completed'?'warn':'bad','Website publish',pg.status!=='completed'?'publishing…':(pg.conclusion==='success'?'OK ':'FAILED ')+ago(pg.updated_at));
  const cm=await gh('/commits?per_page=1');if(cm[0])h+=row('ok','Last data change',ago(cm[0].commit.committer.date));
  const ae=await gh('/commits?path=tools/manual_events.json&per_page=1');if(ae[0])c+='@@AES@@'+ae[0].commit.committer.date+'|'+esc(ae[0].commit.message.split('\\n')[0]);
 }catch(e){h+=row('warn','GitHub status','couldn’t load ('+esc(e.message)+')')}
 if(st){h+=row(st.live_now?'lv':'ok','Tournament live now',st.live_now?'yes':'no');h+=row('ok','Active teams',st.teams_active+' of '+st.teams_total);
  h+=row(st.registrations_scanned?((Date.now()-new Date(st.registrations_scanned.replace('Z',':00Z')))/36e5>30?'warn':'ok'):'warn','Daily entry-list scan',st.registrations_scanned?ago(st.registrations_scanned.replace('Z',':00Z')):'—');}
 $('health').innerHTML=h;
 // connections
 let cc='';
 if(st){cc+=row(st.otto.ok?'ok':'bad','OTTO / SportWrench data',st.otto.ok?'connected':'not reachable: '+esc(st.otto.error));
  if(st.otto.failed_fetches.length)cc+=row('bad','OTTO results that failed to load',esc(st.otto.failed_fetches.join(', ')));}
 else cc+=row('warn','OTTO / SportWrench data','status file not built yet');
 const m=c.match(/@@AES@@([^|]+)\\|(.*)/);
 cc+=row('ok','AES (link-out + checks in your Chrome)','scheduled checks run on your MacBook');
 cc+=row(m?'ok':'warn','Last AES update to the site',m?ago(m[1])+' · '+m[2]:'—');
 if(st&&st.rankings)cc+=row(st.rankings.date?'ok':'warn','Florida Region rankings',st.rankings.date?('report '+esc(st.rankings.date)+' · '+st.rankings.ours+' of our teams'):'first report not posted yet');
 cc+=row(GC?'ok':'warn','Visitor stats (GoatCounter)',GC||'off');
 $('conn').innerHTML=cc;
 // events
 const ev=(list,kind)=>list.length?'<table><tr><th>Event</th><th>Dates</th><th class=n>Teams</th><th>'+(kind==='o'?'Schedule':'Results')+'</th></tr>'+list.slice(0,10).map(e=>`<tr><td>${e.live?'<i class="dot lv"></i>':''}${esc(e.name)}</td><td>${fd(e.start)}${e.end===e.start?'':e.end.slice(0,7)===e.start.slice(0,7)?'–'+(+e.end.slice(8)):'–'+fd(e.end)}</td><td class=n>${e.teams}</td><td>${kind==='o'?(e.schedule?'posted':'pending')+(e.tickets?' · 🎟':''):(e.with_record?e.with_record+' of '+e.teams:'—')}</td></tr>`).join('')+'</table>'+(list.length>10?`<p class="note">+${list.length-10} more</p>`:''):'<p class="note">None scheduled.</p>';
 if(st){$('otto').innerHTML=ev(st.otto.upcoming,'o');$('aes').innerHTML=ev(st.aes.upcoming,'a');
  const tv=await Promise.all(st.team_list.map(t=>gcount('/teams/'+t.slug)));
  const rows=st.team_list.map((t,i)=>[t.name,tv[i]]).sort((a,b)=>(b[1]??-1)-(a[1]??-1));
  $('teams').innerHTML=tv.every(x=>x===null)?'<p class="note">Needs the GoatCounter setting above.</p>':'<table><tr><th>Team</th><th class=n>Team-page visits (new address)</th></tr>'+rows.map(r=>`<tr><td>${esc(r[0])}</td><td class=n>${fmt(r[1])}</td></tr>`).join('')+'</table>';}
 $('upd').textContent='Updated '+new Date().toLocaleTimeString([], {hour:'numeric',minute:'2-digit'});
}
// pull down to refresh (phones; the home-screen app has no built-in one)
{const P=$('ptr'),T=$('ptrt'),MAX=90,GO=60;let y0=null,h=0,busy=false;
const set=v=>{h=v;P.style.height=v+'px';P.querySelector('i').style.transform='rotate('+(v*4)+'deg)';T.textContent=v>=GO?'Release to refresh':'Pull to refresh'};
addEventListener('touchstart',e=>{if(!busy&&scrollY<=0&&e.touches.length===1){y0=e.touches[0].clientY;h=0}else y0=null},{passive:true});
addEventListener('touchmove',e=>{if(y0===null)return;const dy=e.touches[0].clientY-y0;if(dy<=0||scrollY>0){if(h)set(0);return}set(Math.min(MAX,dy*0.5))},{passive:true});
addEventListener('touchend',async()=>{if(y0===null)return;y0=null;
 if(h>=GO){busy=true;P.classList.add('spin');P.style.height='52px';T.textContent='Refreshing…';try{location.reload();return}catch(e){}P.classList.remove('spin');busy=false}
 P.style.transition='height .2s';set(0);setTimeout(()=>{P.style.transition=''},250)});}
$('rf').addEventListener('click',()=>location.reload());load();setInterval(load,5*60e3);
</script></body></html>""" % {"bg": th["bg"], "card": th["card"], "line": th["line"], "ink": th["ink"], "mut": th["mut"], "accent": th["accent"], "live": th["live"],
                              "repo": json.dumps(repo), "gc": json.dumps(gc)})
    html_out = html_out.replace("<body>", "<body>\n" + ADMIN_LOCK, 1).replace('<p class="note" id="visnote"></p></section>', '<p class="note" id="visnote"></p></section>\n' + ADMIN_SECTIONS, 1).replace("</body>", ADMIN_JS + ADMIN_DRILL + "</body>", 1)
    return html_out


def due(cfg):
    """For the 10-minute schedule: run every time on match days, every other time (about 20 minutes) otherwise."""
    teams, _ = model(cfg)
    match_day = any(status(cfg, t) == "live" for tm in teams for t in tm["tournaments"])
    now = datetime.datetime.now(datetime.timezone.utc)
    run = match_day or (now.minute // 10) % 2 == 0
    print(f"match day: {match_day}; run now: {run}")
    sys.exit(0 if run else 1)


if __name__ == "__main__":
    a = sys.argv[1:]
    cmd = a[0]
    if cmd == "scan":
        scan(load_cfg(a[1] if len(a) > 1 else None))
    elif cmd == "due":
        due(load_cfg(a[1] if len(a) > 1 else None))
    elif cmd == "build":
        pos = [x for x in a[1:] if not x.startswith("--")]
        build(load_cfg(pos[0] if len(pos) > 1 else None), pos[-1], force_results="--all" in a)
