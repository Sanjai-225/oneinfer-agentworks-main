# Production configuration reference

This repository no longer ships configuration for any hosting platform. This page describes what the
application itself needs from a production environment: secrets, database, URLs and CORS, migrations,
backups and troubleshooting. Commands are **Windows PowerShell**, run from `backend/`.

The backend is a single FastAPI process (API and in-process execution worker). Run
exactly **one** instance: executions, cancellation and rate limits live in that process.

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

The frontend is a standard Next.js app (`npm run build`, then `npm run start`).

---

## Docker (recommended)

One command starts two app containers, each with its **own** env file. Everything runs from the repository
root.

```
docker compose up -d --build
   ├── migrate   one-off job: brings the database schema to head, then exits (reads backend/.env.docker)
   ├── backend   FastAPI on :8000, starts only after migrate succeeded       (reads backend/.env.docker)
   ├── frontend  Next.js on :3000, starts when the backend is healthy        (reads frontend/.env.docker)
   └── caddy     HTTPS proxy, only with  --profile https                     (reads deploy/caddy.env)
```

### First run

```powershell
copy backend\.env.docker.example backend\.env.docker
copy frontend\.env.docker.example frontend\.env.docker
python backend\scripts\generate_secrets.py     # paste JWT_SECRET + CREDENTIALS_ENCRYPTION_KEY into backend\.env.docker
# fill GEMINI_API_KEY and the Supabase DATABASE_URL in backend\.env.docker
docker compose up -d --build
```

Open http://localhost:3000. Useful commands: `docker compose ps`, `docker compose logs -f backend`,
`docker compose down` (stops containers; Supabase data and volumes are kept), `docker compose up -d --build`
again after pulling new code (migrations run automatically).

### How secrets are handled

- **Never in an image.** `backend/.dockerignore` and `frontend/.dockerignore` exclude every `.env*` file, and
  the backend image sets `AGENTIC_FLOW_NO_DOTENV=1` so it would ignore one anyway. Images can be shared without
  leaking anything.
- **Given at container start.** Compose reads `backend/.env.docker` and passes the values as environment
  variables to the backend and migrate containers only. The frontend container receives `frontend/.env.docker`,
  which holds only `BACKEND_URL=http://backend:8000` (the backend's address on Docker's internal network).
- **Browser.** `NEXT_PUBLIC_API_URL` is left empty: the browser calls the frontend's same-origin `/api` proxy,
  which forwards to `BACKEND_URL` on the server side. No value reaches browser JavaScript.
- **User credentials** (keys users add in the Credentials dialog) are not env values: they are Fernet-encrypted
  in the database with `CREDENTIALS_ENCRYPTION_KEY`. Back that key up; changing or losing it makes them
  unreadable.
- Anyone with Docker access on the host can read container environment (`docker inspect`). That is the trust
  boundary of this setup.
- `backend/.env.docker`, `frontend/.env.docker` and `deploy/caddy.env` are git-ignored; the `*.example` files are
  the committed templates.

### Database

