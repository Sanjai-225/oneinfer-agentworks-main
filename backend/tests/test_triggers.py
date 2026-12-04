"""Form Submission and Webhook triggers (Milestone 2, Phase 5) and the removed Schedule Trigger.

Form tests submit through the real public HTTP endpoint.
"""

from __future__ import annotations

import time

import pytest
from builders import edge, node, workflow
from conftest import register, wait_for_execution

from app.core.config import get_settings
from app.core.ratelimit import limiter

FORM_CONFIG = {
    "title": "Project enquiry", "description": "Tell us about your project.",
    "fields": [
        {"key": "name", "label": "Name", "type": "text", "required": True, "max_length": 100},
        {"key": "email", "label": "Email", "type": "email", "required": True},
        {"key": "budget", "label": "Budget", "type": "number", "required": True, "min": 0, "max": 1_000_000},
        {"key": "plan", "label": "Plan", "type": "select", "options": ["starter", "pro"]},
        {"key": "details", "label": "Details", "type": "textarea"},
        {"key": "consent", "label": "I agree", "type": "checkbox", "required": True},
    ],
    "success_message": "Thanks, we will be in touch!",
}
VALID = {"name": "Ada", "email": "ada@example.com", "budget": "5000", "plan": "pro", "details": "", "consent": True}


@pytest.fixture(autouse=True)
def _reset_limits():
    limiter.reset()
    yield
    limiter.reset()


def form_workflow(base_url: str) -> dict:
    """Workflow F: Form -> Set -> If -> HTTP (high) / HTTP (low) -> End."""
    return workflow("Workflow F", [
        node("form_trigger_1", "core.form_trigger", FORM_CONFIG),
        node("set_1", "core.set", {"fields": [
            {"name": "budget", "value": "{{trigger.submission.budget}}", "type": "number"},
            {"name": "email", "value": "{{trigger.submission.email}}", "type": "string"}]}),
        node("if_1", "core.if", {"conditions": {"combinator": "all", "rules": [
            {"left": "{{nodes.set_1.output.budget}}", "operator": "gte", "right": 1000}]}}),
        node("http_1", "http.request", {"method": "POST", "url": f"{base_url}/echo", "query": {"lane": "high"},
                                        "body_type": "json", "body": {"email": "{{nodes.set_1.output.email}}"}}),
        node("http_2", "http.request", {"method": "POST", "url": f"{base_url}/echo", "query": {"lane": "low"},
                                        "body_type": "json", "body": {"email": "{{nodes.set_1.output.email}}"}}),
        node("end_1", "core.end", {"output": {"lane": "{{input.body.query.lane}}",
                                              "budget": "{{nodes.set_1.output.budget}}"}}),
    ], [edge("e1", "form_trigger_1", "set_1"), edge("e2", "set_1", "if_1"),
        edge("e3", "if_1", "http_1", "true"), edge("e4", "if_1", "http_2", "false"),
        edge("e5", "http_1", "end_1"), edge("e6", "http_2", "end_1")])


def create(client, headers, definition):
    res = client.post("/api/workflows", json={"definition": definition}, headers=headers)
    assert res.status_code == 201, res.text
    assert res.json()["validation"]["valid"], res.json()["validation"]["issues"]
    return res.json()


def form_id_of(client, headers, wf_id):
    forms = client.get(f"/api/workflows/{wf_id}/forms", headers=headers).json()
    assert len(forms) == 1
    return forms[0]


def executions(client, headers, wf_id):
    return client.get(f"/api/workflows/{wf_id}/executions", headers=headers).json()


