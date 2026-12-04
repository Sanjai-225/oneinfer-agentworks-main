"""Chat Trigger (core.chat_trigger) and Click Trigger runs through the real run endpoint and engine."""

from builders import edge, node, workflow
from conftest import wait_for_execution

from app.registry.node_registry import get_default_registry


def chat_workflow() -> dict:
    """Chat Trigger -> Set (mixes static text with the message) -> End."""
    return workflow("Chat summary", [
        node("chat_trigger_1", "core.chat_trigger", {"placeholder": "Say something", "sample_message": "hi"}),
        node("set_1", "core.set", {"fields": [
            {"name": "prompt", "value": "Summarize the following text: {{trigger.message}}", "type": "string"},
            {"name": "length", "value": "{{trigger.message}}", "type": "string"}]}),
        node("end_1", "core.end", {"output": {"prompt": "{{nodes.set_1.output.prompt}}",
                                              "sent_at": "{{trigger.submitted_at}}"}}),
    ], [edge("e1", "chat_trigger_1", "set_1"), edge("e2", "set_1", "end_1")])


def create(client, headers, definition) -> str:
    res = client.post("/api/workflows", json={"definition": definition}, headers=headers)
    assert res.status_code == 201, res.text
    assert res.json()["validation"]["valid"], res.json()["validation"]["issues"]
    return res.json()["id"]


def test_chat_trigger_is_registered_as_a_trigger():
    definition = get_default_registry().get_operation("core.chat_trigger")
    assert definition is not None and definition.is_trigger and definition.category.value == "triggers"
    assert get_default_registry().get("chat").operation_id == "core.chat_trigger"


def test_chat_message_starts_a_run_and_reaches_downstream_nodes(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, chat_workflow())
    message = "AgentWorks is an AI workflow automation platform."
    res = app_client.post(f"/api/workflows/{wf_id}/run", json={"input": {"message": message}}, headers=auth_headers)
    assert res.status_code == 202, res.text
    detail = wait_for_execution(app_client, auth_headers, res.json()["execution_id"])
    assert detail["status"] == "completed", detail
    assert detail["trigger_type"] == "chat"
    assert detail["output"]["prompt"] == f"Summarize the following text: {message}"
    assert detail["output"]["sent_at"]  # submitted_at is stamped by the trigger
    trigger = next(n for n in detail["nodes"] if n["node_id"] == "chat_trigger_1")
    assert trigger["output"]["message"] == message


def test_bare_string_input_is_accepted_as_the_message(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, chat_workflow())
    res = app_client.post(f"/api/workflows/{wf_id}/run?wait=true", json={"input": "hello"}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["output"]["prompt"].endswith("hello")


def test_empty_chat_message_is_rejected_before_any_execution(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, chat_workflow())
    for bad in [{}, {"message": ""}, {"message": "   "}, {"message": 42}, None]:
        res = app_client.post(f"/api/workflows/{wf_id}/run", json={"input": bad}, headers=auth_headers)
        assert res.status_code == 422, bad
        detail = res.json()["detail"]
        assert detail["message"] == "Enter a message before sending."
        assert detail["issues"][0]["node_id"] == "chat_trigger_1"
    assert app_client.get(f"/api/workflows/{wf_id}/executions", headers=auth_headers).json() == []


def test_click_trigger_runs_keep_manual_trigger_type(app_client, auth_headers):
    definition = workflow("Click", [node("manual_trigger_1", "core.manual_trigger", {"sample_payload": {"a": 1}}),
                                    node("end_1", "core.end", {"output": {"a": "{{trigger.a}}"}})],
                          [edge("e1", "manual_trigger_1", "end_1")])
    wf_id = create(app_client, auth_headers, definition)
    res = app_client.post(f"/api/workflows/{wf_id}/run?wait=true", json={"input": {"a": 7}}, headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["trigger_type"] == "manual" and res.json()["output"] == {"a": 7}


def test_chat_output_fields_are_inferred_for_mapping(app_client, auth_headers):
    res = app_client.post("/api/workflows/output-fields", json={"definition": chat_workflow()}, headers=auth_headers)
    assert res.status_code == 200, res.text
    paths = [f["path"] for f in res.json()["nodes"]["chat_trigger_1"]["fields"]]
    assert ".message" in paths or "message" in [p.lstrip(".") for p in paths]
