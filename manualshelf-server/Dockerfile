# ManualShelf Server -- Dockerfile
# Built by GitHub Actions and published as ghcr.io/n4mi73/manualshelf-server
# (see .github/workflows/build-images.yml). Portainer only pulls the image.

FROM python:3.13-slim AS pdfjs

# PDF.js: Mozilla's PDF viewer, official release, "legacy" build (also works on
# older tablet browsers). Version and checksum are pinned; to upgrade, change
# both here and PDFJS_VERSION below.
ADD --checksum=sha256:55138aa33b5f1f6f68809895338b947f395f344eb6381d424b2420d6daa6a844 \
    https://github.com/mozilla/pdf.js/releases/download/v6.5.438/pdfjs-6.5.438-legacy-dist.zip /pdfjs.zip
RUN python -m zipfile -e /pdfjs.zip /pdfjs \
    && find /pdfjs \( -name '*.map' -o -name '*.pdf' \) -delete \
    && chmod -R a+rX /pdfjs

FROM python:3.13-slim

WORKDIR /app

# Flask + waitress serve the pages, PyMuPDF reads covers and text from the PDFs.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --from=pdfjs /pdfjs ./pdfjs
COPY server.py starter_catalog.json ./
COPY templates/ ./templates/
COPY static/ ./static/

# /manuals: the PDFs, mounted read-only. /data: catalog and covers.
ENV PDFJS_VERSION=6.5.438 \
    MANUALS_DIR=/manuals \
    DATA_DIR=/data \
    PYTHONUNBUFFERED=1

EXPOSE 8075

# Python as PID 1 ignores SIGTERM; SIGINT gives a clean, fast stop.
STOPSIGNAL SIGINT

CMD ["python", "server.py"]
