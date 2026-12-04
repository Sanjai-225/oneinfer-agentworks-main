"""Compatibility entry point (`uvicorn main:app`). The canonical entry point is `uvicorn app.main:app`."""

from app.main import app

__all__ = ["app"]

