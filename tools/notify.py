#!/usr/bin/env python3
"""
Push alerts for the club site (OneSignal web push). Parents get alerts only for the teams they star in My teams
(each starred team is a OneSignal tag: <team-slug> = "1").

Alerts (each sent once):
  posted   OTTO pools/schedule posted for a team's tournament (with its first match)
  court    a match moved to another court (OTTO; AES via the hourly check in the owner's Chrome)
  time     a match moved to another time (OTTO)
  tickets  spectator tickets went on sale for a tournament
  rank     a team's Florida Region ranking is new or changed (weekly report); held until 8 AM local time

build() in clubsite.py calls detect_* while it builds and writes data/outbox.json; then
  python3 tools/notify.py send [club.json]
delivers the outbox (needs the ONESIGNAL_API_KEY secret; without it, it only logs = dry run) and logs to data/notify_log.json.
The first run on a new state file only records what it sees, so nothing old is announced.
"""
import base64, datetime, json, os, re, sys, urllib.parse, urllib.request


_DAY = {"Mon": "lun", "Tue": "mar", "Wed": "mié", "Thu": "jue", "Fri": "vie", "Sat": "sáb", "Sun": "dom"}


def es(s):
    """Day names, am/pm and 'Ct' in Spanish (for the Spanish copy of an alert)."""
    s = re.sub(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b", lambda m: _DAY[m.group(1)], s or "")
    s = re.sub(r"(\d{1,2}:\d{2}) ?(am|pm)\b", lambda m: m.group(1) + (" a. m." if m.group(2) == "am" else " p. m."), s)
    return re.sub(r"\bCt (\w+)", r"Cancha \1", s)


def team_short(name):
    return re.sub(r"^Top Select\s+", "", name)


def _ours(data, name):
    me = name.lower()
    out = []
    for rname, items in data["rounds"].items():
        for it in items:
            for m in it["matches"]:
                if me in (m["t1"].lower(), m["t2"].lower()):
                    out.append({"code": m["code"] or f'{rname}|{it["name"]}|{m["dt"]}', "pool": it["name"], "dt": m["dt"], "time": m["time"],
                                "day": m.get("day", ""), "court": m["court"], "court_full": m.get("court_full") or m["court"],
                                "opp": m["t2"] if m["t1"].lower() == me else m["t1"], "final": bool(m["win"])})
    out.sort(key=lambda x: x["dt"])
    return out


class Alerts:
    def __init__(self, cfg):
        self.dir = os.path.join(cfg["_dir"], "data")
        self.sp = os.path.join(self.dir, "notify_state.json")
        self.fresh = not os.path.exists(self.sp)          # first run: record only, announce nothing
        self.state = json.load(open(self.sp)) if not self.fresh else {}
        self.out = []
        self.base = (cfg.get("site_url") or "").rstrip("/") + "/"
        self.on = bool((cfg.get("onesignal_app_id") or "").strip())

    def _say(self, teams, title, body, url, kind, uid, body_es=""):
        if not self.fresh:
            self.out.append({"teams": sorted(set(teams)), "title": title, "body": body, "body_es": body_es, "url": url, "kind": kind, "id": uid})

    # ---- OTTO: schedule posted, court and time changes, per team
    def otto(self, tm, t, data):
        key = f'{t["key"]}|{tm["name"]}'
        st = self.state.setdefault("m", {}).setdefault(key, {})
        ms = _ours(data, tm["name"])
        if not ms:
            return
        url = f'{self.base}teams/{tm["slug"]}/{t["slug"]}/'
        title = f'{team_short(tm["name"])} · {t.get("short") or t["name"]}'
        seen = st.setdefault("seen", {})
        if not st.get("posted"):
            st["posted"] = True
            if not any(m["final"] for m in ms) and not data.get("done"):
                m = ms[0]
                self._say([tm["slug"]], title, f'Schedule is posted. First match {m["day"]} {m["time"]} · {m["court"]} vs {m["opp"]}', url, "posted", f"{key}|posted",
                          es(f'Calendario publicado. Primer partido {m["day"]} {m["time"]} · {m["court"]} vs {m["opp"]}'))
        for m in ms:
            s = seen.get(m["code"])
            if s and not m["final"]:
                if s.get("court") and m["court"] and s["court"] != m["court"]:
                    self._say([tm["slug"]], title, f'Court change: {m["time"]} match vs {m["opp"]} is now on {m["court"]} (was {s["court"]})', url, "court",
                              f'{key}|court|{m["code"]}|{m["court"]}', es(f'Cambio de cancha: el partido de las {m["time"]} vs {m["opp"]} ahora es en {m["court"]} (antes {s["court"]})'))
                if s.get("dt") and s["dt"] != m["dt"]:
                    was = datetime.datetime.fromtimestamp(s["dt"] / 1000, datetime.timezone.utc).strftime("%-I:%M %p").replace("AM", "am").replace("PM", "pm")
                    self._say([tm["slug"]], title, f'Time change: match vs {m["opp"]} is now {m["day"]} {m["time"]} on {m["court"]} (was {was})', url, "time",
                              f'{key}|time|{m["code"]}|{m["dt"]}', es(f'Cambio de horario: el partido vs {m["opp"]} ahora es {m["day"]} {m["time"]} en {m["court"]} (antes {was})'))
            seen[m["code"]] = {"court": m["court"], "dt": m["dt"]}

    # ---- AES: the hourly check writes "next" like "Sat 2:00 pm · Court 5 · vs X"; alert when the court for the same match changes
    def aes(self, tm, t):
        nxt = t.get("next") or ""
        key = f'{t["key"]}|{tm["name"]}'
        st = self.state.setdefault("aes", {})
        parts = [p.strip() for p in nxt.split("·")]
        court = next((p for p in parts if p.lower().startswith("court")), "")
        match = " · ".join(p for p in parts if not p.lower().startswith("court") and not p.lower().startswith("works"))
        old = st.get(key) or {}
        if nxt and old.get("match") == match and old.get("court") and court and old["court"] != court and "tbd" not in court.lower():
            self._say([tm["slug"]], f'{team_short(tm["name"])} · {t.get("short") or t["name"]}', f'Court change: {match} is now on {court} (was {old["court"]})',
                      f'{self.base}teams/{tm["slug"]}/{t["slug"]}/', "court", f"{key}|aes-court|{match}|{court}",
                      es(f'Cambio de cancha: {match} ahora es en {court.replace("Court", "Cancha")} (antes {old["court"].replace("Court", "Cancha")})'))
        if nxt:
            st[key] = {"match": match, "court": court}

    # ---- tickets on sale: one alert per tournament, to every team in it
    def tickets(self, by_event):
        st = self.state.setdefault("tickets", {})
        for ev, (name, teams, tix) in by_event.items():
            if tix and not st.get(ev):
                st[ev] = True
                self._say(teams, name, "Spectator tickets are on sale now. Tap to buy.", tix, "tickets", f"{ev}|tickets",
                          "Las entradas para espectadores ya están a la venta. Toca para comprar.")

    # ---- Florida Region ranking: first ranking, or a new rank in a newer report; delivered no earlier than 8 AM local
    def rank(self, tm, r, off=-5):
        if not r or not r.get("rank"):
            return
        st = self.state.setdefault("rank", {})
        old = st.get(tm["slug"]) or {}
        if old.get("date") == r.get("date"):
            return
        st[tm["slug"]] = {"rank": r["rank"], "of": r.get("of"), "date": r.get("date")}
        if old.get("rank") == r["rank"]:
            return
        of = f' of {r["of"]}' if r.get("of") else ""
        de = f' de {r["of"]}' if r.get("of") else ""
        if old.get("rank"):
            up = old["rank"] - r["rank"]
            arrow = f'▲{up}' if up > 0 else f'▼{-up}'
            body = f'Now #{r["rank"]}{of} in the Florida {r["age"]}U rankings ({arrow} from #{old["rank"]}).'
            body_es = f'Ahora #{r["rank"]}{de} en el ranking de Florida {r["age"]}U ({arrow}, antes #{old["rank"]}).'
        else:
            body = f'First Florida ranking of the season: #{r["rank"]}{of} in {r["age"]}U.'
            body_es = f'Primer ranking de Florida de la temporada: #{r["rank"]}{de} en {r["age"]}U.'
        if r.get("bid"):
            body += f' {r["bid"]} bid.'; body_es += f' Bid {r["bid"]}.'
        now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=off)))
        at = now.replace(hour=8, minute=0, second=0, microsecond=0)
        if now.hour >= 20:
            at += datetime.timedelta(days=1)
        n0 = len(self.out)
        self._say([tm["slug"]], f'{team_short(tm["name"])} · Florida ranking', body, f'{self.base}rankings/?t={r.get("code", "")}', "rank",
                  f'{tm["slug"]}|rank|{r.get("date")}', body_es)
        if len(self.out) > n0 and now < at:
            self.out[-1]["send_after"] = at.isoformat()

    def save(self):
        os.makedirs(self.dir, exist_ok=True)
        json.dump(self.state, open(self.sp, "w"), indent=1, sort_keys=True)
        ob = os.path.join(self.dir, "outbox.json")
        old = json.load(open(ob)) if os.path.exists(ob) else []
        if self.out or old:
            json.dump(old + self.out, open(ob, "w"), indent=1)
        if self.fresh:
            print("alerts: first run, state recorded (nothing announced)")
        elif self.out:
            print(f"alerts: {len(self.out)} queued")


