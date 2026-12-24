# N4MI Shack Server

The always-on web apps behind N4MI's ham shack: band conditions, a record of
what is really being heard, a ham radio news feed and a manual library. Each
one runs as a small Docker container at home and opens in the browser of any
computer, tablet or phone on the network.

This is the **server edition**. The original Windows versions, and the
"Stream Deck for Ham Radio" blog series they come from, are in
[streamdeck-hamradio](https://github.com/N4MI73/streamdeck-hamradio) and still
work as they are.

## The apps

| App | What it is for | Port | Read more |
|---|---|---|---|
| **Propagation Dashboard** | Band ratings, solar data, storm and radio blackout alerts, and active DXpeditions on one screen | 8073 | [User guide](dashboard/USER_GUIDE.md) · [Technical](dashboard/README.md) |
| **PropMon** | The engine behind the dashboard: rates each band and watches the weather for the tower. Serves data only; it has no page | 8076 | [Technical](propmon/README.md) |
| **Propagation Recorder** | Records the ratings next to what stations nearby really hear, and says in plain words which bands have been worth trying | 8088 | [Technical](proprecorder/README.md) · the user guide is the app's own Guide tab |
| **HamShackFeed Pro** | Ham radio blogs, podcasts and YouTube channels in one feed, with read marks shared by all your devices | 8074 | [User guide](hamshackfeedpro/USER_GUIDE.md) · [Technical](hamshackfeedpro/README.md) |
| **ManualShelf Server** | Browse, search and read your PDF manuals | 8075 | [User guide](manualshelf-server/USER_GUIDE.md) · [Technical](manualshelf-server/README.md) |

[`field-engine/`](field-engine/README.md) is not an app. It is a copy of
PropMon's rating engine for the portable Ham Ops Console, which has to rate the
bands with no home network.

**Which one do I want?** HamShackFeed Pro and ManualShelf Server each run on
their own and work for any station. The Propagation Dashboard and the Recorder
need PropMon, and PropMon is set up for N4MI's location: see
[Using it at your own station](#using-it-at-your-own-station).

## How they fit together

```mermaid
flowchart LR
    SRC["HamQSL, NOAA, NWS<br/>and a Tempest weather station"] --> PM[PropMon]
    PM --> DASH[Propagation Dashboard]
    PM --> REC[Propagation Recorder]
    PM --> OTHER["Desk instruments<br/>DX Monitor<br/>Ham Ops Console"]
    PSK[PSKReporter] --> REC
    OP([Your band sweeps]) --> REC
    DXM[DX Monitor] -->|active DXpeditions| DASH
    RSS[Blogs, podcasts, YouTube] --> FEED[HamShackFeed Pro]
    PDF[(Folder of PDFs)] --> MS[ManualShelf Server]
```

The Recorder only watches. Nothing depends on it, and PropMon never reads from
it. The desk instruments, DX Monitor and Ham Ops Console are separate projects.

## Installing (Portainer)

You need a computer that is always on, with Docker and
[Portainer](https://www.portainer.io/). Each app is its own stack.

1. In Portainer, pick the environment, then **Stacks → Add stack → Repository**.
2. Repository URL: `https://github.com/N4MI73/n4mi-shack-server`
3. Reference: `refs/heads/main`
4. Compose path and variables: from the table below.
5. Deploy, then open `http://<server>:<port>/`.

| App | Compose path | Variables to set in Portainer | Data folder on the host |
|---|---|---|---|
| Propagation Dashboard | `dashboard/docker-compose.yml` | none | none |
| PropMon | `propmon/docker-compose.yml` | `TEMPEST_TOKEN` (optional, secret) | none |
| Propagation Recorder | `proprecorder/docker-compose.yml` | none needed; two optional | `/srv/docker/proprecorder/data` |
| HamShackFeed Pro | `hamshackfeedpro/docker-compose.yml` | none | `/srv/docker/hamshackfeedpro/data` |
| ManualShelf Server | `manualshelf-server/docker-compose.yml` | `MANUALS_PATH` (required) | `/volume2/docker/manualshelf-server/data` |

The data folders and the PropMon address in the compose files are N4MI's. Change
them for your own server before deploying, in your own copy of this repository.

At N4MI, PropMon and ManualShelf Server run on the NAS, and the other three on
a mini-PC.

## Updating and rolling back

Images are built on GitHub, not on the server. Every push to `main` that
touches an app folder runs the **Build images** workflow, which publishes all
five to `ghcr.io/n4mi73/` as `propdashboard`, `propmon`, `proprecorder`,
`hamshackfeedpro` and `manualshelf-server`.

**To update an app:**

1. Change the code on GitHub.
2. Wait for the **Build images** run to go green (Actions tab, a minute or two).
3. Use **Pull and redeploy** on the stack. Every redeploy fetches the newest
   image.

A change to the documentation alone also starts a build, but needs no redeploy.

**To roll back:** each image is also tagged with its short commit ID. Change
`:latest` in the compose file to an earlier `:<short-sha>` and redeploy.

**Why not build in Portainer?** It can't build images on a server connected
through the Portainer Agent. The build fails with
`failed to list workers ... http2: frame too large`
([portainer#13255](https://github.com/portainer/portainer/issues/13255)).

**A new image is private at first.** After the first build of a new app, set
its package to Public on GitHub (Packages → the image → Package settings), or
Portainer can't pull it.

## Backups

Three apps keep data, each in one SQLite database inside its data folder. Keep
those folders as they are, not as named Docker volumes, so that a backup of the
host picks them up.

**Don't copy a live database file.** Recent changes can sit in a second file
next to it. Use `sqlite3 <file> ".backup <copy>"`, or Python's `sqlite3` backup.

| App | What you would lose |
|---|---|
| Propagation Recorder | The whole history. It can't be collected again |
| HamShackFeed Pro | Your sources, favorites and read marks |
| ManualShelf Server | Titles, tags and favorites. The rest is rebuilt from the PDFs |

## Security

- **There is no login on any of these apps.** Keep them on your home network or
  a private VPN such as Tailscale. Never open their ports to the internet.
- **Secrets go in Portainer, never in this repository.** There is only one: the
  WeatherFlow Tempest token for PropMon.

## Using it at your own station

| App | What to change |
|---|---|
| HamShackFeed Pro | Nothing. Add and remove sources on the page |
| ManualShelf Server | Nothing beyond the two folders. `starter_catalog.json` only fills in details for N4MI's own manuals |
| PropMon | Location, time zone, weather zone and Tempest station: constants near the top of `propmon_server.py`. The band thresholds were tuned from EM83 |
| Propagation Dashboard | The PropMon address in the compose file; the call sign, grid and links in the page; the DX Monitor address in `dashboard_server.py` |
| Propagation Recorder | Environment variables: grid, call sign, time zone, nearby grids and the PropMon address |

## Running without Docker

Every app also runs directly with Python. The steps are in each app's technical
README.

73 de N4MI — [n4mi.tech](https://n4mi.tech)
