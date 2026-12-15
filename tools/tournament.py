#!/usr/bin/env python3
"""
Season tournament graphic builder (OTTO EVENT / eventslegacy.ottoevent.ai).

Usage:
  python3 tournament.py init  "<tournament link>"      # create season/<event>-<division>/config.json
  python3 tournament.py build <event>-<division>       # fetch live results, write the canvas files
  python3 tournament.py top3  "<event link>"           # print official 1-2-3 for every division
  python3 tournament.py phone <event>-<division>       # write the phone web page (season/<key>/phone/index.html)

Each build prints "RESULTS: CHANGED|UNCHANGED" so a scheduled refresh can skip republishing.
Per-tournament folder:  season/<key>/config.json   (artifact slug, logo blob ids, overrides)
                        season/<key>/canvas/project/{canvas.json, Main.dc.html}
Logo library:           season/logos/*.png  + season/logos.json  (team-name prefix -> png)
"""
import copy, datetime, html, json, os, re, sys, urllib.parse, urllib.request

HOST = "https://eventslegacy.ottoevent.ai/api/esw"
SEASON = os.path.dirname(os.path.abspath(__file__))
FOCUS_CLUB = "Top Select"          # highlighted in every graphic
MIN_H = 1400


def get(path):
    with urllib.request.urlopen(HOST + path, timeout=30) as r:
        return json.loads(r.read().decode())


def esc(s):
    return html.escape(str(s or ""), quote=True)


def clean(name):
    return re.sub(r"\s+", " ", name or "").strip()


def parse_link(link):
    ev = re.search(r"events/([0-9a-z]+)", link)
    dv = re.search(r"divisions/(\d+)", link)
    return (ev.group(1) if ev else None), (dv.group(1) if dv else None)


def court(c):
    m = re.search(r"Ct\s*(\d+)", c or "")
    return f"Ct {m.group(1)}" if m else (c or "")


def t12(ms):
    d = datetime.datetime.fromtimestamp(int(ms) / 1000, datetime.timezone.utc)  # API stores local wall time
    return d.strftime("%-I:%M %p").replace("AM", "am").replace("PM", "pm"), d


def ratio(score, flip=False):
    """Points ratio for a set-score string like '25-11, 25-18' (first number = winner's points). flip = loser's view."""
    a = b = 0
    for x in (score or "").split(","):
        p = x.strip().split("-")
        if len(p) == 2 and p[0].strip().isdigit() and p[1].strip().isdigit():
            a += int(p[0]); b += int(p[1])
    if not b or not a:
        return ""
    return f"{(b / a if flip else a / b):.3f}"


def score_of(r, win):
    if not r or not win:
        return ""
    mm = re.search(r"\((.*)\)", r[f"team{win}"]["scores"])
    return mm.group(1).replace(",", ", ") if mm else r[f"team{win}"]["scores"]


# ------------------------------------------------------------------ data
def fetch(cfg):
    ev, dv = cfg["event"], cfg["division"]
    tz = datetime.timezone(datetime.timedelta(hours=-5))
    now = datetime.datetime.now(tz).replace(tzinfo=datetime.timezone.utc)
    info = get(f"/{ev}")
    divs = {str(d["division_id"]): d for d in get(f"/{ev}/divisions")}
    div = divs.get(str(dv), {})
    pools = get(f"/{ev}/divisions/{dv}/pools")
    rounds = {}
    for p in pools:
        rname = p["r_name"]; name = re.sub(r"\s+", " ", p["pb_name"]).strip()
        item = {"name": name, "pool": bool(p["is_pool"]), "court": court(p.get("court_start")), "teams": [], "matches": []}
        if p["is_pool"]:
            det = get(f"/{ev}/pools/{p['uuid']}")
            stats = {}
            if det.get("standings"):
                stats = json.loads(det["standings"][0].get("pb_stats") or "{}")
            for v in stats.values():
                item["teams"].append({"name": clean(v["name"]), "mw": int(v["matches_won"]), "ml": int(v["matches_lost"]),
                                      "sw": int(v["sets_won"]), "sl": int(v["sets_lost"]), "pr": float(v["points_ratio"] or 0)})
            if not item["teams"]:
                for t in p.get("teams") or []:
                    item["teams"].append({"name": clean(t["opponent_team_name"]), "mw": int(t["matches_won"]), "ml": int(t["matches_lost"]),
                                          "sw": int(t["sets_won"]), "sl": int(t["sets_lost"]), "pr": float(t["points_ratio"] or 0)})
            item["teams"].sort(key=lambda t: (-t["mw"], t["ml"], -(t["sw"] - t["sl"]), -t["pr"]))
            raw = (det.get("results") or []) + (det.get("upcoming_matches") or [])
            ref_key = "ref_team_name"
        else:
            raw = get(f"/{ev}/brackets/{p['uuid']}/matches")["matches"]
            ref_key = "ref_name"
        for m in raw:
            r = m.get("results") or None
            win = int(r["winner"]) if r and r.get("winner") in ("1", "2") else None
            tm, dt = t12(m["date_start"])
            item["matches"].append({
                "code": m.get("display_name", ""), "t1": clean(m.get("team1_name")), "t2": clean(m.get("team2_name")),
                "ref": clean(m.get(ref_key)), "time": tm, "day": dt.strftime("%a"), "dt": int(m["date_start"]), "court": court(m.get("court_name")), "court_full": clean(m.get("court_name")),
                "win": win, "score": score_of(r, win), "live": win is None and dt <= now < dt + datetime.timedelta(minutes=60)})
        item["matches"].sort(key=lambda x: (x["dt"], x["code"]))
        item["complete"] = bool(item["matches"]) and all(x["win"] for x in item["matches"])
        rounds.setdefault(rname, []).append(item)
    # user-reported results (used only until the site posts one)
    for code, winner in (cfg.get("overrides") or {}).items():
        for items in rounds.values():
            for it in items:
                for m in it["matches"]:
                    if m["code"] == code and not m["win"] and winner in (m["t1"], m["t2"]):
                        m["win"] = 1 if winner == m["t1"] else 2; m["live"] = False; m["reported"] = True
    try:
        st = get(f"/{ev}/divisions/{dv}/standings")["teams"]
        final = sorted([t for g in st.values() for t in g], key=lambda t: t.get("rank") or 999)
        final = [{"rank": t.get("rank"), "name": clean(t["team_name"]), "rec": f'{t["matches_won"]}-{t["matches_lost"]}'} for t in final]
    except Exception:
        final = []
    done = all(m["win"] for items in rounds.values() for it in items for m in it["matches"]) and bool(rounds)
    return {"event": info, "division": div, "rounds": dict(sorted(rounds.items())), "final": final, "done": done}


# ------------------------------------------------------------------ render (dark navy design)
INK = "#F3F0E8"; MUTED = "#AEBCCE"; CARD = "#16263D"; LINE = "#253B5C"; GROUND = "#0E1A2B"
TIER = {"gold": "#F2C14E", "silver": "#C9D3DF", "bronze": "#E0A06B", "flight": "#8FB8E8", "live": "#FF8A3D"}
LOGOS = {}


def tier_of(name):
    n = name.lower()
    for k in ("gold", "silver", "bronze", "flight"):
        if k in n:
            return k
    return None


def logo(name, size):
    for k, v in LOGOS.items():
        if re.search(k, name or "", re.I):
            return (f'<img src="/_blob/{v}" alt="" style="width: {size}px; height: {size}px; border-radius: {max(4, size // 6)}px; '
                    f'background: #fff; object-fit: contain; flex: none; display: block">')
    initials = "".join(w[0] for w in re.findall(r"[A-Za-z]+", name or "")[:2]).upper() or "?"
    return (f'<span aria-hidden="true" style="width: {size}px; height: {size}px; border-radius: {max(4, size // 6)}px; background: {LINE}; color: {MUTED}; '
            f'font-size: {max(9, size // 3)}px; font-weight: 700; flex: none; display: flex; align-items: center; justify-content: center">{esc(initials)}</span>')


def tag(label, color):
    return (f'<span style="display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700; '
            f'letter-spacing: 0.06em; text-transform: uppercase; color: {GROUND}; background: {color}">{esc(label)}</span>')


def focus(name):
    return FOCUS_CLUB.lower() in (name or "").lower()