# ------------------------------------------------------------------ delivery
def open_url(cfg, n, when=None):
    """Where tapping the alert goes: always a page of this site (so it opens in the home-screen app), carrying
    the alert in ?crn=... so the page shows it in a pop-up. An outside link (ticket sales) becomes the pop-up's button."""
    base = (cfg.get("site_url") or "").rstrip("/") + "/"
    url, act = n.get("url") or base, ""
    if base and not url.startswith(base):
        act, url = url, base
    note = {"k": n.get("kind", ""), "t": n.get("title", ""), "b": n.get("body", ""), "be": n.get("body_es", ""),
            "s": when or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if act:
        note["a"] = act
    code = base64.urlsafe_b64encode(json.dumps(note, ensure_ascii=False, separators=(",", ":")).encode()).decode().rstrip("=")
    page, _, frag = url.partition("#")
    page += ("&" if "?" in page else "?") + "crn=" + code
    return page + ("#" + frag if frag else "")


def send(cfg):
    d = os.path.join(cfg["_dir"], "data")
    ob = os.path.join(d, "outbox.json"); lg = os.path.join(d, "notify_log.json")
    outbox = json.load(open(ob)) if os.path.exists(ob) else []
    if not outbox:
        print("no alerts"); return
    key = os.environ.get("ONESIGNAL_API_KEY", "").strip()
    app = (cfg.get("onesignal_app_id") or "").strip()
    log = json.load(open(lg)) if os.path.exists(lg) else []
    sent_ids = {x["id"] for x in log}
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    for n in outbox:
        if n["id"] in sent_ids:
            continue
        status = "dry-run (no API key or app id)"
        if key and app:
            filters = []
            for i, slug in enumerate(n["teams"][:90]):
                if i:
                    filters.append({"operator": "OR"})
                filters.append({"field": "tag", "key": slug, "relation": "=", "value": "1"})
            who = {"include_subscription_ids": n["subscriptions"]} if n.get("subscriptions") else {"filters": filters}
            body = {"app_id": app, "target_channel": "push", **who, "headings": {"en": n["title"], "es": n["title"]}, "contents": {"en": n["body"], **({"es": n["body_es"]} if n.get("body_es") else {})},
                    "url": open_url(cfg, n, n.get("send_after")), "priority": 10, "web_push_topic": re.sub(r"[^A-Za-z0-9_-]", "-", n["id"])[:60], "ttl": 6 * 3600}
            if n.get("send_after"):
                body["send_after"] = n["send_after"]; body["ttl"] = 18 * 3600
            req = urllib.request.Request("https://api.onesignal.com/notifications?c=push", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "Authorization": f"Key {key}"})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    res = json.loads(r.read() or b"{}")
                status = "sent" if res.get("id") else f'not sent: {res.get("errors")}'
            except Exception as ex:
                status = f"error: {str(ex)[:120]}"
        print(f"[{status}] {n['title']}: {n['body']}")
        log.append({**n, "at": stamp, "status": status})
    json.dump(log[-300:], open(lg, "w"), indent=1)
    json.dump([], open(ob, "w"))