def wait_for_new_execution(client, headers, wf_id, count=1, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = executions(client, headers, wf_id)
        if len(rows) >= count:
            return rows
        time.sleep(0.05)
    raise AssertionError("no execution started")


# =============================================================================================== form
def test_public_form_definition_is_sanitised(app_client, auth_headers, http_server):
    wf = create(app_client, auth_headers, form_workflow(http_server))
    info = form_id_of(app_client, auth_headers, wf["id"])
    assert info["form_id"].startswith("frm_") and len(info["form_id"]) >= 24
    assert info["url"].endswith(f"/forms/{info['form_id']}")
    res = app_client.get(f"/api/public/forms/{info['form_id']}")
    assert res.status_code == 200
    body = res.json()
    assert body["title"] == "Project enquiry" and [f["key"] for f in body["fields"]][:2] == ["name", "email"]
    text = res.text
    for private in (wf["id"], "set_1", "http", "user_id", "success_message", http_server):
        assert private not in text


def test_valid_submission_starts_workflow_and_routes_branches(app_client, auth_headers, http_server):
    wf = create(app_client, auth_headers, form_workflow(http_server))
    form_id = form_id_of(app_client, auth_headers, wf["id"])["form_id"]
    res = app_client.post(f"/api/public/forms/{form_id}", json={"data": VALID, "_hp": ""})
    assert res.status_code == 202 and res.json() == {"ok": True, "message": "Thanks, we will be in touch!"}
    assert "exe_" not in res.text
    row = wait_for_new_execution(app_client, auth_headers, wf["id"])[0]
    assert row["trigger_type"] == "form"
    detail = wait_for_execution(app_client, auth_headers, row["id"])
    assert detail["status"] == "completed", detail
    assert detail["output"] == {"lane": "high", "budget": 5000}
    trigger = next(n for n in detail["nodes"] if n["node_id"] == "form_trigger_1")["output"]
    assert trigger["submission"]["budget"] == 5000 and trigger["submission"]["consent"] is True
    assert trigger["submission"]["details"] is None and trigger["form_id"] == form_id and trigger["submitted_at"]
    statuses = {n["node_id"]: n["status"] for n in detail["nodes"]}
    assert statuses["http_1"] == "success" and statuses["http_2"] == "skipped"

    low = app_client.post(f"/api/public/forms/{form_id}", json={"data": {**VALID, "budget": 20}})
    assert low.status_code == 202
    rows = wait_for_new_execution(app_client, auth_headers, wf["id"], count=2)
    detail = wait_for_execution(app_client, auth_headers, rows[0]["id"])
    assert detail["output"] == {"lane": "low", "budget": 20}


@pytest.mark.parametrize("data,field,fragment", [
    ({**VALID, "email": "not-an-email"}, "email", "valid email"),
    ({k: v for k, v in VALID.items() if k != "name"}, "name", "required"),
    ({**VALID, "budget": "lots"}, "budget", "must be a number"),
    ({**VALID, "budget": -5}, "budget", "at least 0"),
    ({**VALID, "plan": "enterprise"}, "plan", "listed options"),
    ({**VALID, "consent": False}, "consent", "must be checked"),
    ({**VALID, "name": "x" * 101}, "name", "at most 100"),
    ({**VALID, "admin": True}, "_form", "Unknown field"),
])
def test_invalid_submissions_are_rejected_without_starting_a_run(app_client, auth_headers, http_server, data,
                                                                 field, fragment):
    wf = create(app_client, auth_headers, form_workflow(http_server))
    form_id = form_id_of(app_client, auth_headers, wf["id"])["form_id"]
    res = app_client.post(f"/api/public/forms/{form_id}", json={"data": data})
    assert res.status_code == 422
    assert fragment in res.json()["errors"][field]
    time.sleep(0.1)
    assert executions(app_client, auth_headers, wf["id"]) == []


def test_invalid_form_token_inactive_workflow_and_rotation(app_client, auth_headers, http_server):
    assert app_client.get("/api/public/forms/frm_doesnotexist").status_code == 404
    assert app_client.post("/api/public/forms/frm_doesnotexist", json={"data": VALID}).status_code == 404
    assert app_client.get("/api/public/forms/../../etc").status_code == 404
    wf = create(app_client, auth_headers, form_workflow(http_server))
    form_id = form_id_of(app_client, auth_headers, wf["id"])["form_id"]
    assert app_client.patch(f"/api/workflows/{wf['id']}/active", json={"active": False},
                            headers=auth_headers).json()["active"] is False
    assert app_client.get(f"/api/public/forms/{form_id}").status_code == 404
    assert app_client.post(f"/api/public/forms/{form_id}", json={"data": VALID}).status_code == 404
    app_client.patch(f"/api/workflows/{wf['id']}/active", json={"active": True}, headers=auth_headers)
    rotated = app_client.post(f"/api/workflows/{wf['id']}/forms/form_trigger_1/rotate", headers=auth_headers).json()
    assert rotated["form_id"] != form_id
    assert app_client.get(f"/api/public/forms/{form_id}").status_code == 404
    assert app_client.get(f"/api/public/forms/{rotated['form_id']}").status_code == 200
    # form ids are stable across ordinary saves
    detail = app_client.get(f"/api/workflows/{wf['id']}", headers=auth_headers).json()
    app_client.put(f"/api/workflows/{wf['id']}", json={"definition": detail["definition"]}, headers=auth_headers)
    assert form_id_of(app_client, auth_headers, wf["id"])["form_id"] == rotated["form_id"]
    # other users cannot manage it
    other = register(app_client)
    assert app_client.get(f"/api/workflows/{wf['id']}/forms", headers=other).status_code == 404


def test_honeypot_rate_limit_and_size_limit(app_client, auth_headers, http_server, monkeypatch):
    wf = create(app_client, auth_headers, form_workflow(http_server))
    form_id = form_id_of(app_client, auth_headers, wf["id"])["form_id"]
    res = app_client.post(f"/api/public/forms/{form_id}", json={"data": VALID, "_hp": "i am a bot"})
    assert res.status_code == 202 and res.json()["ok"] is True
    time.sleep(0.1)
    assert executions(app_client, auth_headers, wf["id"]) == []  # bots get a success page, not a run

    big = app_client.post(f"/api/public/forms/{form_id}", content=b'{"data": "' + b"x" * 70_000 + b'"}',
                          headers={"content-type": "application/json"})
    assert big.status_code == 413
    assert app_client.post(f"/api/public/forms/{form_id}", content=b"name=x",
                           headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 415

    limiter.reset()
    monkeypatch.setattr(get_settings(), "FORM_RATE_LIMIT_PER_MINUTE", 2)
    codes = [app_client.post(f"/api/public/forms/{form_id}", json={"data": {"email": "bad"}}).status_code
             for _ in range(3)]
    assert codes == [422, 422, 429]


def test_form_execution_failure_is_recorded_but_not_leaked(app_client, auth_headers, http_server):
    definition = form_workflow(http_server)
    definition["nodes"][3]["config"]["url"] = f"{http_server}/status/500"
    wf = create(app_client, auth_headers, definition)
    form_id = form_id_of(app_client, auth_headers, wf["id"])["form_id"]
    res = app_client.post(f"/api/public/forms/{form_id}", json={"data": VALID})
    assert res.status_code == 202 and "500" not in res.text
    row = wait_for_new_execution(app_client, auth_headers, wf["id"])[0]
    detail = wait_for_execution(app_client, auth_headers, row["id"])
    assert detail["status"] == "failed"
    assert next(n for n in detail["nodes"] if n["node_id"] == "http_1")["status"] == "failed"


def test_form_config_validation():
    from pydantic import ValidationError

    from app.registry.configs import FormTriggerConfig

    with pytest.raises(ValidationError, match="unique"):
        FormTriggerConfig.model_validate({"title": "t", "fields": [{"key": "a", "label": "A"},
                                                                   {"key": "a", "label": "B"}]})
    with pytest.raises(ValidationError, match="at least one option"):
        FormTriggerConfig.model_validate({"title": "t", "fields": [{"key": "a", "label": "A", "type": "select"}]})
    with pytest.raises(ValidationError):
        FormTriggerConfig.model_validate({"title": "t", "fields": [{"key": "bad key", "label": "A"}]})


def test_webhook_respects_active_flag_and_rate_limit(app_client, auth_headers, monkeypatch):
    wf = create(app_client, auth_headers, workflow("hook", [node("webhook_trigger_1", "core.webhook_trigger"),
                                                            node("end_1", "core.end")],
                                                   [edge("e1", "webhook_trigger_1", "end_1")]))
    hook = app_client.post(f"/api/workflows/{wf['id']}/webhook", headers=auth_headers).json()
    path = hook["url"].split("testserver")[1]
    assert app_client.post(path, json={"a": 1}).status_code == 202
    app_client.patch(f"/api/workflows/{wf['id']}/active", json={"active": False}, headers=auth_headers)
    assert app_client.post(path, json={"a": 1}).status_code == 409
    app_client.patch(f"/api/workflows/{wf['id']}/active", json={"active": True}, headers=auth_headers)
    limiter.reset()
    monkeypatch.setattr(get_settings(), "WEBHOOK_RATE_LIMIT_PER_MINUTE", 1)
    assert [app_client.post(path, json={}).status_code for _ in range(2)] == [202, 429]


def test_saved_workflow_with_removed_schedule_trigger_is_reported(app_client, auth_headers):
    """The Schedule Trigger was removed; a saved workflow using it is preserved but never runs."""
    definition = workflow("old schedule", [node("schedule_trigger_1", "core.schedule_trigger", {"mode": "daily"}),
                                           node("end_1", "core.end")], [edge("e1", "schedule_trigger_1", "end_1")])
    res = app_client.post("/api/workflows", json={"definition": definition}, headers=auth_headers)
    assert res.status_code == 201, res.text
    validation = res.json()["validation"]
    assert not validation["valid"]
    issue = next(i for i in validation["issues"] if i.get("node_id") == "schedule_trigger_1")
    assert "Schedule Trigger" in issue["message"] and "Click, Chat, Webhook or Form" in issue["suggestion"]
    run = app_client.post(f"/api/workflows/{res.json()['id']}/run", json={"input": {}}, headers=auth_headers)
    assert run.status_code == 422
