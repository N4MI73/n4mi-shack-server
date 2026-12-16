# ManualShelf Server

Browse, search and read a folder of PDF manuals from any computer, tablet or
phone on the network.

This is the server edition of
[ManualShelf](https://github.com/N4MI73/streamdeck-hamradio/tree/main/manualshelf),
which runs on one Windows PC, handles more file types and opens them in Windows
programs. The two are independent: separate catalogs, no syncing.

## Using it

- **Add a manual:** copy the PDF into the manuals folder. It appears within
  about 5 minutes, or choose **Scan now**.
- **Read:** choose a cover. Each device reopens a manual where it left off.
- **Search:** looks at titles, makes, models and tags, and at the text inside
  every manual, with links straight to the matching pages. Scanned manuals that
  are only pictures have no text to search.
- **Organize:** star favorites; **Edit** changes the title, make, model,
  category, tags and description, for every device.
- **Replace a manual:** save the new PDF under the same file name. Its details
  are kept. Renaming or moving a file also keeps them.
- **Remove a manual:** delete the PDF from the folder. Its details are kept in
  case it comes back.
- A new file in a subfolder gets the subfolder's name as its category.

The app can't change or delete PDFs; the folder is mounted read-only.

**There is no login.** Keep it on the LAN or a private VPN such as Tailscale,
never on the internet, and keep private documents out of the folder.

## Deploying

See the comments in `docker-compose.yml`. One environment variable is needed in
the Portainer stack: `MANUALS_PATH`, the manuals folder's path on the host.

| Check | Address |
|---|---|
| App is running | `/healthz` |
| App can read the manuals folder | `/api/status` contains `"library_ok":true` |

If the folder is unavailable or suddenly empty, the catalog is left alone and
the page says so.

## Data

`/data` holds `manualshelf-server.db` (SQLite: details, favorites, page text)
and `covers/`. Only the details and favorites can't be rebuilt from the PDFs.
Back up the database with `sqlite3 .backup`, not by copying the live file.

`starter_catalog.json` fills in details the first time a listed file name is
seen. After that, edits in the app win; changing the file has no effect on
manuals already in the catalog.

## Running without Docker

Python 3.13: `pip install -r requirements.txt`, unpack a
[PDF.js](https://github.com/mozilla/pdf.js/releases) release into `pdfjs/`, set
`MANUALS_DIR` and `DATA_DIR`, then `python server.py`.

## Third-party parts

PDF.js (Apache 2.0, added when the image is built), PyMuPDF (AGPL 3.0),
Flask, waitress, and the Syne, Literata and JetBrains Mono fonts (OFL, licenses
in `static/fonts/`).
