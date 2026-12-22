"""
Live PSKReporter feed for the Propagation Recorder (HSA-039, 2026-12-13)
=======================================================================

Adds a wider sample of "what was heard" around EM83: every reception report
made by receivers in a few nearby grid squares, from the public MQTT feed at
mqtt.pskreporter.info (Tom M0LTE; the feed comes from pskreporter.info and is
used with permission). The 15-minute PSKReporter query in recorder.py stays as
it is for EM83, so the November-December data remains comparable.

Why a live feed: PSKReporter's query API matches whole 4-character grids only
(a test with "EM8" returned nothing), and asks for at most one query every
5 minutes -- not enough for several grids. The feed has no such limit and its
terms ask for one connection per user, filtered to what that user needs: one
connection here, one subscription per grid square.

What is kept, per 15-minute slot, grid square and band (same counts as the
EM83 query): distinct receivers, unique senders, senders per distance bin,
the farthest sender and the CW senders.

Gaps: the feed is live only (no history). If the connection is down, spots
are lost, so each slot records the share of time the connection was up while
its spots could arrive ("coverage", 0-1). A slot with coverage below 1 is
incomplete, not quiet. "Up" means connected AND delivering: on 2026-12-17 the
feed stayed connected for two hours without sending anything, and the slots
were stored as zeros with full coverage. So a silence longer than SILENCE_SEC
across all grids counts as down (five grids normally bring about one spot a
second, and never fewer than 750 per slot in the first nine days).

Spots are counted by the receiver-reported time ("t"), like the query's
flowStartSeconds, and a slot is written FLUSH_DELAY_SEC after it ends, so the
usual 5-minute WSJT-X upload delay is included.
"""

import json
import logging
import threading
import time
import uuid

from counts import BandCount

log = logging.getLogger("proprecorder.feed")

TOPIC = "pskr/filter/v2/+/+/+/+/+/{grid}/#"   # band/mode/tx/rx/tx_grid/rx_grid/...
FLUSH_DELAY_SEC = 600
MAX_AGE_SEC = 3600          # ignore spots older than this (stale or replayed)
MAX_FUTURE_SEC = 300        # ... or this far in the future (bad clocks)
SILENCE_SEC = 180           # no message at all for this long = the feed is not delivering


