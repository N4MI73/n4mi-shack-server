# ManualShelf Server

Browse, search and read a folder of PDF manuals from any computer, tablet or
phone on the network. Port **8075**.

**Using it:** see the [user guide](USER_GUIDE.md). This page is about running it.

This is the server edition of
[ManualShelf](https://github.com/N4MI73/streamdeck-hamradio/tree/main/manualshelf),
which runs on one Windows PC, handles more file types and opens them in Windows
programs. The two are independent: separate catalogs, no syncing.

## How it works

The app looks through one folder of PDFs every 5 minutes. For each new or
changed file it stores the page count, a cover picture and the text of every
page. Reading happens in the browser with PDF.js, the viewer from Firefox, so
devices need no PDF program.

- **The manuals folder is mounted read-only.** The app can't change or delete a
  PDF.
- Replacing, renaming or moving a file keeps its title, tags and favorite.
- If the folder is unavailable or suddenly empty, the catalog is left alone and
  the page says so.

**There is no login.** Keep it on the LAN or a private VPN such as Tailscale,
never on the internet. Keep private documents and license keys out of the
folder: anyone who can open the page can read and download everything in it.

## Installing

Run it on the machine that holds the PDFs, so that there is no second copy and
no network share in between. Then follow
[Installing](../README.md#installing-portainer) in the main README.

| Setting | Value |
|---|---|
| Compose path | `manualshelf-server/docker-compose.yml` |
| Image | `ghcr.io/n4mi73/manualshelf-server` |
| Address | `http://<server>:8075/` |
| Data folder | `/volume2/docker/manualshelf-server/data` on the host, `/data` in the container |

**Required in Portainer:** `MANUALS_PATH`, the folder's path as the host itself
knows it. That is usually not the path you see from Windows: a share opened as
`S:\Manuals` may be `/volume1/Shared/Manuals` on a NAS.

If the path is wrong, the deployment stops with `bind source path does not
exist`. That is deliberate. Otherwise a typing mistake would create an empty
folder and the shelf would look empty.

The image sets the rest. You would change these only without Docker:

| Variable | Default | Purpose |
|---|---|---|
| `MANUALS_DIR` | `/manuals` | Folder of PDFs, inside the container |
| `DATA_DIR` | `/data` | Catalog and covers |
| `SCAN_MINUTES` | `5` | How often to look for new files |
| `PORT` | `8075` | Port |
| `PDFJS_DIR`, `PDFJS_VERSION` | set in the image | Where the viewer is, and its version |

## Monitoring

| Check | Address |
|---|---|
| App is running | `/healthz` |
| App can read the manuals folder | `/api/status` contains `"library_ok":true` |

The second is the more useful one: it also notices when the folder is missing.

## Data and backup

`/data` holds `manualshelf-server.db` (SQLite: details, favorites, page text)
and `covers/`. Only the details and favorites can't be rebuilt from the PDFs.
Back up the database with `sqlite3 .backup`, not by copying the live file.
`covers/` doesn't need a backup.

`starter_catalog.json` fills in details the first time a listed file name is
seen. After that, edits in the app win; changing the file has no effect on
manuals already in the catalog.

## Troubleshooting

| What the page says | What to do |
|---|---|
| "The manuals folder is empty or not mounted" | Check `MANUALS_PATH` and that the share is there. Tags and details are safe |
| "Can't read all of the manuals folder" | Part of the folder can't be opened. Check its permissions |
| "Password-protected" | Remove the password in a PDF program and save the file again |
| "Not a readable PDF" | The file is damaged or not really a PDF. Download it again |
| "still copying" | Wait. It checks again within seconds |

## Running without Docker

Python 3.13: `pip install -r requirements.txt`, unpack a
[PDF.js](https://github.com/mozilla/pdf.js/releases) release into `pdfjs/`, set
`MANUALS_DIR` and `DATA_DIR`, then `python server.py`.

## Files

| File | What it is |
|---|---|
| `server.py` | Scanner, catalog, search and web server |
| `templates/`, `static/` | The page |
| `starter_catalog.json` | Details for N4MI's manuals, by file name |
| `Dockerfile`, `docker-compose.yml`, `requirements.txt` | Image (which also fetches PDF.js), Portainer stack and packages |

## Third-party parts

PDF.js (Apache 2.0, added when the image is built), PyMuPDF (AGPL 3.0),
Flask, waitress, and the Syne, Literata and JetBrains Mono fonts (OFL, licenses
in `static/fonts/`).
