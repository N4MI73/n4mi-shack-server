# PropMon
**Propagation & Tower Alert Backend** — N4MI | Dan Marshall

This is a technical README. PropMon has no page of its own, so there is no user
guide: you see its ratings on the [Propagation Dashboard](../dashboard/README.md),
whose [user guide](../dashboard/USER_GUIDE.md) explains the ratings and alerts.

A small, always-on Docker service that fetches HF propagation and tower/weather safety data on a
timer, applies band-condition rating logic, and serves the result as flat JSON. No UI, no
persistence beyond an in-memory cache of the last successful fetch. Runs on the NAS, independent
of both shack computers. Port **8076**.

---

## Deploy (Portainer, prebuilt image)

The image is built by GitHub Actions and published as `ghcr.io/n4mi73/propmon`
(tags `latest` + short commit SHA). Portainer only pulls it.

1. Stacks → Add stack → **Repository** (NAS environment)
2. Repository URL: `https://github.com/N4MI73/n4mi-shack-server`
3. Reference: `refs/heads/main`
4. **Compose path: `propmon/docker-compose.yml`**
5. Environment variables: `TEMPEST_TOKEN` (see below)
6. GitOps auto-updates: off — update via manual "Pull and redeploy" after the
   **Build images** run on GitHub goes green
7. Deploy, then confirm via the health check endpoint

Rollback: change `:latest` in the compose file to an earlier `:<short-sha>` tag
and redeploy.

Moved here from `streamdeck-hamradio/propmon/` on 2026-10-19, with its Git
history. Until then it was built by Portainer's Repository build method.

---

## Environment Variables

| Variable | Required | Purpose |
|---|---|---|
| `TEMPEST_TOKEN` | Only for lightning and wind | WeatherFlow Tempest API token (Tempest: Settings → Data Authorizations) |
| `RATING_MODEL_PATH` | No | Another rating model file, for tests |

Set this in Portainer's stack environment config, never in the repo. The compose file passes
it into the container with `TEMPEST_TOKEN=${TEMPEST_TOKEN}`. PropMon still runs without it:
propagation data is unaffected, and tower alerts use National Weather Service alerts alone.

**For your own station,** change the constants near the top of `propmon_server.py`:
`TEMPEST_STATION_ID`, `NWS_ZONE`, `EM83_TZ` and `EM83_LOCATION`. The band thresholds in
`rating_model.json` were tuned from EM83, so treat them as a starting point elsewhere.

---

## Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /api/instrument/propagation` | Main data endpoint |
| `GET /healthz` | Liveness check — `{"status": "ok"}` whenever the process is up, regardless of fetch/data state |
| `GET /api/v2/conditions` | Fuller data for dashboards and displays; see [v2](#v2-apiv2conditions) below |

### Who reads it

Check each of these before changing an endpoint.

| Consumer | Reads |
|---|---|
| ESP32 Propagation Monitor | v1 |
| DX Monitor (band dots) | v1 |
| Propagation Dashboard | v2 |
| Propagation Recorder | v2 |
| Ham Ops Console, at home | v2 |

**The v1 contract:** the same 10 bands in the same order and with the same names; statuses only
`good`, `fair` or `poor`; a non-empty `alerts` array; and the fields `updated`, `summary`, `sfi`,
`a_index`, `k_index`, `sunspots`, `xray` and `solar_wind` unchanged.

**v2 is a contract too:** fields may be added, never renamed or removed.

### v2: `/api/v2/conditions`

The same ratings as v1, plus:

- **For each band:** its time of day, in `bands[].tod`
- **Geomagnetic:** the penalty, the 12-hour recovery state and recent Kp
- **Solar extras from HamQSL:** Bz, proton and electron flux, aurora, signal noise, geomagnetic
  field text
- **NOAA R/S/G scales,** with the 3-day forecast
- **Sun times** at EM83
- **Tower detail:** every NWS alert, and the Tempest readings

| Top-level field | Meaning |
|---|---|
| `period` | `dawn`, `day`, `dusk` or `night`: the 40m–6m time of day at EM83. 160m and 80m have only day and night, in `bands[].tod` |
| `model_version` | The rating model in use |
| `ratings_available` | Always present. `false` when the ratings must not be used |

**Test `ratings_available`** (or `summary == "Data unavailable"`), not only `source`. It is `false`
in two cases:

| Case | What v2 sends |
|---|---|
| HamQSL is down and NOAA is the fallback | `source` is `"noaa"` |
| HamQSL's SFI is missing or below the model's `sfi_floor` (50) | `source` stays `"hamqsl"`, `solar.sfi` is null |

In both, `summary` is `"Data unavailable"`, all bands are `poor` with `tod` null, and
`geomagnetic.penalty` is null.

### v1: `/api/instrument/propagation`

```json
{
  "updated": "2026-07-16T01:15:00Z",
  "summary": "GOOD: 160m 40m 30m | FAIR: 80m 20m 17m",
  "sfi": 100,
  "a_index": 14,
  "k_index": 1,
  "sunspots": 25,
  "xray": "C4.1",
  "solar_wind": 654.6,
  "bands": [
    {"band": "160m", "status": "good"},
    {"band": "80m",  "status": "fair"}
  ],
  "alerts": [
    {"category": "tower", "level": "NONE", "message": "No active alerts"}
  ],
  "tower_status": "NONE"
}
```

`alerts` is never an empty array in steady state — a calm system returns a single `NONE`-level
placeholder entry, not nothing, so a consumer never needs a special empty-array case.

**When the band ratings are unavailable** (NOAA fallback, or an unusable SFI — since 2026-12-13),
v1 `alerts` starts with
`{"category": "propagation", "level": "CAUTION", "message": "Propagation data unavailable"}`
and the tower `NONE` placeholder is left out; real tower alerts follow it. `tower_status` still
describes the tower only. Agreed with the Desktop Instrument Series: the ESP32 keeps the first four
alerts and counts every entry on its Alerts screen. This entry is v1 only (v2 has
`ratings_available`; v2 `tower.alerts` is unchanged). The ESP32 reads `sfi`, `a_index`,
`k_index`, `sunspots`, `solar_wind`, `xray`, `tower_status`, `bands[]` and `alerts[]`
(category, level, message); status words are case-sensitive on the device.

---

## Data sources & refresh

| Data | Source | Refresh |
|---|---|---|
| SFI, sunspots, K/A-index, X-ray, solar wind | HamQSL XML (primary), NOAA SWPC K-index (fallback) | 5 min |
| Lightning, wind gust | WeatherFlow Tempest | 2 min |
| Severe weather alerts | NWS Alerts (zone-based) | 2 min |

On fetch failure, PropMon keeps serving the last successful result with its original timestamp
rather than erroring — a consumer can tell "service is down" (connection refused) apart from
"data is stale" (old `updated` timestamp).

---

## Band rating

10 bands (160m–6m), rated `good`/`fair`/`poor`. **Score = SFI × geomagnetic penalty**, compared
with each band's `[fair, good]` thresholds for its current time of day at EM83.

**The rating model lives in [`rating_model.json`](rating_model.json)** (since 2026-11-17): band
thresholds, time-of-day switches and the geomagnetic penalties. PropMon loads it at startup and
refuses to start if it is missing or invalid. v2 publishes its `model_version`, so a copy of the
model elsewhere (the Ham Ops Console's Field Mode engine) can tell when it is out of date.
**To change the model:** edit the file, bump `model_version`, rebuild and redeploy.

**Unusable SFI (since model `2026-12-13-v3.1`):** an SFI that is missing, not a number, or below
the model's `sfi_floor` (50) is treated as bad data — the bands are not rated, exactly as on the
NOAA fallback (HamQSL once sent SFI 0 for about three hours, 2026-11-19/20, and every band read
POOR as if real). v2 shows `ratings_available: false`; v1 sends `sfi` null, summary
"Data unavailable", ten `poor` bands, and the "Propagation data unavailable" alert.

- **Time of day (real sun at EM83, `astral`):** 40m–6m: dawn = sunrise ±1 h, dusk = sunset ±1 h,
  day between, night outside. 80m switches at sunset/sunrise; 160m at civil dusk/dawn.
- **Geomagnetic penalty (model 2026-11-17-v3):** K0–2 ×1.0, K3 ×0.90, K4 ×0.80, K5 ×0.70,
  K6 ×0.50, K7+ ×0.30 (fractional Kp rounded). For 12 hours after any 3-hour Kp ≥5 the penalty
  is no better than ×0.80.
- **Tuned against on-air data:** the 2026-11-17 values come from ten days of N4MI's SSB/FT8 band
  sweeps, PSKReporter reports heard in EM83 and logged contacts (Propagation Engine Roadmap,
  Ham Shack Automation). Rating scale: GOOD = DX on SSB; FAIR = DX on FT8 only, or North
  America only on SSB; POOR = North America only or nothing, even on FT8.
- Ratings are a guide to where to listen first, not a verdict — check the bands anyway.

Deliberately out of scope: atmospheric noise/QRN modeling (summer static on 160m/80m/40m).
PropMon's job is ionospheric band condition only.

---

## Tower alert levels

The highest level wins. `tower_status` and the tower entries in `alerts` follow these rules:

| Level | Lightning, last 30 min | Wind gust | NWS alerts |
|---|---|---|---|
| `CRITICAL` | | | Tornado Warning or Emergency, Severe Thunderstorm Warning, Extreme Wind Warning, Flash Flood Emergency |
| `WARNING` | within 40 km | | Severe Thunderstorm Watch, Tornado Watch, High Wind Warning, Flash Flood Warning or Watch |
| `CAUTION` | within 80 km | 15 m/s (about 35 mph) or more | Wind Advisory, Dense Fog Advisory, Special Weather Statement, other thunderstorm alerts |

"Wind Advisory" is matched as the whole name, so a Lake Wind Advisory doesn't count.

---

## Related Projects

**[N4MI Propagation Monitor](https://github.com/N4MI73/n4mi-propagation-monitor)** — an
ESP32-based desktop hardware instrument (LilyGO T-Encoder Pro, round AMOLED display) that polls
this service's `/api/instrument/propagation` endpoint to drive a live propagation display. PropMon
was built for it, but is general-purpose — anything that can make
an HTTP GET request can use this API. See that repo's own README for firmware setup and current
build status.

---

## Running without Docker

`pip install -r requirements.txt`, set `TEMPEST_TOKEN` if you have one, then
`python propmon_server.py`. Keep `rating_model.json` next to it.

---

## File structure

```
propmon/
  propmon_server.py    Flask app, background fetch threads, band-rating logic
  rating_model.json    Rating model: thresholds, time-of-day switches, penalties (model_version)
  Dockerfile            Python 3.12-slim, builds from requirements.txt (built by GitHub Actions)
  docker-compose.yml    Portainer stack definition (pulls ghcr.io/n4mi73/propmon)
  requirements.txt      flask, requests, astral
```
---

## Blog Post

This project is also described on my blog, n4mi.tech, in this article [PropMon – a Desktop Propagation Monitor](https://n4mi.tech/propmon-a-desktop-propagation-monitor/)

---
