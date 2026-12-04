"""Verify a OneInfer console session against the OneInfer API.

The console hands AgentWorks the signed-in account's developer id and access token. The OneInfer API answers
GET /v1/developer/{developer_id}/get-details only when that token belongs to that account (its auth layer refuses
another developer's id), so a successful answer proves who the person is. The token is used for this one call
and never stored or logged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote

import httpx

TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class OneInferDeveloper:
    developer_id: str
    email: str


class OneInferUnavailable(Exception):
    """The OneInfer API could not be reached or answered unexpectedly."""


async def fetch_developer(base_url: str, developer_id: str, access_token: str) -> Optional[OneInferDeveloper]:
    """The account the token belongs to, or None when the OneInfer API refuses it."""
    url = f"{base_url}/v1/developer/{quote(developer_id, safe='')}/get-details"
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
            res = await client.get(url, headers={"Authorization": f"Bearer {access_token}"})
    except httpx.HTTPError as exc:
        raise OneInferUnavailable(type(exc).__name__) from None
    if res.status_code in (401, 403, 404):
        return None
    if res.status_code != 200:
        raise OneInferUnavailable(f"HTTP {res.status_code}")
    try:
        body = res.json()
    except ValueError:
        raise OneInferUnavailable("response is not JSON") from None
    if not isinstance(body, dict) or (body.get("api_details") or {}).get("api_status") != "success":
        return None
    developer = ((body.get("data") or {}).get("developer")) or {}
    found_id = str(developer.get("developer_id") or "")
    email = str(developer.get("email") or "").strip().lower()
    # The account must be the one asked about, and it must have an email to show in AgentWorks.
    if found_id != developer_id or not email:
        return None
    return OneInferDeveloper(developer_id=found_id, email=email)
