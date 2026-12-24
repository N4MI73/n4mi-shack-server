"""Offline checks for the recorder: python -m unittest test_recorder -v
No network; the database is a temporary file."""

import csv
import io
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree

_tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(_tmp, "t.db")
import bigpicture as big                    # noqa: E402
import conditions                           # noqa: E402
import recorder as rec                      # noqa: E402
from feed import FLUSH_DELAY_SEC, GridFeed  # noqa: E402
from suggest import parse, suggest, windows  # noqa: E402

UTC = timezone.utc
T0 = int(datetime(2026, 12, 22, 15, 0, tzinfo=UTC).timestamp())
# sender, sender grid, receiver, receiver grid, mode, Hz
SPOTS = [
    ("G4ABC", "IO91WM", "N4MI", "EM83AB", "FT8", 14074000), ("G4ABC", "IO91WM", "W4XYZ", "EM83CD", "FT8", 14074100),
    ("G4ABC", "IO91", "N4MI", "EM83AB", "FT4", 14080000), ("JA1AAA", "PM95", "W4XYZ", "EM83CD", "FT8", 14074500),
    ("K1ABC", "FN42", "W4XYZ", "EM83CD", "CW", 14030000), ("N0LOC", "", "W4XYZ", "EM83CD", "FT8", 14074500),
    ("PY2AAA", "GG66", "N4MI", "EM83AB", "RTTY", 14080000), ("VK3AAA", "QF22", "N4MI/P", "EM83AB", "FT8", 28074000),
]


def new_feed(**kw):
    return GridFeed(["EM83", "EM73"], rec.band_of, rec.grid_to_latlon, rec.km_between, rec.dist_bin, 5, rec.REGIONS.of, **kw)


def query_xml():
    root = ElementTree.Element("r")
    for i, (sc, sl, rc, rl, md, f) in enumerate(SPOTS):
        ElementTree.SubElement(root, "receptionReport", senderCallsign=sc, senderLocator=sl, receiverCallsign=rc,
                               receiverLocator=rl, mode=md, frequency=str(f), flowStartSeconds=str(T0 + i))
    return root


class Counting(unittest.TestCase):
    def test_query_and_feed_agree(self):
        agg, used, _ = rec.aggregate_reports(query_xml(), datetime.fromtimestamp(T0, UTC), datetime.fromtimestamp(T0 + 900, UTC))
        f = new_feed()
        for i, (sc, sl, rc, rl, md, hz) in enumerate(SPOTS):
            self.assertTrue(f.add_spot(dict(sq=i, sc=sc, sl=sl, rc=rc, rl=rl, md=md, f=hz, t=T0 + i), now=T0 + 60))
        rows, n, _ = f.take(T0, T0 + 3000)
        self.assertEqual((used, n), (len(SPOTS), len(SPOTS)))
        for band in ("20m", "10m"):
            q, g = agg[band], rows["EM83"][band]
            for a, b in (("area_receivers", "receivers"), ("area_senders", "senders"), ("bins", "bins"), ("area_maxkm", "maxkm"),
                         ("area_cw", "cw"), ("area_detail", "detail"), ("who", "who")):
                self.assertEqual(q[a], g[b], (band, a))
        self.assertEqual(json.loads(agg["20m"]["area_detail"]),
                         {"CW": {"NA-E": 1}, "FT4": {"EU-W": 1}, "FT8": {"??": 1, "EU-W": 1, "JA": 1}, "RTTY": {"SA-S": 1}})
        self.assertEqual(json.loads(agg["10m"]["own_detail"]), {"FT8": {"OC": 1}})   # N4MI/P counts as own

    def test_mode_names(self):
        from counts import mode_name
        self.assertEqual([mode_name(m) for m in ("ft8", " JS8 ", "", None, "X" * 40)], ["FT8", "JS8", "other", "other", "X" * 12])

    def test_regions(self):
        for loc, want in {"EM83": "NA-E", "EN52": "NA-C", "DM43": "NA-W", "CN89": "NA-W", "DO33": "NA-W", "BP51": "NA-N",
                          "EL96": "NA-E", "EL09": "NA-C", "EL83": "CAR", "FK68": "CAR", "FJ08": "CAM", "FK30": "SA-N",
                          "GG66": "SA-S", "GF05": "SA-S", "IO91": "EU-W", "JN45": "EU-W", "JN58": "EU-C", "JO62": "EU-C",
                          "JO20": "EU-W", "JO65": "EU-N", "KP20": "EU-N", "KO85": "EU-C", "KM18": "EU-C", "KM72": "AS-SW",
                          "KN41": "AS-SW", "JM56": "AF-N", "JM75": "EU-W", "IL18": "AF-N", "KG33": "AF-S", "LL75": "AS-SW",
                          "MO05": "AS-R", "MN83": "AS-C", "ML88": "AS-S", "MK83": "AS-S", "OK03": "AS-SE", "PK04": "AS-SE",
                          "OL72": "AS-E", "OM89": "AS-E", "PM37": "AS-E", "PM95": "JA", "PN35": "AS-E", "PN53": "AS-R", "QN03": "JA",
                          "PN73": "AS-R", "BL11": "OC", "QF56": "OC", "RF80": "OC"}.items():
            self.assertEqual(rec.REGIONS.of(loc, rec.grid_to_latlon(loc)), want, loc)
        self.assertEqual(len(rec.REGIONS.ids), 21)
        self.assertEqual(rec.REGIONS.of("", None), "??")


