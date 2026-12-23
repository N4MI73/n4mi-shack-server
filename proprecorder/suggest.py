"""
Suggested sweeps (HSA-043): which bands and times would help the reviews most
=============================================================================

Pure functions, no database or network, so the rules can be tested. The rules
are data (sweep_rules.json). Four sources, in rank order: open condition
windows (low SFI, storms and so on; conditions.py, HSA-004), dated campaigns,
standing focus, and coverage gaps (bands and times of day with few sweeps in
the last month).

A suggestion covers one window (say, today's dusk). It is ticked off when its
bands have a sweep in that window, whether or not the sweep was started from
the box, and it disappears when the window ends.
"""

from datetime import datetime, timedelta, timezone

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
MIN_LEFT = timedelta(minutes=15)      # don't suggest a window that is almost over
PERIOD_NAMES = {"dawn": "dawn", "morning": "morning", "afternoon": "afternoon", "day": "daytime",
                "dusk": "dusk", "evening": "evening", "late_night": "late-night"}


def parse(ts):
    d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _iso(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def windows(sunrise, sunset, near):
    """Every period's windows from the day before `near` to two days after, using one
    day's sun times (they move by only a minute or two a day)."""
    while sunset < sunrise:
        sunset += DAY
    shift = (near - sunrise) // DAY
    out = {p: [] for p in PERIOD_NAMES}
    for n in range(shift - 1, shift + 3):
        rise, sset = sunrise + n * DAY, sunset + n * DAY
        noon, midnight = rise + (sset - rise) / 2, sset + (rise + DAY - sset) / 2
        out["dawn"].append((rise - HOUR, rise + HOUR))
        out["morning"].append((rise + HOUR, noon))
        out["afternoon"].append((noon, sset - HOUR))
        out["day"].append((rise + HOUR, sset - HOUR))
        out["dusk"].append((sset - HOUR, sset + HOUR))
        out["evening"].append((sset + HOUR, midnight))
        out["late_night"].append((midnight, rise + DAY - HOUR))
    return out


def sessions(sweeps, period, sunrise, sunset, since, before):
    """{band: number of separate windows of this period with a sweep on the band}."""
    seen = {}
    for s in sweeps:
        t = parse(s["ts"])
        if not since <= t < before or s.get("inferred"):
            continue
        for w0, w1 in windows(sunrise, sunset, t)[period]:
            if w0 <= t < w1:
                seen.setdefault(s["band"], set()).add(round(w0.timestamp() / 86400))
    return {b: len(v) for b, v in seen.items()}


def suggest(now, sunrise, sunset, sweeps, rules, open_windows=()):
    wins = windows(sunrise, sunset, now)
    horizon = now + timedelta(hours=rules.get("horizon_hours", 18))
    taken, out = {}, []

    def next_window(period):
        for w in wins[period]:
            if w[1] > now + MIN_LEFT:
                return w if w[0] <= horizon else None
        return None

    def overlaps(a, b):
        return a[0] < b[1] and b[0] < a[1]

    def offer(kind, rid, title, bands, modes, period, reason):
        w = next_window(period)
        if not w:
            return False
        # A band already asked for at the same time isn't asked for twice.
        bands = [b for b in bands if not any(overlaps(w, t) for t in taken.get(b, []))]
        if not bands:
            return False
        if callable(reason):
            reason = reason(bands)
        done = [b for b in bands
                if any(s["band"] == b and w[0] <= parse(s["ts"]) < w[1] for s in sweeps)]
        for b in bands:
            taken.setdefault(b, []).append(w)
        out.append({"id": f"{rid}@{w[0]:%Y-%m-%d}", "kind": kind, "title": title, "bands": bands,
                    "bands_done": done, "done": len(done) == len(bands), "modes": modes,
                    "period": PERIOD_NAMES[period], "start": _iso(w[0]), "end": _iso(w[1]),
                    "now": w[0] <= now < w[1], "reason": reason})
        return True

    def satisfied(rule, since):
        w = next_window(rule["period"])
        n = sessions(sweeps, rule["period"], sunrise, sunset, since, w[0] if w else now)
        return min(n.get(b, 0) for b in rule["bands"]) >= rule["want"]

    for c in rules.get("conditions", []):
        ours, sw = [w for w in open_windows if w["rule"] == c["id"]], c.get("sweep")
        if not ours or not sw:
            continue
        soonest = [(next_window(p), p) for p in sw["periods"] if next_window(p)]
        if not soonest:
            continue
        w, period = min(soonest)
        bands = []
        for b in sw["bands"]:      # a rule about single bands asks only for those with an open window
            since = [parse(o["start"]) for o in ours if o["band"] in ("", b)]
            if since and sum(sessions(sweeps, p, sunrise, sunset, min(since), w[0]).get(b, 0)
                             for p in sw["periods"]) < sw["want"]:
                bands.append(b)
        if bands:
            offer("condition", sw["id"], sw["title"], bands, sw["modes"], period, sw["reason"])
    for r in rules.get("campaigns", []):
        first = datetime.fromisoformat(r["from"]).replace(tzinfo=timezone.utc)
        last = datetime.fromisoformat(r["until"]).replace(tzinfo=timezone.utc) + DAY
        if first <= now < last and not satisfied(r, first):
            offer("campaign", r["id"], r["title"], r["bands"], r["modes"], r["period"], r["reason"])
    for r in rules.get("focus", []):
        if not satisfied(r, now - timedelta(days=r["days"])):
            offer("focus", r["id"], r["title"], r["bands"], r["modes"], r["period"], r["reason"])

    g = rules.get("gaps")
    if g:
        needy = []
        for period, bands in g["bands"].items():
            w = next_window(period)
            if not w:
                continue
            n = sessions(sweeps, period, sunrise, sunset, now - timedelta(days=g["days"]), w[0])
            thin = [b for b in bands if n.get(b, 0) < g["min_sessions"]]
            if thin:
                needy.append((sum(n.get(b, 0) for b in thin) / len(thin), w[0], period, thin, n))
        left = g["max"]
        for _, _, period, thin, n in sorted(needy, key=lambda x: x[:2]):
            def reason(bands, n=n):
                return f"Few sweeps in the last {g['days']} days: " + ", ".join(f"{b} ({n.get(b, 0)})" for b in bands) + "."
            name = PERIOD_NAMES[period]
            if left and offer("gap", f"gap-{period}", f"{name.capitalize()} gap", thin, g["modes"], period, reason):
                left -= 1

    out = out[:rules.get("max", 4)]
    return sorted(out, key=lambda s: (s["done"], s["start"]))