class GridFeed:
    """Collects live spots for a few receiver grid squares into 15-minute
    slots. Thread-safe: the MQTT thread adds spots, the recorder's flusher
    takes finished slots."""

    def __init__(self, grids, band_of, grid_to_latlon, km_between, dist_bin, n_bins,
                 region_of, interval_sec=900, host="mqtt.pskreporter.info", port=1884, tls=True,
                 silence_sec=SILENCE_SEC):
        self.grids = [g.strip().upper()[:4] for g in grids if g.strip()]
        self.band_of, self.grid_to_latlon = band_of, grid_to_latlon
        self.km_between, self.dist_bin, self.n_bins = km_between, dist_bin, n_bins
        self.region_of = region_of        # (locator, latlon) -> region id
        self.interval = interval_sec
        self.silence = silence_sec
        self.host, self.port, self.tls = host, port, tls
        self._lock = threading.Lock()
        self._slots = {}          # slot start (epoch) -> {"grids": {grid: {band: agg}}, "seen": set, "spots": int}
        self._up_since = None     # epoch when the current connection came up
        self._up = []             # finished (start, end) intervals when connected
        self._last_msg = None     # epoch of the last message (or of connecting)
        self._quiet = []          # finished (start, end) silences while connected
        self.last_error = None
        self.client = None

    # ---- MQTT ------------------------------------------------------------

    def start(self):
        import paho.mqtt.client as mqtt   # only needed when the feed is on
        self._mqtt = mqtt
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                        client_id="n4mi-proprecorder-" + uuid.uuid4().hex[:8])
        if self.tls:
            c.tls_set()
        c.reconnect_delay_set(min_delay=2, max_delay=120)   # growing delays, as the feed asks
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        c.on_connect_fail = self._on_connect_fail
        c.connect_async(self.host, self.port, keepalive=60)
        c.loop_start()   # background thread; reconnects by itself
        self.client = c
        log.info("Live feed: %s:%d, grids %s", self.host, self.port, ",".join(self.grids))

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            self.last_error = f"connect refused: {reason_code}"
            log.warning("Live feed %s", self.last_error)
            return
        with self._lock:
            if self._up_since is None:
                self._up_since = self._last_msg = time.time()
        self.last_error = None
        client.subscribe([(TOPIC.format(grid=g), 0) for g in self.grids])
        log.info("Live feed connected; subscribed to %d grids", len(self.grids))

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        now = time.time()
        with self._lock:
            if self._up_since is not None:
                self._note_silence(now)
                self._up.append((self._up_since, now))
                self._up_since = None
        self.last_error = f"disconnected: {reason_code}"
        log.warning("Live feed %s (reconnecting)", self.last_error)

    def _on_connect_fail(self, client, userdata):
        self.last_error = f"cannot reach {self.host}:{self.port}"
        log.warning("Live feed %s (retrying)", self.last_error)

    def _note_silence(self, now):
        """Called with the lock held when a message arrives or the connection
        ends: remember a silence that was too long to be normal."""
        if self._last_msg is not None and now - self._last_msg > self.silence:
            self._quiet.append((self._last_msg, now))
            log.warning("Live feed: connected but silent for %d s", now - self._last_msg)
        self._last_msg = now

    def heard_something(self, now=None):
        with self._lock:
            self._note_silence(time.time() if now is None else now)

    def _silent_for(self, now):
        """Seconds of the current silence if it is too long, else 0 (lock held)."""
        if self._up_since is None or self._last_msg is None:
            return 0
        gap = now - self._last_msg
        return gap if gap > self.silence else 0

    def _on_message(self, client, userdata, msg):
        self.heard_something()
        try:
            self.add_spot(json.loads(msg.payload))
        except Exception as e:   # never let one bad spot stop the feed
            log.debug("Live feed: skipped a spot (%s)", e)

    # ---- Counting ----------------------------------------------------------

    def add_spot(self, s, now=None):
        """Count one spot (the feed's JSON object). Returns True if counted."""
        now = time.time() if now is None else now
        rx_loc = str(s.get("rl") or "").upper()
        grid = rx_loc[:4]
        if grid not in self.grids:
            return False
        try:
            t = int(s["t"])
            freq = int(float(s["f"]))
        except (KeyError, TypeError, ValueError):
            return False
        if t < now - MAX_AGE_SEC or t > now + MAX_FUTURE_SEC:
            return False
        band = self.band_of(freq)
        sender = str(s.get("sc") or "").upper()
        receiver = str(s.get("rc") or "").upper()
        if band is None or not sender:
            return False
        a, b = self.grid_to_latlon(rx_loc), self.grid_to_latlon(s.get("sl"))
        km = self.km_between(a, b) if (a and b) else None
        start = t - t % self.interval
        with self._lock:
            slot = self._slots.setdefault(start, {"grids": {}, "seen": set(), "spots": 0})
            sq = s.get("sq")
            if sq is not None:
                if sq in slot["seen"]:
                    return False     # same spot twice (overlapping subscriptions)
                slot["seen"].add(sq)
            agg = slot["grids"].setdefault(grid, {}).setdefault(band, BandCount())
            agg.add(sender, receiver, rx_loc, km, s.get("md"), self.region_of(s.get("sl"), b))
            slot["spots"] += 1
        return True

    def coverage(self, start, now=None):
        """Share (0-1) of the window in which this slot's spots could arrive
        (slot start to slot end + FLUSH_DELAY_SEC) that the feed was up:
        connected, and not in a long silence."""
        now = time.time() if now is None else now
        w0, w1 = start, start + self.interval + FLUSH_DELAY_SEC
        with self._lock:
            ivs = list(self._up) + ([(self._up_since, now)] if self._up_since is not None else [])
            quiet = list(self._quiet)
            if self._silent_for(now):
                quiet.append((self._last_msg, now))

        def inside(intervals):
            return sum(max(0.0, min(e, w1) - max(s, w0)) for s, e in intervals)
        # A silence only happens while connected, so it is always part of an "up" interval.
        return round(max(0.0, min(1.0, (inside(ivs) - inside(quiet)) / (w1 - w0))), 3)

    def last_ready(self, now=None):
        """Start of the newest slot whose spot window (slot end +
        FLUSH_DELAY_SEC) has closed."""
        now = time.time() if now is None else now
        return int(now - FLUSH_DELAY_SEC) // self.interval * self.interval - self.interval

    def discard_before(self, start):
        """Drop slots older than start (late spots for slots already written)."""
        with self._lock:
            for k in [k for k in self._slots if k < start]:
                del self._slots[k]

    def take(self, start, now=None):
        """Remove a finished slot and return (rows, spots, coverage), where rows
        are {grid: {band: {...}}} with the same counts as the EM83 query."""
        cov = self.coverage(start, now)
        with self._lock:
            slot = self._slots.pop(start, {"grids": {}, "spots": 0})
            cutoff = start - 2 * (self.interval + FLUSH_DELAY_SEC)
            self._up = [(s, e) for s, e in self._up if e > cutoff]
            self._quiet = [(s, e) for s, e in self._quiet if e > cutoff]
        rows = {}
        for grid, bands in slot["grids"].items():
            for band, agg in bands.items():
                rows.setdefault(grid, {})[band] = {
                    "receivers": len(agg.receivers),
                    "senders": len(agg.senders),
                    "bins": agg.bins(self.dist_bin, self.n_bins),
                    "maxkm": agg.maxkm(),
                    "cw": len(agg.cw),
                    "detail": agg.detail(),
                    "who": dict(agg.receivers),
                }
        return rows, slot["spots"], cov

    def status(self):
        with self._lock:
            up = self._up_since is not None
            silent = self._silent_for(time.time())
        error = None if up else self.last_error
        if silent:
            error = f"connected, but silent for {int(silent // 60)} min"
        return {"grids": self.grids, "connected": up, "silent": bool(silent), "error": error}
