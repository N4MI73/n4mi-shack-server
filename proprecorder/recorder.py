"""
Propagation Recorder -- N4MI
============================

Long-term observation of what is actually heard from and near EM83, next to
PropMon's ratings, for tuning PropMon and for quarterly reviews of its model.
(Started 2026-11-07 as a temporary comparison; permanent since 2026-12-20,
HSA-043.) It only observes: PropMon never reads from it.

Every 15 minutes it records, per band:
  - PropMon's rating and time of day      (GET <PROPMON_URL>/api/v2/conditions),
    with the model version and every model input for the slot
  - HamQSL's global day/night rating       (hamqsl.com/solarxml.php)
  - What was actually heard, from PSKReporter: every reception report made by
    receivers in the home grid during the last 15 minutes (one query), counted
    as unique senders per band in distance bands, by mode and by region, with
    the receivers that reported, plus MYCALL's own reports
  - The same counts from a live PSKReporter feed (MQTT) for receivers in the
    home grid and nearby ones (FEED_GRIDS) -- see feed.py

It also keeps Dan's manual band sweeps and a station log (antenna changes,
outages), entered on its web page.

Design notes:
  - Python standard library only, except paho-mqtt for the feed. Without it
    the recorder runs and logs that the feed is off.
  - A failed source is stored as NULL, never as zero, so "no data" can't be
    mistaken for "band dead". slots.quality lists what was wrong with a slot.
  - The baseline is collected the same way in all conditions. Condition windows
    (conditions.py: low SFI, storms, PropMon against what was heard) only label
    it, in a thread of their own, so a fault there can't cost a recording.
  - Distances are kept as a histogram per band (unique senders in 0-1000,
    1000-2000, 2000-4000, 4000-8000 and 8000+ km), so the "DX" line can be
    moved later. DX is 4000 km and beyond by default (DX_KM): that leaves out
    the continental US, Canada, Mexico, the Caribbean and Central America.
  - Counting is in counts.py, regions in regions.json, the Suggested sweeps
    box in suggest.py, the Big picture tab's words in bigpicture.py, and
    sweep_rules.json (which also holds the condition rules).
  - PSKReporter asks for queries no more often than every 5 minutes; this
    makes one every 15. Set PSKR_APPCONTACT (an email) so its operator can
    reach you if he needs to -- optional, left blank by default.
  - LAN only, no login, like the other shack apps.
"""

import csv
import io
import json
import logging
import math
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import bigpicture                       # noqa: E402  (these sit next to this file)
import conditions                       # noqa: E402
from counts import BandCount, Regions   # noqa: E402
from suggest import parse as parse_ts, suggest   # noqa: E402

# ---------------------------------------------------------------------------
# Settings (environment variables)
# ---------------------------------------------------------------------------

PORT = int(os.environ.get("PORT", "8088"))
DB_PATH = os.environ.get("DB_PATH", "/data/proprecorder.db")
PROPMON_URL = os.environ.get("PROPMON_URL", "http://192.168.6.29:8076").rstrip("/")
GRID = os.environ.get("GRID", "EM83")
MYCALL = os.environ.get("MYCALL", "N4MI").upper()
HOME_TZ = os.environ.get("HOME_TZ", "America/New_York")    # for "by day" and clock times on the Big picture tab
SCOREBOARD_FROM = "2026-11-18"          # first full day of PropMon's current thresholds (model v3)
DX_KM = int(os.environ.get("DX_KM", "4000"))
PSKR_APPCONTACT = os.environ.get("PSKR_APPCONTACT", "").strip()
PSKR_RPTLIMIT = int(os.environ.get("PSKR_RPTLIMIT", "10000"))
FEED_ON = os.environ.get("FEED", "on").strip().lower() not in ("off", "0", "no", "false")
FEED_GRIDS = [g.strip().upper() for g in os.environ.get("FEED_GRIDS", "EM83,EM73,EM84,EM93,EM92").split(",")
              if len(g.strip()) == 4]
MQTT_HOST = os.environ.get("MQTT_HOST", "mqtt.pskreporter.info")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1884"))       # 1884 = MQTT over TLS
MQTT_TLS = os.environ.get("MQTT_TLS", "on").strip().lower() not in ("off", "0", "no", "false")
INTERVAL_MIN = 15
SETTLE_SEC = 60          # wait after each quarter hour so late reports arrive
HTTP_TIMEOUT = 30

HAMQSL_URL = "https://www.hamqsl.com/solarxml.php"
PSKR_URL = "https://retrieve.pskreporter.info/query"
USER_AGENT = "N4MI-PropRecorder/1.0"

BANDS = [  # name, low Hz, high Hz
    ("160m", 1_800_000, 2_000_000),
    ("80m", 3_500_000, 4_000_000),
    ("40m", 7_000_000, 7_300_000),
    ("30m", 10_100_000, 10_150_000),
    ("20m", 14_000_000, 14_350_000),
    ("17m", 18_068_000, 18_168_000),
    ("15m", 21_000_000, 21_450_000),
    ("12m", 24_890_000, 24_990_000),
    ("10m", 28_000_000, 29_700_000),
    ("6m", 50_000_000, 54_000_000),
]
BAND_NAMES = [b[0] for b in BANDS]
HAMQSL_GROUP = {"80m": "80m-40m", "40m": "80m-40m", "30m": "30m-20m", "20m": "30m-20m",
                "17m": "17m-15m", "15m": "17m-15m", "12m": "12m-10m", "10m": "12m-10m"}
DIST_BINS = [1000, 2000, 4000, 8000]   # km edges -> 5 bins: d0..d4
REGIONS = Regions(os.path.join(HERE, "regions.json"))
with open(os.path.join(HERE, "sweep_rules.json"), encoding="utf-8") as _f:
    SWEEP_RULES = json.load(_f)
