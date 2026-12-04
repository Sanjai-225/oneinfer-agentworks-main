"""Runnable-first AI designer: user context, credential hygiene, placeholder URLs and honest readiness."""

import json
from unittest.mock import MagicMock

from builders import edge, node, workflow

from app.core.config import get_settings
from app.engine.planner import placeholder_host, plan_workflow
from app.main import app
from app.schemas.workflow import WorkflowSchema
from app.services.llm_service import LLMService, build_architect_system_prompt
from app.services.workflow_generator import DesignerContext, WorkflowGenerator
from app.services.workflow_upgrade import upgrade_workflow


def _settings():
    settings = MagicMock()
    settings.has_gemini_api_key = True
    settings.MOCK_DEV_MODE = False
    settings.MAX_GENERATION_RETRIES = 1
    settings.MAX_REVIEW_CORRECTION_ATTEMPTS = 0
    settings.ENABLE_WORKFLOW_REVIEW = False
    return settings


def _summarize_json(credential_id=None, url=None) -> str:
    model = {"provider": "gemini", "model": "gemini-3.5-flash"}
    if credential_id:
        model["credential_id"] = credential_id
    nodes = [
        {"id": "chat_trigger_1", "type": "chat_trigger", "operation": "core.chat_trigger", "label": "Chat",
         "config": {"sample_message": "AgentWorks is an AI workflow automation platform."}},
        {"id": "ai_generate_1", "type": "ai_generate", "operation": "ai.generate", "label": "Summarize",
         "config": {"model": model, "prompt": "Summarize: {{trigger.message}}"}},
        {"id": "end_1", "type": "end", "operation": "core.end", "label": "End",
         "config": {"output": "{{nodes.ai_generate_1.output.result}}"}},
    ]
    edges = [{"id": "e1", "source": "chat_trigger_1", "target": "ai_generate_1"},
             {"id": "e2", "source": "ai_generate_1", "target": "end_1"}]
    if url:
        nodes.insert(2, {"id": "http_1", "type": "api_call", "operation": "http.request", "label": "Send",
                         "config": {"method": "POST", "url": url}})
        edges = [edges[0], {"id": "e2", "source": "ai_generate_1", "target": "http_1"},
                 {"id": "e3", "source": "http_1", "target": "end_1"}]
    return json.dumps({"workflow_id": "wf", "workflow_name": "Summarize", "description": "d", "nodes": nodes,
                       "edges": edges, "start_nodes": ["chat_trigger_1"], "end_nodes": ["end_1"]})


def _generator(*outputs: str) -> tuple[WorkflowGenerator, MagicMock]:
    llm = MagicMock(spec=LLMService)
    llm.generate_workflow_json.return_value = outputs[0]
    llm.fix_workflow_json.side_effect = list(outputs[1:]) or [outputs[0]]
    return WorkflowGenerator(llm_service=llm, settings=_settings()), llm


def test_prompt_is_runnable_first():
    prompt = build_architect_system_prompt()
    for rule in ("RUNNABLE FIRST", "core.chat_trigger", "NEVER use placeholder hosts", "hitl.approval",
                 '"provider": "gemini"', "NO application integrations"):
        assert rule in prompt, rule


def test_users_gemini_credential_is_used_and_invented_ids_are_dropped(monkeypatch):
    monkeypatch.setattr(get_settings(), "GEMINI_API_KEY", "")
    context = DesignerContext(credentials={"cred_gem": "gemini_api_key", "cred_http": "http_bearer"},
                              credential_names={"cred_gem": "My Gemini"}, platform_ai_keys={"gemini": False})
    generator, llm = _generator(_summarize_json(credential_id="cred_made_up"))
    result = generator.generate("Summarize the text I enter", enable_review=False, context=context)
    environment = llm.generate_workflow_json.call_args.kwargs["environment"]
    assert 'credential_id "cred_gem"' in environment and "My Gemini" in environment
    ai_node = next(n for n in result["nodes"] if n["id"] == "ai_generate_1")
    assert ai_node["config"]["model"]["credential_id"] == "cred_gem"  # the user's real key, never the invented one
    assert result["execution_readiness"]["executable"] is True
    assert result["execution_readiness"]["needs_setup"] == []


