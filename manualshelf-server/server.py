"""
ManualShelf Server -- browse and read the shack's PDF manuals from any device
N4MI | Dan Marshall | Grovetown GA

The server edition of ManualShelf. The Windows edition (streamdeck-hamradio,
manualshelf/) opens files in Windows programs on one PC; this one reads a
folder of PDFs on the NAS and shows them in the browser.

How it works:
- The manuals folder is mounted READ-ONLY. Nothing here can change or delete a
  manual. Add one by copying it into the folder; the scan finds it.
- Everything the app writes (SQLite catalog, cover images) is in DATA_DIR.
- There is no login: LAN and Tailscale only. Never expose it to the internet,
  and don't put private documents in the manuals folder.

Environment variables:
  MANUALS_DIR     folder of PDFs                    (default /manuals)
  DATA_DIR        catalog and cover images          (default /data)
  PDFJS_DIR       unpacked PDF.js release           (default ./pdfjs)
  PDFJS_VERSION   its version, used in viewer URLs  (default dev)
  SCAN_MINUTES    how often to look for new files   (default 5)
  PORT            (default 8075)
"""

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import pymupdf
from flask import (Flask, Response, abort, jsonify, redirect, render_template,
                   request, send_file, send_from_directory)

VERSION = "2026-12-16"

BASE_DIR = Path(__file__).resolve().parent
MANUALS_DIR = Path(os.environ.get("MANUALS_DIR", "/manuals"))
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
PDFJS_DIR = Path(os.environ.get("PDFJS_DIR", BASE_DIR / "pdfjs"))
PDFJS_VERSION = os.environ.get("PDFJS_VERSION", "dev")
SCAN_MINUTES = max(1.0, float(os.environ.get("SCAN_MINUTES", "5")))
PORT = int(os.environ.get("PORT", "8075"))

DB_PATH = DATA_DIR / "manualshelf-server.db"
COVER_DIR = DATA_DIR / "covers"
STARTER_FILE = BASE_DIR / "starter_catalog.json"

# A file that changed within this many seconds may still be copying.
SETTLE_SECONDS = 5
# Page links shown per manual in search results.
MAX_PAGE_HITS = 6

TEXT_FIELDS = {"title": 200, "description": 2000, "make": 100,
               "model": 100, "category": 100, "tags": 500}

log = logging.getLogger("manualshelf")
app = Flask(__name__)


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

