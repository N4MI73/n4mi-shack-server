# Propagation Recorder

Every 15 minutes it saves the band ratings next to what stations nearby are
really hearing, and keeps the history for good. It shows which bands have been
worth trying, and whether the ratings are right. Port **8088**.

**Using it:** open the page and choose the **Guide** tab. It covers the daily
routine, logging a sweep, every tab, and what to do when something looks wrong.
This page is about running it.

![The Big picture tab: which bands have been worth trying](docs/big-picture.png)

## What it records

| Source | What is kept, every quarter hour |
|---|---|
| [PropMon](../propmon/README.md) | Rating and time of day for each band, the model version, and the solar figures behind it |
| HamQSL | Its worldwide day and night ratings, for comparison |
| PSKReporter query | Stations heard by receivers in the home grid: by band, distance, mode and region, and which receivers reported |
| PSKReporter live feed | The same for the home grid and the grids around it |
| You | Band sweeps on FT8 and SSB, and a station log (antenna changes, outages) |

It also marks **condition windows**, such as low solar flux, storms, or times
when PropMon and the air disagree.

**Rules it follows:**

- **It only watches.** PropMon never reads from it. If it stops, nothing else
  does.
- **Missing is never zero.** A source that fails is stored as empty, so an
  outage can't look like a dead band.
- **The same data is collected in all conditions.** Condition windows only label
  it. Otherwise the averages would lean toward unusual days.

## Installing

Follow [Installing](../README.md#installing-portainer) in the main README.
PropMon has to be running first.

| Setting | Value |
|---|---|
| Compose path | `proprecorder/docker-compose.yml` |
| Image | `ghcr.io/n4mi73/proprecorder` |
| Address | `http://<server>:8088/` |
| Data folder | `/srv/docker/proprecorder/data` on the host, `/data` in the container |
| Outgoing connections | PropMon; `hamqsl.com`; `retrieve.pskreporter.info`; `mqtt.pskreporter.info` port 1884 |

**Optional, in Portainer:**

| Variable | Default | Purpose |
|---|---|---|
| `PSKR_APPCONTACT` | empty | An email address where PSKReporter's operator can reach you |
| `FEED_GRIDS` | `EM83,EM73,EM84,EM93,EM92` | Grids for the live feed, four characters each |

**For your own station,** set these in the compose file:

| Variable | Default | Purpose |
|---|---|---|
| `PROPMON_URL` | N4MI's PropMon address | Where PropMon runs |
| `GRID` | `EM83` | Home grid, four characters |
| `MYCALL` | `N4MI` | Your call sign, to pick out your own reports |
| `HOME_TZ` | `America/New_York` | Time zone for the Big picture |

Less often needed: `DX_KM` (4000), `FEED` (`off` stops the live feed), `DB_PATH`
and `PORT`.

**Be a good guest.** PSKReporter is a free service that asks for no more than
one query every 5 minutes; this makes one every 15. The live feed is run by a
volunteer. Keep one connection per user and a short list of grids.

## Monitoring

`/healthz` answers 200 while all is well. It answers 503 when data is being lost:

- nothing has been recorded for 40 minutes, or
- the PSKReporter query or the live feed has brought nothing for 2 hours.

Watch it with an uptime monitor. A gap can't be filled in later, because
PSKReporter reaches back only 24 hours at most.

## Data and backup

Everything is in one SQLite file, `proprecorder.db`. **This history can't be
collected again,** so include it in your backups, and use `sqlite3 .backup`
rather than copying the live file.

**Export everything as CSV** on the Station and data tab (or
`/api/export.csv`) gives a second copy in plain text. Make one before each
redeploy, and always before deleting the data folder.

**Updates and rollback:** a new version only adds to the database, so an older
image still runs on it.

## Changing the rules

| File | What it controls |
|---|---|
| `sweep_rules.json` | Suggested sweeps, dated campaigns and condition windows. Changing a condition rebuilds its history at the next start |
| `regions.json` | The 21 world regions. Give it a new `version` when a border moves: stored counts keep the version they were made with |

Both are part of the image, so a change needs a new build and a redeploy.

## Addresses

| Address | What it returns |
|---|---|
| `/#picture`, `#now`, `#sweeps`, `#accuracy`, `#station`, `#guide` | A tab of the page. Good for a bookmark or a Stream Deck button |
| `/healthz` | Health, as above |
| `/api/export.csv` | Everything recorded |

The page's other `/api/` addresses are for the page itself and may change.

There is no login. Anyone who can open the page can add and delete sweeps.

## Running without Docker

Python 3.13:

```
pip install paho-mqtt==2.2.0 tzdata
```

Set `DB_PATH` to a file you can write and `PROPMON_URL` to your PropMon, then run
`python recorder.py`. Without paho-mqtt it still runs, with the live feed off.

**Tests:** `python -m unittest test_recorder` in this folder. They need no
network.

## Files

| File | What it is |
|---|---|
| `recorder.py` | Schedule, sources, database and web server |
| `feed.py` | The live PSKReporter feed |
| `counts.py`, `regions.json` | Counting stations by distance, mode and region |
| `conditions.py` | Condition windows |
| `suggest.py`, `sweep_rules.json` | Suggested sweeps, and the rules for them and the windows |
| `bigpicture.py` | The sentences and figures on the Big picture tab, and the scoreboard |
| `index.html`, `guide.html` | The page, and its Guide tab |
| `test_recorder.py` | Tests |