CONVERT_REGIONS_FROM = "2026-12-20"    # sweeps since then use the new region names in their text

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("proprecorder")

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS slots (
    ts TEXT PRIMARY KEY,            -- end of the 15-min window, UTC ISO
    sfi INTEGER, k_index REAL, penalty REAL,
    propmon_source TEXT, propmon_updated TEXT, propmon_error TEXT,
    hamqsl_updated TEXT, hamqsl_error TEXT,
    sun_up INTEGER,                 -- 1 if the sun is up at EM83 (from PropMon)
    pskr_reports INTEGER, pskr_truncated INTEGER, pskr_error TEXT
);
CREATE TABLE IF NOT EXISTS band_slots (
    ts TEXT, band TEXT,
    propmon_status TEXT, propmon_tod TEXT,
    hamqsl_day TEXT, hamqsl_night TEXT,
    area_receivers INTEGER,         -- distinct EM83 receivers reporting this band
    area_senders INTEGER,           -- unique senders heard in EM83
    area_d0 INTEGER, area_d1 INTEGER, area_d2 INTEGER, area_d3 INTEGER, area_d4 INTEGER,
    area_maxkm INTEGER,
    area_cw INTEGER,                -- unique senders heard on CW
    own_senders INTEGER,            -- unique senders heard by MYCALL
    own_dx INTEGER,                 -- ... at DX_KM or more (at the time recorded)
    own_maxkm INTEGER,
    PRIMARY KEY (ts, band)
);
CREATE TABLE IF NOT EXISTS feed_slots (
    ts TEXT PRIMARY KEY,            -- end of the 15-min window, UTC ISO
    coverage REAL,                  -- share of the slot's spot window the live feed was up (0-1)
    spots INTEGER,                  -- spots counted for the feed grids
    grids TEXT,                     -- grid squares collected, comma-separated
    error TEXT
);
CREATE TABLE IF NOT EXISTS grid_band_slots (
    ts TEXT, grid TEXT, band TEXT,
    receivers INTEGER,              -- distinct receivers in this grid reporting this band
    senders INTEGER,                -- unique senders they heard
    d0 INTEGER, d1 INTEGER, d2 INTEGER, d3 INTEGER, d4 INTEGER,
    maxkm INTEGER,
    cw INTEGER,                     -- unique senders heard on CW
    PRIMARY KEY (ts, grid, band)
);
CREATE TABLE IF NOT EXISTS sweeps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,               -- UTC ISO, when Dan listened
    band TEXT NOT NULL, mode TEXT NOT NULL, heard TEXT NOT NULL,
    region TEXT, antenna TEXT, note TEXT,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS receivers (
    id INTEGER PRIMARY KEY,         -- the ids listed in the rx columns
    call TEXT NOT NULL, loc TEXT NOT NULL,
    first_ts TEXT, last_ts TEXT,
    UNIQUE (call, loc)
);
CREATE TABLE IF NOT EXISTS station_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,               -- UTC ISO, when the change took effect
    kind TEXT NOT NULL, note TEXT NOT NULL,
    created TEXT NOT NULL
);
"""

# Columns added after a table's first release (HSA-043, 2026-12-22). Added at
# startup when missing; older rows keep NULL ("not recorded then"). The earlier
# image still runs on the upgraded database, so a rollback needs no restore.
NEW_COLUMNS = {
    "slots": {
        "model_version": "TEXT",
        "inputs": "TEXT",           # JSON: PropMon v2 solar, geomagnetic, NOAA scales, sun
        "quality": "TEXT",          # comma-separated problems with this slot, '' = none
        "region_version": "TEXT",   # regions.json version used for this slot's counts
    },
    "band_slots": {
        "area_detail": "TEXT",      # JSON: unique senders per mode and region
        "own_detail": "TEXT",
        "area_rx": "TEXT",          # receivers.id list
    },
    "feed_slots": {"region_version": "TEXT"},
    "grid_band_slots": {"detail": "TEXT", "rx": "TEXT"},
    "sweeps": {
        "regions": "TEXT",          # comma-separated region ids heard
        "worked": "TEXT",           # ... of those, worked
        "act_na": "TEXT", "act_dx": "TEXT",     # FT8 activity: None/Light/Moderate/Heavy
        "act_all": "TEXT",          # SSB activity, one level
        "contest": "INTEGER",
        "inferred": "INTEGER",      # 1 = SSB not swept because FT8 showed nothing at all
        "suggestion": "TEXT",       # the suggestion it was started from; NULL = spontaneous
    },
}

_db_lock = threading.Lock()


def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    with _db_lock, db() as conn:
        conn.executescript(SCHEMA + conditions.SCHEMA)
        for table, cols in NEW_COLUMNS.items():
            have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            for name, kind in cols.items():
                if name not in have:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        mark_silent_feed(conn)
        convert_region_text(conn)


def mark_silent_feed(conn):
    """Correct slots stored before the feed noticed its own silences: no spots
    at all from any grid, yet full coverage. Those become coverage 0, and a
    full-coverage neighbour, caught at the edge of the silence, becomes 0.5."""
    silent = [r["ts"] for r in conn.execute("SELECT ts FROM feed_slots WHERE spots = 0 AND coverage = 1")]
    for ts in silent:
        conn.execute("UPDATE feed_slots SET coverage = 0, error = 'feed silent (marked later)' WHERE ts = ?", (ts,))
    for ts in silent:
        for side in (-INTERVAL_MIN, INTERVAL_MIN):
            conn.execute("UPDATE feed_slots SET coverage = 0.5, error = 'next to a feed silence (marked later)' "
                         "WHERE ts = ? AND coverage = 1 AND spots > 0",
                         (iso(parse_ts(ts) + timedelta(minutes=side)),))
    if silent:
        log.warning("Live feed: marked %d silent slots (%s to %s)", len(silent), min(silent), max(silent))


def regions_from_text(text):
    """Region ids named in a free-text sweep note, or None unless every name is known."""
    text = re.sub(r"\([^)]*\)", "", text or "")
    ids = []
    for name in (n.strip().lower() for n in text.split(",")):
        if not name:
            continue
        if name not in REGIONS.aliases:
            return None
        ids += [i for i in REGIONS.aliases[name] if i not in ids]
    return ids or None


def convert_region_text(conn):
    """Fill the region checkboxes from notes written before they existed. The
    text stays; notes with any unknown name are left for Dan. Entries from the
    new form (contest is 0 or 1, not NULL) are never touched."""
    rows = conn.execute("SELECT id, region FROM sweeps WHERE regions IS NULL AND region IS NOT NULL "
                        "AND contest IS NULL AND heard != 'Nothing' AND ts >= ?",
                        (CONVERT_REGIONS_FROM,)).fetchall()
    for r in rows:
        ids = regions_from_text(r["region"])
        if ids:
            conn.execute("UPDATE sweeps SET regions = ? WHERE id = ?", (",".join(ids), r["id"]))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_get(url, params=None):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return resp.read()


def short_error(e):
    # Never include URLs with query strings (appcontact) in stored errors.
    return f"{type(e).__name__}: {str(e)[:120]}".replace(PSKR_APPCONTACT or "\0", "***")


def grid_to_latlon(loc):
    """Centre of a Maidenhead locator (4, 6 or 8 characters). None if invalid."""
    if not loc:
        return None
    loc = loc.strip().upper()
    if len(loc) < 4 or len(loc) % 2:
        return None
    try:
        lon = (ord(loc[0]) - 65) * 20 - 180
        lat = (ord(loc[1]) - 65) * 10 - 90
        lon += int(loc[2]) * 2
        lat += int(loc[3])
        w, h = 2.0, 1.0
        if len(loc) >= 6:
            w, h = w / 24, h / 24
            lon += (ord(loc[4]) - 65) * w
            lat += (ord(loc[5]) - 65) * h
        if len(loc) >= 8:
            w, h = w / 10, h / 10
            lon += int(loc[6]) * w
            lat += int(loc[7]) * h
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            return None
        return lat + h / 2, lon + w / 2
    except (ValueError, IndexError):
        return None


def km_between(a, b):
    (la1, lo1), (la2, lo2) = a, b
    p1, p2 = math.radians(la1), math.radians(la2)
    dp, dl = p2 - p1, math.radians(lo2 - lo1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(h)))


def band_of(freq_hz):
    for name, lo, hi in BANDS:
        if lo <= freq_hz <= hi:
            return name
    return None


def dist_bin(km):
    for i, edge in enumerate(DIST_BINS):
        if km < edge:
            return i
    return len(DIST_BINS)


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

def fetch_propmon():
    data = json.loads(http_get(PROPMON_URL + "/api/v2/conditions"))
    if "bands" not in data:
        raise ValueError(data.get("error", "no bands in response"))
    return data


def parse_hamqsl(xml_bytes):
    """HamQSL calculated conditions: {group: {"day": "Good", "night": "Poor"}}."""
    root = ElementTree.fromstring(xml_bytes)
    sd = root.find("solardata")
    if sd is None:
        raise ValueError("no <solardata>")
    out = {}
    cc = sd.find("calculatedconditions")
    for b in (cc if cc is not None else []):
        name, when = b.get("name"), (b.get("time") or "").lower()
        if name and when in ("day", "night") and b.text:
            out.setdefault(name, {})[when] = b.text.strip().lower()
    upd = sd.findtext("updated")
    return out, (upd.strip() if upd else None)


def fetch_pskreporter(window_start, window_end):
    """One query: every reception report by receivers in GRID, covering the
    window. Returns (per-band aggregates, report count, truncated flag)."""
    lookback = int((datetime.now(timezone.utc) - window_start).total_seconds()) + 120
    params = {
        "receiverCallsign": GRID, "modify": "grid",
        "flowStartSeconds": -min(lookback, 86400),
        "rronly": 1, "rptlimit": PSKR_RPTLIMIT,
    }
    if PSKR_APPCONTACT:
        params["appcontact"] = PSKR_APPCONTACT
    root = ElementTree.fromstring(http_get(PSKR_URL, params))
    return aggregate_reports(root, window_start, window_end)


def aggregate_reports(root, window_start, window_end):
    t0, t1 = window_start.timestamp(), window_end.timestamp()
    reports = root.findall("receptionReport")
    truncated = len(reports) >= PSKR_RPTLIMIT
    agg = {b: BandCount() for b in BAND_NAMES}
    used = 0
    for r in reports:
        try:
            ts = int(r.get("flowStartSeconds", "0"))
            freq = int(float(r.get("frequency", "0")))
        except ValueError:
            continue
        if not (t0 <= ts < t1):
            continue
        band = band_of(freq)
        rx_loc = (r.get("receiverLocator") or "").upper()
        if band is None or not rx_loc.startswith(GRID.upper()):
            continue
        sender = (r.get("senderCallsign") or "").upper()
        receiver = (r.get("receiverCallsign") or "").upper()
        if not sender:
            continue
        used += 1
        a, b = grid_to_latlon(rx_loc), grid_to_latlon(r.get("senderLocator"))
        km = km_between(a, b) if (a and b) else None
        agg[band].add(sender, receiver, rx_loc, km, r.get("mode"), REGIONS.of(r.get("senderLocator"), b),
                      own=receiver.split("/")[0] == MYCALL)
    out = {}
    for band, c in agg.items():
        own_km = [k for k in c.own.values() if k >= 0]
        out[band] = {
            "area_receivers": len(c.receivers),
            "area_senders": len(c.senders),
            "bins": c.bins(dist_bin, len(DIST_BINS) + 1),
            "area_maxkm": c.maxkm(),
            "area_cw": len(c.cw),
            "own_senders": len(c.own),
            "own_dx": sum(1 for k in own_km if k >= DX_KM),
            "own_maxkm": int(max(own_km, default=0)),
            "area_detail": c.detail(),
            "own_detail": c.own_detail(),
            "who": dict(c.receivers),
        }
    return out, used, truncated


# ---------------------------------------------------------------------------
# One recording cycle
# ---------------------------------------------------------------------------

def model_inputs(pm):
    """Everything a future rating model might want to replay, from PropMon v2."""
    geo, scales = pm.get("geomagnetic") or {}, pm.get("noaa_scales") or {}
    return json.dumps({
        "solar": pm.get("solar"),
        "recovery_active": geo.get("recovery_active"), "recovery_ends": geo.get("recovery_ends"),
        "kp_recent": [[k.get("time"), k.get("kp")] for k in geo.get("kp_recent") or []],
        "noaa": {k: scales.get(k) for k in ("current", "past_24h")},
        "sun": pm.get("sun"), "period": pm.get("period"),
    }, separators=(",", ":"))


def receiver_ids(conn, who, ts):
    """Comma-separated receivers.id list for {callsign: locator}."""
    ids = []
    for call, loc in sorted(who.items()):
        conn.execute("INSERT INTO receivers (call, loc, first_ts, last_ts) VALUES (?,?,?,?) "
                     "ON CONFLICT (call, loc) DO UPDATE SET last_ts = MAX(last_ts, excluded.last_ts)",
                     (call, loc, ts, ts))
        ids.append(conn.execute("SELECT id FROM receivers WHERE call = ? AND loc = ?", (call, loc)).fetchone()["id"])
    return ",".join(str(i) for i in sorted(ids))


def record_slot(slot_end):
    window_start = slot_end - timedelta(minutes=INTERVAL_MIN)
    row = {"ts": iso(slot_end), "region_version": REGIONS.version}
    who, quality = {}, []
    bands = {b: {} for b in BAND_NAMES}

    try:
        pm = fetch_propmon()
        solar = pm.get("solar") or {}
        row.update(sfi=solar.get("sfi"), k_index=solar.get("k_index"),
                   penalty=(pm.get("geomagnetic") or {}).get("penalty"),
                   propmon_source=pm.get("source"), propmon_updated=pm.get("updated"),
                   model_version=pm.get("model_version"))
        usable = (pm.get("ratings_available") is not False and pm.get("source") != "noaa"
                  and pm.get("summary") != "Data unavailable")
        for b in pm.get("bands", []):
            if b.get("band") in bands and usable:
                bands[b["band"]].update(propmon_status=b.get("status"), propmon_tod=b.get("tod"))
        if not usable:
            row["propmon_error"] = "PropMon: ratings unavailable"
            quality.append("ratings_unavailable")
        sun = pm.get("sun") or {}
        if sun.get("sunrise") and sun.get("sunset"):
            row["sun_up"] = int(sun["sunrise"] <= iso(slot_end) < sun["sunset"])
        try:    # on its own, so a change in one of these fields can't cost the ratings
            row["inputs"] = model_inputs(pm)
        except Exception as e:
            quality.append("inputs_error")
            log.warning("PropMon inputs not stored: %s", short_error(e))
    except Exception as e:
        row["propmon_error"] = short_error(e)
        quality.append("propmon_missing")
        log.warning("PropMon fetch failed: %s", e)

    try:
        groups, upd = parse_hamqsl(http_get(HAMQSL_URL))
        row["hamqsl_updated"] = upd
        for b, g in HAMQSL_GROUP.items():
            if g in groups:
                bands[b].update(hamqsl_day=groups[g].get("day"), hamqsl_night=groups[g].get("night"))
    except Exception as e:
        row["hamqsl_error"] = short_error(e)
        quality.append("hamqsl_missing")
        log.warning("HamQSL fetch failed: %s", e)

    try:
        agg, used, truncated = fetch_pskreporter(window_start, slot_end)
        row.update(pskr_reports=used, pskr_truncated=int(truncated))
        if truncated:
            quality.append("pskr_truncated")
        for b, a in agg.items():
            bands[b].update(
                area_receivers=a["area_receivers"], area_senders=a["area_senders"],
                area_d0=a["bins"][0], area_d1=a["bins"][1], area_d2=a["bins"][2],
                area_d3=a["bins"][3], area_d4=a["bins"][4], area_maxkm=a["area_maxkm"],
                area_cw=a["area_cw"], own_senders=a["own_senders"],
                own_dx=a["own_dx"], own_maxkm=a["own_maxkm"],
                area_detail=a["area_detail"], own_detail=a["own_detail"])
            who[b] = a["who"]
    except Exception as e:
        row["pskr_error"] = short_error(e)
        quality.append("pskr_missing")
        log.warning("PSKReporter fetch failed: %s", short_error(e))

    row["quality"] = ",".join(quality)
    # A value of an unexpected shape becomes NULL rather than losing the whole slot.
    for r in (row, *bands.values()):
        for k, v in r.items():
            if isinstance(v, (dict, list)):
                r[k] = None
    with _db_lock, db() as conn:
        cols = list(row)
        conn.execute(f"INSERT OR REPLACE INTO slots ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                     [row[c] for c in cols])
        for b, vals in bands.items():
            vals = dict(vals, ts=row["ts"], band=b)
            if b in who:
                vals["area_rx"] = receiver_ids(conn, who[b], row["ts"])
            cols = list(vals)
            conn.execute(f"INSERT OR REPLACE INTO band_slots ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                         [vals[c] for c in cols])
    log.info("Recorded %s: SFI=%s K=%s pskr=%s%s", row["ts"], row.get("sfi"), row.get("k_index"),
             row.get("pskr_reports"), " (truncated)" if row.get("pskr_truncated") else "")


def next_slot_end(now):
    minute = (now.minute // INTERVAL_MIN + 1) * INTERVAL_MIN
    base = now.replace(minute=0, second=0, microsecond=0)
    return base + timedelta(minutes=minute)


def recorder_loop():
    while True:
        now = datetime.now(timezone.utc)
        slot_end = next_slot_end(now)
        wait = (slot_end - now).total_seconds() + SETTLE_SEC
        time.sleep(max(1, wait))
        try:
            record_slot(slot_end)
        except Exception:
            log.exception("Recording cycle failed")


# ---------------------------------------------------------------------------
# Live feed (HSA-039): write finished 15-minute slots
# ---------------------------------------------------------------------------

FEED = None


def write_feed_slot(feed, start, now=None):
    rows, spots, cov = feed.take(start, now)
    ts = iso(datetime.fromtimestamp(start + INTERVAL_MIN * 60, timezone.utc))
    with _db_lock, db() as conn:
        error = None if cov >= 1 else (feed.last_error or "feed silent")
        conn.execute("INSERT OR REPLACE INTO feed_slots (ts, coverage, spots, grids, error, region_version) "
                     "VALUES (?,?,?,?,?,?)", (ts, cov, spots, ",".join(feed.grids), error, REGIONS.version))
        if cov > 0:
            # Every grid and band gets a row (zero = nothing reported), so a
            # quiet band can be told apart from a slot the feed missed.
            for grid in feed.grids:
                for band in BAND_NAMES:
                    a = rows.get(grid, {}).get(band)
                    bins = a["bins"] if a else [0] * (len(DIST_BINS) + 1)
                    conn.execute(
                        "INSERT OR REPLACE INTO grid_band_slots (ts, grid, band, receivers, senders, "
                        "d0, d1, d2, d3, d4, maxkm, cw, detail, rx) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (ts, grid, band, a["receivers"] if a else 0, a["senders"] if a else 0,
                         *bins, a["maxkm"] if a else 0, a["cw"] if a else 0,
                         a["detail"] if a else "{}", receiver_ids(conn, a["who"], ts) if a else ""))
    return ts, spots, cov


def feed_flush_loop(feed):
    """Every minute, write the slots whose spot window has closed. Starts with
    the first slot that begins after startup (earlier ones are incomplete)."""
    interval = INTERVAL_MIN * 60
    next_start = int(time.time()) // interval * interval + interval
    while True:
        time.sleep(60)
        try:
            last = feed.last_ready()
            while next_start <= last:
                try:
                    ts, spots, cov = write_feed_slot(feed, next_start)
                    log.info("Live feed %s: %d spots, coverage %.0f%%", ts, spots, cov * 100)
                except Exception:
                    # The slot's spots were already taken from memory, so a retry
                    # would store zeros that look like a quiet band. Skip it: a
                    # missing slot reads as "unknown", not as "nothing heard".
                    log.exception("Live feed: could not write the slot starting %s; skipped", next_start)
                next_start += interval
            feed.discard_before(next_start)
        except Exception:
            log.exception("Live feed flush failed")


def start_feed():
    global FEED
    if not FEED_ON or not FEED_GRIDS:
        log.info("Live feed off")
        return
    try:
        from feed import GridFeed
        FEED = GridFeed(FEED_GRIDS, band_of, grid_to_latlon, km_between, dist_bin, len(DIST_BINS) + 1,
                        REGIONS.of, interval_sec=INTERVAL_MIN * 60, host=MQTT_HOST, port=MQTT_PORT, tls=MQTT_TLS)
        FEED.start()
    except Exception as e:   # missing paho, TLS setup, anything: the recorder keeps running
        FEED = None
        log.warning("Live feed off: %s", e)
        return
    threading.Thread(target=feed_flush_loop, args=(FEED,), daemon=True).start()


# ---------------------------------------------------------------------------
# Condition windows (HSA-004)
# ---------------------------------------------------------------------------

def update_conditions():
    more = True
    while more:      # a week of slots at a time, so a recording never waits long
        with _db_lock, db() as conn:
            more = conditions.update(conn, SWEEP_RULES["conditions"])


def conditions_loop():
    while True:
        try:
            update_conditions()
        except Exception:
            log.exception("Condition windows not updated")
        time.sleep(300)


# ---------------------------------------------------------------------------
# Web
# ---------------------------------------------------------------------------

SWEEP_MODES = {"SSB", "FT8", "CW"}   # form offers SSB and FT8 (Dan, 2026-11-07); CW still accepted
SWEEP_HEARD = {"DX", "NA only", "Nothing"}
ACTIVITY = ("None", "Light", "Moderate", "Heavy")
WARC_BANDS = {"30m", "17m", "12m"}   # no contests there
LOG_KINDS = ("Antenna", "Amplifier", "Receiver", "Outage", "Other")

# Columns the page needs; the JSON columns stay out of it to keep it quick.
PAGE_SLOT_COLS = ("ts, sfi, k_index, penalty, propmon_error, hamqsl_error, sun_up, pskr_reports, "
                  "pskr_truncated, pskr_error, model_version, quality")
PAGE_BAND_COLS = ("ts, band, propmon_status, propmon_tod, hamqsl_day, hamqsl_night, area_receivers, area_senders, "
                  "area_d0, area_d1, area_d2, area_d3, area_d4, area_maxkm, area_cw, own_senders, own_dx, own_maxkm")


def query_data(days):
    since = iso(datetime.now(timezone.utc) - timedelta(days=days))
    with db() as conn:
        slots = [dict(r) for r in conn.execute(f"SELECT {PAGE_SLOT_COLS} FROM slots WHERE ts >= ? ORDER BY ts", (since,))]
        bands = [dict(r) for r in conn.execute(f"SELECT {PAGE_BAND_COLS} FROM band_slots WHERE ts >= ? ORDER BY ts", (since,))]
        sweeps = [dict(r) for r in conn.execute("SELECT * FROM sweeps WHERE ts >= ? ORDER BY ts", (since,))]
        last_feed = conn.execute("SELECT * FROM feed_slots ORDER BY ts DESC LIMIT 1").fetchone()
    feed = dict(FEED.status()) if FEED else {"grids": [], "connected": False, "error": "off"}
    feed["last_slot"] = dict(last_feed) if last_feed else None
    return {"slots": slots, "bands": bands, "sweeps": sweeps, "feed": feed,
            "settings": {"grid": GRID, "mycall": MYCALL, "dx_km": DX_KM,
                         "dist_bins": DIST_BINS, "band_names": BAND_NAMES}}


def query_sweeps(days):
    """Recent sweeps, newest first, each with PropMon's rating from the nearest
    recorded slot (within 15 minutes)."""
    since = iso(datetime.now(timezone.utc) - timedelta(days=days))
    with db() as conn:
        out = [dict(r) for r in conn.execute("SELECT * FROM sweeps WHERE ts >= ? ORDER BY ts DESC, id", (since,))]
        for s in out:
            t = parse_ts(s["ts"])
            near = conn.execute(
                "SELECT ts, propmon_status FROM band_slots WHERE band = ? AND ts BETWEEN ? AND ? "
                "AND propmon_status IS NOT NULL",
                (s["band"], iso(t - timedelta(minutes=INTERVAL_MIN)), iso(t + timedelta(minutes=INTERVAL_MIN)))).fetchall()
            best = min(near, key=lambda r: abs(parse_ts(r["ts"]) - t), default=None)
            s["propmon"] = best["propmon_status"] if best else None
    return {"sweeps": out, "regions": REGIONS.regions}


def query_suggestions(now=None):
    now = now or datetime.now(timezone.utc)
    with db() as conn:
        last = conn.execute("SELECT ts, inputs FROM slots WHERE inputs IS NOT NULL ORDER BY ts DESC LIMIT 1").fetchone()
        sweeps = [dict(r) for r in conn.execute("SELECT ts, band, mode, inferred FROM sweeps WHERE ts >= ?",
                                                (iso(now - timedelta(days=120)),))]
        try:
            wins = [w for w in conditions.query(conn, SWEEP_RULES["conditions"], now, 7) if w["open"]]
        except Exception:      # the other suggestions still stand
            log.exception("Condition windows left out of the suggestions")
            wins = []
    sun = (json.loads(last["inputs"]).get("sun") or {}) if last else {}
    if not (sun.get("sunrise") and sun.get("sunset")):
        return {"suggestions": [], "note": "Waiting for sun times from PropMon (next quarter hour)."}
    return {"suggestions": suggest(now, parse_ts(sun["sunrise"]), parse_ts(sun["sunset"]), sweeps, SWEEP_RULES, wins)}


def query_conditions(days=60, now=None):
    now, rules = now or datetime.now(timezone.utc), SWEEP_RULES["conditions"]
    with db() as conn:
        wins = conditions.query(conn, rules, now, days)
    return {"days": days, "windows": wins, "rules": [{k: r[k] for k in ("id", "title", "why")} for r in rules]}


def feed_rows(conn, since, until):
    """(ts, band, grids listening, grids with DX, PropMon's rating, its time of day) for every complete feed slot."""
    marks = ",".join("?" * len(bigpicture.BANDS))
    return [tuple(r) for r in conn.execute(
        f"SELECT g.ts, g.band, SUM(g.receivers > 0), SUM(g.d3 + g.d4 >= {bigpicture.DX_MIN}), "
        "MAX(b.propmon_status), MAX(b.propmon_tod) FROM grid_band_slots g JOIN feed_slots f ON f.ts = g.ts "
        f"LEFT JOIN band_slots b ON b.ts = g.ts AND b.band = g.band WHERE g.ts > ? AND g.ts <= ? AND f.coverage >= 1 AND g.band IN ({marks}) "
        "GROUP BY g.ts, g.band", (since, until, *bigpicture.BANDS))]


def query_scoreboard(now=None):
    """PropMon's and HamQSL's ratings against the EFHW sweeps they can both be judged by."""
    now, checks = now or datetime.now(timezone.utc), []
    with db() as conn:
        sweeps = [dict(r) for r in conn.execute("SELECT ts, band, mode, heard, inferred FROM sweeps WHERE ts >= ? AND ts <= ? "
                                                "AND UPPER(antenna) = 'EFHW'", (SCOREBOARD_FROM, iso(now)))]
        for ts, band, rating in bigpicture.verdicts(sweeps):
            t, near = parse_ts(ts), timedelta(minutes=INTERVAL_MIN)
            rows = conn.execute("SELECT b.ts, b.propmon_status, b.hamqsl_day, b.hamqsl_night, s.sun_up FROM band_slots b "
                                "JOIN slots s ON s.ts = b.ts WHERE b.band = ? AND b.ts BETWEEN ? AND ?",
                                (band, iso(t - near), iso(t + near))).fetchall()
            r = min(rows, key=lambda r: abs(parse_ts(r["ts"]) - t), default=None)
            hamqsl = r and r["sun_up"] is not None and (r["hamqsl_day"] if r["sun_up"] else r["hamqsl_night"])
            if r and r["propmon_status"] in bigpicture.RATING and hamqsl in bigpicture.RATING:
                checks.append((band, rating, r["propmon_status"], hamqsl))
    board = bigpicture.scoreboard(checks)
    return dict(board, since=SCOREBOARD_FROM, text=bigpicture.scoreboard_text(board["all"]))


def query_picture(days=7, now=None):
    now, tz = now or datetime.now(timezone.utc), ZoneInfo(HOME_TZ)
    start, earlier = iso(now - timedelta(days=days)), iso(now - timedelta(days=2 * days))
    with db() as conn:
        last = conn.execute("SELECT inputs FROM slots WHERE inputs IS NOT NULL ORDER BY ts DESC LIMIT 1").fetchone()
        begun = conn.execute("SELECT MIN(ts) AS ts FROM feed_slots WHERE coverage >= 1").fetchone()["ts"]
        begun = iso(parse_ts(begun) - timedelta(minutes=INTERVAL_MIN)) if begun else start      # a slot is stamped at its end
        start, earlier = max(start, begun), max(earlier, begun)      # solar data goes back further; keep them in step
        rows, before = feed_rows(conn, start, iso(now)), feed_rows(conn, earlier, start) if earlier < start else []
        slots, slots_before = [[tuple(r) for r in conn.execute("SELECT sfi, k_index FROM slots WHERE ts > ? AND ts <= ?", w)]
                               for w in ((start, iso(now)), (earlier, start))]
        sweeps = [dict(r) for r in conn.execute("SELECT ts, band, mode, heard, inferred FROM sweeps WHERE ts > ? AND ts <= ?", (start, iso(now)))]
        detail = conn.execute("SELECT MIN(ts) AS ts FROM slots WHERE region_version IS NOT NULL").fetchone()["ts"]
        wins = conditions.query(conn, SWEEP_RULES["conditions"], now, 400)
    sun = (json.loads(last["inputs"]).get("sun") or {}) if last else {}
    if not (sun.get("sunrise") and sun.get("sunset")):
        return {"note": "Waiting for sun times from PropMon (next quarter hour)."}
    for s in sweeps:
        s["hour"] = parse_ts(s["ts"]).astimezone(tz).hour
    out = bigpicture.picture(rows, before, slots, slots_before, sweeps, wins, parse_ts(sun["sunrise"]), parse_ts(sun["sunset"]), tz, detail, now)
    return dict(out, days=days, start=start, end=iso(now), hour=now.astimezone(tz).hour, scoreboard=query_scoreboard(now)["text"])


STARTED = datetime.now(timezone.utc)
STOPPED_AFTER = timedelta(minutes=40)    # a slot is due every 15 minutes
SILENT_AFTER = timedelta(hours=2)        # rides out short outages of an internet source


def health(now=None):
    """(healthy, details) for /healthz. Unhealthy means data is being lost for
    good: recording has stopped, or a PSKReporter source has brought nothing
    for two hours. A restart gets the same time to prove itself. PropMon has
    its own monitor, and HamQSL is only a reference, so neither counts here."""
    now = now or datetime.now(timezone.utc)
    checks = [("recording", "SELECT MAX(ts) AS ts FROM slots", STOPPED_AFTER),
              ("pskreporter_query", "SELECT MAX(ts) AS ts FROM slots WHERE pskr_error IS NULL", SILENT_AFTER)]
    if FEED_ON and FEED_GRIDS:
        checks.append(("live_feed", "SELECT MAX(ts) AS ts FROM feed_slots WHERE coverage > 0", SILENT_AFTER))
    last, problems = {}, []
    try:
        with db() as conn:
            for name, sql, limit in checks:
                last[name] = conn.execute(sql).fetchone()["ts"]
                since = max(parse_ts(last[name]), STARTED) if last[name] else STARTED
                if now - since > limit:
                    problems.append(f"{name}: nothing since {last[name] or 'the start'}")
    except sqlite3.Error as e:
        problems.append("database: " + short_error(e))
    return not problems, {"status": "error" if problems else "ok", "problems": problems, "last": last}


def query_station(days=7):
    now = datetime.now(timezone.utc)
    since, slots_due = iso(now - timedelta(days=days)), days * 24 * 60 // INTERVAL_MIN
    with db() as conn:
        def rows(sql, *a):
            return [dict(r) for r in conn.execute(sql, a)]
        logbook = rows("SELECT * FROM station_log ORDER BY ts DESC, id DESC")
        q = rows("SELECT COUNT(*) AS slots, SUM(propmon_error IS NOT NULL) AS propmon_bad, "
                 "SUM(hamqsl_error IS NOT NULL) AS hamqsl_bad, SUM(pskr_error IS NOT NULL) AS pskr_bad, "
                 "SUM(COALESCE(pskr_truncated, 0)) AS truncated FROM slots WHERE ts >= ?", since)[0]
        f = rows("SELECT COUNT(*) AS slots, SUM(coverage >= 1) AS full FROM feed_slots WHERE ts >= ?", since)[0]
        gaps = rows("SELECT ts, coverage, error FROM feed_slots WHERE ts >= ? AND coverage < 1 ORDER BY ts DESC LIMIT 20", since)
        grids = rows("SELECT g.grid, g.band, ROUND(AVG(g.receivers), 1) AS avg_rx, MAX(g.receivers) AS max_rx, "
                     "ROUND(100.0 * AVG(g.receivers > 0)) AS pct FROM grid_band_slots g JOIN feed_slots f ON f.ts = g.ts "
                     "WHERE g.ts >= ? AND f.coverage >= 1 GROUP BY g.grid, g.band", since)
        first = rows("SELECT MIN(ts) AS ts FROM slots WHERE region_version IS NOT NULL")[0]["ts"]
        rx = rows("SELECT call, loc, first_ts, last_ts FROM receivers WHERE loc LIKE ? AND last_ts >= ? "
                  "ORDER BY call, loc", GRID[:4] + "%", since)
    try:
        db_mb = round(os.path.getsize(DB_PATH) / 1e6, 1)
    except OSError:
        db_mb = None
    return {"log": logbook, "kinds": LOG_KINDS, "days": days, "slots_due": slots_due, "query": q, "feed": f,
            "feed_gaps": gaps, "grid_bands": grids, "home_receivers": rx, "db_mb": db_mb, "grid": GRID,
            "feed_grids": FEED_GRIDS, "band_names": BAND_NAMES, "detail_since": first,
            "region_version": REGIONS.version}


def export_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    with db() as conn:
        cols = ", ".join("b." + c for c in PAGE_BAND_COLS.split(", "))   # new columns go last
        rows = conn.execute(
            f"SELECT {cols}, s.sfi, s.k_index, s.penalty, s.sun_up, s.propmon_error, s.hamqsl_error, "
            "s.pskr_error, s.pskr_truncated, s.model_version, s.quality, b.area_detail, b.own_detail, b.area_rx "
            "FROM band_slots b JOIN slots s ON s.ts = b.ts ORDER BY b.ts, b.band")
        w.writerow([d[0] for d in rows.description])
        w.writerows(rows)
        w.writerow([])
        rows = conn.execute("SELECT * FROM sweeps ORDER BY ts")
        w.writerow(["sweeps"] + [d[0] for d in rows.description])
        w.writerows([[""] + list(r) for r in rows])
        # Live feed (HSA-039): per grid square, with the slot's feed coverage.
        w.writerow([])
        rows = conn.execute(
            "SELECT g.*, f.coverage, f.spots AS feed_spots FROM grid_band_slots g "
            "JOIN feed_slots f ON f.ts = g.ts ORDER BY g.ts, g.grid, g.band")
        w.writerow(["grid_slots"] + [d[0] for d in rows.description])
        w.writerows([[""] + list(r) for r in rows])
        rows = conn.execute("SELECT * FROM feed_slots ORDER BY ts")
        w.writerow([])
        w.writerow(["feed_slots"] + [d[0] for d in rows.description])
        w.writerows([[""] + list(r) for r in rows])
        # HSA-043: model inputs per slot, who is behind the rx id lists, the station log.
        for name, sql in (("slot_inputs", "SELECT ts, region_version, inputs FROM slots WHERE inputs IS NOT NULL ORDER BY ts"),
                          ("receivers", "SELECT * FROM receivers ORDER BY id"),
                          ("station_log", "SELECT * FROM station_log ORDER BY ts"),
                          ("condition_windows", "SELECT * FROM condition_windows ORDER BY start, rule, band")):
            rows = conn.execute(sql)
            w.writerow([])
            w.writerow([name] + [d[0] for d in rows.description])
            w.writerows([[""] + list(r) for r in rows])
    return buf.getvalue()


def clean_text(body, k, n):
    return str(body.get(k) or "")[:n].strip() or None


def validate_sweep(body):
    try:
        ts = parse_ts(body.get("ts", ""))
    except ValueError:
        return None, "time must be an ISO date-time"
    band, mode, heard = body.get("band"), body.get("mode"), body.get("heard")
    if band not in BAND_NAMES:
        return None, "unknown band"
    if mode not in SWEEP_MODES:
        return None, "mode must be SSB or FT8"
    if mode == "SSB" and band == "30m":
        return None, "no phone on 30m"
    if heard not in SWEEP_HEARD:
        return None, "heard must be DX, NA only or Nothing"
    regions, worked = body.get("regions") or [], body.get("worked") or []
    if (not isinstance(regions, list) or not isinstance(worked, list)
            or any(i not in REGIONS.ids for i in regions + worked)):
        return None, "unknown region"
    if set(worked) - set(regions):
        return None, "a region worked must also be marked heard"
    act = {k: body.get(k) or None for k in ("act_na", "act_dx", "act_all")}
    if any(v is not None and v not in ACTIVITY for v in act.values()):
        return None, "activity must be None, Light, Moderate or Heavy"
    if (act["act_all"] and mode == "FT8") or ((act["act_na"] or act["act_dx"]) and mode == "SSB"):
        return None, "FT8 takes NA and DX activity; SSB takes one level"
    if act["act_na"] and act["act_dx"]:
        implied = "DX" if act["act_dx"] != "None" else "NA only" if act["act_na"] != "None" else "Nothing"
        if heard != implied:
            return None, f"{band}: these activity levels mean '{implied}', not '{heard}'"
    inferred = bool(body.get("inferred"))
    if inferred and (mode != "SSB" or heard != "Nothing" or regions or act["act_all"]):
        return None, "'skipped, no FT8 activity' is an SSB entry with nothing heard"
    if heard == "Nothing" and regions:
        return None, f"{band}: regions are marked, but nothing was heard"
    if body.get("contest") and band in WARC_BANDS:
        return None, "no contests on the WARC bands"
    return {"ts": iso(ts), "band": band, "mode": mode, "heard": heard,
            "region": clean_text(body, "region", 120), "antenna": clean_text(body, "antenna", 30),
            "note": clean_text(body, "note", 200), "created": iso(datetime.now(timezone.utc)),
            "regions": ",".join(i for i in REGIONS.ids if i in regions) or None,
            "worked": ",".join(i for i in REGIONS.ids if i in worked) or None, **act,
            "contest": int(bool(body.get("contest"))), "inferred": int(inferred),
            "suggestion": clean_text(body, "suggestion", 60)}, None


def validate_log(body):
    try:
        ts = parse_ts(body.get("ts", ""))
    except ValueError:
        return None, "time must be an ISO date-time"
    note = clean_text(body, "note", 300)
    if body.get("kind") not in LOG_KINDS or not note:
        return None, "pick a type and write what changed"
    return {"ts": iso(ts), "kind": body["kind"], "note": note, "created": iso(datetime.now(timezone.utc))}, None


POSTS = {"/api/sweeps": ("sweeps", validate_sweep), "/api/station_log": ("station_log", validate_log)}


class Handler(BaseHTTPRequestHandler):
    server_version = "PropRecorder/1.0"

    def log_message(self, fmt, *args):
        pass  # keep the container log for recording cycles

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if "text" in ctype or "json" in ctype else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(url.query)
        if url.path in ("/", "/index.html", "/guide.html"):
            with open(os.path.join(HERE, "guide.html" if url.path == "/guide.html" else "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html")
        if url.path == "/api/data":
            try:
                days = max(1, min(30, int(qs.get("days", ["3"])[0])))
            except ValueError:
                days = 3
            return self._send(200, query_data(days))
        if url.path == "/api/sweeps":
            return self._send(200, query_sweeps(30))
        if url.path == "/api/suggestions":
            return self._send(200, query_suggestions())
        if url.path == "/api/picture":
            days = {"14": 14, "30": 30}.get(qs.get("days", [""])[0], 7)
            return self._send(200, query_picture(days))
        if url.path == "/api/scoreboard":
            return self._send(200, query_scoreboard())
        if url.path == "/api/conditions":
            return self._send(200, query_conditions())
        if url.path == "/api/station":
            return self._send(200, query_station())
        if url.path == "/api/export.csv":
            data = export_csv()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", "attachment; filename=proprecorder.csv")
            self.end_headers()
            return self.wfile.write(data.encode())
        if url.path == "/healthz":
            ok, details = health()
            return self._send(200 if ok else 503, details)
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path not in POSTS:
            return self._send(404, {"error": "not found"})
        table, validate = POSTS[self.path]
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n > 20_000:
                return self._send(413, {"error": "too large"})
            body = json.loads(self.rfile.read(n) or b"{}")
            if isinstance(body, dict):
                body = [body]
            rows = []
            for item in body[:20]:
                row, err = validate(item if isinstance(item, dict) else {})
                if err:
                    return self._send(400, {"error": err})
                rows.append(row)
        except (ValueError, json.JSONDecodeError):
            return self._send(400, {"error": "bad JSON"})
        with _db_lock, db() as conn:
            for row in rows:
                cols = list(row)
                conn.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                             [row[c] for c in cols])
        self._send(200, {"saved": len(rows)})

    def do_DELETE(self):
        parts = self.path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "api" and parts[1] in ("sweeps", "station_log") and parts[2].isdigit():
            with _db_lock, db() as conn:
                n = conn.execute(f"DELETE FROM {parts[1]} WHERE id = ?", (int(parts[2]),)).rowcount
            return self._send(200, {"deleted": n})
        self._send(404, {"error": "not found"})


def main():
    init_db()
    threading.Thread(target=recorder_loop, daemon=True).start()
    threading.Thread(target=conditions_loop, daemon=True).start()
    start_feed()
    server = ThreadingHTTPServer(("", PORT), Handler)
    log.info("Propagation Recorder on port %d; PropMon %s; grid %s; DX >= %d km",
             PORT, PROPMON_URL, GRID, DX_KM)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
