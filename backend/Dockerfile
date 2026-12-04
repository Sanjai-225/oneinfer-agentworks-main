# AgentWorks backend (FastAPI + execution engine).
# Secrets are NOT baked into this image: .dockerignore excludes every .env file. Values are passed at
# container start (docker-compose.yml -> env_file: backend/.env.docker).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # Never read a backend/.env file inside the container, even if one slipped into the build context.
    AGENTIC_FLOW_NO_DOTENV=1

WORKDIR /app

RUN useradd --create-home --uid 10001 app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY --chown=app:app . .
# /app/data is the mount point for the optional SQLite volume (try-out without Supabase).
RUN mkdir -p /app/data && chown app:app /app/data

USER app
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)" || exit 1

# Exactly ONE worker: executions run as in-process asyncio tasks (app/engine/worker.py). Several workers or
# replicas would split running executions, cancellation and polling state between processes.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
