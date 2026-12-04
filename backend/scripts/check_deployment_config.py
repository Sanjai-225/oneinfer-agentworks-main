"""Static checks of the deployment package: env examples, frontend build guard, routes, migrations.

Usage (PowerShell, from backend/):
    python scripts/check_deployment_config.py                      # offline checks

Reads files only; never contacts external services and never prints secret values.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from _deploy_common import BACKEND_DIR, FAIL, PASS, REPO_DIR, SKIP, Report

FRONTEND_DIR = REPO_DIR / "frontend"
# Set by the runtime, not by the operator.
PLATFORM_PROVIDED = {"AGENTIC_FLOW_NO_DOTENV", "NODE_ENV"}


def backend_env_names() -> set[str]:
    text = (BACKEND_DIR / "app" / "core" / "config.py").read_text(encoding="utf-8")
    return set(re.findall(r'os\.getenv\("([A-Z0-9_]+)"', text)) - PLATFORM_PROVIDED


def frontend_env_names() -> set[str]:
    names: set[str] = set()
    for folder in ("app", "lib", "components", "store"):
        for path in (FRONTEND_DIR / folder).rglob("*.ts*"):
            names |= set(re.findall(r"process\.env\.([A-Z0-9_]+)", path.read_text(encoding="utf-8")))
    names |= set(re.findall(r"env\.([A-Z0-9_]+)", (FRONTEND_DIR / "lib" / "backendUrl.ts").read_text("utf-8")))
    return names - PLATFORM_PROVIDED


def documented(path: Path) -> set[str]:
    return set(re.findall(r"^\s*#?\s*([A-Z][A-Z0-9_]+)=", path.read_text(encoding="utf-8"), re.MULTILINE))


def check_frontend(report: Report) -> None:
    scripts = json.loads((FRONTEND_DIR / "package.json").read_text(encoding="utf-8")).get("scripts", {})
    report.add(PASS if "build" in scripts else FAIL, "frontend build script exists in package.json")
    report.add(PASS if (FRONTEND_DIR / "package-lock.json").is_file() else FAIL,
               "package-lock.json present (npm ci)")
    report.add(PASS if "check-env" in scripts.get("prebuild", "") else FAIL,
               "prebuild env guard (scripts/check-env.mjs)")


def check_env_examples(report: Report) -> None:
    backend_doc = documented(BACKEND_DIR / ".env.example")
    missing = sorted(backend_env_names() - backend_doc)
    report.add(PASS if not missing else FAIL, "backend/.env.example documents every backend variable",
               ", ".join(missing))
    frontend_doc = documented(FRONTEND_DIR / ".env.example")
    missing = sorted(frontend_env_names() - frontend_doc)
    report.add(PASS if not missing else FAIL, "frontend/.env.example documents every frontend variable",
               ", ".join(missing))
    public_secret = [n for n in frontend_doc if n.startswith("NEXT_PUBLIC_") and re.search(
        r"SECRET|PASSWORD|TOKEN|API_KEY|DATABASE|ENCRYPTION|JWT", n[12:])]
    report.add(PASS if not public_secret else FAIL, "no secret-like NEXT_PUBLIC_ variables", ", ".join(public_secret))
    for path in (BACKEND_DIR / ".env.example", FRONTEND_DIR / ".env.example"):
        text = path.read_text(encoding="utf-8")
        leaked = re.findall(r"^\s*(?:[A-Z_]*(?:KEY|SECRET))=(?!your_|$|change-me)(\S{24,})", text, re.MULTILINE)
        report.add(PASS if not leaked else FAIL, f"{path.relative_to(REPO_DIR)} has no real-looking secrets")


def check_git_hygiene(report: Report) -> None:
    try:
        tracked = subprocess.run(["git", "ls-files"], cwd=REPO_DIR, capture_output=True, text=True,
                                 check=True).stdout.splitlines()
    except Exception as exc:  # noqa: BLE001
        report.add(SKIP, "git hygiene", f"git unavailable ({type(exc).__name__})")
        return
    bad = [f for f in tracked if re.search(r"(^|/)\.env(\.local|\.production)?$", f) or f.endswith((".db", ".pem"))]
    report.add(PASS if not bad else FAIL, "no .env / database / key files tracked by git", ", ".join(bad))


def check_app(report: Report) -> None:
    import os

    os.environ.setdefault("AGENTIC_FLOW_NO_DOTENV", "1")
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from app.main import app

    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # duplicate operation ids for multi-method webhook routes are harmless here
        paths = set(app.openapi()["paths"])
    for path in ("/health", "/health/ready", "/api/webhooks/{workflow_id}/{token}", "/api/public/forms/{form_id}"):
        report.add(PASS if path in paths else FAIL, f"route {path} exists")
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    report.add(PASS if len(heads) == 1 else FAIL, "migrations have a single head", ", ".join(heads))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args()
    report = Report()
    check_frontend(report)
    check_env_examples(report)
    check_git_hygiene(report)
    check_app(report)
    return report.finish("Deployment configuration")


if __name__ == "__main__":
    raise SystemExit(main())