class FeedSilence(unittest.TestCase):
    def run_feed(self, quiet_from, quiet_to, until):
        f = new_feed()
        f._up_since = f._last_msg = T0 - 3600
        for t in range(T0 - 3600, until, 10):
            if not quiet_from <= t < quiet_to:
                f.heard_something(t)
        return f

    def test_silence_lowers_coverage(self):
        end = T0 + 900 + FLUSH_DELAY_SEC
        self.assertEqual(self.run_feed(0, 0, end).coverage(T0, end), 1.0)
        self.assertEqual(self.run_feed(T0 - 600, end + 600, end).coverage(T0, end), 0.0)        # still silent
        self.assertAlmostEqual(self.run_feed(T0 - 600, T0 + 750, end).coverage(T0, end), 0.5, 2)  # came back half way
        self.assertEqual(self.run_feed(T0, T0 + 120, end).coverage(T0, end), 1.0)               # a short pause is normal

    def test_disconnect_during_silence_not_counted_twice(self):
        f = self.run_feed(T0 + 300, T0 + 9999, T0 + 600)
        end = T0 + 900 + FLUSH_DELAY_SEC
        with f._lock:
            f._note_silence(T0 + 900); f._up.append((f._up_since, T0 + 900)); f._up_since = None
        self.assertAlmostEqual(f.coverage(T0, end), 300 / 1500, 1)