Set `DATABASE_URL` to the Supabase **session pooler** string (see [Database](#database-postgresql--supabase)).
For a try-out without Supabase, use `DATABASE_URL=sqlite+aiosqlite:////app/data/agentic_flow.db`: the file lives
on the `backend-data` Docker volume (survives restarts; removed by `docker compose down -v`). SQLite is refused
when `APP_ENV=production`.

The migrate job runs `scripts/deploy_migrations.py --apply --yes`. On an **empty** database every migration is
applied. On a database that already holds data, a pending destructive migration (drop/rename/delete) is refused
and the backend does not start; take a backup, then apply it once explicitly:

```powershell
docker compose run --rm migrate python scripts/deploy_migrations.py --apply --yes --allow-destructive
docker compose up -d
```

### URLs: with and without a domain

`PUBLIC_APP_URL` / `PUBLIC_BASE_URL` / `CORS_ORIGINS` must be the address users actually open; the backend uses
them to build form links and webhook URLs.

| Where | `APP_ENV` | `PUBLIC_APP_URL` | `PUBLIC_BASE_URL` | `CORS_ORIGINS` |
|---|---|---|---|---|
| This PC | development | `http://localhost:3000` | `http://localhost:8000` | `http://localhost:3000` |
| Server, no domain | development | `http://<ip>:3000` | `http://<ip>:8000` | `http://<ip>:3000` |
| Domain + HTTPS | production | `https://<domain>` | `https://<domain>` | `https://<domain>` |

`APP_ENV=production` refuses to start without https, so it needs a domain. With a domain whose DNS points at
the server and ports 80/443 open:

```powershell
copy deploy\caddy.env.example deploy\caddy.env      # set APP_DOMAIN
# backend\.env.docker: APP_ENV=production and the three URLs = https://<domain>
docker compose --profile https up -d --build
```

Caddy obtains the certificate automatically and routes `/api/*` to the backend and everything else to the
frontend (`deploy/Caddyfile`). Then close ports 3000/8000 to the internet in the server firewall.

### Notes

- The backend runs **one** uvicorn worker by design; do not scale the `backend` service beyond one replica.
- Inside containers `localhost` is the container itself. HTTP nodes cannot reach services on the host;
  `HTTP_ALLOW_PRIVATE_NETWORKS` stays `false`.
- Smoke test a running stack: `python backend/scripts/smoke_test_deployment.py --backend http://localhost:8000 --frontend http://localhost:3000`
  (creates two throwaway users).

### Code node (users' Python) and the code runner

Code nodes run user-written Python **only** in the `code-runner` container, never in the backend. Two extra
services in `docker-compose.yml` make that possible:

| Service | Job | Running? |
|---|---|---|
| `code-runner` | Runs each Code node execution in a fresh Python process as its own unprivileged user | Only while Code nodes run: started by the backend when one runs, stopped after `CODE_RUNNER_IDLE_MINUTES` without Code node runs (a runner `docker compose up` started is stopped at the first idle check, ~30 s) |
| `docker-proxy` | Lets the backend **start/stop** the code runner. Every other Docker call is refused; the backend never gets the Docker socket | Always (~5–10 MB RAM) |

Settings (in `backend/.env.docker`, see `.env.docker.example`):

| Variable | Default | Meaning |
|---|---|---|
| `CODE_RUNNER_URL` | `http://code-runner:8080` | Runner address (internal `sandbox` network) |
| `CODE_RUNNER_CONTAINER` | `agentworks-code-runner` | Container the proxy starts/stops |
| `CODE_RUNNER_DOCKER_URL` | `http://docker-proxy:2375` | The start/stop-only Docker proxy |
| `CODE_RUNNER_IDLE_MINUTES` | `10` | Idle time before the runner is stopped (0 MB RAM while stopped) |
| `CODE_MAX_TIMEOUT_SECONDS` | `120` | Upper limit for a node's timeout |

Runner limits are environment variables of the `code-runner` service: `RUNNER_MAX_CONCURRENCY` (2),
`RUNNER_MEMORY_MB` per run (512), `RUNNER_MAX_TIMEOUT_SECONDS` (120), `RUNNER_MAX_PROCESSES` (64),
`RUNNER_MAX_FILE_MB` (32). Libraries available to user code are listed in `code-runner/requirements.txt` (numpy,
pandas, python-dateutil, pytz, pydantic, beautifulsoup4, lxml, PyYAML, openpyxl, Jinja2); add one and run
`docker compose up -d --build`.

What the sandbox guarantees (verified against the container, `backend/tests/test_code_runner_container.py`):
- no secrets (the container has no env file; each run gets a minimal environment), no internet (`sandbox` is an
  internal network), read-only filesystem, all capabilities dropped except SETUID/SETGID, no-new-privileges;
- each run is a separate process as its own slot user (uid 20000+), with hard limits for memory, CPU time, file
  size, open files and processes, a private temporary folder, and a wall-clock timeout;
- after every run all processes of that slot user are killed and its folder deleted; `tini` (PID 1) reaps zombies.

Docker Desktop (Windows/macOS) and Docker Engine (Linux) both work as-is. For extra isolation on a Linux server,
install gVisor and add `runtime: runsc` to the `code-runner` service. The k8s manifests (`k8s/`) do not deploy a
code runner yet: there, Code nodes fail with "The code runner is not running ... could not be started" (the rest
of the workflow features are unaffected).

Without Docker (local development only): Code nodes fail with the same clear error, unless a runner is already
answering at `CODE_RUNNER_URL`; the backend uses a runner that answers and never tries to start it. To run one
by hand, from the repo root, with the packages from `code-runner/requirements.txt` installed for that Python:
`RUNNER_ISOLATION=off RUNNER_PORT=8080 python code-runner/runner/server.py`, and set
`CODE_RUNNER_URL=http://localhost:8080`. That runner is **not sandboxed** (no network block, no memory/CPU limits,
runs as your own user): only for your own test code on your own machine.

Troubleshooting: `docker compose logs code-runner` / `docker compose logs docker-proxy`. A Code node error
"The Docker proxy refused to start the code runner" means `POST=1` and `ALLOW_START=1` are missing on the proxy;
"container ... does not exist" means `docker compose up -d` has not created it yet.

### Wait node

Waits up to `WAIT_INLINE_MAX_SECONDS` (60) run inside the node; longer ones pause the run (status `paused`) and a
timer stored in the database (`wait_timers`, migration `0008`) resumes the **same** run when it is due, also
after a restart. `WAIT_MAX_SECONDS` (30 days) caps a wait; `WAIT_POLL_INTERVAL_SECONDS` (2) is the timer check
interval.

---

## Secrets

```powershell
python scripts\generate_secrets.py
```

It prints `JWT_SECRET` and `CREDENTIALS_ENCRYPTION_KEY` once.
- **`CREDENTIALS_ENCRYPTION_KEY`:** save it in a password manager. If it is ever lost or changed, all stored
  provider keys (credentials) become unreadable.
- **`JWT_SECRET`:** signs login tokens; changing it signs everyone out.

Never commit these values or put them in any file in the repository.

---

## Database (PostgreSQL / Supabase)

Local development uses SQLite (`backend/agentic_flow.db`). Production needs PostgreSQL; `APP_ENV=production`
refuses to start on SQLite.

With Supabase:
1. Create a project and save the database password.
2. **Connect** → choose the **Session pooler** connection (not "Direct connection", not "Transaction pooler").
3. Copy the URI, e.g.
   ```
   postgresql://postgres.abcdefghijkl:[YOUR-PASSWORD]@aws-0-us-west-1.pooler.supabase.com:5432/postgres
   ```
4. Replace `[YOUR-PASSWORD]` (including the brackets). URL-encode special characters: `@`→`%40`, `#`→`%23`,
   `%`→`%25`, `/`→`%2F`, `:`→`%3A`, `?`→`%3F`, `&`→`%26`.
5. This string is your **`DATABASE_URL`**. Keep it private.

You do not need to create tables or enable Supabase Auth. Migrations create and upgrade the tables and enable
row level security on every table, which blocks Supabase's public Data API from reading your data.

Keep `DB_POOL_SIZE` + `DB_MAX_OVERFLOW` below the pooler's client limit (small values such as 3 + 2 suit the
Supabase free tier).

### Migrations

- `DB_AUTO_MIGRATE=true` applies the (additive) migrations at startup.
- With `DB_AUTO_MIGRATE=false`, apply them explicitly:
  ```powershell
  python scripts\deploy_migrations.py --prompt-url            # dry run: current revision + pending list
  python scripts\deploy_migrations.py --prompt-url --apply    # apply after typing the confirmation
  ```

Migrations only add tables and columns, so an older backend version still runs on a newer schema (the app
logs a warning). Take a backup before deploying a release that changes the schema.

---

## Environment

### Backend

| Variable | Secret | Value / behaviour |
|---|---|---|
| `APP_ENV` | no | `production`: refuses to start on unsafe settings and names them in the log |
| `DATABASE_URL` | **yes** | PostgreSQL URI (Supabase: session pooler, port 5432). TLS is enforced automatically for hosted databases. |
| `CREDENTIALS_ENCRYPTION_KEY` | **yes** | Fernet key from `generate_secrets.py`; **never change it** |
| `JWT_SECRET` | **yes** | at least 32 characters |
| `PUBLIC_BASE_URL` | no | public `https://` URL of the backend; used in webhook URLs |
| `PUBLIC_APP_URL` | no | public `https://` URL of the frontend; used in hosted form links |
| `CORS_ORIGINS` | no | frontend origin(s), comma-separated, exact, no trailing slash |
| `GEMINI_API_KEY` | **yes** | AI designer; placeholder = labelled mock mode |
| `DB_AUTO_MIGRATE` | no | `true`: creates/upgrades tables at startup |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | no | connection pool size (see above) |
| `AI_ALLOW_PLATFORM_KEYS` | no | `false` in production: users use their own encrypted keys |
| `HTTP_ALLOW_PRIVATE_NETWORKS` | no | must be `false` (SSRF protection) |
| `CORS_ORIGIN_REGEX` | no | optional |

All other tuning variables have safe defaults; see `backend/.env.example`. Check an environment without
printing values: `python scripts\validate_environment.py --help`.

### Frontend

| Variable | Exposure | Value |
|---|---|---|
| `NEXT_PUBLIC_API_URL` | public (built into the browser code; changing it needs a rebuild) | backend origin, no trailing slash, no `/api` |
| `BACKEND_URL` | server-only | backend origin for the `/api` proxy and `/health` |

Never put API keys, database URLs or other secrets in frontend variables. `npm run build` runs
`scripts/check-env.mjs`, which fails on secret-looking `NEXT_PUBLIC_*` names;
`node scripts/check-env.mjs --production` also rejects a missing, non-https or localhost backend URL.

### Checks against a running deployment

```powershell
python scripts\verify_production.py --backend https://api.example.com --frontend https://app.example.com
python scripts\smoke_test_deployment.py --backend https://api.example.com --frontend https://app.example.com   # writes data
```

---

## Backups

Take your own PostgreSQL backups when you have data worth keeping, e.g. with `pg_dump`:

```powershell
$env:PGPASSWORD = Read-Host "Database password"
& "C:\Program Files\PostgreSQL\17\bin\pg_dump.exe" --format=custom --no-owner --no-privileges `
    --host <db-host> --port 5432 --username <db-user> `
    --dbname postgres --schema public --file "agentic-flow-$(Get-Date -Format yyyyMMdd).dump"
Remove-Item Env:PGPASSWORD
```

Keep the `CREDENTIALS_ENCRYPTION_KEY` together with the backup. Without it, stored credentials in the backup
cannot be decrypted.

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Log: `Refusing to start with APP_ENV=production: invalid configuration for X, Y` | The named variables are wrong. Common: `CORS_ORIGINS`/`PUBLIC_APP_URL` must start with `https://` and must not be localhost; `CREDENTIALS_ENCRYPTION_KEY` must be the exact value from `generate_secrets.py`. |
| Log: `Network is unreachable` / timeout to `db.<ref>.supabase.co` | You used Supabase's **Direct connection** (IPv6). Use the **Session pooler** string (host `*.pooler.supabase.com`, port 5432). |
| Log: `password authentication failed` | Wrong password, `[YOUR-PASSWORD]` brackets left in, or special characters not encoded. The Supabase user must be `postgres.<project-ref>`. |
| Log: `prepared statement ... already exists` | Transaction pooler (port 6543) used; switch to the session pooler (5432). |
| Log: `Tenant or user not found` | The project ref or region in the URI is wrong. Copy the string again from **Connect**. |
| Supabase project shows **Paused** | Inactive for about a week (free tier). Click **Restore** in the Supabase dashboard. |
| Browser console shows a CORS error | `CORS_ORIGINS` must equal the frontend origin exactly (no `/` at the end). Restart the backend after changing it. |
| Form links point to localhost | `PUBLIC_APP_URL` is not set to the public frontend URL. |
| Saved credentials fail after a change | `CREDENTIALS_ENCRYPTION_KEY` was changed. Put the original value back. |
| A run shows "interrupted by a server restart" | The backend restarted during the run. Run it again. |
