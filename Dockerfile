# The 큐비 server: one uvicorn process (02 4.1). Built by deploy/compose.yml.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CUEVY_DATA=/data
WORKDIR /app

# Dependencies first, so a code change does not reinstall them: install the project with an
# empty package, then remove it. The code runs from /app (python -m from this folder).
COPY pyproject.toml ./
RUN mkdir server && touch server/__init__.py \
    && pip install --no-cache-dir . && pip uninstall -y cuevy \
    && rm -rf server build *.egg-info

COPY server ./server
COPY web ./web

# The data disk is mounted at /data and belongs to uid 1000 (docs/deploy.md).
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin cuevy \
    && mkdir -p /data && chown cuevy /data
USER cuevy

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/v1/health', timeout=4)"]

# One process: live meetings, their SSE subscribers and the purge loop are in its memory.
CMD ["python", "-m", "uvicorn", "server.app:app", "--host", "0.0.0.0", "--port", "8000", \
     "--workers", "1", "--no-server-header", "--no-access-log", "--timeout-graceful-shutdown", "10"]
