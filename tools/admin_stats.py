#!/usr/bin/env python3
"""
Visitor details for the admin page, locked with the admin password.

  python3 admin_stats.py [club.json] <site root>

Reads (all optional; the step is skipped when one is missing):
  GOATCOUNTER_TOKEN   GoatCounter API key with "Read statistics" (GitHub secret)
  ADMIN_PASSWORD      the admin page password (GitHub secret)
  ONESIGNAL_API_KEY   for alert delivery numbers (already a secret)

Writes <site>/admin/stats.enc.json: AES-GCM encrypted, key from the password with PBKDF2-SHA256.
Nothing in it names anyone: GoatCounter keeps no personal data.
Runs at most once every 14 minutes (the workflow calls it on every build).
"""
import base64, datetime, json, os, sys, time, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import clubsite  # noqa: E402

ITER = 210000


def gc(code, token, path, **q):
    url = f"https://{code}.goatcounter.com/api/v0/{path}" + ("?" + urllib.parse.urlencode(q, doseq=True) if q else "")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as ex:
            if ex.code == 429 and attempt < 2:
                time.sleep(3); continue
            body = ex.read()[:200].decode("utf-8", "replace")
            raise RuntimeError(f"{path}: HTTP {ex.code} {body}") from None


def local_series(stats, off, today):
    """GoatCounter hours are UTC; regroup into the club's local days. Returns ({date: n}, [24 hourly for today])."""
    days, hours = {}, [0] * 24
    for d in stats or []:
        day = datetime.date.fromisoformat(d["day"])
        hourly = d.get("hourly") or []
        if not hourly and d.get("daily"):
            days[day.isoformat()] = days.get(day.isoformat(), 0) + d["daily"]; continue
        for h, n in enumerate(hourly):
            if not n:
                continue
            t = datetime.datetime(day.year, day.month, day.day, h) + datetime.timedelta(hours=off)
            k = t.date().isoformat(); days[k] = days.get(k, 0) + n
            if k == today:
                hours[t.hour] += n
    return days, hours


def rows(j):
    return [{"name": x.get("name") or x.get("id") or "(unknown)", "id": x.get("id"), "count": x.get("count", 0)} for x in (j or {}).get("stats") or []]