@contextmanager
def db():
    """One connection per use: commits on success, rolls back on error, and
    always closes (sqlite3's own context manager does not close)."""
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
            CREATE TABLE IF NOT EXISTS manuals (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                rel_path     TEXT NOT NULL UNIQUE,
                content_hash TEXT NOT NULL,
                signature    TEXT NOT NULL,
                file_size    INTEGER NOT NULL,
                page_count   INTEGER NOT NULL DEFAULT 0,
                text_pages   INTEGER NOT NULL DEFAULT 0,
                has_cover    INTEGER NOT NULL DEFAULT 0,
                missing      INTEGER NOT NULL DEFAULT 0,
                title        TEXT NOT NULL,
                description  TEXT NOT NULL DEFAULT '',
                make         TEXT NOT NULL DEFAULT '',
                model        TEXT NOT NULL DEFAULT '',
                category     TEXT NOT NULL DEFAULT '',
                tags         TEXT NOT NULL DEFAULT '',
                favorite     INTEGER NOT NULL DEFAULT 0,
                open_count   INTEGER NOT NULL DEFAULT 0,
                last_opened  TEXT NOT NULL DEFAULT '',
                added_at     TEXT NOT NULL,
                updated_at   TEXT NOT NULL DEFAULT ''
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS page_text USING fts5(
                content, manual_id UNINDEXED, page UNINDEXED
            );
        """)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Scanning the manuals folder
# ---------------------------------------------------------------------------

class Scanner:
    """Keeps the catalog in step with the folder. One scan runs at a time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.scanning = False
        self.library_ok = False
        self.message = "First scan has not finished yet"
        self.last_scan = ""
        self.waiting = 0              # files that may still be copying
        self.problems = {}            # rel_path -> (signature, reason)

    def status(self) -> dict:
        return {
            "library_ok": self.library_ok,
            "message": self.message,
            "scanning": self.scanning,
            "last_scan": self.last_scan,
            "waiting": self.waiting,
            "problems": [{"file": k, "reason": v[1]}
                         for k, v in sorted(self.problems.copy().items())],
        }

    def loop(self):
        while True:
            self.wake.clear()
            try:
                self.scan()
            except Exception as e:
                log.exception("Scan failed")
                self.library_ok = False
                self.message = f"Scan failed: {type(e).__name__}"
            # Come back soon for files that were still copying.
            self.wake.wait(SETTLE_SECONDS * 2 if self.waiting else SCAN_MINUTES * 60)

    def scan(self):
        with self.lock:
            self.scanning = True
            try:
                self._scan()
            finally:
                self.scanning = False
                self.last_scan = now_iso()

    def _scan(self):
        self.waiting = 0
        found, errors = find_pdfs()
        with db() as c:
            known = {r["rel_path"]: dict(r) for r in c.execute("SELECT * FROM manuals")}

        # An unreadable or suddenly empty folder almost always means the mount
        # or the share is the problem, not that every manual was deleted. Leave
        # the catalog alone and say so.
        if errors:
            self.library_ok = False
            self.message = "Can't read all of the manuals folder"
            log.warning("Folder errors: %s", errors[:3])
        elif not found and any(not r["missing"] for r in known.values()):
            self.library_ok = False
            self.message = "The manuals folder is empty or not mounted"
            return
        else:
            self.library_ok = True
            self.message = "" if found else "No PDFs in the manuals folder yet"

        self.problems = {k: v for k, v in self.problems.items() if k in found}

        # Entries whose file is gone: a new file with the same content is a
        # rename or move, and keeps its tags. Skipped if part of the folder
        # couldn't be read, since then "gone" isn't certain.
        gone = {} if errors else {p: r for p, r in known.items() if p not in found}

        for rel in sorted(found):
            try:
                self._process(rel, known.get(rel), gone)
            except OSError as e:
                self.problems[rel] = ("", "Can't be read")
                log.warning("%s: %s", rel, e)

        newly_missing = [r["id"] for r in gone.values() if not r["missing"]]
        if newly_missing:
            with db() as c:
                c.executemany("UPDATE manuals SET missing=1 WHERE id=?",
                              [(i,) for i in newly_missing])
            log.info("%d manual(s) no longer in the folder (tags kept)", len(newly_missing))

    def _process(self, rel, row, gone):
        path = MANUALS_DIR / rel
        st = path.stat()
        sig = signature(st)

        if row and row["signature"] == sig and not row["missing"] and (
                not row["has_cover"] or cover_path(row["content_hash"]).exists()):
            return
        if self.problems.get(rel, ("",))[0] == sig:
            return
        if time.time() - max(st.st_ctime, st.st_mtime) < SETTLE_SECONDS:
            self.waiting += 1
            return

        digest = hash_file(path)
        if row and row["content_hash"] == digest and (
                not row["has_cover"] or cover_path(digest).exists()):
            # Same content: only timestamps changed, or a missing file is back.
            with db() as c:
                c.execute("UPDATE manuals SET signature=?, missing=0 WHERE id=?",
                          (sig, row["id"]))
            self.problems.pop(rel, None)
            return

        if not row:
            match = next((p for p, r in gone.items() if r["content_hash"] == digest), None)
            if match:
                moved = gone.pop(match)
                with db() as c:
                    c.execute(
                        "UPDATE manuals SET rel_path=?, signature=?, missing=0, "
                        "category=CASE WHEN category='' THEN ? ELSE category END WHERE id=?",
                        (rel, sig, folder_category(rel), moved["id"]))
                self.problems.pop(rel, None)
                log.info("Moved: %s -> %s", match, rel)
                return

        try:
            info = read_pdf(path, digest)
        except Exception as e:
            log.warning("%s: %s", rel, e)
            self.problems[rel] = (sig, str(e) if isinstance(e, UnreadablePdf)
                                  else "Not a readable PDF")
            return
        if signature(path.stat()) != sig:       # changed while we were reading
            self.waiting += 1
            return
        self.problems.pop(rel, None)

        with db() as c:
            if row:
                mid = row["id"]
                c.execute(
                    "UPDATE manuals SET content_hash=?, signature=?, file_size=?, page_count=?, "
                    "text_pages=?, has_cover=?, missing=0, updated_at=? WHERE id=?",
                    (digest, sig, st.st_size, info["pages"], len(info["text"]),
                     info["cover"], now_iso(), mid))
                c.execute("DELETE FROM page_text WHERE manual_id=?", (mid,))
            else:
                meta = starter_entry(rel)
                mid = c.execute(
                    "INSERT INTO manuals (rel_path, content_hash, signature, file_size, page_count, "
                    "text_pages, has_cover, title, make, model, category, tags, added_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rel, digest, sig, st.st_size, info["pages"], len(info["text"]), info["cover"],
                     meta["title"], meta["make"], meta["model"], meta["category"], meta["tags"],
                     now_iso())).lastrowid
            c.executemany("INSERT INTO page_text (content, manual_id, page) VALUES (?,?,?)",
                          [(text, mid, page) for page, text in info["text"]])
            old = row["content_hash"] if row and row["content_hash"] != digest else None
            if old and not c.execute("SELECT 1 FROM manuals WHERE content_hash=?", (old,)).fetchone():
                cover_path(old).unlink(missing_ok=True)
        log.info("%s: %s (%d pages)", "Updated" if row else "Added", rel, info["pages"])