def standings_table(teams, compact=False, tiers=None):
    rows = []
    fs, ls, tw, cp = (12, 24, 58, 4) if compact else (14, 30, 58, 6)
    ow = (100 - tw) // 3
    for i, t in enumerate(teams):
        numc = TIER.get(tiers[i]) if tiers and i < len(tiers) and tiers[i] else MUTED
        weight = "700" if (i == 0 and t["mw"] + t["ml"] > 0) or focus(t["name"]) else "500"
        color = TIER["gold"] if focus(t["name"]) else INK
        ratio = f'{t["pr"]:.3f}' if t["sw"] + t["sl"] else "–"
        rows.append(
            f'<tr><th scope="row" style="text-align: left; padding: 8px {cp + 2}px; font-weight: {weight}; font-size: {fs}px; line-height: 1.3; color: {color}">'
            f'<div style="display: flex; align-items: center; gap: 7px"><span style="color: {numc}; width: 12px; flex: none; font-size: 12px; font-weight: 700">{i + 1}</span>'
            f'{logo(t["name"], ls)}<span>{esc(t["name"])}</span></div></th>'
            f'<td style="text-align: center; padding: 8px {cp}px; font-size: {fs}px; font-weight: 700; color: {INK}">{t["mw"]}–{t["ml"]}</td>'
            f'<td style="text-align: center; padding: 8px {cp}px; font-size: {fs - 1}px; color: {MUTED}">{t["sw"]}–{t["sl"]}</td>'
            f'<td style="text-align: center; padding: 8px {cp}px; font-size: {fs - 1}px; color: {MUTED}; font-variant-numeric: tabular-nums">{ratio}</td></tr>')
    hs = f"font-size: 10px; color: {MUTED}; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase"
    return (f'<table class="t" style="width: 100%"><thead><tr>'
            f'<th scope="col" style="width: {tw}%; text-align: left; padding: 7px {cp + 2}px; {hs}">Team</th>'
            f'<th scope="col" style="width: {ow}%; text-align: center; padding: 7px {cp}px; {hs}">W–L</th>'
            f'<th scope="col" style="width: {ow}%; text-align: center; padding: 7px {cp}px; {hs}">Sets</th>'
            f'<th scope="col" style="width: {100 - tw - 2 * ow}%; text-align: center; padding: 7px {cp}px; {hs}">Ratio</th>'
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table>')


def nm(name, bold=False):
    inner = esc(name or "TBD")
    if bold:
        inner = f"<strong>{inner}</strong>"
    if focus(name):
        inner = f'<span style="color: {TIER["gold"]}">{inner}</span>'
    return f'<span style="display: inline-flex; align-items: center; gap: 6px; vertical-align: middle">{logo(name, 20)}<span>{inner}</span></span>'


def match_list(matches, show_court=False):
    out = []
    for m in matches:
        where = f' · {m["court"]}' if show_court and m["court"] else ""
        if m["win"]:
            w, l = (m["t1"], m["t2"]) if m["win"] == 1 else (m["t2"], m["t1"])
            status = f'<div style="font-size: 12px; font-weight: 700; color: {TIER["gold"]}; letter-spacing: 0.06em">FINAL</div>'
            sc = m["score"] or ("Reported · score not yet posted" if m.get("reported") else "")
            body = (f'<div style="font-size: 14px; color: {INK}; line-height: 1.6">{nm(w, True)} <span style="color: {MUTED}">def.</span> {nm(l)}</div>'
                    f'<div style="font-size: 12px; color: {MUTED}; margin-top: 3px">{esc(sc)}{esc(where)}</div>')
        else:
            status = tag("Live", TIER["live"]) if m["live"] else ""
            ref = f'Ref: {m["ref"]}' if m["ref"] else ""
            body = (f'<div style="font-size: 14px; color: {INK}; line-height: 1.6">{nm(m["t1"])} <span style="color: {MUTED}">vs</span> {nm(m["t2"])}</div>'
                    f'<div style="font-size: 12px; color: {MUTED}; margin-top: 3px">{esc(ref)}{esc(where)}</div>')
        out.append(
            f'<div style="display: flex; gap: 14px; padding: 11px 0; border-top: 1px solid {LINE}">'
            f'<div style="width: 70px; flex: none; display: flex; flex-direction: column; gap: 5px"><div style="font-size: 13px; font-weight: 700; color: {INK}">{esc(m["time"])}</div>{status}</div>'
            f'<div style="flex: 1; min-width: 0">{body}</div></div>')
    return "".join(out)


def card(title, sub, inner, accent):
    return (f'<div style="background: {CARD}; border: 1px solid {LINE}; border-radius: 16px; padding: 18px 18px 8px; display: flex; flex-direction: column; gap: 10px; min-width: 0">'
            f'<div style="display: flex; align-items: baseline; justify-content: space-between; gap: 8px">'
            f'<h3 style="margin: 0; font-family: \'Space Grotesk\', sans-serif; font-size: 22px; font-weight: 700; color: {accent}">{esc(title)}</h3>'
            f'<span style="font-size: 12px; color: {MUTED}">{esc(sub)}</span></div>{inner}</div>')


def section(kicker, title, inner, note=""):
    n = f'<p style="margin: 6px 0 0; font-size: 14px; color: {MUTED}">{esc(note)}</p>' if note else ""
    return (f'<section style="display: flex; flex-direction: column; gap: 18px">'
            f'<div><div style="font-size: 12px; font-weight: 700; letter-spacing: 0.14em; text-transform: uppercase; color: {TIER["live"]}">{esc(kicker)}</div>'
            f'<h2 style="margin: 4px 0 0; font-family: \'Space Grotesk\', sans-serif; font-size: 34px; font-weight: 700; color: {INK}">{esc(title)}</h2>{n}</div>'
            f'{inner}</section>')


def grid(cards, cols):
    return f'<div style="display: grid; grid-template-columns: repeat({cols}, minmax(0, 1fr)); gap: 16px">{"".join(cards)}</div>'


def final_block(m, label):
    def slot(team, won):
        name = esc(team) if team else f'<span style="color: {MUTED}; font-weight: 500">TBD</span>'
        border = TIER["gold"] if won else LINE
        lg = logo(team, 52) if team else f'<span aria-hidden="true" style="width: 52px; height: 52px; border-radius: 9px; border: 2px dashed {LINE}; box-sizing: border-box; flex: none"></span>'
        col = TIER["gold"] if focus(team) else INK
        return (f'<div style="background: {CARD}; border: 2px solid {border}; border-radius: 12px; padding: 12px 16px; display: flex; align-items: center; gap: 14px">{lg}'
                f'<div style="font-family: \'Space Grotesk\', sans-serif; font-size: 22px; font-weight: 700; color: {col}">{name}</div></div>')
    champ = (m["t1"] if m["win"] == 1 else m["t2"]) if m["win"] else ""
    meta = f'{m["time"]} · {m["court"]}' + (f' · {m["score"]}' if m["score"] else (" · Final · official score not yet posted" if m.get("reported") else ""))
    live = tag("Live", TIER["live"]) if m["live"] else ""
    return (
        f'<div style="display: flex; align-items: stretch">'
        f'<div style="width: 380px; flex: none; display: flex; flex-direction: column; gap: 28px">{slot(m["t1"], m["win"] == 1)}{slot(m["t2"], m["win"] == 2)}</div>'
        f'<div aria-hidden="true" style="width: 56px; flex: none; display: flex; flex-direction: column; justify-content: center">'
        f'<div style="height: 50%; border-top: 2px solid {LINE}; border-bottom: 2px solid {LINE}; border-right: 2px solid {LINE}; border-radius: 0 10px 10px 0; box-sizing: border-box"></div></div>'
        f'<div aria-hidden="true" style="width: 40px; flex: none; display: flex; align-items: center"><div style="width: 100%; height: 2px; background: {LINE}"></div></div>'
        f'<div style="flex: 1; min-width: 0; display: flex; align-items: center">'
        f'<div style="width: 100%; border: 2px solid {TIER["gold"]}; border-radius: 16px; padding: 22px 24px; display: flex; flex-direction: column; gap: 8px; background: {CARD}">'
        f'<div style="display: flex; align-items: center; gap: 10px"><svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="{TIER["gold"]}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0V4zM17 5h3v2a3 3 0 0 1-3 3M7 5H4v2a3 3 0 0 0 3 3"/></svg>'
        f'<span style="font-size: 12px; font-weight: 700; letter-spacing: 0.14em; text-transform: uppercase; color: {TIER["gold"]}">{esc(label)} Champion</span>{live}</div>'
        f'<div style="display: flex; align-items: center; gap: 16px">{logo(champ, 72) if champ else ""}<div style="font-family: \'Space Grotesk\', sans-serif; font-size: 30px; font-weight: 700; color: {INK}">{esc(champ) if champ else "TBD"}</div></div>'
        f'<div style="font-size: 14px; color: {MUTED}">{esc(meta)}</div></div></div></div>')


TIER_ORDER = {"gold": 0, None: 1, "silver": 2, "bronze": 3, "flight": 4}


def round_title(items, first):
    bases = []
    for i in items:
        base = re.sub(r"\s+([A-Z]|\d+)$", "", i["name"]).strip()
        base = re.sub(r"\s+Pool$", "", base) or i["name"]
        base = {"Pool": "Pool play", "Crossover": "Crossovers"}.get(base, base)
        if base not in bases:
            bases.append(base)
    return bases[0] if len(bases) == 1 else (" & ".join(bases) if len(bases) == 2 else ", ".join(bases[:-1]) + " & " + bases[-1])


def render(data, H):
    ev, div = data["event"], data["division"]
    dname = div.get("name") or div.get("short_name") or "Division"
    rounds = data["rounds"]; names = list(rounds)
    secs = []
    for ri, rname in enumerate(names):
        items = sorted(rounds[rname], key=lambda i: (TIER_ORDER.get(tier_of(i["name"]), 1), i["name"]))
        first = ri == 0
        last = ri == len(names) - 1
        parts = []
        # 1) championship final (single-match Gold bracket, or lone bracket in the last round)
        finals = [b for b in items if not b["pool"] and len(b["matches"]) == 1 and "rossover" not in b["name"]
                  and (tier_of(b["name"]) == "gold" or (last and tier_of(b["name"]) is None))]
        for b in finals:
            parts.append(final_block(b["matches"][0], f'{div.get("short_name", "")} {b["name"]}'.strip()))
        rest = [i for i in items if i not in finals]
        pools = [i for i in rest if i["pool"]]
        cols = 3 if (first and len(pools) >= 3) else 2
        cards = []
        for p in pools:
            inner = standings_table(p["teams"], compact=(cols == 3))
            if not first or len(pools) == 1:
                inner += f'<div style="margin-top: 6px">{match_list(p["matches"])}</div>'
            cards.append(card(p["name"], "Complete" if p["complete"] else p["court"], inner, TIER.get(tier_of(p["name"]) or "", INK)))
        if cards:
            parts.append(grid(cards, 1 if len(cards) == 1 else cols))
        brs = [i for i in rest if not i["pool"]]
        xo = [b for b in brs if "rossover" in b["name"]]
        other = [b for b in brs if b not in xo]
        bcards = []
        if xo:
            ms = [dict(m, ref="") for b in xo for m in b["matches"]]
            bcards.append(card("Crossovers", "Complete" if all(b["complete"] for b in xo) else "", match_list(sorted(ms, key=lambda m: m["dt"]), show_court=True), INK))
        for b in other:
            bcards.append(card(b["name"], "Complete" if b["complete"] else "Bracket", match_list(b["matches"], show_court=True), TIER.get(tier_of(b["name"]) or "", INK)))
        if bcards:
            parts.append(grid(bcards, 1 if len(bcards) == 1 else 2))
        done = all(i["complete"] for i in items)
        secs.append(section(f'{rname}{" · Complete" if done else ""}', round_title(items, first), "".join(parts)))
    if data["done"] and data["final"]:
        top = data["final"][:4]
        medal = {1: TIER["gold"], 2: TIER["silver"], 3: TIER["bronze"]}
        rows = "".join(
            f'<div style="display: flex; align-items: center; gap: 14px; padding: 12px 0; border-top: 1px solid {LINE}">'
            f'<span style="width: 34px; height: 34px; border-radius: 50%; background: {medal.get(t["rank"], LINE)}; color: {GROUND}; font-weight: 700; display: flex; align-items: center; justify-content: center; flex: none">{t["rank"]}</span>'
            f'{logo(t["name"], 36)}<span style="font-size: 17px; font-weight: 700; color: {TIER["gold"] if focus(t["name"]) else INK}">{esc(t["name"])}</span>'
            f'<span style="margin-left: auto; font-size: 14px; color: {MUTED}">{esc(t["rec"])}</span></div>'
            for t in top if (t["rank"] or 9) <= 3)
        secs.append(section("Final", "Podium", card("Final standings", "Official", rows, TIER["gold"])))
    updated = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-5))).strftime("%a %b %-d · %-I:%M %p").replace("AM", "am").replace("PM", "pm")
    loc = ", ".join(x for x in (ev.get("city"), ev.get("state")) if x)
    title = f'{ev.get("name", "")} {dname}'.strip()
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{esc(title)} pool play and bracket</title>
<script src="./support.js"></script>
</head>
<body>
<x-dc>
<helmet>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&amp;family=Space+Grotesk:wght@500;700&amp;display=swap">
<style>
body{{margin:0}}
a{{color:#F2C14E}}a:hover{{color:#FFD97A}}
.t{{border-collapse: separate; border-spacing: 0; overflow: clip}}
.t thead th{{border-bottom: 1px solid #253B5C}}
.t tbody th, .t tbody td{{border-bottom: 1px solid #253B5C}}
.t tbody tr:last-child th, .t tbody tr:last-child td{{border-bottom: 0}}
</style>
</helmet>
<div style="width: 1080px; min-height: {H}px; box-sizing: border-box; padding: 56px; background: {GROUND}; font-family: Inter, system-ui, sans-serif; color: {INK}; display: flex; flex-direction: column; gap: 44px">
<header style="display: flex; flex-direction: column; gap: 10px; padding-bottom: 28px; border-bottom: 1px solid {LINE}">
<div style="font-size: 13px; font-weight: 700; letter-spacing: 0.14em; text-transform: uppercase; color: {TIER["gold"]}">{esc(ev.get("long_name") or ev.get("name"))} · {esc(dname)}</div>
<h1 style="margin: 0; font-family: 'Space Grotesk', sans-serif; font-size: 60px; line-height: 1.02; font-weight: 700; color: {INK}">Pool play &amp; bracket</h1>
<p style="margin: 0; font-size: 16px; color: {MUTED}">{esc(loc)} · {esc(ev.get("date_start", ""))}–{esc(ev.get("date_end", ""))} · Updated {esc(updated)}</p>
</header>
{"".join(secs)}
<footer style="font-size: 12px; color: {MUTED}">Results from OTTO EVENT. Sets shown as won–lost. Ratio = points won ÷ points lost (pool tiebreaker). {esc(FOCUS_CLUB)} teams highlighted in gold.</footer>
</div>
</x-dc>
<script type="text/x-dc" data-dc-script data-props='{{"$preview":{{"width":1080,"height":{H}}}}}'>
class Component extends DCLogic {{
renderVals() {{
return {{}};
}}
}}
</script>
</body>
</html>
'''


def estimate_height(data):
    h = 112 + 210 + 60
    for rname, items in data["rounds"].items():
        h += 44 + 80
        pools = [i for i in items if i["pool"]]; br = [i for i in items if not i["pool"]]
        if pools:
            cols = 3 if (rname == list(data["rounds"])[0] and len(pools) >= 3) else 2
            rows = -(-len(pools) // cols) if len(pools) > 1 else 1
            per = max(90 + 50 * len(p["teams"]) + (0 if cols == 3 else 72 * len(p["matches"])) for p in pools)
            h += rows * (per + 16)
        for b in br:
            if len(b["matches"]) == 1:
                h += 200
        multi = [b for b in br if len(b["matches"]) > 1]
        if multi:
            rows = -(-len(multi) // 2) if len(multi) > 1 else 1
            h += rows * (90 + 78 * max(len(b["matches"]) for b in multi) + 16)
    if data["done"]:
        h += 380
    return max(MIN_H, int(h * 1.08 / 20) * 20)


def measure_height(page):
    """Lay the page out in headless Chromium (if installed) and return its real height + margin."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None
    src = page.replace('<script src="./support.js"></script>', "").replace("<helmet>", "").replace("</helmet>", "")
    src = re.sub(r'<script type="text/x-dc".*?</script>', "", src, flags=re.S)
    src = re.sub(r'<img src="/_blob/[^"]+"', '<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="', src)
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1080, "height": 800})
            pg.set_content(src); pg.wait_for_timeout(400)
            h = pg.evaluate("document.querySelector('x-dc > div').scrollHeight"); b.close()
        return int((h * 1.03 + 40 + 19) // 20 * 20)
    except Exception:
        return None


def build(key):
    global LOGOS
    folder = os.path.join(SEASON, key)
    cfg = json.load(open(os.path.join(folder, "config.json")))
    LOGOS = cfg.get("logo_blobs", {})
    data = fetch(cfg)
    snap = copy.deepcopy({"rounds": data["rounds"], "final": data["final"] if data["done"] else []})
    for items in snap["rounds"].values():
        for it in items:
            for m in it["matches"]:
                m.pop("live", None)
    sp = os.path.join(folder, "snapshot.json")
    old = json.load(open(sp)) if os.path.exists(sp) else None
    print("RESULTS:", "UNCHANGED" if old == snap else "CHANGED")
    json.dump(snap, open(sp, "w"))
    out = os.path.join(folder, "canvas", "project"); os.makedirs(out, exist_ok=True)
    H = measure_height(render(data, 400)) or estimate_height(data)
    H = max(H, cfg.get("min_height", 0))
    open(os.path.join(out, "Main.dc.html"), "w").write(render(data, H))
    cp = os.path.join(out, "canvas.json")
    c = json.load(open(cp)) if os.path.exists(cp) else {
        "v": 3, "createdOnFiles": {"v": 1, "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
        "title": cfg.get("title", key), "launch": {"view": "canvas"}, "pages": [], "boards": {}, "order": ["Main.dc.html"], "notes": {}, "designSystems": []}
    c["boards"]["Main.dc.html"] = {**c["boards"].get("Main.dc.html", {"x": 0, "y": 0}), "w": 1080, "h": H, "title": cfg.get("title", key)}
    json.dump(c, open(cp, "w"), indent=1)
    print("DONE:", "YES" if data["done"] else "NO", "| height", H, "| files in", out)
    for rname, items in data["rounds"].items():
        for it in items:
            print(f"  {rname} | {it['name']}{' (complete)' if it['complete'] else ''}")
            for m in it["matches"]:
                if m["win"] or m["live"] or True:
                    st = f"W{m['win']} {m['score']}" if m["win"] else ("LIVE" if m["live"] else "")
                    print(f"     {m['time']:>8} {m['t1']} v {m['t2']} {st}")
    if data["done"]:
        print("  FINAL:", [(t["rank"], t["name"]) for t in data["final"][:4]])


def init(link):
    ev, dv = parse_link(link)
    if not ev:
        sys.exit("No event id found in link")
    info = get(f"/{ev}")
    divs = get(f"/{ev}/divisions")
    if not dv:
        print("EVENT:", info.get("long_name") or info.get("name"))
        print("NO DIVISION IN LINK. Divisions:")
        for d in divs:
            print("  ", d["division_id"], d.get("name"), d.get("teams_count"))
        return
    div = next((d for d in divs if str(d["division_id"]) == str(dv)), {})
    key = f"{ev}-{dv}"
    folder = os.path.join(SEASON, key); os.makedirs(folder, exist_ok=True)
    cp = os.path.join(folder, "config.json")
    cfg = json.load(open(cp)) if os.path.exists(cp) else {}
    cfg.update({"event": ev, "division": dv, "link": link,
                "title": f'{info.get("name", "")} {div.get("name", "")} pool play and bracket'.strip(),
                "event_name": info.get("long_name") or info.get("name"), "division_name": div.get("name"),
                "dates": f'{info.get("date_start")}–{info.get("date_end")}', "city": info.get("city")})
    cfg.setdefault("slug", None); cfg.setdefault("logo_blobs", {}); cfg.setdefault("overrides", {})
    json.dump(cfg, open(cp, "w"), indent=1)
    # which logo-library entries match teams in this division
    lib = json.load(open(os.path.join(SEASON, "logos.json")))
    teams = [clean(t["team_name"]) for t in get(f"/{ev}/divisions/{dv}/teams")] if True else []
    used = sorted({k for k in lib if any(re.search(k, t, re.I) for t in teams)})
    missing = [t for t in teams if not any(re.search(k, t, re.I) for k in lib)]
    print("KEY:", key)
    print("EVENT:", cfg["event_name"], "|", cfg["division_name"], "|", cfg["dates"], cfg["city"])
    print("TEAMS:", len(teams))
    print("LOGOS TO UPLOAD:", json.dumps({k: lib[k] for k in used}))
    print("TEAMS WITHOUT LOGO:", missing)


def top3(link):
    ev, _ = parse_link(link)
    for d in get(f"/{ev}/divisions"):
        st = get(f"/{ev}/divisions/{d['division_id']}/standings")["teams"]
        allt = sorted([t for g in st.values() for t in g], key=lambda t: t.get("rank") or 999)
        print(d["name"], "|", [(t.get("rank"), clean(t["team_name"])) for t in allt if (t.get("rank") or 9) <= 3])


# ------------------------------------------------------------------ phone web page (hand-built HTML artifact)
def logo_data_uris():
    """team-name pattern -> small PNG data URI, from the local logo library (season/logos/*.png)."""
    import base64, io
    out = {}
    try:
        from PIL import Image
    except Exception:
        Image = None
    lib = json.load(open(os.path.join(SEASON, "logos.json")))
    for pat, fn in lib.items():
        p = os.path.join(SEASON, "logos", fn)
        if not os.path.exists(p):
            continue
        if Image:
            im = Image.open(p).convert("RGB"); im.thumbnail((96, 96))
            buf = io.BytesIO(); im.save(buf, "PNG"); raw = buf.getvalue()
        else:
            raw = open(p, "rb").read()
        out[pat] = "data:image/png;base64," + base64.b64encode(raw).decode()
    return out


def render_phone(data, team, uris):
    ev, div = data["event"], data["division"]
    dname = div.get("name") or "Division"
    keys = list(uris)
    def lg(name, cls="lg"):
        for i, k in enumerate(keys):
            if re.search(k, name or "", re.I):
                return f'<span class="{cls} L{i}" aria-hidden="true"></span>'
        ini = "".join(w[0] for w in re.findall(r"[A-Za-z]+", name or "")[:2]).upper() or "?"
        return f'<span class="{cls} ini" aria-hidden="true">{esc(ini)}</span>'
    me = lambda n: bool(team) and (n or "").lower() == team.lower()
    tn = lambda n: f'<b class="us">{esc(n)}</b>' if me(n) else (f'<span class="ts">{esc(n)}</span>' if focus(n) else esc(n or "TBD"))
    # ---- our matches across all rounds
    mine, nxt = [], None
    for rname, items in data["rounds"].items():
        for it in items:
            for m in it["matches"]:
                if me(m["t1"]) or me(m["t2"]):
                    mine.append((rname, it["name"], m))
                elif me(m["ref"]) and not m["win"]:
                    mine.append((rname, it["name"], dict(m, refduty=True)))
    mine.sort(key=lambda x: x[2]["dt"])
    w = sum(1 for _, _, m in mine if m["win"] and not m.get("refduty") and me(m["t1"] if m["win"] == 1 else m["t2"]))
    l = sum(1 for _, _, m in mine if m["win"] and not m.get("refduty") and not me(m["t1"] if m["win"] == 1 else m["t2"]))
    for _, _, m in mine:
        if not m["win"]:
            nxt = m; break
    final = data["final"]
    rank = next((t["rank"] for t in final if me(t["name"])), None) if data["done"] else None
    if data["done"] and rank:
        status = {1: "Champions", 2: "2nd place", 3: "3rd place"}.get(rank, f"Finished #{rank}")
    elif nxt:
        what = "Ref" if nxt.get("refduty") else "Next"
        opp = nxt["t2"] if me(nxt["t1"]) else nxt["t1"]
        status = f'{what}: {nxt["time"]} · {nxt["court"]}' + ("" if nxt.get("refduty") else f" vs {opp}")
    else:
        status = "Day complete"
    rows = []
    for rname, pname, m in mine:
        if m.get("refduty"):
            rows.append(f'<li class="m ref"><div class="t">{esc(m["time"])}<small>{esc(m.get("day", ""))} · {esc(m["court"])}</small></div><div class="b"><div>Ref duty</div><small>{esc(m["t1"])} vs {esc(m["t2"])}</small></div></li>')
            continue
        opp = m["t2"] if me(m["t1"]) else m["t1"]
        if m["win"]:
            won = me(m["t1"] if m["win"] == 1 else m["t2"])
            res = f'<span class="pill {"w" if won else "l"}">{"W" if won else "L"}</span>'
            sc = m["score"] if won or not m["score"] else ", ".join("-".join(reversed(x.split("-"))) for x in m["score"].split(", "))
            rr = ratio(m["score"], flip=not won)
            sub = esc((sc + (f" · ratio {rr}" if rr else "")) if sc else ("score not posted yet" if m.get("reported") else ""))
        else:
            res = '<span class="pill live">Live</span>' if m["live"] else '<span class="pill up">Up</span>'
            sub = f'Ref: {esc(m["ref"])}' if m["ref"] else ""
        rows.append(f'<li class="m"><div class="t">{esc(m["time"])}<small>{esc(m.get("day", ""))} · {esc(m["court"])}</small></div>{lg(opp)}<div class="b"><div>vs {esc(opp)}</div><small>{esc(pname)} · {sub}</small></div>{res}</li>')
    hero = ""
    nextcard = ""
    if nxt and not data["done"]:
        locs = ev.get("locations") or []
        if isinstance(locs, str):
            try:
                locs = json.loads(locs.replace("'", '"'))
            except Exception:
                locs = []
        cf = nxt.get("court_full") or nxt["court"]
        loc = None
        for L in locs:
            words = [x for x in re.findall(r"[A-Za-z]+", L.get("location_name", "")) if len(x) > 3 and x.lower() not in ("beach", "daytona", "center", "high", "school")]
            if any(wd.lower() in cf.lower() for wd in words) or (L.get("location_name", "").split()[-2:] and " ".join(L.get("location_name", "").split()[-2:]).lower() in cf.lower()):
                loc = L; break
        if not loc and locs:
            loc = locs[0]
        bldg = re.sub(r"\s*Ct\s*\d+.*$", "", cf).strip()
        addr = ", ".join(x for x in ((loc or {}).get("address"), (loc or {}).get("city"), (loc or {}).get("state")) if x)
        q = urllib.parse.quote(", ".join(x for x in ((loc or {}).get("location_name"), addr) if x))
        mp = f'<a class="mapbtn" href="https://www.google.com/maps/search/?api=1&query={q}">Directions</a>' if addr else ""
        played = any(m["win"] for _, _, m in mine if not m.get("refduty"))
        if nxt.get("refduty"):
            label, who = "Next up: ref duty", f'{esc(nxt["t1"])} vs {esc(nxt["t2"])}'
        else:
            opp = nxt["t2"] if me(nxt["t1"]) else nxt["t1"]
            label = "Next match" if played else "First match"
            who = f'<span class="tc">{lg(opp)}<span>vs <b>{esc(opp)}</b></span></span>'
        refl = f'<p class="nref">Ref: {esc(nxt["ref"])}</p>' if nxt.get("ref") and not nxt.get("refduty") else ""
        live_tag = '<span class="pill live">Live now</span>' if nxt["live"] else ""
        nextcard = (f'<section class="next"><p class="nl">{label} {live_tag}</p>'
                    f'<div class="ng"><div><p class="nk">Time</p><p class="nv">{esc(nxt["time"].split(" ")[0])}</p><p class="ns">{esc(" · ".join(x for x in (nxt["time"].split(" ")[-1].upper(), nxt.get("day", "")) if x))}</p></div>'
                    f'<div><p class="nk">Court</p><p class="nv">{esc(nxt["court"].replace("Ct ", ""))}</p><p class="ns">{esc(bldg)}</p></div></div>'
                    f'<div class="nw">{who}</div>{refl}'
                    f'<p class="nadr">{esc((loc or {}).get("location_name", ""))}{("<br>" + esc(addr)) if addr else ""}</p>{mp}</section>')
    if team:
        hero = (nextcard + f'<section class="hero">{lg(team, "big")}<div><p class="k">Our team</p><h2>{esc(team)}</h2>'
                + (f'<p class="st">{esc(status)}</p>' if not nextcard else "") + f'<p class="rec">{w}–{l}{"" if data["done"] else " so far"}</p></div></section>'
                f'<section><h3>Our matches</h3><ul class="ml">{"".join(rows) or "<li class=m>No matches yet</li>"}</ul></section>')
    # ---- championship final + podium
    blink = ('<a class="bview" href="bracket/"><span class="bi" aria-hidden="true">&#8596;</span><span><b>Full pool &amp; bracket</b>'
           '<small>Every pool and bracket, round by round.</small></span><span aria-hidden="true">&#8250;</span></a>')
    top = ""
    for items in data["rounds"].values():
        for b in items:
            if not b["pool"] and len(b["matches"]) == 1 and tier_of(b["name"]) == "gold":
                m = b["matches"][0]
                cw = (m["t1"] if m["win"] == 1 else m["t2"]) if m["win"] else None
                def side(t, won):
                    return f'<div class="fs{" win" if won else ""}">{lg(t)}<span>{tn(t) if t else "TBD"}</span></div>'
                meta = f'{m["time"]} · {m["court"]}' + (f' · {m["score"]}' if m["score"] else "")
                top = (f'<section class="final"><h3>Gold final</h3>{side(m["t1"], m["win"] == 1)}<p class="vs">vs</p>{side(m["t2"], m["win"] == 2)}'
                       f'<p class="champ">{"Champion: " + esc(cw) if cw else ("Live now" if m["live"] else "Champion: TBD")}</p><small>{esc(meta)}</small></section>')
    if data["done"] and final:
        pod = "".join(f'<li{" class=me" if me(t["name"]) else ""}><span class="rk r{t["rank"] if (t["rank"] or 9) <= 3 else "x"}">{t["rank"] or "–"}</span>{lg(t["name"])}<span class="pn">{tn(t["name"])}</span><small>{esc(t["rec"])}</small></li>'
                      for t in final)
        top += f'<section><h3>Final standings</h3><p class="podn">{esc(dname)} · {len(final)} teams</p><ul class="pod">{pod}</ul></section>'
    # ---- every round: pools as tables, brackets as match lists (collapsed except the latest round)
    rsecs = []
    names = list(data["rounds"])
    for ri, rname in enumerate(reversed(names)):
        items = sorted(data["rounds"][rname], key=lambda i: (TIER_ORDER.get(tier_of(i["name"]), 1), i["name"]))
        body = []
        for it in items:
            if not it["pool"] and len(it["matches"]) == 1 and tier_of(it["name"]) == "gold":
                continue
            if it["pool"]:
                trs = "".join(f'<tr{" class=me" if me(t["name"]) else ""}><td>{i + 1}</td><td><span class="tc">{lg(t["name"], "sm")}{tn(t["name"])}</span></td>'
                              f'<td>{t["mw"]}–{t["ml"]}</td><td>{t["sw"]}–{t["sl"]}</td><td>{(f"{t[chr(112)+chr(114)]:.3f}") if t["sw"] + t["sl"] else "–"}</td></tr>'
                              for i, t in enumerate(it["teams"]))
                tbl = f'<table><thead><tr><th>#</th><th>Team</th><th>W–L</th><th>Sets</th><th>Ratio</th></tr></thead><tbody>{trs}</tbody></table>'
            else:
                tbl = ""
            ms = "".join(
                (f'<li><span class="t2">{esc(m["time"])}</span><span>{tn(m["t1"] if m["win"] == 1 else m["t2"])} <i>def.</i> {tn(m["t2"] if m["win"] == 1 else m["t1"])}<small>{esc(m["score"])}{(" · ratio " + ratio(m["score"])) if ratio(m["score"]) else ""}</small></span></li>'
                 if m["win"] else
                 f'<li><span class="t2">{esc(m["time"])}</span><span>{tn(m["t1"])} <i>vs</i> {tn(m["t2"])}<small>{"Live · " if m["live"] else ""}{esc(m["court"])}</small></span></li>')
                for m in it["matches"])
            acc = tier_of(it["name"]) or "none"
            body.append(f'<div class="card {acc}"><h4>{esc(it["name"])}<small>{"Complete" if it["complete"] else esc(it["court"])}</small></h4>{tbl}<ul class="rl">{ms}</ul></div>')
        title = round_title(items, ri == len(names) - 1)
        rsecs.append(f'<details{" open" if ri == 0 else ""}><summary>{esc(rname)} · {esc(title)}</summary>{"".join(body)}</details>')
    updated = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-5))).strftime("%a %b %-d, %-I:%M %p").replace("AM", "am").replace("PM", "pm")
    t = f'{ev.get("name", "")} {dname} live results'
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(t)}</title>
<meta name="claude:search" content="A phone-friendly live results page for one youth volleyball division at a club tournament. It leads with one team's matches, record and next court time, then the gold final, pool standings with point ratios and every match result. Dark navy with gold accents, like a scoreboard.">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&family=Space+Grotesk:wght@600;700&display=swap">
<style>
:root{{color-scheme:dark;--bg:#0E1A2B;--card:#16263D;--line:#253B5C;--ink:#F3F0E8;--mut:#AEBCCE;--gold:#F2C14E;--live:#FF8A3D;--win:#5FD38D;--loss:#F07A7A}}
*{{box-sizing:border-box;min-width:0}}body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Inter,system-ui,sans-serif;overflow-x:clip}}
h1,h2,h3,h4{{font-family:'Space Grotesk',sans-serif;margin:0;line-height:1.1}}small{{display:block;color:var(--mut);font-size:13px}}ul{{list-style:none;margin:0;padding:0}}
main{{max-width:640px;margin:0 auto;padding:0 16px 40px}}section,details{{margin-top:22px}}
@media (min-width:960px){{main{{max-width:1200px;padding:0 32px 48px}}.dcols{{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:36px;align-items:start}}.dB>section:first-child,.dB>details:first-child{{margin-top:22px}}}}h3{{font-size:20px;margin-bottom:10px}}
.lg,.sm,.big{{background:#fff;border-radius:7px;object-fit:contain;flex:none}}.lg{{width:34px;height:34px}}.sm{{width:22px;height:22px;border-radius:5px}}.big{{width:76px;height:76px;border-radius:14px}}
.lg,.sm,.big{{background-size:contain;background-repeat:no-repeat;background-position:center;background-color:#fff;display:inline-block}}{"".join(f".L{i}{{background-image:url({uris[k]})}}" for i, k in enumerate(keys))}
.ini{{background:var(--line);color:var(--mut);display:inline-flex;align-items:center;justify-content:center;font-size:12px;font-weight:700}}.us{{color:var(--gold)}}.ts{{color:var(--gold);font-weight:600}}
@media (prefers-reduced-motion:reduce){{*,*::before,*::after{{animation:none!important;transition:none!important}}}}
</style></head><body>
<style>header{{background:var(--card);border-bottom:3px solid var(--gold);padding:20px 16px 18px}}header div{{max-width:640px;margin:0 auto}}@media (min-width:960px){{header{{padding-left:32px;padding-right:32px}}header div{{max-width:1200px}}header h1{{font-size:40px}}}}header p{{margin:0;color:var(--gold);font-size:13px;font-weight:700}}header h1{{font-size:32px;margin:4px 0}}</style>
<header><div><p>{esc(ev.get("long_name") or ev.get("name"))}</p><h1>{esc(dname)}</h1><small>{esc(ev.get("city") or "")} · Updated {esc(updated)}</small></div></header>
<main>
<style>.hero{{display:flex;gap:16px;align-items:center;background:var(--card);border:1px solid var(--line);border-radius:18px;padding:16px}}.hero .k{{margin:0;color:var(--mut);font-size:13px}}.hero h2{{font-size:26px}}.st{{margin:6px 0 0;color:var(--gold);font-weight:700;font-size:18px}}.rec{{margin:2px 0 0;color:var(--mut)}}
.ml{{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:4px 14px}}.m{{display:flex;gap:12px;align-items:center;padding:12px 0;border-top:1px solid var(--line)}}.m:first-child{{border-top:0}}.m .t{{width:76px;flex:none;font-weight:700;font-size:14px;white-space:nowrap}}.m .b{{flex:1}}.m.ref{{opacity:.75}}
.next{{background:var(--gold);color:#0E1A2B;border-radius:20px;padding:18px}}.next p{{margin:0}}.nl{{font-weight:700;font-size:15px;display:flex;gap:8px;align-items:center}}
.ng{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-top:10px}}.ng>div{{background:#FFF6DA;border-radius:14px;padding:10px 12px}}.nk{{font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:#5A4A12}}
.nv{{font-family:'Space Grotesk',sans-serif;white-space:nowrap;font-size:38px;font-weight:700;line-height:1.05}}.ns{{font-size:13px;color:#3B3216}}.nw{{margin-top:12px;font-size:18px}}.nw .tc{{display:flex;gap:10px;align-items:center}}.nref{{font-size:14px;margin-top:4px!important}}
.nadr{{margin-top:10px!important;font-size:14px}}.mapbtn{{display:inline-flex;align-items:center;min-height:44px;margin-top:10px;padding:0 18px;border-radius:12px;background:#0E1A2B;color:#F2C14E!important;font-weight:700;text-decoration:none}}
.bview{{display:flex;gap:14px;align-items:center;margin-top:18px;padding:14px 16px;background:var(--card);border:1px solid var(--gold);border-radius:16px;color:var(--ink);text-decoration:none;min-height:44px}}.bview b{{display:block;color:var(--gold);font-size:17px}}.bview span:nth-child(2){{flex:1}}.bi{{font-size:26px;color:var(--gold)}}
.pill{{flex:none;font-weight:700;font-size:13px;padding:4px 10px;border-radius:99px;color:#0E1A2B}}.w{{background:var(--win)}}.l{{background:var(--loss)}}.live{{background:var(--live)}}.up{{background:var(--line);color:var(--ink)}}</style>
<div class="dcols"><div class="dA">{blink}{hero}</div><div class="dB">
<style>.final{{background:var(--card);border:2px solid var(--gold);border-radius:18px;padding:16px}}.fs{{display:flex;gap:12px;align-items:center;padding:10px 12px;border:1px solid var(--line);border-radius:12px;font-weight:700;font-size:18px}}.fs.win{{border-color:var(--gold)}}.vs{{margin:6px 0;text-align:center;color:var(--mut);font-size:13px}}.champ{{margin:12px 0 2px;color:var(--gold);font-weight:700;font-size:18px}}
.pod li{{display:flex;gap:12px;align-items:center;padding:10px 0;border-top:1px solid var(--line)}}.pod .pn{{flex:1;font-weight:700}}.rk{{width:30px;height:30px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:700;color:#0E1A2B;flex:none}}.r1{{background:var(--gold)}}.r2{{background:#C9D3DF}}.r3{{background:#E0A06B}}.rx{{background:var(--line);color:var(--ink)}}.pod li.me{{background:#1E3352;margin:0 -10px;padding:10px;border-radius:10px}}.podn{{margin:-4px 0 6px;color:var(--mut);font-size:14px}}</style>
{top}
<style>summary{{font-family:'Space Grotesk',sans-serif;font-size:20px;font-weight:700;cursor:pointer;padding:12px 0;min-height:44px}}.card{{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px;margin-bottom:12px}}.card h4{{font-size:18px;display:flex;justify-content:space-between;align-items:baseline;gap:8px}}.card.gold h4{{color:var(--gold)}}.card.silver h4{{color:#C9D3DF}}.card.bronze h4{{color:#E0A06B}}
table{{width:100%;border-collapse:collapse;margin-top:8px;font-size:14px}}th{{color:var(--mut);font-size:12px;font-weight:600;text-align:center;padding:6px 4px;border-bottom:1px solid var(--line)}}th:nth-child(2){{text-align:left}}td{{padding:8px 4px;border-bottom:1px solid var(--line);text-align:center}}td:nth-child(2){{text-align:left}}td:nth-child(5){{color:var(--mut);font-variant-numeric:tabular-nums}}tr.me td{{background:#1E3352}}tr:last-child td{{border-bottom:0}}.tc{{display:flex;gap:8px;align-items:center}}
.rl li{{display:flex;gap:10px;padding:9px 0;border-top:1px solid var(--line);font-size:14px}}.rl i{{color:var(--mut);font-style:normal}}.t2{{width:62px;flex:none;color:var(--mut)}}</style>
{"".join(rsecs)}
</div></div>
<p style="margin-top:28px;color:var(--mut);font-size:13px">Results from the tournament's official site (OTTO EVENT), refreshed about every 20 minutes during play. Live point scores aren't published; scores appear when a match ends. Ratio = points won ÷ points lost.</p>
</main></body></html>"""


def phone(key):
    folder = os.path.join(SEASON, key)
    cfg = json.load(open(os.path.join(folder, "config.json")))
    data = fetch(cfg)
    team = cfg.get("focus_team")
    out = os.path.join(folder, "phone"); os.makedirs(out, exist_ok=True)
    open(os.path.join(out, "index.html"), "w").write(render_phone(data, team, logo_data_uris()))
    print("PHONE PAGE:", os.path.join(out, "index.html"), "| team:", team, "| done:", data["done"])
    bo = os.path.join(folder, "bracket"); os.makedirs(bo, exist_ok=True)
    open(os.path.join(bo, "index.html"), "w").write(render_bracket(data, team, logo_data_uris()))
    print("BRACKET PAGE:", os.path.join(bo, "index.html"))


# ------------------------------------------------------------------ landscape pool & bracket graphic (season site: <slug>/bracket/)
def _subrounds(ms):
    """Split a bracket's matches (time order) into bracket rounds: 7 -> 4,2,1 ; 3 -> 2,1 ; else one column."""
    ms = sorted(ms, key=lambda m: (m["dt"], m["code"]))
    n = len(ms)
    if n >= 3 and ((n + 1) & n) == 0:
        out, size = [], (n + 1) // 2
        while ms:
            out.append(ms[:size]); ms = ms[size:]; size = max(1, size // 2)
        return out
    return [ms]


def render_bracket(data, team, uris):
    ev, div = data["event"], data["division"]
    dname = div.get("name") or "Division"
    keys = list(uris)
    def lg(name):
        for i, k in enumerate(keys):
            if re.search(k, name or "", re.I):
                return f'<span class="lg L{i}" aria-hidden="true"></span>'
        ini = "".join(w[0] for w in re.findall(r"[A-Za-z]+", name or "")[:2]).upper() or "?"
        return f'<span class="lg ini" aria-hidden="true">{esc(ini)}</span>'
    me = lambda n: bool(team) and (n or "").lower() == team.lower()
    def tcls(n):
        return " us" if me(n) else (" ts" if focus(n) else "")
    names = list(data["rounds"])

    def box(it, ri):
        tier = tier_of(it["name"]) or "none"
        if it["pool"]:
            trs = "".join(f'<tr class="{tcls(t["name"]).strip()}"><td class="rk">{i + 1}</td><td class="nm"><span class="tc">{lg(t["name"])}<span>{esc(t["name"])}</span></span></td>'
                          f'<td>{t["mw"]}–{t["ml"]}</td><td class="mu">{t["sw"]}–{t["sl"]}</td><td class="mu">{(f"{t[chr(112)+chr(114)]:.3f}") if t["sw"] + t["sl"] else "–"}</td></tr>' for i, t in enumerate(it["teams"]))
            sub = "Complete" if it["complete"] else (it["court"] or "")
            return (f'<div class="box pool {tier}" data-tier="{tier}" data-r="{ri}"><h3>{esc(it["name"])}<small>{esc(sub)}</small></h3>'
                    f'<table><thead><tr><th></th><th class="nm">Team</th><th>W–L</th><th>Sets</th><th>Ratio</th></tr></thead><tbody>{trs}</tbody></table></div>')
        srs = _subrounds(it["matches"])
        final = len(it["matches"]) == 1 and (tier == "gold" or ri == len(names) - 1)
        scols = []
        for si, sr in enumerate(srs):
            ms = []
            for mi, m in enumerate(sr):
                def slot(n, won, sc):
                    return (f'<div class="sl{" win" if won else ""}{tcls(n)}">{lg(n) if n else ""}<span class="sn">{esc(n or "TBD")}</span>'
                            f'<span class="sc">{esc(sc)}</span></div>')
                sets = [x.split("-") for x in (m["score"] or "").split(", ") if "-" in x]
                wsets = len(sets); lsets = 0
                if sets:
                    wsets = sum(1 for a, b in sets if int(a) > int(b)); lsets = len(sets) - wsets
                s1 = (str(wsets) if m["win"] == 1 else str(lsets)) if m["win"] and sets else ""
                s2 = (str(wsets) if m["win"] == 2 else str(lsets)) if m["win"] and sets else ""
                st = "Final" if m["win"] else ("Live" if m["live"] else f'{m["time"]} · {m["court"]}')
                ms.append(f'<div class="mt{" live" if m["live"] else ""}" data-s="{si}" data-i="{mi}">'
                          f'<p class="mh"><span>{esc(m["code"])}</span><span>{esc(st)}</span></p>'
                          f'{slot(m["t1"], m["win"] == 1, s1)}{slot(m["t2"], m["win"] == 2, s2)}'
                          f'<p class="mf">{esc((m["score"] + (" · ratio " + ratio(m["score"]) if ratio(m["score"]) else "")) or ("Ref: " + m["ref"] if m["ref"] and not m["win"] else ""))}</p></div>')
            scols.append(f'<div class="scol">{"".join(ms)}</div>')
        champ = ""
        if final:
            m = it["matches"][0]
            cw = (m["t1"] if m["win"] == 1 else m["t2"]) if m["win"] else ""
            champ = (f'<div class="champ"><p>🏆 {esc(dname)} Champion</p>'
                     f'<div class="cw{tcls(cw)}">{lg(cw) if cw else ""}<b>{esc(cw or "TBD")}</b></div></div>')
        return (f'<div class="box br {tier}{" final" if final else ""}" data-tier="{tier}" data-r="{ri}"><h3>{esc(it["name"])}<small>{"Complete" if it["complete"] else "Bracket"}</small></h3>'
                f'<div class="tree">{"".join(scols)}{champ}</div></div>')

    def stage_label(rname, items):
        kinds = {("Pools" if i["pool"] else ("Final" if len(i["matches"]) == 1 else "Bracket")) for i in items}
        return f'{rname} · {" & ".join(sorted(kinds))}'

    # one page per flight: pool play first, then Gold, Silver, Bronze (each flows round by round), then standings
    pages = []
    untiered = [(ri, r, [i for i in data["rounds"][r] if not tier_of(i["name"])]) for ri, r in enumerate(names)]
    untiered = [x for x in untiered if x[2]]
    if untiered:
        first_title = round_title(untiered[0][2], True)
        stages = [(stage_label(r, its) if len(untiered) > 1 else r, [box(i, ri) for i in sorted(its, key=lambda i: i["name"])]) for ri, r, its in untiered]
        done = all(i["complete"] for _, _, its in untiered for i in its)
        pages.append(("Pool play" if first_title == "Pool play" else first_title, "none", first_title, done, stages))
    for tier in ("gold", "silver", "bronze", "flight"):
        st = [(ri, r, [i for i in data["rounds"][r] if tier_of(i["name"]) == tier]) for ri, r in enumerate(names)]
        st = [x for x in st if x[2]]
        if not st:
            continue
        stages = [(stage_label(r, its), [box(i, ri) for i in sorted(its, key=lambda i: i["name"])]) for ri, r, its in st]
        done = all(i["complete"] for _, _, its in st for i in its)
        lab = tier.capitalize() if tier != "flight" else "Flights"
        pages.append((lab, tier, lab, done, stages))
    cols = []
    for lab, tier, title, done, stages in pages:
        sh = "".join(f'<div class="stage"><p class="sh">{esc(sl)}</p><div class="stack">{"".join(bx)}</div></div>' for sl, bx in stages)
        cols.append(f'<section class="col page t-{tier}" data-tier="{tier}"><p class="rh">{esc(title)}{" · Complete" if done else ""}</p>'
                    f'<h2>{esc(title)}{"" if tier == "none" else " flight"}</h2><div class="flow">{sh}</div></section>')
    podium = ""
    if data["done"] and data["final"]:
        pod = "".join(f'<li class="{tcls(t["name"]).strip()}"><span class="pk p{t["rank"] if (t["rank"] or 9) <= 3 else "x"}">{t["rank"] or "–"}</span>{lg(t["name"])}<span class="pn">{esc(t["name"])}</span><small>{esc(t["rec"])}</small></li>'
                      for t in data["final"])
        podium = f'<section class="col page podcol"><p class="rh">Final · {len(data["final"])} teams</p><h2>Final standings</h2><ul class="pod">{pod}</ul></section>'
    ncol = len(cols) + (1 if podium else 0)
    tabs = "".join(f'<button type="button" class="tb-{p[1]}">{esc(p[0])}</button>' for p in pages) + ('<button type="button">Standings</button>' if podium else "")
    W = max(1100, 48 + ncol * 400)
    updated = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-5))).strftime("%a %b %-d, %-I:%M %p").replace("AM", "am").replace("PM", "pm")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(ev.get("name", ""))} {esc(dname)} pool &amp; bracket</title>
<meta name="robots" content="noindex">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&family=Space+Grotesk:wght@600;700&display=swap">
<style>
:root{{color-scheme:dark;--bg:#0E1A2B;--card:#16263D;--line:#253B5C;--ink:#F3F0E8;--mut:#AEBCCE;--gold:#F2C14E;--silver:#C9D3DF;--bronze:#E0A06B;--live:#FF8A3D}}
*{{box-sizing:border-box;min-width:0}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.4 Inter,system-ui,sans-serif;overflow-x:hidden}}
h1,h2,h3{{font-family:'Space Grotesk',sans-serif;margin:0;line-height:1.1}}a{{color:var(--gold)}}p{{margin:0}}
.bar{{position:sticky;top:0;left:0;z-index:5;display:flex;gap:10px;align-items:center;padding:10px 16px;background:#0B1524;border-bottom:1px solid var(--line)}}
.bar a{{display:inline-flex;align-items:center;min-height:44px;padding:0 16px;border-radius:10px;font-weight:700;text-decoration:none}}.bar a.p{{background:var(--gold);color:#0E1A2B}}.bar a.s{{border:1px solid var(--line);color:var(--ink)}}
.tabs{{position:sticky;top:65px;z-index:4;display:flex;gap:8px;overflow-x:auto;padding:10px 16px;background:var(--bg);border-bottom:1px solid var(--line);scrollbar-width:none}}.tabs::-webkit-scrollbar{{display:none}}
.tabs button{{flex:none;min-height:40px;padding:0 14px;border-radius:99px;border:1px solid var(--line);background:var(--card);color:var(--ink);font:600 14px Inter,system-ui,sans-serif;cursor:pointer}}.tabs button.on{{background:var(--gold);border-color:var(--gold);color:#0E1A2B}}
.hint{{margin:0 16px;color:var(--mut);font-size:13px}}
header{{padding:16px 16px 8px}}header p{{color:var(--gold);font-weight:700;font-size:12px;letter-spacing:.08em;text-transform:uppercase}}header h1{{font-size:26px;margin-top:4px}}header small{{color:var(--mut);font-size:14px}}
.scroller{{overflow-x:auto;scroll-snap-type:x mandatory;scroll-padding:0 16px;-webkit-overflow-scrolling:touch;scrollbar-width:none}}.scroller::-webkit-scrollbar{{display:none}}
.grid{{position:relative;display:grid;grid-template-columns:repeat({ncol},calc(100vw - 52px));gap:20px;padding:14px 16px 24px;width:max-content}}.col{{scroll-snap-align:start}}
.flow{{display:flex;flex-direction:column;gap:0}}.stage+.stage::before{{content:"▼  advance to";display:block;text-align:center;color:var(--mut);font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;margin:14px 0 4px}}
.sh{{color:var(--mut);font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;margin:4px 0 8px}}
.t-gold h2{{color:var(--gold)}}.t-silver h2{{color:var(--silver)}}.t-bronze h2{{color:var(--bronze)}}.tabs .tb-gold.on{{background:var(--gold)}}.tabs .tb-silver.on{{background:var(--silver);border-color:var(--silver)}}.tabs .tb-bronze.on{{background:var(--bronze);border-color:var(--bronze)}}
@media (min-width:1000px){{.grid{{grid-template-columns:repeat({ncol},min(1240px,calc(100vw - 64px)));gap:48px;padding:18px 32px 30px}}.scroller{{scroll-padding:0 32px}}
.hint{{display:none}}.tabs{{padding:10px 32px}}header{{padding:22px 32px 6px}}header h1{{font-size:38px}}.bar{{padding:12px 32px}}footer{{padding:0 32px 30px}}
.flow{{flex-direction:row;gap:72px;align-items:stretch}}.stage{{flex:1;display:flex;flex-direction:column}}.stage+.stage::before{{display:none}}.stage .stack{{flex:1;justify-content:space-around}}
.page.t-none .flow{{display:block}}.page.t-none .stack{{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:18px}}.podcol .pod{{max-width:640px}}}}
svg.wires{{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;overflow:visible}}
.col{{display:flex;flex-direction:column;gap:6px}}.rh{{color:var(--live);font-weight:700;font-size:12px;letter-spacing:.12em;text-transform:uppercase}}.col h2{{font-size:22px;margin-bottom:8px}}
.stack{{display:flex;flex-direction:column;justify-content:space-around;gap:14px;flex:1}}
.box{{position:relative;z-index:1;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 12px 8px}}.box h3{{display:flex;justify-content:space-between;align-items:baseline;gap:8px;font-size:18px;margin-bottom:6px}}.box h3 small{{font:600 12px Inter,sans-serif;color:var(--mut)}}
.gold h3{{color:var(--gold)}}.silver h3{{color:var(--silver)}}.bronze h3{{color:var(--bronze)}}.box.gold{{border-color:#5a4b1e}}.final{{border:2px solid var(--gold)}}
table{{width:100%;border-collapse:collapse;font-size:14px}}th{{color:var(--mut);font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.05em;padding:4px;text-align:center;white-space:nowrap}}td{{padding:6px 4px;border-top:1px solid var(--line);text-align:center;white-space:nowrap}}
.nm{{text-align:left!important;white-space:normal}}.rk{{color:var(--mut);width:16px}}.mu{{color:var(--mut)}}tr.us td{{background:#1E3352}}tr.us .nm,.us .sn,.cw.us b{{color:var(--gold);font-weight:700}}tr.ts .nm,.ts .sn{{color:var(--gold)}}
.tc{{display:flex;gap:8px;align-items:center}}.lg{{width:24px;height:24px;border-radius:5px;flex:none;display:inline-block;background:#fff center/contain no-repeat}}.ini{{background:var(--line);color:var(--mut);display:inline-flex;align-items:center;justify-content:center;font-size:10px;font-weight:700}}
{"".join(f".L{i}{{background-image:url({uris[k]})}}" for i, k in enumerate(keys))}
.tree{{display:flex;flex-direction:column;gap:14px;align-items:stretch}}.scol{{display:flex;flex-direction:column;gap:10px}}
.mt{{position:relative;z-index:1;background:#0F1F35;border:1px solid var(--line);border-radius:10px;padding:6px 8px}}.mt.live{{border-color:var(--live)}}
.mh,.mf{{display:flex;justify-content:space-between;gap:8px;color:var(--mut);font-size:11px;font-weight:600}}.mf{{display:block;margin-top:2px}}
.sl{{display:flex;gap:8px;align-items:center;padding:5px 4px;border-radius:6px;font-size:14px}}.sl .sn{{flex:1}}.sl .sc{{font-weight:700;width:14px;text-align:right}}.sl.win{{background:#22385A}}.sl.win .sn{{font-weight:700}}
.final .tree{{flex-direction:column;align-items:stretch;gap:18px}}.champ{{flex:none;text-align:center;border:2px solid var(--gold);border-radius:12px;padding:10px;background:#1A2C46}}.champ p{{color:var(--gold);font-weight:700;font-size:12px;letter-spacing:.06em;text-transform:uppercase}}.cw{{display:flex;flex-direction:column;align-items:center;gap:6px;margin-top:8px}}.cw .lg{{width:48px;height:48px;border-radius:9px}}.cw b{{font-family:'Space Grotesk',sans-serif;font-size:18px}}
.pod li{{display:flex;gap:10px;align-items:center;padding:10px 0;border-top:1px solid var(--line)}}.pod{{list-style:none;margin:0;padding:12px;background:var(--card);border:1px solid var(--line);border-radius:14px}}.pod small{{margin-left:auto;color:var(--mut)}}
.pk{{width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:700;color:#0E1A2B;flex:none}}.p1{{background:var(--gold)}}.p2{{background:var(--silver)}}.p3{{background:var(--bronze)}}.px{{background:var(--line);color:var(--ink)}}.pod .pn{{flex:1}}.pod li.us{{background:#1E3352;margin:0 -8px;padding:10px 8px;border-radius:8px}}.pod li.us .pn,.pod li.ts .pn{{color:var(--gold);font-weight:700}}
footer{{padding:0 16px 30px;color:var(--mut);font-size:13px}}
</style></head><body>
<div class="bar"><a class="p" href="../">&#8592; Results</a><a class="s" href="../../">Home</a></div>
<header><p>{esc(ev.get("long_name") or ev.get("name"))}</p><h1>{esc(dname)} · Pool play &amp; bracket</h1><small>{esc(ev.get("city") or "")} · Updated {esc(updated)}</small></header>
<nav class="tabs" id="tabs" aria-label="Pages">{tabs}</nav>
<p class="hint">Swipe left and right to move between pool play, each flight and the standings.</p>
<div class="scroller" id="sc"><div class="grid" id="g"><svg class="wires" id="w" aria-hidden="true"></svg>{"".join(cols)}{podium}</div></div>
<footer>Results from the tournament's official site, refreshed about every 20 minutes during play. Bracket scores show sets won; set scores underneath. {esc(team or FOCUS_CLUB)} highlighted in gold.</footer>
<script>
(function(){{
const g=document.getElementById('g'),w=document.getElementById('w');
function draw(){{
 const gb=g.getBoundingClientRect();let out='';
 const pt=(el,side)=>{{const b=el.getBoundingClientRect();return [side==='r'?b.right-gb.left:b.left-gb.left,b.top-gb.top+b.height/2]}};
 const path=(a,b,c)=>{{const mx=(a[0]+b[0])/2;out+=`<path d="M${{a[0]}} ${{a[1]}} H${{mx}} V${{b[1]}} H${{b[0]}}" fill="none" stroke="${{c}}" stroke-width="2" stroke-linejoin="round" opacity=".75"/>`}};
 const col={{gold:'#F2C14E',silver:'#C9D3DF',bronze:'#E0A06B',none:'#3B5B86',flight:'#8FB8E8'}};
 g.querySelectorAll('.page').forEach(pg=>{{const t=pg.dataset.tier;if(t==='none')return;const fl=pg.querySelector('.flow');if(!fl||getComputedStyle(fl).flexDirection!=='row')return;
   const st=[...pg.querySelectorAll('.stage')];
   for(let k=1;k<st.length;k++){{const prev=[...st[k-1].querySelectorAll('.stack > .box')],nxt=[...st[k].querySelectorAll('.stack > .box')];
     nxt.forEach((b,j)=>{{const tgt=b.classList.contains('br')?(b.querySelector('.scol .mt')||b):b;
       const feed=nxt.length===1?prev:prev.filter((_,i)=>Math.floor(i*nxt.length/prev.length)===j);
       feed.forEach(p=>path(pt(p,'r'),pt(tgt,'l'),col[t]||col.none))}})}}}});
 w.innerHTML=out}}
addEventListener('load',draw);addEventListener('resize',draw);document.fonts&&document.fonts.ready.then(draw);
const sc=document.getElementById('sc'),cs=[...g.querySelectorAll('.col')],tb=[...document.querySelectorAll('#tabs button')];
tb.forEach((b,i)=>b.addEventListener('click',()=>sc.scrollTo({{left:cs[i].offsetLeft-16,behavior:'smooth'}})));
const mark=()=>{{let k=0;cs.forEach((c,i)=>{{if(c.offsetLeft-16<=sc.scrollLeft+40)k=i}});tb.forEach((b,i)=>{{b.classList.toggle('on',i===k);b.setAttribute('aria-current',i===k?'true':'false')}});tb[k]&&tb[k].scrollIntoView({{block:'nearest',inline:'nearest'}})}};
sc.addEventListener('scroll',()=>requestAnimationFrame(mark),{{passive:true}});mark();
}})();
</script>
</body></html>"""


def bracket(key):
    folder = os.path.join(SEASON, key)
    cfg = json.load(open(os.path.join(folder, "config.json")))
    data = fetch(cfg)
    out = os.path.join(folder, "bracket"); os.makedirs(out, exist_ok=True)
    open(os.path.join(out, "index.html"), "w").write(render_bracket(data, cfg.get("focus_team"), logo_data_uris()))
    print("BRACKET PAGE:", os.path.join(out, "index.html"))


if __name__ == "__main__":
    cmd, arg = sys.argv[1], sys.argv[2]
    {"init": init, "build": build, "top3": top3, "phone": phone, "bracket": bracket}[cmd](arg)