def collect(cfg):
    code = (cfg.get("goatcounter_code") or "").strip()
    token = os.environ.get("GOATCOUNTER_TOKEN", "").strip()
    out = {"generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")}
    if code and token:
        end = datetime.datetime.now(datetime.timezone.utc)
        rng = {"30d": end - datetime.timedelta(days=30), "7d": end - datetime.timedelta(days=7)}
        s30 = {"start": rng["30d"].strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end.strftime("%Y-%m-%dT%H:%M:%SZ")}
        try:
            tot = gc(code, token, "stats/total", **s30)
        except Exception as ex:
            tot = {}; out.setdefault("errors", []).append(str(ex)[:200])
        out["total_30d"] = tot.get("total"); out["events_30d"] = tot.get("total_events")
        # busy times: GoatCounter stores hours in UTC; shift to the club's time
        off = cfg.get("timezone_offset_hours", -5)
        hours, days = [0] * 24, [0] * 7
        for d in tot.get("stats") or []:
            day = datetime.date.fromisoformat(d["day"])
            for h, n in enumerate(d.get("hourly") or []):
                t = datetime.datetime(day.year, day.month, day.day, h) + datetime.timedelta(hours=off)
                hours[t.hour] += n; days[t.weekday()] += n
        out["hours"] = hours; out["weekdays"] = days
        out["daily"] = [{"day": d["day"], "count": d.get("daily", 0)} for d in tot.get("stats") or []]
        today = (end + datetime.timedelta(hours=off)).date().isoformat()
        out["today"] = today; out["series"] = {}; out["hourly_today"] = {}
        d0, h0 = local_series(tot.get("stats"), off, today)
        out["series"]["TOTAL"] = d0; out["hourly_today"]["TOTAL"] = h0
        for page in ("systems", "browsers", "sizes", "locations", "languages", "toprefs"):
            try:
                out[page] = rows(gc(code, token, f"stats/{page}", limit=15, **s30))
            except Exception as ex:
                out[page] = []; out.setdefault("errors", []).append(f"{page}: {str(ex)[:80]}")
        # US states (GoatCounter keeps region only, never city or address)
        us = next((r for r in out.get("locations") or [] if (r.get("id") or "").upper() == "US"), None)
        if us:
            try:
                out["us_states"] = rows(gc(code, token, "stats/locations/US", limit=15, **s30))
            except Exception:
                pass
        try:
            hits = gc(code, token, "stats/hits", limit=100, **s30).get("hits") or []
            out["pages"] = [{"path": h.get("path"), "title": h.get("title") or "", "count": h.get("count", 0), "event": bool(h.get("event"))} for h in hits]
            for h in hits:
                dd, hh = local_series(h.get("stats"), off, out["today"])
                out["series"][h.get("path")] = dd
                if any(hh):
                    out["hourly_today"][h.get("path")] = hh
        except Exception as ex:
            out["pages"] = []; out.setdefault("errors", []).append(f"hits: {str(ex)[:80]}")
    else:
        out["note"] = "GoatCounter key not set up"
    # alerts: what each alert reached, from OneSignal's own delivery numbers
    key = os.environ.get("ONESIGNAL_API_KEY", "").strip(); app = (cfg.get("onesignal_app_id") or "").strip()
    if key and app:
        try:
            req = urllib.request.Request(f"https://api.onesignal.com/notifications?app_id={app}&limit=15",
                                         headers={"Authorization": f"Key {key}"})
            with urllib.request.urlopen(req, timeout=20) as r:
                ns = json.loads(r.read()).get("notifications") or []
            out["alerts"] = [{"at": n.get("completed_at") or n.get("queued_at"), "text": (n.get("contents") or {}).get("en", ""),
                              "sent": n.get("successful", 0), "failed": n.get("failed", 0), "opened": n.get("converted", 0)} for n in ns]
        except Exception as ex:
            out.setdefault("errors", []).append(f"onesignal: {str(ex)[:80]}")
    return out


def encrypt(obj, password):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(password.encode())
    ct = AESGCM(key).encrypt(iv, json.dumps(obj, separators=(",", ":")).encode(), None)
    b = lambda x: base64.b64encode(x).decode()
    return {"v": 1, "kdf": "PBKDF2-SHA256", "iter": ITER, "salt": b(salt), "iv": b(iv), "data": b(ct)}


def main():
    a = sys.argv[1:]
    pos = [x for x in a if not x.startswith("--")]
    cfg = clubsite.load_cfg(pos[0] if len(pos) > 1 else None)
    out_root = pos[-1]
    pw = os.environ.get("ADMIN_PASSWORD", "")
    if not pw:
        print("admin stats: no ADMIN_PASSWORD secret, skipped"); return
    dest = os.path.join(out_root, "admin", "stats.enc.json")
    if os.path.exists(dest) and "--force" not in a:
        try:
            age = (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.strptime(json.load(open(dest)).get("t", ""), "%Y-%m-%dT%H:%MZ").replace(tzinfo=datetime.timezone.utc)).total_seconds()
            if age < 14 * 60:
                print("admin stats: fresh, skipped"); return
        except Exception:
            pass
    stats = collect(cfg)
    enc = encrypt(stats, pw); enc["t"] = stats["generated"]
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    json.dump(enc, open(dest, "w"))
    print("admin stats: written;", "GoatCounter key set" if os.environ.get("GOATCOUNTER_TOKEN") else "no GoatCounter key yet", "(" + "; ".join(stats.get("errors", [])) + ")" if stats.get("errors") else "")


if __name__ == "__main__":
    main()