class UnreadablePdf(Exception):
    """A PDF problem worth showing in plain words."""


def find_pdfs():
    """Relative paths (with /) of every PDF, plus any folder errors. Skips
    hidden files, NAS system folders (@eaDir, #recycle) and links."""
    errors, found = [], set()
    if not MANUALS_DIR.is_dir():
        return found, [f"{MANUALS_DIR} not found"]
    for root, dirs, files in os.walk(MANUALS_DIR, onerror=errors.append):
        dirs[:] = [d for d in dirs if d[0] not in ".@#"]
        for name in files:
            full = Path(root) / name
            if name[0] in ".~" or not name.lower().endswith(".pdf") or full.is_symlink():
                continue
            rel = full.relative_to(MANUALS_DIR).as_posix()
            try:
                rel.encode("utf-8")
            except UnicodeEncodeError:
                log.warning("Skipped, unreadable file name: %r", rel)
                continue
            found.add(rel)
    return found, errors


def signature(st) -> str:
    # ctime is included because Windows copies keep the original mtime.
    return f"{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


def hash_file(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()[:32]


def cover_path(digest: str) -> Path:
    return COVER_DIR / f"{digest}.jpg"


def read_pdf(path: Path, digest: str) -> dict:
    """Page count, text by page, and a cover image saved to COVER_DIR."""
    with pymupdf.open(path, filetype="pdf") as doc:
        if doc.needs_pass:
            raise UnreadablePdf("Password-protected")
        pages = doc.page_count
        if not pages:
            raise UnreadablePdf("No pages")
        cover = 0
        try:
            page = doc[0]
            zoom = 480 / max(1, page.rect.width)
            page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(
                cover_path(digest), jpg_quality=82)
            cover = 1
        except Exception as e:
            log.warning("%s: no cover (%s)", path.name, e)
        text = []
        for i in range(pages):
            try:
                content = doc[i].get_text("text").strip()
            except Exception as e:
                log.warning("%s: page %d has no readable text (%s)", path.name, i + 1, e)
                continue
            if content:
                text.append((i + 1, content))
    return {"pages": pages, "cover": cover, "text": text}


def load_starter() -> dict:
    try:
        return json.loads(STARTER_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("Starter catalog not used: %s", e)
        return {}


STARTER = load_starter()


def folder_category(rel: str) -> str:
    parts = rel.split("/")
    return parts[0] if len(parts) > 1 else ""


def starter_entry(rel: str) -> dict:
    """Details for a manual seen for the first time: the starter catalog if it
    lists this file name, otherwise the file name and its subfolder."""
    name = rel.rsplit("/", 1)[-1]
    meta = STARTER.get(name, {})
    title = meta.get("title") or re.sub(r"[_\s]+", " ", name[:-4]).strip() or name
    return {"title": title, "make": meta.get("make", ""), "model": meta.get("model", ""),
            "category": folder_category(rel) or meta.get("category", ""),
            "tags": meta.get("tags", "")}


scanner = Scanner()


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

def squash(s: str) -> str:
    """Letters and digits only, so "ic7610" finds "IC-7610"."""
    return re.sub(r"[\W_]+", "", s.lower())


def search(c, rows, q: str):
    """Manuals whose details match every word, or with a page containing every
    word. Adds the matching page numbers to each result."""
    words = [w for w in (squash(w) for w in q.split()) if w]
    terms = re.findall(r"\w+", q.replace("_", " "))
    if not words or not terms:
        return []
    hits = {}
    match = " ".join(f'"{t}"*' for t in terms)
    for r in c.execute("SELECT manual_id, page FROM page_text WHERE page_text MATCH ? "
                       "ORDER BY manual_id, page", (match,)):
        hits.setdefault(r["manual_id"], []).append(r["page"])
    results = []
    for m in rows:
        # Fields stay separate so a match can't straddle two of them.
        fields = [squash(m[k]) for k in ("title", "make", "model", "category",
                                         "tags", "description", "rel_path")]
        in_details = all(any(w in f for f in fields) for w in words)
        pages = hits.get(m["id"], [])
        if in_details or pages:
            m["pages"], m["page_hits"] = pages[:MAX_PAGE_HITS], len(pages)
            m["in_details"] = in_details
            results.append(m)
    # Manuals about the thing first, then those that only mention it.
    results.sort(key=lambda m: not m["in_details"])
    return results


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.after_request
def headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if request.path.startswith("/api/") or request.path == "/":
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.before_request
def same_site_changes_only():
    """There is no login, so make sure another web site open in the same
    browser can't change anything: browsers won't send a cross-site JSON
    request without permission, which this server never gives."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and not request.is_json:
        abort(415)


@app.get("/")
def index():
    resp = Response(render_template("index.html", version=VERSION))
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'")
    return resp


@app.get("/healthz")
def healthz():
    return jsonify({"status": "ok"})


@app.get("/api/status")
def api_status():
    with db() as c:
        total, missing = c.execute(
            "SELECT COUNT(*) - COALESCE(SUM(missing),0), COALESCE(SUM(missing),0) FROM manuals").fetchone()
    return jsonify({**scanner.status(), "manuals": total, "missing": missing, "version": VERSION})


@app.post("/api/scan")
def api_scan():
    scanner.scan()
    return api_status()


def public(row) -> dict:
    m = {k: row[k] for k in ("id", "rel_path", "file_size", "page_count", "text_pages", "title",
                             "description", "make", "model", "category", "tags", "open_count",
                             "last_opened", "added_at", "updated_at")}
    m["favorite"] = bool(row["favorite"])
    m["cover"] = f"/cover/{row['content_hash']}.jpg" if row["has_cover"] else ""
    return m


@app.get("/api/manuals")
def api_manuals():
    q = request.args.get("q", "").strip()[:200]
    with db() as c:
        rows = [public(r) for r in c.execute(
            "SELECT * FROM manuals WHERE missing=0 ORDER BY title COLLATE NOCASE, id")]
        return jsonify(search(c, rows, q) if q else rows)


@app.patch("/api/manuals/<int:mid>")
def api_update(mid):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected an object"}), 400
    changes = {}
    for field, limit in TEXT_FIELDS.items():
        if field in data:
            if not isinstance(data[field], str) or len(data[field]) > limit:
                return jsonify({"error": f"{field}: text up to {limit} characters"}), 400
            changes[field] = data[field].strip()
    if "title" in changes and not changes["title"]:
        return jsonify({"error": "The title can't be empty"}), 400
    if "tags" in changes:
        tags = {}
        for t in changes["tags"].split(","):
            if t.strip():
                tags.setdefault(t.strip().lower(), t.strip())
        changes["tags"] = ", ".join(tags.values())
    if "favorite" in data:
        if not isinstance(data["favorite"], bool):
            return jsonify({"error": "favorite: true or false"}), 400
        changes["favorite"] = int(data["favorite"])
    with db() as c:
        if changes:
            c.execute(f"UPDATE manuals SET {', '.join(f'{k}=?' for k in changes)} WHERE id=?",
                      [*changes.values(), mid])
        row = c.execute("SELECT * FROM manuals WHERE id=?", (mid,)).fetchone()
    if not row:
        return jsonify({"error": "Not found"}), 404
    return jsonify(public(row))


def get_manual(mid):
    with db() as c:
        row = c.execute("SELECT * FROM manuals WHERE id=?", (mid,)).fetchone()
    if not row:
        abort(404)
    return row


@app.get("/read/<int:mid>")
def read(mid):
    """Count the opening and go to the PDF viewer, at ?page=N if given.
    Without a page, the viewer returns to where this device left off."""
    row = get_manual(mid)
    with db() as c:
        c.execute("UPDATE manuals SET open_count=open_count+1, last_opened=? WHERE id=?",
                  (now_iso(), mid))
    name = row["rel_path"].rsplit("/", 1)[-1]
    file_url = f"/pdf/{mid}/{quote(name)}?v={row['content_hash'][:8]}"
    url = f"/viewer/{PDFJS_VERSION}/web/viewer.html?file={quote(file_url, safe='')}"
    page = request.args.get("page", type=int)
    if page and page > 0:
        url += f"#page={page}"
    resp = redirect(url)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/pdf/<int:mid>/<path:name>")
def pdf(mid, name):
    row = get_manual(mid)                     # the path comes from the catalog, never the URL
    path = MANUALS_DIR / row["rel_path"]
    if not path.resolve().is_relative_to(MANUALS_DIR.resolve()) or not path.is_file():
        abort(404)
    return send_file(path, mimetype="application/pdf", conditional=True,
                     as_attachment="download" in request.args,
                     download_name=path.name)


@app.get("/cover/<digest>.jpg")
def cover(digest):
    if not re.fullmatch(r"[0-9a-f]{32}", digest):
        abort(404)
    return send_from_directory(COVER_DIR, f"{digest}.jpg", max_age=31536000)


VIEWER_TYPES = {".mjs": "text/javascript", ".wasm": "application/wasm",
                ".ftl": "text/plain", ".bcmap": "application/octet-stream"}


@app.get("/viewer/<version>/<path:name>")
def viewer(version, name):
    """PDF.js, Mozilla's viewer (the one in Firefox), unmodified except for a
    link back to the shelf. The version is in the URL so that an upgrade can't
    mix with files a browser cached earlier."""
    if version != PDFJS_VERSION:
        abort(404)
    if name == "web/viewer.html":
        page = (PDFJS_DIR / name).read_text(encoding="utf-8")
        page = page.replace("</head>", f'<link rel="stylesheet" href="/static/viewer-extra.css?v={VERSION}">\n'
                            f'<script src="/static/viewer-extra.js?v={VERSION}" defer></script>\n</head>', 1)
        resp = Response(page, mimetype="text/html")
        resp.headers["Cache-Control"] = "no-cache"
        return resp
    return send_from_directory(PDFJS_DIR, name, max_age=86400 * 30,
                               mimetype=VIEWER_TYPES.get(Path(name).suffix))


# ---------------------------------------------------------------------------
# Start
# ---------------------------------------------------------------------------

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    pymupdf.TOOLS.mupdf_display_errors(False)
    init_db()
    threading.Thread(target=scanner.loop, daemon=True).start()
    log.info("ManualShelf Server %s on port %d, manuals in %s", VERSION, PORT, MANUALS_DIR)
    from waitress import serve
    serve(app, host="0.0.0.0", port=PORT, threads=8)


if __name__ == "__main__":
    main()