def test_readiness_reports_missing_gemini_key_instead_of_claiming_ready(monkeypatch):
    monkeypatch.setattr(get_settings(), "GEMINI_API_KEY", "")
    context = DesignerContext(credentials={}, platform_ai_keys={"gemini": False})
    generator, llm = _generator(_summarize_json())
    result = generator.generate("Summarize the text I enter", enable_review=False, context=context)
    readiness = result["execution_readiness"]
    assert readiness["executable"] is False
    assert [i["category"] for i in readiness["needs_setup"]] == ["MISSING_CREDENTIALS"]
    assert "Google Gemini API key" in readiness["needs_setup"][0]["message"]
    assert not llm.fix_workflow_json.called  # a missing key is the user's to add, not the designer's to "fix"
    assert "NOT configured" in llm.generate_workflow_json.call_args.kwargs["environment"]


def test_placeholder_urls_are_sent_back_to_the_designer(monkeypatch):
    monkeypatch.setattr(get_settings(), "GEMINI_API_KEY", "")
    context = DesignerContext(credentials={"cred_gem": "gemini_api_key"}, platform_ai_keys={"gemini": False})
    generator, llm = _generator(_summarize_json(url="https://hooks.example.com/notify"), _summarize_json())
    result = generator.generate("Summarize and notify", enable_review=False, context=context)
    errors = llm.fix_workflow_json.call_args.kwargs["validation_errors"]
    assert any("PLACEHOLDER_URL" in e and "hooks.example.com" in e for e in errors)
    assert not any(n["operation"] == "http.request" for n in result["nodes"])
    assert result["execution_readiness"]["executable"] is True


def test_planner_flags_placeholder_hosts_as_warnings():
    assert placeholder_host("https://api.example.com/x") == "api.example.com"
    assert placeholder_host("https://service.invalid") == "service.invalid"
    assert placeholder_host("https://httpbin.org/get") is None
    assert placeholder_host("{{trigger.url}}") is None
    wf = upgrade_workflow(WorkflowSchema.model_validate(workflow("p", [
        node("manual_trigger_1", "core.manual_trigger"), node("http_1", "http.request", {"url": "https://example.com"}),
    ], [edge("e1", "manual_trigger_1", "http_1")])))
    plan = plan_workflow(wf)
    assert plan.valid
    assert any(i.severity == "warning" and i.node_id == "http_1" and "placeholder" in i.message for i in plan.issues)


def test_generate_endpoint_passes_the_users_context(app_client, auth_headers, monkeypatch):
    from app.api.workflow import get_workflow_generator

    monkeypatch.setattr(get_settings(), "GEMINI_API_KEY", "")
    cred = app_client.post("/api/credentials", json={"type": "gemini_api_key", "name": "Mine",
                                                     "data": {"api_key": "AIza-test-key-12345678"}},
                           headers=auth_headers).json()
    seen = {}

    class Recorder:
        def generate(self, prompt, enable_review=None, context=None, history=None, current_workflow=None):
            seen["context"] = context
            return {"ok": True}

    app.dependency_overrides[get_workflow_generator] = lambda: Recorder()
    try:
        res = app_client.post("/api/workflows/generate", json={"prompt": "Summarize the text I type", "review": False},
                              headers=auth_headers)
    finally:
        app.dependency_overrides.pop(get_workflow_generator, None)
    assert res.status_code == 200
    context = seen["context"]
    assert context.credentials == {cred["id"]: "gemini_api_key"} and context.platform_ai_keys == {"gemini": False}
    assert "AIza-test-key" not in context.describe()  # only ids and names, never secrets


def test_mock_designs_are_runnable_without_any_setup(app_client, auth_headers):
    for prompt in ["Create an invoice processing pipeline with approvals", "Triage customer support tickets",
                   "Notify slack about critical alerts", "Anything else"]:
        body = app_client.post("/api/workflows/generate", json={"prompt": prompt}, headers=auth_headers).json()
        assert body["execution_readiness"]["executable"] is True, (prompt, body["execution_readiness"])
        assert not [i for i in body["execution_readiness"]["issues"] if i["severity"] == "warning"], prompt
        assert not any(n["operation"] == "http.request" for n in body["nodes"]), prompt
