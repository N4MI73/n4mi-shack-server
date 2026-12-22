"""
Counting shared by the EM83 query (recorder.py) and the live feed (feed.py)
============================================================================

One BandCount per 15-minute slot, grid and band, so both sources count the
same way (HSA-043, 2026-12-22). Besides the original counts it keeps:
  - detail: unique senders per mode and region, {"FT8": {"EU-W": 5}}. Modes are
    counted separately, so a station heard on FT8 and FT4 is in both. Modes keep
    the name PSKReporter gives them; the first slots (2026-12-22) lumped
    everything except FT8, FT4 and CW together as "other".
  - receivers: who was listening (callsign -> locator), because "nothing
    heard" means little without knowing how many receivers were reporting.

Regions come from regions.json: a default region per Maidenhead field (first
two letters), and latitude/longitude boxes for fields that straddle regions.
Senders with no locator, or outside every region, count under "??".
"""

import json

UNKNOWN = "??"


def mode_name(mode):
    return str(mode or "").strip().upper()[:12] or "other"


class Regions:
    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        self.version = d["version"]
        self.regions = d["regions"]
        self.ids = [r["id"] for r in self.regions]
        self.fields = d["fields"]
        self.boxes = d["boxes"]
        self.aliases = {k.lower(): v for k, v in d.get("aliases", {}).items()}
        used = set(self.fields.values()) | {b["region"] for b in self.boxes}
        used |= {i for v in self.aliases.values() for i in v}
        if len(set(self.ids)) != len(self.ids) or used - set(self.ids):
            raise ValueError(f"regions.json: duplicate or unknown region ids {sorted(used - set(self.ids))}")

    def of(self, locator, latlon):
        """Region id for a sender. latlon is the locator's centre (or None)."""
        if not latlon:
            return UNKNOWN
        lat, lon = latlon
        for b in self.boxes:
            if b["w"] <= lon < b["e"] and b["s"] <= lat < b["n"]:
                return b["region"]
        return self.fields.get(str(locator).strip().upper()[:2], UNKNOWN)


class BandCount:
    __slots__ = ("receivers", "senders", "cw", "modes", "own", "own_modes")

    def __init__(self):
        self.receivers = {}     # callsign -> locator (first 6 characters)
        self.senders = {}       # callsign -> longest km (-1 = distance unknown)
        self.cw = set()
        self.modes = {}         # mode -> {callsign: region}
        self.own = {}           # senders heard by MYCALL -> longest km
        self.own_modes = {}

    @staticmethod
    def _km(table, sender, km):
        prev = table.get(sender)
        if prev is None or (km is not None and (prev < 0 or km > prev)):
            table[sender] = km if km is not None else -1

    @staticmethod
    def _mode(table, group, sender, region):
        t = table.setdefault(group, {})
        if t.get(sender, UNKNOWN) == UNKNOWN:
            t[sender] = region

    def add(self, sender, receiver, rx_loc, km, mode, region, own=False):
        if len(rx_loc) > len(self.receivers.get(receiver, "")):
            self.receivers[receiver] = rx_loc[:6]
        group = mode_name(mode)
        self._km(self.senders, sender, km)
        self._mode(self.modes, group, sender, region)
        if group == "CW":
            self.cw.add(sender)
        if own:
            self._km(self.own, sender, km)
            self._mode(self.own_modes, group, sender, region)

    def bins(self, dist_bin, n_bins):
        out = [0] * n_bins
        for km in self.senders.values():
            if km >= 0:
                out[dist_bin(km)] += 1
        return out

    def maxkm(self):
        return int(max([k for k in self.senders.values() if k >= 0], default=0))

    def detail(self):
        return detail_json(self.modes)

    def own_detail(self):
        return detail_json(self.own_modes)


def detail_json(modes):
    out = {}
    for group in sorted(modes):
        c = {}
        for region in modes[group].values():
            c[region] = c.get(region, 0) + 1
        out[group] = dict(sorted(c.items()))
    return json.dumps(out, separators=(",", ":"))