def test(cfg, who):
    """Send one test alert. who = a OneSignal Subscription ID (that one phone only) or a team slug (everyone following that team)."""
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M")
    base = (cfg.get("site_url") or "").rstrip("/") + "/"
    if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", who or ""):
        n = {"teams": [], "subscriptions": [who], "title": cfg["site_title"], "body": "Test alert: alerts are working on this phone.", "body_es": "Alerta de prueba: las alertas funcionan en este teléfono.",
             "url": base, "kind": "test", "id": f"test|device|{stamp}"}
    elif re.fullmatch(r"[a-z0-9-]{1,60}", who or ""):
        n = {"teams": [who], "title": cfg["site_title"], "body": "Test alert: alerts are working for this team.", "body_es": "Alerta de prueba: las alertas funcionan para este equipo.",
             "url": base + f"teams/{who}/", "kind": "test", "id": f"test|{who}|{stamp}"}
    else:
        print("test: not a subscription id or team slug"); return
    d = os.path.join(cfg["_dir"], "data"); os.makedirs(d, exist_ok=True)
    ob = os.path.join(d, "outbox.json")
    old = json.load(open(ob)) if os.path.exists(ob) else []
    old.append(n)
    json.dump(old, open(ob, "w"), indent=1)
    send(cfg)


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import clubsite
    cmd = sys.argv[1]
    cfg = clubsite.load_cfg(sys.argv[2] if len(sys.argv) > 2 and sys.argv[2].endswith(".json") else None)
    if cmd == "send":
        send(cfg)
    elif cmd == "test":
        test(cfg, sys.argv[-1])
