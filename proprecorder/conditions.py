"""
Condition windows (HSA-004): periods worth a closer look in the reviews
=======================================================================

The rules are data: "conditions" in sweep_rules.json. After each recorded slot
every rule is asked "does this slot match?" and answers yes, no, or unknown
(an input is missing, or the rule doesn't apply, such as a daytime rule at
night). Matching slots less than gap_hours apart form one window, so a
low-flux spell stays one window across its nights and one odd day.

Windows only label data that is recorded anyway. They never change what is
collected (Dan, 2026-12-20: "triggers change detail, not coverage").

The windows are derived from the stored slots. When a rule changes, all of
them are worked out again from the first recording, so the history always
follows the rules in use. window ids therefore change; refer to a window by
its rule and start.
"""

import hashlib
import json
from datetime import datetime, timedelta, timezone

ENGINE = 1            # raise when the code below changes what a rule means
CHUNK = timedelta(days=7)
DX_MIN = 3            # "DX heard" in a grid: this many stations at 4,000 km or more

SCHEMA = """
CREATE TABLE IF NOT EXISTS condition_windows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule TEXT NOT NULL, band TEXT NOT NULL,     -- band '' = all bands
    start TEXT NOT NULL, last TEXT NOT NULL,    -- first and latest matching slot, UTC ISO
    matched INTEGER NOT NULL,       -- slots that matched
    checked INTEGER NOT NULL,       -- slots from start to last that could be judged
    tail INTEGER NOT NULL,          -- judged slots since the last match
    detail TEXT                     -- JSON: ranges seen during the matching slots
);
CREATE INDEX IF NOT EXISTS condition_windows_rule ON condition_windows (rule, band, id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def parse(ts):
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


def iso(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def signature(rules):
    """Changes when a rule's meaning changes, not when a title or sweep text does."""
    core = [{k: r.get(k) for k in ("id", "daytime", "any", "disagree", "bands", "gap_hours")} for r in rules]
    return hashlib.sha256(json.dumps([ENGINE, core], sort_keys=True).encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# One slot against one rule
# ---------------------------------------------------------------------------

def number(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def flare_scale(xray):
    """NOAA R scale from an X-ray class such as 'M5.2' (M1 = R1, M5 = R2, X1 = R3)."""
    xray = str(xray or "").strip().upper()
    size = number(xray[1:])
    if not xray or xray[0] not in "ABCMX" or size is None:
        return None
    return {"M": 2 if size >= 5 else 1, "X": 3}.get(xray[0], 0)


def facts(slot):
    """What the rules can ask about a slot. None = not known."""
    try:
        inputs = json.loads(slot["inputs"] or "{}")
        scales = (inputs.get("noaa") or {}).get("current") or {}
        scale = {k: number((scales.get(k) or {}).get("scale")) for k in "GRS"}
        flare = flare_scale((inputs.get("solar") or {}).get("xray"))
        recovery = inputs.get("recovery_active")
    except (ValueError, TypeError, AttributeError):    # an input of a new shape is an unknown input
        scale, flare, recovery = dict.fromkeys("GRS"), None, None
    seen = [v for v in (scale["R"], flare) if v is not None]
    sfi = number(slot["sfi"])
    return {
        "sfi": sfi if sfi and sfi >= 50 else None,      # below 50 is a feed fault (HSA-035)
        "k": number(slot["k_index"]), "g": scale["G"], "s": scale["S"], "r": max(seen) if seen else None,
        "recovery": None if recovery is None else float(bool(recovery)),
        "date": parse(slot["ts"]),
    }


def near_date(d, spec):
    for year in (d.year - 1, d.year, d.year + 1):
        for md in spec["dates"]:
            day = datetime.fromisoformat(f"{year}-{md}").replace(tzinfo=timezone.utc)
            if day - timedelta(days=spec["days"]) <= d < day + timedelta(days=spec["days"] + 1):
                return True
    return False


def holds(test, f):
    """One test such as {"sfi_max": 105, "k_max": 2.99}: every part must hold."""
    answers = []
    for key, limit in test.items():
        if key == "near":
            answers.append(near_date(f["date"], limit))
            continue
        name, _, side = key.rpartition("_")
        v = f[name]
        answers.append(None if v is None else v <= limit if side == "max" else v >= limit)
    return False if False in answers else None if None in answers else True


def in_part(rule, is_day):
    """Whether the rule applies at this time: 'daytime' true = by day, false =
    the rest, left out = always. Not known (None) means no for either. Day is
    sun up at home, or for a disagreement PropMon's own 'day' for that band,
    which leaves out the hours around sunrise and sunset."""
    want = rule.get("daytime")
    return want is None or (is_day is not None and bool(is_day) == want)


def matches(rule, slot, f):
    """True, False or None (unknown or not applicable) for an all-band rule."""
    if not in_part(rule, slot["sun_up"]):
        return None
    answers = [holds(t, f) for t in rule["any"]]
    return True if True in answers else None if None in answers else False


def disagrees(kind, status, grids):
    """PropMon against the live feed on one band. grids: [(receivers, DX stations)].
    'poor': rated POOR, yet two or more grids each heard DX.
    'good': rated GOOD, yet nobody heard any DX, with two or more receivers listening."""
    if status != kind:
        return None
    listening = [dx for rx, dx in grids if rx]
    if kind == "poor":
        return None if len(listening) < 2 else sum(dx >= DX_MIN for dx in listening) >= 2
    return None if sum(rx for rx, _ in grids) < 2 else not any(listening)


# ---------------------------------------------------------------------------
# Slots into windows
# ---------------------------------------------------------------------------

class Windows:
    """The latest window of each rule and band, extended slot by slot."""

    def __init__(self, conn):
        self.latest, self.dirty = {}, set()
        for r in conn.execute("SELECT * FROM condition_windows WHERE id IN "
                              "(SELECT MAX(id) FROM condition_windows GROUP BY rule, band)"):
            self.latest[r["rule"], r["band"]] = dict(r, detail=json.loads(r["detail"] or "{}"))

    def add(self, conn, rule, band, ts, answer, values=()):
        if answer is None:
            return
        key = rule["id"], band
        w = self.latest.get(key)
        if not answer:
            if w:
                w["tail"] += 1
                self.dirty.add(key)
            return
        if w and parse(ts) - parse(w["last"]) <= timedelta(hours=rule["gap_hours"]):
            w.update(last=ts, matched=w["matched"] + 1, checked=w["checked"] + w["tail"] + 1, tail=0)
        else:
            self.save(conn)      # the finished window, before its place is taken
            w = self.latest[key] = {"rule": key[0], "band": band, "start": ts, "last": ts,
                                    "matched": 1, "checked": 1, "tail": 0, "detail": {}}
        for name, v in values:
            if v is not None:
                low, high = w["detail"].get(name, (v, v))
                w["detail"][name] = [min(low, v), max(high, v)]
        self.dirty.add(key)

    def save(self, conn):
        for key in self.dirty:
            w = self.latest[key]
            vals = [w[c] for c in ("rule", "band", "start", "last", "matched", "checked", "tail")] + [json.dumps(w["detail"])]
            if w.get("id"):
                conn.execute("UPDATE condition_windows SET rule=?, band=?, start=?, last=?, matched=?, checked=?, "
                             "tail=?, detail=? WHERE id=?", vals + [w["id"]])
            else:
                w["id"] = conn.execute("INSERT INTO condition_windows (rule, band, start, last, matched, checked, "
                                       "tail, detail) VALUES (?,?,?,?,?,?,?,?)", vals).lastrowid
        self.dirty.clear()


def get_meta(conn, key):
    r = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return r["value"] if r else None


def set_meta(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def update(conn, rules):
    """Read the slots recorded since the last call, at most a week of them, and
    extend the windows. True while there is more to read. The caller commits, so
    a rebuild over a long history never holds up the recording for long."""
    if get_meta(conn, "conditions_rules") != signature(rules):
        conn.execute("DELETE FROM condition_windows")
        conn.execute("DELETE FROM meta WHERE key LIKE 'conditions_%'")
        set_meta(conn, "conditions_rules", signature(rules))
    wins, more = Windows(conn), False

    def pending(table, key):
        """(after, until) of the next unread piece of a table, or None."""
        done = get_meta(conn, key) or ""
        first = conn.execute(f"SELECT MIN(ts) AS ts FROM {table} WHERE ts > ?", (done,)).fetchone()["ts"]
        return first and (done, iso(parse(first) + CHUNK))

    general = [r for r in rules if "any" in r]
    todo = pending("slots", "conditions_slots")
    if todo:
        for s in conn.execute("SELECT ts, sfi, k_index, sun_up, inputs FROM slots WHERE ts > ? AND ts <= ? ORDER BY ts",
                              todo).fetchall():
            f = facts(s)
            values = [(k, f[k]) for k in ("sfi", "k", "g", "r", "s")]
            for r in general:
                wins.add(conn, r, "", s["ts"], matches(r, s, f), values)
            set_to = s["ts"]
        set_meta(conn, "conditions_slots", set_to)
        more = True

    # Disagreement needs the live feed, whose slot is written ten minutes later.
    paired = [r for r in rules if "disagree" in r]
    todo = pending("feed_slots", "conditions_feed")
    if todo and paired:
        ratings, grids = {}, {}
        for r in conn.execute("SELECT ts, band, propmon_status, propmon_tod FROM band_slots WHERE ts > ? AND ts <= ?", todo):
            ratings[r["ts"], r["band"]] = r["propmon_status"], r["propmon_tod"] and r["propmon_tod"] == "day"
        for r in conn.execute("SELECT ts, band, receivers, d3 + d4 AS dx FROM grid_band_slots WHERE ts > ? AND ts <= ?", todo):
            grids.setdefault((r["ts"], r["band"]), []).append((r["receivers"], r["dx"]))
        for s in conn.execute("SELECT ts, coverage FROM feed_slots WHERE ts > ? AND ts <= ? ORDER BY ts", todo).fetchall():
            for r in paired if (s["coverage"] or 0) >= 1 else ():
                for band in r["bands"]:
                    key = s["ts"], band
                    status, is_day = ratings.get(key, (None, None))
                    if in_part(r, is_day):
                        wins.add(conn, r, band, s["ts"], disagrees(r["disagree"], status, grids.get(key, [])))
            set_to = s["ts"]
        set_meta(conn, "conditions_feed", set_to)
        more = True
    wins.save(conn)
    return more


# ---------------------------------------------------------------------------
# For the page and the suggestions
# ---------------------------------------------------------------------------

def query(conn, rules, now, days):
    """Windows still open or ending in the last `days`, newest first. Those with
    fewer matching slots than the rule's min_slots are left out as noise."""
    by_id, out = {r["id"]: r for r in rules}, []
    for w in conn.execute("SELECT * FROM condition_windows WHERE last >= ? ORDER BY start DESC, rule, id",
                          (iso(now - timedelta(days=days)),)):
        r = by_id.get(w["rule"])
        if r and w["matched"] >= r.get("min_slots", 1):
            out.append({"rule": w["rule"], "title": r["title"], "disagree": r.get("disagree"), "daytime": r.get("daytime"), "band": w["band"], "start": w["start"], "last": w["last"],
                        "matched": w["matched"], "checked": w["checked"], "detail": json.loads(w["detail"] or "{}"),
                        "open": now - parse(w["last"]) <= timedelta(hours=r["gap_hours"])})
    return sorted(out, key=lambda w: not w["open"])
