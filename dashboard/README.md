# Propagation Dashboard

One screen with band ratings, solar data, storm and radio blackout alerts,
NOAA's space weather scales, a MUF map and the active DXpeditions. Port
**8073**.

**Using it:** see the [user guide](USER_GUIDE.md). This page is about running it.

## How it works

The dashboard does no rating or weather work of its own.
[PropMon](../propmon/README.md) does all of that; this is a small web server
that passes PropMon's data to one page. It uses only Python's standard library
and stores nothing.

| Part of the page | Comes from |
|---|---|
| Band ratings, solar figures, NOAA scales, storm status | PropMon, through this server |
| Radio blackout alert | Worked out in the page, from PropMon's X-ray figure |
| Active DXpeditions | N4MI's DX Monitor, a separate project, through this server |
| HamQSL pictures and the KC2G MUF map | Loaded by your browser straight from the internet |

Without PropMon the page still opens, but shows no new ratings or storm status.
Without DX Monitor only the DXpeditions box is empty.

## Installing

Follow [Installing](../README.md#installing-portainer) in the main README.

| Setting | Value |
|---|---|
| Compose path | `dashboard/docker-compose.yml` |
| Image | `ghcr.io/n4mi73/propdashboard` |
| Address | `http://<server>:8073/` |
| Data folder | none |

| Variable | Default | Purpose |
|---|---|---|
| `PROPMON_URL` | N4MI's PropMon address | Where PropMon runs. Set in the compose file |

No secrets. (Until November 2026 it needed a Tempest token. It no longer does.)

**For your own station,** also change the DX Monitor address in
`dashboard_server.py`, and the call sign, grid and links in
`N4MI_PropagationDashboard.html`.

## Endpoints

| Address | What it returns |
|---|---|
| `/` | The page |
| `/api/conditions` | PropMon's current data. Error 502 when PropMon isn't answering |
| `/api/storm` | Storm and tower status. Always answers 200; `error` is filled in when PropMon is down, with the last known values |

Data is kept for up to 60 seconds, so many open pages don't add load on PropMon.

**Monitoring:** `/api/storm` shows that the dashboard is running. To be told
when PropMon's data stops as well, watch `/api/conditions`.

**Before changing `/api/storm`:** treat its field names as fixed. Other tools
may read it.

## Troubleshooting

| What you see | Likely cause |
|---|---|
| PROPMON OFFLINE | PropMon is stopped, or `PROPMON_URL` is wrong. Open PropMon's `/healthz` |
| RATINGS UNAVAILABLE | PropMon is running, but HamQSL gave it no usable solar flux |
| "DX Expeditions feed unavailable" | DX Monitor is stopped or its address has changed |
| The map or HamQSL pictures are missing | That website is down, or the browser has no internet |

## Running without Docker

Python 3.13, nothing to install. Set `PROPMON_URL`, then run
`python dashboard_server.py`.

## Files

| File | What it is |
|---|---|
| `dashboard_server.py` | The web server and the PropMon relay |
| `N4MI_PropagationDashboard.html` | The whole page: layout, style and script |
| `Dockerfile`, `docker-compose.yml` | Image and Portainer stack |
