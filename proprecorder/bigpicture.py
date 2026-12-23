"""
The Big picture tab (HSA-051): what the bands have been doing, in plain words
=============================================================================

PropMon says what the bands should be doing now; the Accuracy tab says whether
it was right. This tells the operator what has actually been heard, and what
that means at the radio. It describes; it does not forecast.

The words come from fixed rules, not from an AI: the same numbers feed the
sentences and the charts, so the two can't disagree, and every statement says
how strong its evidence is. Pure functions on rows already read, so the rules
can be tested.

"DX heard" in a quarter hour: two or more of the feed's grids each heard
DX_MIN stations or more at 4,000 km and beyond. Quarter hours with fewer than
two grids listening on the band are left out: nobody listening is not "closed".

The scoreboard compares PropMon and HamQSL with the same sweeps.
"""

from datetime import datetime, timedelta, timezone

BANDS = ["10m", "12m", "15m", "17m", "20m", "30m", "40m", "80m"]
HIGH = BANDS[:5]                # where solar flux matters most
DX_MIN = 3
OPEN, PARTLY = 0.8, 0.3         # share of quarter hours with DX: open / part of the time / mostly closed
MIN_HOUR = 5                    # quarter hours needed to colour one square
MIN_PART = 20                   # ... to say anything about a band by day or after dark
CHANGE = 0.15                   # a smaller change in share is not called a change
SFI_CHANGE = 10
RATING = {"poor": 0, "fair": 1, "good": 2}


def parse(ts):
    d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Wording
# ---------------------------------------------------------------------------

def names(items, last="and"):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + f" {last} " + items[-1] if items else ""


def by_freq(bands, low_first=True):
    return sorted(bands, key=lambda b: int(b[:-1]), reverse=low_first)


def hour(h):
    h %= 24
    return "midnight" if h == 0 else "noon" if h == 12 else f"{h % 12 or 12} {'AM' if h < 12 else 'PM'}"


def pct(x):
    return round(100 * x)


def spread(values):
    a, b = pct(min(values)), pct(max(values))
    return f"{a}%" if a == b else f"{a}–{b}%"


def rng(a, b):
    a, b = (int(v) if float(v).is_integer() else v for v in (a, b))
    return f"{a}" if a == b else f"{a}–{b}"


def evidence(cells):
    """How far to trust a statement about the feed: its weakest band decides."""
    slots, days = min(c["n"] for c in cells), min(c["days"] for c in cells)
    return "strong" if slots >= 100 and days >= 5 else "moderate" if slots >= 40 and days >= 3 else "thin"


# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------

def tally(rows, tz):
    """{(band, local hour): [judged, with DX, set of days]} from (ts, band, grids listening, grids with DX)."""
    out = {}
    for ts, band, listening, hits, *_ in rows:
        if listening < 2:
            continue
        t = (parse(ts) - timedelta(minutes=8)).astimezone(tz)     # the middle of the quarter hour
        c = out.setdefault((band, t.hour), [0, 0, set()])
        c[0] += 1
        c[1] += hits >= 2
        c[2].add(t.date())
    return out


def one_night(date, h):
    """The hours after midnight belong to the evening before, so a night counts once."""
    return date - timedelta(days=1) if h < 12 else date


def part(table, band, hours, night=False):
    cells = [(h, table[band, h]) for h in hours if (band, h) in table]
    n, hit = sum(c[0] for _, c in cells), sum(c[1] for _, c in cells)
    days = {one_night(d, h) if night else d for h, c in cells for d in c[2]}
    return {"band": band, "n": n, "share": hit / n if n else None, "days": len(days)}


def poor_but_open(rows, tz):
    """{(band, by day?): cell} over the slots PropMon rated POOR. Day is PropMon's own for
    the band, as on the Accuracy tab. rows end with PropMon's rating and time of day."""
    out = {}
    for ts, band, listening, hits, status, tod in rows:
        if status != "poor" or not tod or listening < 2:
            continue
        t = (parse(ts) - timedelta(minutes=8)).astimezone(tz)
        c = out.setdefault((band, tod == "day"), [0, 0, set()])
        c[0] += 1
        c[1] += hits >= 2
        c[2].add(t.date() if tod == "day" else one_night(t.date(), t.hour))
    return {k: {"band": k[0], "n": n, "share": hit / n, "days": len(days)} for k, (n, hit, days) in out.items()}


