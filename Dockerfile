FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY assets ./assets
COPY backend ./backend
COPY data/bus.zip ./data/bus.zip
COPY data/pune_metro_gtfs.zip ./data/pune_metro_gtfs.zip
COPY pipeline/adapt_pune_gtfs.py ./pipeline/adapt_pune_gtfs.py
COPY pipeline/build_pune_metro_gtfs.py ./pipeline/build_pune_metro_gtfs.py
COPY server ./server
COPY web ./web

# Rebuild Pune static GeoJSON/JSON layers & indexed SQLite routing store inside image
RUN python pipeline/adapt_pune_gtfs.py \
    --gtfs /app/data/bus.zip \
    --metro /app/web/data/metro_lines.geojson \
    --out /app/web/data \
    --db /app/data/pune_transit.db \
    --report /app/data/PUNE_GTFS_VALIDATION.md \
    && mkdir -p /app/web/live /app/data/archive /app/data/reports \
    && useradd --create-home --shell /bin/bash appuser \
    && chown -R appuser:appuser /app

USER appuser

ENV PYTHONUNBUFFERED=1
ENV PORT=8010
EXPOSE 8010

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8010\")}/health', timeout=3)" || exit 1

# Single worker keeps the background live collector thread clean and non-duplicated
CMD ["sh", "-c", "python server/serve_pune.py --host 0.0.0.0 --port ${PORT:-8010}"]
