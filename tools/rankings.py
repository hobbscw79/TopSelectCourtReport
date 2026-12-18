#!/usr/bin/env python3
"""
Florida Region (USA Volleyball) girls ranking report -> data/rankings.json.

The Region posts a PDF every Thursday during the season on https://floridavolleyball.org/bids-and-rankings/
(rows look like "14 Top Select 13 Top Blue G13TSVBA2FL 1 0.316 0.316": rank, team, team code, events, average).
This finds the newest girls report for the current season, reads every row, and keeps the club's teams
(plus the previous report, for the up/down arrow). The site build shows "#14 of 38 in Florida 13U" on team pages.

  python3 rankings.py [club.json] [--season 25-26]   (season override only for testing)
"""
import datetime, io, json, os, re, sys, urllib.request

PAGE = "https://floridavolleyball.org/bids-and-rankings/"
UA = {"User-Agent": "CourtReport-rankings/1.0 (+https://vbcourtreport.com)"}
ROW = re.compile(r"^\s*(\d{1,3})\s?(\S.*?)\s+(G(\d{2})[A-Z0-9]{3,8}FL)\s+(?:([A-Z]{2,5})\s+)?(\d+)\s+([\d.]+)")
BIDS = {"OPEN": "Open", "NAT": "National", "USA": "USA", "AMER": "American", "LIB": "Liberty", "FRE": "Freedom", "FREE": "Freedom", "PAT": "Patriot"}


def fetch(url, timeout=60):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def season_code(cfg, override=None):
    if override:
        return override
    m = re.match(r"(\d{4})\D+(\d{2,4})", cfg.get("season", ""))
    return f"{m.group(1)[2:]}-{m.group(2)[-2:]}" if m else ""


def latest_report(html, season):
    """Newest girls report link for this season (by upload folder, then the report's date in its name)."""
    links = set(re.findall(r'href="([^"]+Girls-Ranking-Report[^"]*\.pdf)"', html))
    best = None
    for u in links:
        name = u.rsplit("/", 1)[-1]
        if not name.startswith(season + "-"):
            continue
        up = re.search(r"/uploads/(\d{4})/(\d{2})/", u)
        d = re.search(r"Report-(\d{1,2})\.(\d{1,2})", name)
        key = ((up.group(1) + up.group(2)) if up else "", int(d.group(1)) if d else 0, int(d.group(2)) if d else 0, "FINAL" in name)
        if best is None or key > best[0]:
            best = (key, u, f"{d.group(1)}/{d.group(2)}" if d else "")
    return (best[1], best[2]) if best else (None, None)


ROW2 = re.compile(r"^\s*(\d+)(\s?)(\S.*?)\s+(G(\d{2})[A-Z0-9]{3,8}FL)\s+(?:([A-Z]{2,5})\s+)?(\d+)\s+([\d.]+)")


def _split_rank(digits, spaced, prev, count):
    """The PDF sometimes glues the rank to a team name that starts with digits ("1407 11 Blue" = #1 "407 11 Blue").
    Ranks run in order within an age group (ties repeat), so the right split is the one giving the previous
    rank or the next place."""
    if spaced and len(digits) <= 3:
        return int(digits), ""
    opts = [(int(digits[:i]), digits[i:]) for i in range(1, min(3, len(digits)) + 1)]
    for want in (count + 1, prev):
        for rk, rest in opts:
            if rk == want:
                return rk, rest
    ok = [o for o in opts if prev <= o[0] <= count + 1]
    return (ok[-1] if ok else opts[0])


def parse(pdf_bytes):
    from pypdf import PdfReader
    rows, seen = [], {}
    for p in PdfReader(io.BytesIO(pdf_bytes)).pages:
        for line in (p.extract_text() or "").splitlines():
            m = ROW2.match(line)
            if not m:
                continue
            age = int(m.group(5))
            prev, count = seen.get(age, (0, 0))
            rank, lead = _split_rank(m.group(1), bool(m.group(2)), prev, count)
            name = " ".join(((lead + " " if lead and m.group(2) else lead) + m.group(3)).split())
            rows.append({"rank": rank, "name": name, "code": m.group(4), "age": age,
                         "bid": BIDS.get(m.group(6) or "", m.group(6) or "")})
            seen[age] = (rank, count + 1)
    for r in rows:
        r["of"] = seen[r["age"]][1]
    return rows


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def update(cfg, season=None):
    d = os.path.join(cfg["_dir"], "data"); os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "rankings.json")
    old = json.load(open(p)) if os.path.exists(p) else {}
    sc = season_code(cfg, season)
    url, date = latest_report(fetch(PAGE).decode("utf-8", "replace"), sc)
    if not url:
        print(f"rankings: no {sc} girls report posted yet")
        if old.get("season") != sc:
            json.dump({"season": sc, "report": None, "teams": {}}, open(p, "w"), indent=1)
        return
    if url == old.get("report"):
        print(f"rankings: report {date} unchanged"); return
    rows = parse(fetch(url))
    match = [m.lower() for m in cfg["club_match"]]
    ours = {norm(r["name"]): r for r in rows if any(m in r["name"].lower() for m in match)}
    for alias, real in (cfg.get("ranking_names") or {}).items():   # manual fixes: {"name on our site": "name on the report"}
        r = next((x for x in rows if norm(x["name"]) == norm(real)), None)
        if r:
            ours[norm(alias)] = r
    prev = old.get("teams") if old.get("season") == sc and old.get("report") else old.get("prev", {})
    prev_codes = {r["code"]: r["rank"] for r in old.get("all") or []} if old.get("season") == sc else {}
    out = {"season": sc, "report": url, "date": date, "fetched": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
           "rows": len(rows), "teams": ours, "prev": prev or {}, "all": rows, "prev_codes": prev_codes or old.get("prev_codes", {})}
    json.dump(out, open(p, "w"), indent=1, sort_keys=True)
    print(f"rankings: report {date}: {len(rows)} teams read, {len(ours)} of ours")


def for_team(cfg, name):
    """{'rank','of','age','change','date'} for a team, or None."""
    p = os.path.join(cfg["_dir"], "data", "rankings.json")
    if not os.path.exists(p):
        return None
    j = json.load(open(p))
    r = (j.get("teams") or {}).get(norm(name))
    if not r:
        return None
    was = (j.get("prev") or {}).get(norm(name))
    return {"rank": r["rank"], "of": r["of"], "age": r["age"], "date": j.get("date") or "", "bid": r.get("bid") or "", "code": r.get("code") or "",
            "change": (was["rank"] - r["rank"]) if was and was.get("age") == r["age"] else None}


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import clubsite
    a = sys.argv[1:]
    cfg_path = next((x for x in a if x.endswith(".json")), None)
    season = a[a.index("--season") + 1] if "--season" in a else None
    update(clubsite.load_cfg(cfg_path), season)
