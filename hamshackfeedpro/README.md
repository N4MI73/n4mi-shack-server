# HamShackFeed Pro

Ham radio blogs, podcasts and YouTube channels in one feed. Your sources,
favorites and read marks are kept on the server, so every device shows the
same. Port **8074**.

**Using it:** see the [user guide](USER_GUIDE.md). This page is about running it.

This is the server edition. The version for a single Windows PC is in
[streamdeck-hamradio](https://github.com/N4MI73/streamdeck-hamradio/tree/main/hamshackfeedpro).

## How it works

A Flask server reads each source's public RSS or Atom feed every 30 minutes and
stores new entries in a SQLite database. There are no accounts and no API keys.
On its first start it adds 19 ham radio sources to begin with.

- At each refresh it takes the 10 newest entries from each feed. Older entries
  stay in the database until their source is removed.
- The page shows the newest 200 entries.
- YouTube channels work through YouTube's public channel feeds.
- **Only public internet addresses are fetched.** The server refuses addresses on
  your own network, so a pasted link can't be used to reach your other devices.

## Installing

Follow [Installing](../README.md#installing-portainer) in the main README.

| Setting | Value |
|---|---|
| Compose path | `hamshackfeedpro/docker-compose.yml` |
| Image | `ghcr.io/n4mi73/hamshackfeedpro` |
| Address | `http://<server>:8074/` |
| Data folder | `/srv/docker/hamshackfeedpro/data` on the host, `/data` in the container |

Nothing needs setting in Portainer. The image already sets these two:

| Variable | In the image | Purpose |
|---|---|---|
| `HSF_DB_PATH` | `/data/hamshackfeed.db` | Where the database is |
| `HSF_OPEN_BROWSER` | `0` | `1` opens a browser when the server starts, for use on a PC |

There is no login. Anyone who can open the page can add and remove sources.

## Data and backup

Everything is in `hamshackfeed.db`. Next to it you may see `-wal` and `-shm`
files, which can hold the latest changes, so never copy just the `.db` file
while the app runs:

```
sqlite3 hamshackfeed.db ".backup hamshackfeed-backup.db"
```

**To restore,** stop the stack, delete all `hamshackfeed.db*` files, put the
backup in place as `hamshackfeed.db`, and start the stack. An old `-wal` file
left beside a restored database can damage it.

## Monitoring and API

`/api/status` returns the number of sources and items, and the times of the last
and next refresh. It suits a simple uptime check.

| Address | Purpose |
|---|---|
| `GET /api/status` | Counts and refresh times |
| `GET /api/sources`, `POST`, `DELETE /api/sources/<id>` | List, add and remove sources |
| `POST` or `DELETE /api/sources/<id>/favorite` | Set or clear a favorite |
| `GET /api/items` | Entries. Filters: `source`, `type`, `unread=true`, `q`, `limit` (up to 500) |
| `POST` or `DELETE /api/read`, `POST /api/read/all` | Set or clear read marks |
| `POST /api/refresh`, `/api/refresh/<id>` | Refresh everything, or one source |

## Troubleshooting

| What you see | What to do |
|---|---|
| A source has a faded dot | Its last refresh failed. `/api/sources` shows the reason in `last_error`. Many sites recover by themselves |
| "is not a public internet address" | The link points to your own network, which is refused on purpose |
| Nothing new for hours | Look at "Updated" at the top of the page, then at the container's log |

## Running without Docker

Python 3.13: `pip install -r requirements.txt`, then `python server.py`. The
database is created next to `server.py`, and a browser opens by itself.

## Files

| File | What it is |
|---|---|
| `server.py` | The web server, database and refresh timer. The starting sources are listed near the top |
| `fetcher.py` | Finds, fetches and reads feeds, and refuses private addresses |
| `templates/index.html` | The whole page |
| `Dockerfile`, `docker-compose.yml`, `requirements.txt` | Image, Portainer stack and packages |
