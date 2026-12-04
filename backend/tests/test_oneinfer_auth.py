"""OneInfer console sign-in: POST /api/auth/oneinfer and the OneInfer API check behind it."""

import asyncio
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.services import oneinfer_auth
from app.services.oneinfer_auth import OneInferDeveloper, OneInferUnavailable, fetch_developer

BASE = "https://oneinfer.test"


@pytest.fixture
def oneinfer_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "ONEINFER_API_BASE_URL", BASE)


def _fake_oneinfer(monkeypatch, developer=None, error=None):
    calls = []

    async def fake(base_url, developer_id, access_token):
        calls.append((base_url, developer_id, access_token))
        if error:
            raise error
        return developer

    monkeypatch.setattr(oneinfer_auth, "fetch_developer", fake)
    return calls


def _developer():
    return OneInferDeveloper(developer_id=f"dev_{uuid.uuid4().hex[:8]}", email=f"p_{uuid.uuid4().hex[:6]}@example.com")


def test_console_session_signs_in_and_reuses_the_user(app_client: TestClient, oneinfer_on, monkeypatch):
    dev = _developer()
    calls = _fake_oneinfer(monkeypatch, developer=dev)
    body = {"developer_id": dev.developer_id, "access_token": "console-token"}

    first = app_client.post("/api/auth/oneinfer", json=body)
    assert first.status_code == 200, first.text
    assert first.json()["user"]["email"] == dev.email
    assert calls == [(BASE, dev.developer_id, "console-token")]
    me = app_client.get("/api/auth/me", headers={"Authorization": f"Bearer {first.json()['access_token']}"})
    assert me.json()["email"] == dev.email

    second = app_client.post("/api/auth/oneinfer", json=body)
    assert second.json()["user"]["id"] == first.json()["user"]["id"]


def test_refused_session_is_401(app_client: TestClient, oneinfer_on, monkeypatch):
    _fake_oneinfer(monkeypatch, developer=None)
    res = app_client.post("/api/auth/oneinfer", json={"developer_id": "dev_x", "access_token": "bad"})
    assert res.status_code == 401


def test_unreachable_oneinfer_is_502(app_client: TestClient, oneinfer_on, monkeypatch):
    _fake_oneinfer(monkeypatch, error=OneInferUnavailable("ConnectError"))
    res = app_client.post("/api/auth/oneinfer", json={"developer_id": "dev_x", "access_token": "t"})
    assert res.status_code == 502


def test_not_configured_is_503(app_client: TestClient, monkeypatch):
    monkeypatch.setattr(get_settings(), "ONEINFER_API_BASE_URL", "")
    calls = _fake_oneinfer(monkeypatch, developer=_developer())
    res = app_client.post("/api/auth/oneinfer", json={"developer_id": "dev_x", "access_token": "t"})
    assert res.status_code == 503
    assert calls == []


def test_never_links_an_existing_password_account_by_email(app_client: TestClient, oneinfer_on, monkeypatch):
    dev = _developer()
    assert app_client.post("/api/auth/register", json={"email": dev.email, "password": "long-enough-pw"}).status_code == 201
    _fake_oneinfer(monkeypatch, developer=dev)
    res = app_client.post("/api/auth/oneinfer", json={"developer_id": dev.developer_id, "access_token": "t"})
    assert res.status_code == 409


def test_rejects_malformed_developer_ids(app_client: TestClient, oneinfer_on, monkeypatch):
    calls = _fake_oneinfer(monkeypatch, developer=_developer())
    for bad in ["", "../admin", "a/b", "x" * 129]:
        assert app_client.post("/api/auth/oneinfer", json={"developer_id": bad, "access_token": "t"}).status_code == 422
    assert calls == []


def _run_fetch(monkeypatch, handler, developer_id="dev_1"):
    real_client = httpx.AsyncClient

    def client(**kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(oneinfer_auth.httpx, "AsyncClient", client)
    return asyncio.run(fetch_developer(BASE, developer_id, "tok"))


def _details(developer_id="dev_1", email="Person@Example.com", status="success"):
    return {"api_details": {"api_status": status}, "data": {"developer": {"developer_id": developer_id, "email": email}}}


def test_fetch_developer_reads_the_account(monkeypatch):
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json=_details())

    assert _run_fetch(monkeypatch, handler) == OneInferDeveloper("dev_1", "person@example.com")
    assert seen == {"url": f"{BASE}/v1/developer/dev_1/get-details", "auth": "Bearer tok"}