def parts(sunrise, sunset, tz):
    """(daytime hours, hours after dark): whole local hours, an hour clear of sunrise and sunset."""
    def hours(a, b):
        a, b = a.astimezone(tz), b.astimezone(tz)
        first = a.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1 if a.minute or a.second else 0)
        n = int((b - first) / timedelta(hours=1))
        return [(first.hour + i) % 24 for i in range(max(0, n))]
    while sunset < sunrise:
        sunset += timedelta(days=1)
    h = timedelta(hours=1)
    return hours(sunrise + h, sunset - h), hours(sunset + h, sunrise + 23 * h)


def closes(table, band, day_hours):
    """The local hour at which a band open all day stops being open, or None if it doesn't close."""
    if not day_hours:
        return None
    for i in range(1, 18):
        h = (day_hours[-1] + i) % 24
        c = table.get((band, h))
        if not c or c[0] < 2 * MIN_HOUR or len(c[2]) < 3:
            return None
        if c[1] / c[0] < 0.5:
            return h
    return None


# ---------------------------------------------------------------------------
# The sentences
# ---------------------------------------------------------------------------

def conditions_text(sfi, k):
    if not sfi:
        return "No solar data was recorded in this period."
    mid = sorted(sfi)[len(sfi) // 2]
    flux = "Low" if mid <= 105 else "High" if mid >= 150 else "Moderate"
    if (max(sfi) > 105) if flux == "Low" else (min(sfi) < 150) if flux == "High" else (min(sfi) <= 105 or max(sfi) >= 150):
        flux = f"Mostly {flux.lower()}"
    text = f"{flux} solar flux (SFI {rng(min(sfi), max(sfi))})"
    if k:
        top = max(k)
        text += (" and a quiet magnetic field" if top < 3 else " and a mostly quiet magnetic field" if top < 4
                 else " and a disturbed magnetic field at times") + f" (K up to {rng(top, top)})."
        return text
    return text + "."


def picture(rows, before, slots, slots_before, sweeps, windows, sunrise, sunset, tz, detail_since, now):
    """Everything the tab shows. rows/before: this period's and the previous period's
    (ts, band, grids listening, grids with DX, PropMon's rating, its time of day); slots: (sfi, k)."""
    table, old = tally(rows, tz), tally(before, tz)
    day, dark = parts(sunrise, sunset, tz)
    sfi, k = [s for s, _ in slots if s and s >= 50], [x for _, x in slots if x is not None]
    by_day = {b: part(table, b, day) for b in BANDS}
    by_night = {b: part(table, b, dark, night=True) for b in BANDS}
    known = {b: c for b, c in by_day.items() if c["n"] >= MIN_PART}
    night = {b: c for b, c in by_night.items() if c["n"] >= MIN_PART}
    opened = by_freq(b for b in known if known[b]["share"] >= OPEN)
    partly = by_freq(b for b in known if PARTLY <= known[b]["share"] < OPEN and b in HIGH + ["30m"])
    shut = by_freq(b for b in known if known[b]["share"] < PARTLY and b in HIGH)
    lit = by_freq(b for b in night if night[b]["share"] >= OPEN)
    dim = by_freq(b for b in night if 0.5 <= night[b]["share"] < OPEN)
    span = f"{hour(day[0])} to {hour(day[-1] + 1)}" if day else ""
    dark_span = f"{hour(dark[0])} to {hour(dark[-1] + 1)}" if dark else ""
    points, unknown = [], []

    def say(head, text, level, cells=None):
        points.append({"head": head, "text": text, "evidence": level or evidence(cells)})

    # In short
    low = bool(sfi) and sorted(sfi)[len(sfi) // 2] <= 105
    if not known and not night:
        short = "Not enough was recorded in this period to say anything useful."
    else:
        bits = []
        if opened:
            bits.append((f"Despite the low solar flux, {names(opened)} still {'carries' if len(opened) == 1 else 'carry'}"
                         if low and set(opened) & {"10m", "12m", "15m", "17m"} else f"By day, {names(opened)} {'carries' if len(opened) == 1 else 'carry'}")
                        + " DX nearly all day on FT8.")
        if partly:
            bits.append(f"{names(partly)} {'does' if len(partly) == 1 else 'do'} so only part of the time." if opened
                        else f"By day, {names(partly)} {'carries' if len(partly) == 1 else 'carry'} DX part of the time on FT8.")
        if shut:
            bits.append(f"{names(shut)} {'is' if len(shut) == 1 else 'are'} mostly closed.")
        if lit:
            bits.append(f"After dark, {names(lit)} {'is' if len(lit) == 1 else 'are'} the best for DX.")
        elif dim:
            bits.append(f"After dark, {names(dim)} {'carries' if len(dim) == 1 else 'carry'} DX more often than not.")
        short = " ".join(bits) or "No band carried DX reliably, by day or after dark."

    # What it means for you
    if opened:
        say(f"By day ({span})", f"Start on {names(opened, 'or')}. Stations near you heard DX there {spread([known[b]['share'] for b in opened])} of the time.",
            None, [known[b] for b in opened])
    if partly:
        say("Worth a quick FT8 look by day", "DX was heard " + names(f"{pct(known[b]['share'])}% of the time on {b}" for b in partly) + ".",
            None, [known[b] for b in partly])
    if shut:
        say("Not much to expect by day", "DX was heard only " + names(f"{pct(known[b]['share'])}% of the time on {b}" for b in shut) + ".",
            None, [known[b] for b in shut])

    wrong = {}
    for (b, is_day), c in poor_but_open(rows, tz).items():
        if b in HIGH and c["n"] >= MIN_PART and c["share"] >= OPEN:
            wrong.setdefault(is_day, []).append(c)
    for is_day, cells in sorted(wrong.items(), reverse=True):
        bands = by_freq(c["band"] for c in cells)
        ft8 = [(b, *score(sweeps, b, "FT8", is_day, day)) for b in bands]
        mine = names(f"{dx} of {n} on {b}" for b, dx, n in ft8 if n)
        say(f"Don't write off {names(bands, 'or')} {'by day' if is_day else 'from dusk to dawn'} when PropMon says POOR",
            f"Stations near you still heard DX {spread([c['share'] for c in cells])} of the time it said so."
            + (f" Your own FT8 checks heard DX {mine}." if mine and is_day else ""), None, cells)

    ssb = {b: [s for s in sweeps if s["band"] == b and s["mode"] == "SSB" and not s["inferred"]] for b in BANDS if b != "30m"}
    ssb = {b: (sum(s["heard"] == "DX" for s in v), len(v)) for b, v in ssb.items() if v}
    if ssb:
        some, none = by_freq(b for b in ssb if ssb[b][0]), by_freq(b for b in ssb if not ssb[b][0])
        text = "You heard DX in " + names(f"{ssb[b][0]} of {ssb[b][1]}{' checks' if b == some[0] else ''} on {b}" for b in some) + "." if some else ""
        if none:
            text += (" None" if some else "You heard no DX") + " on " + names(f"{b} ({ssb[b][1]})" for b in none) + "."
        fewest = min(n for _, n in ssb.values())
        say("On SSB", text.strip(), "moderate" if fewest >= 5 else "thin")
    else:
        unknown.append("How SSB is doing: you did not listen on SSB in this period, and the charts are nearly all FT8.")

    if lit:
        ends = {b: closes(table, b, day) for b in opened}
        fading = {}
        for b in opened:
            if ends[b] is not None and b not in lit:
                fading.setdefault(ends[b], []).append(b)
        say(f"After dark ({dark_span})", f"{names(lit)} carried DX {spread([night[b]['share'] for b in lit])} of the time."
            + (" " + names(f"{b} did {pct(night[b]['share'])}%" for b in dim) + " of the time." if dim else "")
            + (" " + names(f"{names(bs)} {'fades' if len(bs) == 1 else 'fade'} around {hour(h)}"
                           for h, bs in sorted(fading.items(), key=lambda x: (x[0] - day[-1]) % 24)) + "." if fading else ""),
            None, [night[b] for b in lit + dim])

    # What changed
    was, changed = {b: part(old, b, day) for b in BANDS}, []
    both = [b for b in known if was[b]["n"] >= MIN_PART]
    sfi_was = [s for s, _ in slots_before if s and s >= 50]
    mid = lambda v: sorted(v)[len(v) // 2]
    shift = bool(sfi and sfi_was) and abs(mid(sfi) - mid(sfi_was)) >= SFI_CHANGE
    down = by_freq(b for b in both if known[b]["share"] - was[b]["share"] <= -CHANGE)
    up = by_freq(b for b in both if known[b]["share"] - was[b]["share"] >= CHANGE)
    if not both:
        change = "There is no earlier period to compare with yet."
    else:
        text = [f"SFI went from {rng(min(sfi_was), max(sfi_was))} to {rng(min(sfi), max(sfi))}."] if shift else []
        for bands, verb in ((down, "less"), (up, "more")):
            if bands:
                text.append(f"By day, DX was heard {verb} often on " + names(f"{b} ({pct(was[b]['share'])}% to {pct(known[b]['share'])}%)" for b in bands) + ".")
        rest = by_freq(b for b in both if b not in down + up)
        if down or up:
            text += [f"{names(rest)} stayed about the same."] if rest else []
            changed = [{"band": b, "was": pct(was[b]["share"]), "now": pct(known[b]["share"])} for b in BANDS if b in both]
        else:
            text.append("The daytime bands behaved much as in the period before.")
        if min(was[b]["days"] for b in both) < 3:
            text.append("The earlier period has less than three days of data, so take this as a first hint.")
        change = " ".join(text)

    # What we don't know
    quiet = by_freq(b for b in BANDS if b not in known)
    if quiet:
        unknown.append(f"{names(quiet)} by day: too little was recorded to judge.")
    spells = {w["start"] for w in windows if w["rule"] == "low-sfi"}
    if low and len(spells) < 3:
        unknown.append("Whether this is typical of low solar flux: "
                       + ("no quiet low-flux spell", "only one such spell", "only two such spells")[len(spells)]
                       + (" have" if len(spells) == 2 else " has") + " been recorded.")
    if not detail_since or now - parse(detail_since) < timedelta(days=21):
        unknown.append("Which parts of the world each band reaches: that count started only recently.")

    marks = {}
    for s in sweeps:
        if s["mode"] == "SSB" and not s["inferred"]:
            key = s["band"], parse(s["ts"]).astimezone(tz).hour
            marks[key] = marks.get(key, False) or s["heard"] == "DX"
    grid = [{"band": b, "hours": [[c[0], pct(c[1] / c[0]) if c[0] >= MIN_HOUR else None, marks.get((b, h))]
                                  for h in range(24) for c in [table.get((b, h), (0, 0))]]} for b in BANDS]
    return {"conditions": conditions_text(sfi, k), "short": short, "points": points, "change": change,
            "unknown": unknown, "grid": grid, "changed": changed}


def score(sweeps, band, mode, is_day, day_hours):
    """(checks with DX, checks) among the sweeps marked with their local hour."""
    mine = [s for s in sweeps if s["band"] == band and s["mode"] == mode and not s["inferred"] and (s["hour"] in day_hours) == is_day]
    return sum(s["heard"] == "DX" for s in mine), len(mine)


# ---------------------------------------------------------------------------
# Scoreboard: PropMon and HamQSL against the same sweeps
# ---------------------------------------------------------------------------

PAIR_WITHIN = timedelta(minutes=45)


def verdicts(sweeps):
    """[(ts, band, rating the sweep supports)]. FT8 and SSB on one band within 45
    minutes are judged together. GOOD = DX on SSB; FAIR = North America on SSB, or
    DX on FT8 only; POOR = less. A check that leaves two ratings possible (FT8
    alone, or 'nothing on SSB' without FT8) is left out, and so is 30m: without
    phone it can't show GOOD."""
    todo = sorted((s for s in sweeps if s["band"] != "30m" and s["mode"] in ("FT8", "SSB")), key=lambda s: s["ts"])
    used, out = set(), []
    for i, s in enumerate(todo):
        if i in used:
            continue
        near = [j for j in range(i + 1, len(todo)) if j not in used and todo[j]["band"] == s["band"]
                and todo[j]["mode"] != s["mode"] and parse(todo[j]["ts"]) - parse(s["ts"]) <= PAIR_WITHIN]
        heard = {s["mode"]: s["heard"]}
        if near:
            used.add(near[0])
            heard[todo[near[0]]["mode"]] = todo[near[0]]["heard"]
        ssb, ft8 = heard.get("SSB"), heard.get("FT8")
        if ssb == "DX":
            rating = "good"
        elif ssb == "NA only":
            rating = "fair"
        elif ssb and (ft8 or s.get("inferred")):
            rating = "fair" if ft8 == "DX" else "poor"
        else:
            continue
        out.append((s["ts"], s["band"], rating))
    return out


def scoreboard(checks):
    """checks: [(band, sweep's rating, PropMon's, HamQSL's)], all three known."""
    def line(rows):
        one = lambda i: {"exact": sum(r[1] == r[i] for r in rows), "high": sum(RATING[r[i]] > RATING[r[1]] for r in rows),
                         "low": sum(RATING[r[i]] < RATING[r[1]] for r in rows)}
        return {"n": len(rows), "propmon": one(2), "hamqsl": one(3)}
    return {"all": line(checks), "bands": [dict(line(rows), band=b) for b in BANDS for rows in [[c for c in checks if c[0] == b]] if rows]}


def scoreboard_text(total):
    n, p, h = total["n"], total["propmon"]["exact"], total["hamqsl"]["exact"]
    if n < 20:
        return None
    lead = ("PropMon and HamQSL are about level" if abs(p - h) <= max(2, n * 0.05)
            else f"{'PropMon' if p > h else 'HamQSL'} is ahead")
    return f"{lead}: PropMon's rating matched {p} of your {n} full checks, HamQSL's {h}."
