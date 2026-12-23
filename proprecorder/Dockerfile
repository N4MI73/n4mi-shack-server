# Propagation Recorder -- Dockerfile
# Built on GitHub by .github/workflows/build-images.yml and published to
# ghcr.io; Portainer on n4misrv only pulls the finished image.
# Standard library only, except paho-mqtt for the live PSKReporter feed
# (feed.py, HSA-039, 2026-12-13). Without it the recorder runs, feed off.

FROM python:3.13-slim

WORKDIR /app

RUN pip install --no-cache-dir paho-mqtt==2.2.0

COPY recorder.py feed.py counts.py suggest.py conditions.py regions.json sweep_rules.json index.html ./

ENV PYTHONUNBUFFERED=1

EXPOSE 8088

# Ctrl+C-style stop so the server shuts down cleanly on "docker stop"
STOPSIGNAL SIGINT

CMD ["python", "recorder.py"]
