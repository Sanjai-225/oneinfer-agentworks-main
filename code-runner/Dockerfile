# AgentWorks code runner: runs Code node Python in a sandbox (see runner/server.py for the isolation model).
# This image holds NO secrets and gets no env file. docker-compose.yml runs it with a read-only filesystem, a
# tmpfs /tmp, every capability dropped except SETUID/SETGID, no-new-privileges, CPU/memory/pid limits and only
# an internal (no internet) network shared with the backend.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# tini runs as PID 1: it reaps the orphaned (zombie) processes that user code leaves behind. Without it they would
# accumulate under PID 1 and count against each slot user's process limit.
RUN apt-get update && apt-get install -y --no-install-recommends tini && rm -rf /var/lib/apt/lists/*

# Libraries available to user code (add a package here and rebuild: docker compose up -d --build).
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY runner/ /app/runner/
RUN chmod -R a-w /app/runner

EXPOSE 8080

# tini (PID 1) reaps zombies and forwards SIGTERM to the server.
ENTRYPOINT ["/usr/bin/tini", "--"]

HEALTHCHECK --interval=10s --timeout=4s --start-period=10s --retries=6 \
  CMD python -I -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)" || exit 1

# The server process stays root (with only CAP_SETUID/CAP_SETGID, see docker-compose.yml) so it can start every
# run as a separate unprivileged slot user; user code never runs as root.
CMD ["python", "-I", "/app/runner/server.py"]