class Database(unittest.TestCase):
    def setUp(self):
        if os.path.exists(rec.DB_PATH):
            os.remove(rec.DB_PATH)

    def test_upgrade_old_database(self):
        c = sqlite3.connect(rec.DB_PATH)
        c.executescript(rec.SCHEMA)    # base tables, without NEW_COLUMNS
        slots = ["2026-12-17T%02d:%02d:00Z" % (h, m) for h in (16, 17) for m in (0, 15, 30, 45)]
        for i, ts in enumerate(slots):
            c.execute("INSERT INTO feed_slots VALUES (?,1,?,'EM83',NULL)", (ts, 0 if 3 <= i <= 5 else 900))
        for ts, text in (("2026-12-21T19:49:00Z", "AF-South, EU-West, NA-East-Central-West, SA-North"),
                         ("2026-12-21T19:50:00Z", "NA-East (one station)"), ("2026-12-21T19:51:00Z", "EU, SA"),
                         ("2026-12-01T19:51:00Z", "EU-West")):
            c.execute("INSERT INTO sweeps (ts, band, mode, heard, region, created) VALUES (?,'20m','FT8','DX',?,'x')", (ts, text))
        c.commit(); c.close()
        rec.init_db(); rec.init_db()       # twice: the upgrade must be repeatable
        with rec.db() as c:
            self.assertEqual([r["coverage"] for r in c.execute("SELECT coverage FROM feed_slots ORDER BY ts")],
                             [1, 1, 0.5, 0, 0, 0, 0.5, 1])
            self.assertEqual([r["regions"] for r in c.execute("SELECT regions FROM sweeps ORDER BY id")],
                             ["AF-S,EU-W,NA-E,NA-C,NA-W,SA-N", "NA-E", None, None])

    def record(self, **fail):
        now = datetime.now(UTC).replace(second=0, microsecond=0)
        pm = {"model_version": "m1", "source": "hamqsl", "summary": "x", "ratings_available": True,
              "solar": {"sfi": 84, "k_index": 1, "bz": -1.5}, "geomagnetic": {"penalty": 1.0, "kp_recent": [{"time": "t", "kp": 1.33}]},
              "noaa_scales": {"current": {"R": {"scale": 0}}, "past_24h": {}, "forecast": ["big"]},
              "sun": {"sunrise": rec.iso(now - timedelta(hours=3)), "sunset": rec.iso(now + timedelta(hours=7))},
              "bands": [{"band": "20m", "status": "fair", "tod": "day"}]}
        pm.update(fail.get("pm", {}))
        saved = rec.fetch_propmon, rec.http_get, rec.fetch_pskreporter
        rec.fetch_propmon = lambda: pm
        rec.http_get = lambda *a: b"<solar><solardata><updated>u</updated><calculatedconditions/></solardata></solar>"

        def psk(a, b):
            if fail.get("psk"):
                raise OSError("down")
            return rec.aggregate_reports(query_xml(), datetime.fromtimestamp(T0, UTC), datetime.fromtimestamp(T0 + 900, UTC))
        rec.fetch_pskreporter = psk
        try:
            rec.record_slot(now)
        finally:
            rec.fetch_propmon, rec.http_get, rec.fetch_pskreporter = saved
        with rec.db() as c:
            return dict(c.execute("SELECT * FROM slots").fetchone()), dict(c.execute("SELECT * FROM band_slots WHERE band='20m'").fetchone())

    def test_slot_contents(self):
        rec.init_db()
        slot, band = self.record()
        self.assertEqual((slot["model_version"], slot["quality"], slot["region_version"]), ("m1", "", rec.REGIONS.version))
        inputs = json.loads(slot["inputs"])
        self.assertEqual(inputs["solar"]["bz"], -1.5)
        self.assertNotIn("forecast", inputs["noaa"])
        self.assertEqual(band["area_rx"], "1,2")
        self.assertIn("suggestions", rec.query_suggestions())
        self.assertTrue(rec.query_suggestions()["suggestions"])
        st = rec.query_station()
        self.assertEqual([r["call"] for r in st["home_receivers"]], ["N4MI", "N4MI/P", "W4XYZ"])

    def test_failures_are_null_and_flagged(self):
        rec.init_db()
        slot, band = self.record(psk=True, pm={"ratings_available": False})
        self.assertEqual(slot["quality"], "ratings_unavailable,pskr_missing")
        self.assertIsNone(band["propmon_status"]); self.assertIsNone(band["area_senders"])
        self.assertIsNone(band["area_detail"]); self.assertIsNone(band["area_rx"])

    def test_odd_propmon_values_cost_only_themselves(self):
        rec.init_db()
        slot, band = self.record(pm={"noaa_scales": ["changed"], "model_version": {"v": 1}})
        self.assertEqual((slot["quality"], slot["sfi"], slot["model_version"], slot["inputs"]), ("inputs_error", 84, None, None))
        self.assertEqual((band["propmon_status"], band["area_senders"]), ("fair", 5))

    def test_health(self):
        rec.init_db()
        start, saved, rec.FEED_ON = rec.STARTED, (rec.STARTED, rec.FEED_ON), True
        at = lambda minutes: rec.health(start + timedelta(minutes=minutes))
        names = lambda minutes: [p.split(":")[0] for p in at(minutes)[1]["problems"]]
        try:
            self.assertTrue(at(39)[0])                                   # just started, nothing recorded yet
            self.assertEqual(names(41), ["recording"])                  # never began
            self.assertEqual(names(121), ["recording", "pskreporter_query", "live_feed"])
            with rec.db() as c:
                c.execute("INSERT INTO slots (ts, pskr_error) VALUES (?, 'down')", (rec.iso(start + timedelta(minutes=300)),))
                c.execute("INSERT INTO feed_slots (ts, coverage) VALUES (?, 0.4)", (rec.iso(start + timedelta(minutes=290)),))
            self.assertEqual(names(310), ["pskreporter_query"])         # recording, but the query keeps failing
            with rec.db() as c:
                c.execute("UPDATE slots SET pskr_error = NULL"); c.execute("UPDATE feed_slots SET coverage = 0")
            self.assertEqual(names(310), ["live_feed"])                 # connected but silent
            rec.FEED_ON = False
            self.assertTrue(at(310)[0])                                  # a feed switched off on purpose is fine
            self.assertEqual(names(345), ["recording"])                 # stopped later
            os.remove(rec.DB_PATH)
            self.assertEqual(names(310), ["database"])                  # no tables: reported, not a crash
        finally:
            rec.STARTED, rec.FEED_ON = saved

    def test_new_entries_are_not_converted(self):
        rec.init_db()
        row, _ = rec.validate_sweep({"ts": "2026-12-22T15:00:00Z", "band": "20m", "mode": "FT8", "heard": "DX", "region": "Japan"})
        with rec.db() as c:
            c.execute(f"INSERT INTO sweeps ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
        rec.init_db()
        with rec.db() as c:
            self.assertIsNone(c.execute("SELECT regions FROM sweeps").fetchone()["regions"])

    def test_feed_slot_and_export(self):
        rec.init_db(); self.record()
        f = new_feed(); f._up_since = f._last_msg = T0 - 60
        for i, (sc, sl, rc, rl, md, hz) in enumerate(SPOTS):
            f.add_spot(dict(sq=i, sc=sc, sl=sl, rc=rc, rl=rl, md=md, f=hz, t=T0 + i), now=T0 + 60)
        for t in range(T0, T0 + 1500, 60):
            f.heard_something(t)
        rec.write_feed_slot(f, T0, T0 + 1500)
        rows = list(csv.reader(io.StringIO(rec.export_csv())))
        self.assertEqual(rows[0][:24], ("ts,band,propmon_status,propmon_tod,hamqsl_day,hamqsl_night,area_receivers,area_senders,area_d0,"
                                        "area_d1,area_d2,area_d3,area_d4,area_maxkm,area_cw,own_senders,own_dx,own_maxkm,sfi,k_index,"
                                        "penalty,sun_up,propmon_error,hamqsl_error").split(","))   # as exported before
        heads = [r[0] for r in rows if r and r[0]]
        self.assertEqual([h for h in heads if h in ("sweeps", "grid_slots", "feed_slots", "slot_inputs", "receivers", "station_log")],
                         ["sweeps", "grid_slots", "feed_slots", "slot_inputs", "receivers", "station_log"])
        with rec.db() as c:
            r = c.execute("SELECT * FROM grid_band_slots WHERE grid='EM83' AND band='20m'").fetchone()
            self.assertEqual((r["senders"], r["rx"]), (5, "1,2"))
            self.assertEqual(c.execute("SELECT COUNT(*) n FROM receivers").fetchone()["n"], 3)
            self.assertEqual(c.execute("SELECT detail FROM grid_band_slots WHERE grid='EM73' AND band='20m'").fetchone()["detail"], "{}")


class Sweeps(unittest.TestCase):
    def check(self, ok, **kw):
        row, err = rec.validate_sweep(dict({"ts": "2026-12-22T15:00:00Z", "band": "20m", "mode": "FT8", "heard": "DX"}, **kw))
        self.assertEqual(err is None, ok, err)
        return row

    def test_rules(self):
        self.check(True)                                    # the old form's fields still work
        r = self.check(True, act_na="Heavy", act_dx="Light", regions=["JA", "EU-W"], worked=["JA"], contest=True)
        self.assertEqual((r["regions"], r["worked"], r["contest"]), ("EU-W,JA", "JA", 1))
        self.check(False, act_na="Heavy", act_dx="None")     # that means NA only
        self.check(False, regions=["XX"]); self.check(False, regions=[], worked=["JA"]); self.check(False, regions="JA"); self.check(False, regions=[{}])
        self.check(False, band="30m", contest=True); self.check(False, act_all="Light")
        self.check(False, mode="SSB", band="30m"); self.check(False, heard="Nothing", regions=["JA"])
        r = self.check(True, mode="SSB", heard="Nothing", inferred=True)
        self.assertEqual(r["inferred"], 1)
        self.check(False, inferred=True); self.check(False, mode="SSB", heard="DX", inferred=True)


class Conditions(unittest.TestCase):
    RULES = rec.SWEEP_RULES["conditions"]
    DAY1 = datetime(2026, 11, 10, 15, 15, tzinfo=UTC)

    def setUp(self):
        if os.path.exists(rec.DB_PATH):
            os.remove(rec.DB_PATH)
        rec.init_db()

    def slots(self, start, n, sfi=120, k=1, sun=1, **inputs):
        with rec.db() as c:
            c.executemany("INSERT OR REPLACE INTO slots (ts, sfi, k_index, sun_up, inputs) VALUES (?,?,?,?,?)",
                          [(rec.iso(start + timedelta(minutes=15 * i)), sfi, k, sun, json.dumps(inputs) if inputs else None) for i in range(n)])

    def found(self, rule=None):
        rec.update_conditions()
        with rec.db() as c:
            return [(r["rule"], r["start"][5:16], r["last"][5:16], r["matched"], r["checked"]) for r in
                    c.execute("SELECT * FROM condition_windows ORDER BY start") if rule in (None, r["rule"])]

    def test_rules_file(self):
        known = {f + s for f in ("sfi", "k", "g", "r", "s", "recovery") for s in ("_min", "_max")} | {"near"}
        self.assertEqual(len({r["id"] for r in self.RULES}), len(self.RULES))
        for r in self.RULES:
            self.assertTrue(r["title"] and r["why"] and r["gap_hours"] and ("any" in r) != ("disagree" in r), r["id"])
            for t in r.get("any", []):
                self.assertLessEqual(set(t), known, r["id"])
            for s in [r["sweep"]] if "sweep" in r else []:
                self.assertTrue(s["bands"] and set(s["bands"]) <= set(rec.BAND_NAMES) and s["want"] and s["reason"], r["id"])
                self.assertLessEqual(set(s["periods"]), set(windows(*[parse("2026-12-22T%d:00:00Z" % h) for h in (12, 22, 15)])))

    def test_low_flux_spell(self):
        d = self.DAY1
        self.slots(d, 8, sfi=105, k=2)
        self.slots(d + timedelta(hours=10), 8, sfi=95, k=0, sun=0)       # night: not judged
        self.slots(d + timedelta(days=1), 4, sfi=95, k=3)                # a disturbed hour: judged, no match
        self.slots(d + timedelta(days=1, hours=1), 4, sfi=0)             # feed fault: unknown
        self.slots(d + timedelta(days=1, hours=2), 4, sfi=94)
        self.assertEqual(self.found("low-sfi"), [("low-sfi", "11-10T15:15", "11-11T18:00", 12, 16)])
        self.slots(d + timedelta(days=5), 4, sfi=94)                     # more than two days later: a new spell
        self.assertEqual(len(self.found("low-sfi")), 2)

    def test_storm_and_blackout(self):
        d, noaa = self.DAY1, lambda **k: {"current": {x: {"scale": v} for x, v in k.items()}}
        self.slots(d, 4, k=4)                                            # before inputs were stored
        self.slots(d + timedelta(hours=1), 4, k=2, recovery_active=True, noaa=noaa(G=0, R=0, S=0))
        self.slots(d + timedelta(hours=2), 4, k=1, recovery_active=False, noaa=noaa(G=0, R=0, S=0))
        self.slots(d + timedelta(hours=3), 1, k=1, recovery_active=False, noaa=noaa(G=0, R=0, S=0), solar={"xray": "M5.4"})
        self.slots(d + timedelta(hours=4), 1, k=1, recovery_active=False, noaa=noaa(G=0, R="1", S="1"), solar={"xray": "C9"})
        self.assertEqual(self.found(), [("storm", "11-10T15:15", "11-10T17:00", 8, 8), ("blackout", "11-10T18:15", "11-10T19:15", 2, 2)])
        for x, want in (("A1", 0), ("M1.0", 1), ("M5", 2), ("X2.3", 3), ("", None), (None, None), ("M", None), ("?9", None)):
            self.assertEqual(conditions.flare_scale(x), want, x)

    def test_odd_inputs_are_unknown(self):
        for i, odd in enumerate(({"noaa": ["changed"]}, {"noaa": {"current": {"G": 3}}}, {"solar": "x"})):
            self.slots(self.DAY1 + timedelta(hours=i), 1, **odd)
        self.assertEqual(self.found(), [])

    def test_season(self):
        for ts, want in (("2026-12-06T23:45", False), ("2026-12-07T00:00", True), ("2027-01-04T23:45", True), ("2027-01-05T00:00", False)):
            spec = next(r for r in self.RULES if r["id"] == "season")["any"][0]["near"]
            self.assertEqual(conditions.near_date(parse(ts + ":00Z"), spec), want, ts)

    def feed(self, start, n, band, status, grids, coverage=1, tod="day"):
        with rec.db() as c:
            for i in range(n):
                ts = rec.iso(start + timedelta(minutes=15 * i))
                c.execute("INSERT INTO feed_slots (ts, coverage) VALUES (?,?)", (ts, coverage))
                c.execute("INSERT INTO band_slots (ts, band, propmon_status, propmon_tod) VALUES (?,?,?,?)", (ts, band, status, tod))
                c.executemany("INSERT INTO grid_band_slots (ts, grid, band, receivers, d3, d4) VALUES (?,?,?,?,?,?)",
                              [(ts, "G%d" % j, band, rx, dx, 0) for j, (rx, dx) in enumerate(grids)])

    def test_disagreement(self):
        d, h = self.DAY1, timedelta(hours=1)
        self.feed(d, 4, "15m", "poor", [(1, 3), (2, 9), (0, 0)])
        self.feed(d + h, 4, "15m", "poor", [(1, 2), (2, 9)])             # one grid only: judged, no match
        self.feed(d + 2 * h, 4, "15m", "poor", [(4, 9), (0, 0)])         # one grid listening: unknown
        self.feed(d + 3 * h, 4, "15m", "poor", [(1, 3), (2, 9)], coverage=0.5)   # feed incomplete: left out
        self.feed(d + 4 * h, 4, "15m", "fair", [(1, 3), (2, 9)])
        self.feed(d + 5 * h, 4, "15m", "poor", [(1, 3), (2, 9)])
        self.feed(d + 6 * h, 4, "15m", "good", [(1, 0), (1, 0)])
        self.feed(d + 7 * h, 4, "15m", "good", [(1, 1), (1, 0)])
        self.assertEqual(self.found(), [("poor-but-open", "11-10T15:15", "11-10T21:00", 8, 12), ("good-but-quiet", "11-10T21:15", "11-10T22:00", 4, 4)])

    def test_disagreement_by_night_is_kept_apart(self):
        d, h = self.DAY1, timedelta(hours=1)
        self.feed(d, 4, "20m", "poor", [(1, 3), (2, 9)])
        self.feed(d + 9 * h, 4, "20m", "poor", [(1, 3), (2, 9)], tod="dusk")
        self.feed(d + 10 * h, 4, "20m", "poor", [(1, 0), (2, 0)], tod="night")
        self.feed(d + 11 * h, 4, "20m", "poor", [(1, 3), (2, 9)], tod=None)      # time of day unknown: left out
        self.assertEqual(self.found(), [("poor-but-open", "11-10T15:15", "11-10T16:00", 4, 4), ("poor-but-open-night", "11-11T00:15", "11-11T01:00", 4, 4)])
        w = [x for x in rec.query_conditions(now=d + 12 * h)["windows"] if x["disagree"]]
        self.assertEqual({(x["disagree"], x["daytime"]) for x in w}, {("poor", True), ("poor", False)})

    def test_piecewise_equals_rebuild(self):
        """Slot by slot as recorded, and all at once after a rule change, give the same windows."""
        import random
        rnd, d = random.Random(4), self.DAY1
        for i in range(3000):
            t = d + timedelta(minutes=15 * i)
            if i % 60 == 0:
                sfi, k = rnd.choice([90, 104, 106, 120, 151]), rnd.choice([0, 1, 2, 3, 3, 4])
            self.slots(t, 1, sfi=sfi, k=k, sun=int(t.hour in range(12, 22)))
            if i % 50 == 0:
                rec.update_conditions()
        a = self.found()
        with rec.db() as c:
            conditions.set_meta(c, "conditions_rules", "older rules")
        self.assertEqual(self.found(), a)
        self.assertGreater(len(a), 5)

    def test_text_changes_do_not_rebuild(self):
        other = json.loads(json.dumps(self.RULES))
        other[0]["title"] = "x"; other[0]["sweep"]["want"] = 9
        self.assertEqual(conditions.signature(other), conditions.signature(self.RULES))
        other[3]["any"][0]["sfi_max"] = 100
        self.assertNotEqual(conditions.signature(other), conditions.signature(self.RULES))

    def test_page_data(self):
        self.slots(self.DAY1, 8, sfi=95)
        self.slots(self.DAY1 + timedelta(hours=3), 1, k=4)               # under min_slots: stored, not shown
        rec.update_conditions()
        for hours, is_open in ((10, True), (72, False)):
            w = rec.query_conditions(now=self.DAY1 + timedelta(hours=hours))["windows"]
            self.assertEqual([(x["rule"], x["open"], x["detail"]["sfi"]) for x in w], [("low-sfi", is_open, [95, 95])])
        self.assertIn("condition_windows", rec.export_csv())


class BigPicture(unittest.TestCase):
    TZ = timezone(timedelta(hours=-5))
    RISE, SET = parse("2026-12-22T12:29:36Z"), parse("2026-12-22T22:25:17Z")
    START = datetime(2026, 12, 15, 5, 15, tzinfo=UTC)       # the quarter hour that begins at midnight in EM83

    def rows(self, days, start=None, status="fair", tod=lambda h: "day" if 9 <= h < 16 else "night", **share):
        """Feed rows for `days` days; share: band=f(local hour, i) giving 'dx', 'none' or None (nobody listening)."""
        out = []
        for i in range(96 * days):
            ts = (start or self.START) + timedelta(minutes=15 * i)
            h = i // 4 % 24
            for b, f in share.items():
                v = f(h, i)
                out.append((rec.iso(ts), b[1:], 0 if v is None else 3, 2 if v == "dx" else 1, status, tod(h)))
        return out

    def go(self, rows, before=(), slots=((84, 1),), slots_before=((84, 1),), sweeps=(), wins=(), now="2026-12-22T05:15:00Z", detail=None):
        for s in sweeps:
            s.update(hour=parse(s["ts"]).astimezone(self.TZ).hour, inferred=s.get("inferred", 0))
        return big.picture(rows, before, slots, slots_before, sweeps, wins, self.RISE, self.SET, self.TZ, detail, parse(now))

    def text(self, p):
        return " | ".join([p["short"], p["conditions"], p["change"], *(x["head"] + ": " + x["text"] for x in p["points"]), *p["unknown"]])

    def test_day_and_dark_hours(self):
        day, dark = big.parts(self.RISE, self.SET, self.TZ)
        self.assertEqual((day, dark[0], dark[-1]), (list(range(9, 16)), 19, 5))
        day, dark = big.parts(parse("2026-06-21T10:20:00Z"), parse("2026-06-22T00:45:00Z"), timezone(timedelta(hours=-4)))
        self.assertEqual((day[0], day[-1], dark), (8, 18, [22, 23, 0, 1, 2, 3, 4]))

    def test_words_follow_the_numbers(self):
        rows = self.rows(7, b20m=lambda h, i: "dx", b15m=lambda h, i: "dx" if 7 <= h < 18 else "none",
                         b12m=lambda h, i: "dx" if i % 4 == 0 else "none", b10m=lambda h, i: "dx" if i % 2 else "none", b17m=lambda h, i: None)
        p = self.go(rows)
        self.assertEqual(p["short"], "Despite the low solar flux, 20m and 15m still carry DX nearly all day on FT8. "
                                     "10m does so only part of the time. 12m is mostly closed. After dark, 20m is the best for DX.")
        t = self.text(p)
        for part in ("By day (9 AM to 4 PM): Start on 20m or 15m. Stations near you heard DX there 100% of the time.", "50% of the time on 10m",
                     "only 25% of the time on 12m", "15m fades around 6 PM", "by day: too little was recorded",
                     "did not listen on SSB in this period", "no earlier period"):
            self.assertIn(part, t)
        self.assertEqual({x["evidence"] for x in p["points"]}, {"strong"})
        g = {r["band"]: r["hours"] for r in p["grid"]}
        self.assertEqual((g["15m"][6][:2], g["15m"][7][:2], g["15m"][17][:2], g["15m"][18][:2]), ([28, 0], [28, 100], [28, 100], [28, 0]))
        self.assertEqual(g["17m"][12], [0, None, None])

    def test_evidence_and_nothing(self):
        p = self.go(self.rows(2, b20m=lambda h, i: "dx"))
        self.assertEqual([x["evidence"] for x in p["points"]], ["thin", "moderate"])     # two days; parts of three nights
        p = self.go([], slots=())
        self.assertEqual((p["points"], p["changed"]), ([], []))
        self.assertIn("Not enough", p["short"]); self.assertIn("No solar data", p["conditions"])

    def test_flux_words(self):
        for sfi, want in (((84, 90, 105), "Low solar flux"), ((84, 90, 130), "Mostly low"), ((120, 130, 149), "Moderate"), ((90, 120, 130), "Mostly moderate"),
                          ((155, 160, 170), "High"), ((140, 160, 170), "Mostly high")):
            self.assertTrue(big.conditions_text(list(sfi), [1.33]).startswith(want), (sfi, big.conditions_text(list(sfi), [1])))
        self.assertNotIn("low solar", self.go(self.rows(5, b15m=lambda h, i: "dx"), slots=((130, 1),))["short"])
        only20 = self.go(self.rows(7, b20m=lambda h, i: "dx", b15m=lambda h, i: "none"))["short"]
        self.assertTrue(only20.startswith("By day, 20m carries DX nearly all day on FT8. 15m is mostly closed."), only20)
        dim = self.go(self.rows(7, b20m=lambda h, i: "none", b40m=lambda h, i: "dx" if i % 4 < 3 and not 6 <= h < 19 else "none"))["short"]
        self.assertIn("After dark, 40m carries DX more often than not.", dim)

    def test_change(self):
        now = self.rows(7, b20m=lambda h, i: "dx", b10m=lambda h, i: "dx" if i % 2 else "none")
        was = self.rows(7, self.START - timedelta(days=7), b20m=lambda h, i: "dx", b10m=lambda h, i: "dx")
        p = self.go(now, was, slots_before=((100, 1), (110, 1)))
        self.assertEqual(p["change"], "SFI went from 100–110 to 84. By day, DX was heard less often on 10m (100% to 50%). 20m stayed about the same.")
        self.assertEqual(p["changed"], [{"band": "10m", "was": 100, "now": 50}, {"band": "20m", "was": 100, "now": 100}])
        self.assertEqual(self.go(was, was)["changed"], [])

    def test_ssb_and_disagreement(self):
        sw = [dict(ts=f"2026-12-{d}T15:00:00Z", band="17m", mode=m, heard=h) for d, m, h in
              ((16, "FT8", "DX"), (16, "SSB", "DX"), (18, "SSB", "NA only"), (19, "FT8", "DX"))]
        sw += [dict(ts="2026-12-19T15:00:00Z", band="12m", mode="SSB", heard="Nothing", inferred=1), dict(ts="2026-12-19T15:00:00Z", band="10m", mode="SSB", heard="Nothing")]
        mostly = lambda h, i: "dx" if i % 10 else "none"
        p = self.go(self.rows(7, b17m=mostly, status="poor"), sweeps=sw)
        t = self.text(p)
        self.assertIn("Don't write off 17m by day when PropMon says POOR: Stations near you still heard DX 90% of the time it said so. Your own FT8 checks heard DX 2 of 2 on 17m.", t)
        self.assertIn("On SSB: You heard DX in 1 of 2 checks on 17m. None on 10m (1).", t)     # the skipped 12m is not a check
        self.assertEqual({r["band"]: r["hours"][10][2] for r in p["grid"]}["17m"], True)
        self.assertNotIn("write off", self.text(self.go(self.rows(7, b17m=mostly))))                       # rated FAIR: no quarrel
        self.assertNotIn("write off", self.text(self.go(self.rows(7, b17m=lambda h, i: "dx" if i % 4 else "none", status="poor"))))    # 75%
        two = [x["evidence"] for x in self.go(self.rows(2, b20m=lambda h, i: "dx", status="poor"))["points"] if "write off" in x["head"]]
        self.assertEqual(two, ["thin", "moderate"])                      # over 100 quarter hours by night, but only three nights

    def test_low_flux_spells(self):
        say = lambda n: self.text(self.go(self.rows(3, b20m=lambda h, i: "dx"), wins=[dict(rule="low-sfi", start=str(i)) for i in range(n)]))
        for n, want in ((0, "no quiet low-flux spell has"), (1, "only one such spell has"), (2, "only two such spells have")):
            self.assertIn(want, say(n))
        self.assertNotIn("typical of low", say(3))

    def test_a_night_counts_once(self):
        table = big.tally(self.rows(3, b40m=lambda h, i: "dx"), self.TZ)
        self.assertEqual(big.part(table, "40m", [22, 23, 0, 1], night=True)["days"], 4)     # three evenings, and the first small hours
        self.assertEqual(big.part(table, "40m", [22, 23], night=True)["days"], 3)
        self.assertEqual(big.part(table, "40m", [9, 10])["days"], 3)

    def test_verdicts(self):
        def v(*heard):
            return [r for _, _, r in big.verdicts([dict(ts=f"2026-12-20T15:{m:02d}:00Z", band=b, mode=mode, heard=h, inferred=i) for m, b, mode, h, i in heard])]
        self.assertEqual(v((0, "20m", "FT8", "DX", 0), (30, "20m", "SSB", "DX", 0)), ["good"])
        self.assertEqual(v((0, "20m", "SSB", "Nothing", 0), (30, "20m", "FT8", "DX", 0)), ["fair"])
        self.assertEqual(v((0, "20m", "FT8", "NA only", 0), (30, "20m", "SSB", "NA only", 0)), ["fair"])
        self.assertEqual(v((0, "20m", "FT8", "NA only", 0), (30, "20m", "SSB", "Nothing", 0)), ["poor"])
        self.assertEqual(v((0, "20m", "FT8", "DX", 0)), []); self.assertEqual(v((0, "20m", "SSB", "Nothing", 0)), [])
        self.assertEqual(v((0, "20m", "SSB", "Nothing", 1)), ["poor"]); self.assertEqual(v((0, "20m", "SSB", "DX", 0)), ["good"])
        self.assertEqual(v((0, "20m", "FT8", "DX", 0), (50, "20m", "SSB", "Nothing", 0)), [])      # too far apart
        self.assertEqual(v((0, "30m", "FT8", "DX", 0)), []); self.assertEqual(v((0, "20m", "FT8", "DX", 0), (5, "17m", "SSB", "Nothing", 0)), [])

    def test_scoreboard(self):
        s = big.scoreboard([("20m", "good", "good", "poor"), ("20m", "fair", "good", "fair"), ("10m", "poor", "poor", "good")])
        self.assertEqual(s["all"], {"n": 3, "propmon": {"exact": 2, "high": 1, "low": 0}, "hamqsl": {"exact": 1, "high": 1, "low": 1}})
        self.assertEqual([b["band"] for b in s["bands"]], ["10m", "20m"])
        self.assertIsNone(big.scoreboard_text(s["all"]))

    def test_from_the_database(self):
        if os.path.exists(rec.DB_PATH):
            os.remove(rec.DB_PATH)
        rec.init_db()
        now = datetime(2026, 12, 22, 20, 5, tzinfo=UTC)
        self.assertIn("note", rec.query_picture(now=now))                 # nothing recorded yet
        self.assertEqual(rec.query_scoreboard(now=now)["all"]["n"], 0)
        with rec.db() as c:
            for i in range(200):
                ts = rec.iso(now.replace(minute=0) - timedelta(minutes=15 * i))
                c.execute("INSERT INTO slots (ts, sfi, k_index, sun_up, inputs) VALUES (?,84,1,1,?)",
                          (ts, json.dumps({"sun": {"sunrise": "2026-12-22T12:29:36Z", "sunset": "2026-12-22T22:25:17Z"}})))
                c.execute("INSERT INTO feed_slots (ts, coverage) VALUES (?,?)", (ts, 1 if i < 100 else 0.5))
                c.execute("INSERT INTO band_slots (ts, band, propmon_status, hamqsl_day, hamqsl_night) VALUES (?,'20m','fair','good','poor')", (ts,))
                c.executemany("INSERT INTO grid_band_slots (ts, grid, band, receivers, d3, d4) VALUES (?,?,'20m',1,2,?)", [(ts, "A", 1), (ts, "B", 1), (ts, "C", 0)])
            c.execute("INSERT INTO sweeps (ts, band, mode, heard, antenna, created) VALUES ('2026-12-22T15:00:00Z','20m','SSB','NA only','EFHW','x')")
            c.execute("INSERT INTO sweeps (ts, band, mode, heard, antenna, created) VALUES ('2026-12-22T15:00:00Z','20m','SSB','DX','Hexbeam','x')")
        p = rec.query_picture(now=now)
        self.assertEqual(sum(h[0] for r in p["grid"] for h in r["hours"]), 100)      # incomplete slots are left out
        self.assertEqual(p["start"], rec.iso(now.replace(minute=0) - timedelta(minutes=15 * 100)))
        self.assertEqual(rec.query_scoreboard(now=now)["all"], {"n": 1, "propmon": {"exact": 1, "high": 0, "low": 0}, "hamqsl": {"exact": 0, "high": 1, "low": 0}})


class Guide(unittest.TestCase):
    """The guide states numbers that live elsewhere in the code; this fails when one of them changes."""

    def test_matches_the_code(self):
        guide = open(os.path.join(rec.HERE, "guide.html"), encoding="utf-8").read()
        page = open(os.path.join(rec.HERE, "index.html"), encoding="utf-8").read()
        self.assertEqual((big.OPEN, big.PARTLY, big.DX_MIN, big.CHANGE, big.PAIR_WITHIN), (0.8, 0.3, 3, 0.15, timedelta(minutes=45)))
        self.assertEqual([big.evidence([{"n": n, "days": d}]) for n, d in ((100, 5), (99, 5), (40, 3), (39, 9))], ["strong", "moderate", "moderate", "thin"])
        self.assertIn("act_na: ['0','1–5','6–20','20+'], act_dx: ['0','1–2','3–5','6+']", page)
        low, high = [next(r for r in rec.SWEEP_RULES["conditions"] if r["id"] == i)["any"][0] for i in ("low-sfi", "high-sfi")]
        self.assertEqual((low["sfi_max"], high["sfi_min"]), (105, 150))
        import re
        for part in re.findall(r'href="#guide/(\w+)"', guide):
            self.assertIn(f'id="g-{part}"', guide)
        for tab in re.findall(r'href="#(\w+)"', guide):
            self.assertIn(f'data-tab="{tab}"', page)
        self.assertEqual(set(re.findall(r"data-live=\"(\w+)\"", guide)), {"rules", "regions"})
        self.assertNotIn("<script", guide)


class Suggestions(unittest.TestCase):
    RISE, SET = parse("2026-12-22T12:33:00Z"), parse("2026-12-22T22:27:00Z")

    LOW = [{"rule": "low-sfi", "band": "", "start": "2026-12-14T13:00:00Z"}]

    def go(self, now, sweeps=(), wins=None):
        return suggest(parse(now), self.RISE, self.SET, list(sweeps), rec.SWEEP_RULES, self.LOW if wins is None else wins)

    def test_conditions(self):
        now = "2026-12-22T15:00:00Z"
        self.assertNotIn("condition", [x["kind"] for x in self.go(now, wins=[])])
        poor = [{"rule": "poor-but-open", "band": b, "start": "2026-12-20T13:00:00Z"} for b in ("40m", "17m", "15m")]
        s = {x["id"].split("@")[0]: x for x in self.go(now, wins=self.LOW + poor)}
        self.assertEqual(s["low-sfi-day"]["bands"], ["15m", "12m", "10m"])
        self.assertEqual(s["poor-but-open"]["bands"], ["17m"])           # 15m is already asked for; 40m is not on its list
        storm = self.go(now, wins=[{"rule": "storm", "band": "", "start": "2026-12-22T09:00:00Z"}])
        self.assertEqual([(x["id"], x["period"]) for x in storm if x["kind"] == "condition"], [("storm@2026-12-22", "dusk")])
        night = [{"rule": "poor-but-open-night", "band": b, "start": "2026-12-15T06:45:00Z"} for b in ("20m", "17m")]
        s = {x["id"]: x for x in self.go("2026-12-22T21:00:00Z", wins=night)}["poor-but-open-evening@2026-12-22"]
        self.assertEqual((s["bands"], s["period"], s["start"]), (["20m"], "evening", "2026-12-22T23:27:00Z"))
        done = [{"ts": f"2026-12-{d}T14:00:00Z", "band": "17m", "mode": "FT8"} for d in (20, 21)]
        self.assertIn("poor-but-open", " ".join(x["id"] for x in self.go(now, done, poor)))
        done.append(dict(done[0], ts="2026-12-20T21:00:00Z"))            # same day again: still two sessions
        self.assertIn("17m", str([x["bands"] for x in self.go(now, done, poor) if x["kind"] == "condition"]))

    def test_windows_tile_the_day(self):
        w = windows(self.RISE, self.SET, parse("2026-12-22T15:00:00Z"))
        for a, b in (("dawn", "morning"), ("morning", "afternoon"), ("afternoon", "dusk"), ("dusk", "evening"), ("evening", "late_night")):
            self.assertEqual(w[a][1][1], w[b][1][0])
        self.assertEqual(w["late_night"][1][1], w["dawn"][2][0])

    def test_daytime(self):
        s = self.go("2026-12-22T15:00:00Z")
        self.assertLessEqual(len(s), 4)
        self.assertEqual((s[0]["id"], s[0]["now"]), ("low-sfi-day@2026-12-22", True))
        self.assertIn("wfd-low-bands", " ".join(x["id"] for x in s))

    def test_ticked_off_then_rested(self):
        sw = [{"ts": "2026-12-22T14:00:00Z", "band": b, "mode": "FT8"} for b in ("15m", "12m", "10m")]
        s = {x["id"]: x for x in self.go("2026-12-22T15:00:00Z", sw)}
        self.assertTrue(s["low-sfi-day@2026-12-22"]["done"])
        sw = [{"ts": f"2026-12-{d}T14:00:00Z", "band": b, "mode": "FT8"} for d in (15, 16, 17, 18, 19, 20) for b in ("15m", "12m", "10m")]
        ids = " ".join(x["id"] for x in self.go("2026-12-22T15:00:00Z", sw))
        self.assertNotIn("low-sfi-day", ids); self.assertNotIn("high-bands-day", ids)

    def test_campaign_ends(self):
        self.assertNotIn("campaign", [x["kind"] for x in self.go("2027-01-25T15:00:00Z")])

    def test_no_band_twice_at_once(self):
        for h in range(24):
            seen = []
            for x in self.go(f"2026-12-22T{h:02d}:20:00Z"):
                for b in x["bands"]:
                    for y in seen:
                        self.assertFalse(y[0] == b and y[1] < x["end"] and x["start"] < y[2], (h, x["id"], b))
                    seen.append((b, x["start"], x["end"]))


if __name__ == "__main__":
    unittest.main()