@pytest.mark.parametrize("response", [
    httpx.Response(401, json={}),
    httpx.Response(403, json={"detail": "You cannot access another developer's resources"}),
    httpx.Response(200, json=_details(status="error")),
    httpx.Response(200, json=_details(developer_id="dev_other")),
    httpx.Response(200, json=_details(email="")),
])
def test_fetch_developer_refuses(monkeypatch, response):
    assert _run_fetch(monkeypatch, lambda request: response) is None


@pytest.mark.parametrize("response", [httpx.Response(500, json={}), httpx.Response(200, text="<html>")])
def test_fetch_developer_reports_unexpected_answers(monkeypatch, response):
    with pytest.raises(OneInferUnavailable):
        _run_fetch(monkeypatch, lambda request: response)


def test_fetch_developer_reports_network_errors(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(OneInferUnavailable):
        _run_fetch(monkeypatch, handler)


# --- More than one console: each names its OneInfer API (issuer) and keeps its own accounts ---

OTHER = "https://other-oneinfer.test"


@pytest.fixture
def two_consoles(monkeypatch):
    monkeypatch.setattr(get_settings(), "ONEINFER_API_BASE_URL", BASE)
    monkeypatch.setattr(get_settings(), "ONEINFER_APIS", {"oneinfer": OTHER})


def _sign_in(client, developer_id, issuer=None):
    body = {"developer_id": developer_id, "access_token": "t"}
    if issuer:
        body["issuer"] = issuer
    return client.post("/api/auth/oneinfer", json=body)


def test_each_console_is_checked_with_its_own_api(app_client: TestClient, two_consoles, monkeypatch):
    dev = _developer()
    calls = _fake_oneinfer(monkeypatch, developer=dev)
    assert _sign_in(app_client, dev.developer_id).status_code == 200
    assert _sign_in(app_client, dev.developer_id, "oneinfer").status_code == 200
    assert [call[0] for call in calls] == [BASE, OTHER]


def test_same_developer_id_and_email_on_two_consoles_are_separate_users(
    app_client: TestClient, two_consoles, monkeypatch
):
    dev = _developer()
    _fake_oneinfer(monkeypatch, developer=dev)
    enterprise = _sign_in(app_client, dev.developer_id, "enterprise").json()
    other = _sign_in(app_client, dev.developer_id, "oneinfer").json()
    assert enterprise["user"]["id"] != other["user"]["id"]
    assert enterprise["user"]["email"] == other["user"]["email"] == dev.email
    # Each keeps signing in to its own user.
    assert _sign_in(app_client, dev.developer_id, "oneinfer").json()["user"]["id"] == other["user"]["id"]
    assert _sign_in(app_client, dev.developer_id).json()["user"]["id"] == enterprise["user"]["id"]


def test_a_console_without_an_api_is_503(app_client: TestClient, two_consoles, monkeypatch):
    calls = _fake_oneinfer(monkeypatch, developer=_developer())
    assert _sign_in(app_client, "dev_x", "unknown").status_code == 503
    assert _sign_in(app_client, "dev_x", "Not-Valid!").status_code == 422
    assert calls == []


def test_oneinfer_apis_alone_can_configure_enterprise(app_client: TestClient, monkeypatch):
    monkeypatch.setattr(get_settings(), "ONEINFER_API_BASE_URL", "")
    monkeypatch.setattr(get_settings(), "ONEINFER_APIS", {"enterprise": OTHER})
    dev = _developer()
    calls = _fake_oneinfer(monkeypatch, developer=dev)
    assert _sign_in(app_client, dev.developer_id).status_code == 200
    assert calls[0][0] == OTHER


def test_password_accounts_keep_unique_emails(app_client: TestClient, two_consoles, monkeypatch):
    dev = _developer()
    _fake_oneinfer(monkeypatch, developer=dev)
    assert _sign_in(app_client, dev.developer_id, "oneinfer").status_code == 200
    # A console account with this email doesn't block a password account, but a second password account is refused.
    body = {"email": dev.email, "password": "long-enough-pw"}
    assert app_client.post("/api/auth/register", json=body).status_code == 201
    assert app_client.post("/api/auth/register", json=body).status_code == 409
    assert app_client.post("/api/auth/login", json=body).status_code == 200


def test_parse_oneinfer_apis():
    from app.core.config import _parse_oneinfer_apis

    assert _parse_oneinfer_apis(" OneInfer = https://api.oneinfer.ai/ , bad, =x, y= ") == {
        "oneinfer": "https://api.oneinfer.ai"
    }
    assert _parse_oneinfer_apis("") == {}
