"""AI Designer harness: the worked example is valid, the design analysis flows to the user and the reviewer,
follow-up requests update the canvas workflow, corrections are spent only on real problems, and an overloaded
model fails over quickly."""

import copy
import json
from unittest.mock import MagicMock

from app.core.config import get_settings
from app.engine.planner import plan_workflow
from app.schemas.review import ReviewStatus, WorkflowReview
from app.schemas.workflow import WorkflowSchema
from app.services.designer_prompts import DESIGN_EXAMPLE, build_design_request, build_designer_system_prompt
from app.services.llm_errors import GeminiHTTPError
from app.services.llm_service import LLMGenerationError, LLMService
from app.services.workflow_generator import WorkflowGenerator, _clean_design, _worth_correcting
from app.services.workflow_reviewer import WorkflowReviewer
from app.services.workflow_upgrade import upgrade_workflow


def _settings(review=False, corrections=0):
    s = MagicMock()
    s.has_gemini_api_key = True
    s.MOCK_DEV_MODE = False
    s.MAX_GENERATION_RETRIES = 1
    s.MAX_REVIEW_CORRECTION_ATTEMPTS = corrections
    s.ENABLE_WORKFLOW_REVIEW = review
    return s


def _answer(mode="new", label_suffix="") -> str:
    data = copy.deepcopy(DESIGN_EXAMPLE)
    data["mode"] = mode
    data["nodes"][1]["label"] += label_suffix
    return json.dumps(data)


# ------------------------------------------------------------------------------------------------ the prompt
def test_worked_example_is_a_valid_runnable_workflow():
    workflow = upgrade_workflow(WorkflowSchema.model_validate(DESIGN_EXAMPLE))
    plan = plan_workflow(workflow)
    # Only "add an AI key" may be missing (the test environment has no key); no design problems, no warnings.
    assert [i for i in plan.errors if i.code != "ai.no_key"] == []
    assert plan.warnings == []
    ids = {n.id for n in workflow.nodes}
    for requirement in DESIGN_EXAMPLE["design"]["requirements"]:
        assert set(requirement["nodes"]) <= ids, requirement
    # It demonstrates the rules: a Settings node that is used, a JSON-schema AI result, an End per outcome.
    assert workflow.nodes[1].label == "Settings"
    assert "{{nodes.set_1.output.hot_lead_score}}" in json.dumps(workflow.nodes[3].config)
    assert workflow.nodes[2].config["output_format"] == "json"


def test_system_prompt_teaches_analysis_defaults_and_updates():
    prompt = build_designer_system_prompt()
    for rule in ("STANDARD NODE REGISTRY", '"design"', "requirements", "settings", "assumptions", "limitations",
                 'labelled "Settings"', "Deterministic first", "output_schema", '"mode": "update"',
                 "Never invent node types", "NEVER use placeholder hosts", DESIGN_EXAMPLE["workflow_name"]):
        assert rule in prompt, rule
    assert "core.code" not in prompt  # people write code, never the designer


def test_follow_up_request_carries_the_conversation_and_the_canvas_without_positions():
    current = {"workflow_name": "Leads", "nodes": [
        {"id": "set_1", "operation": "core.set", "type": "set_variable", "label": "Settings", "config": {"fields": []},
         "ui": {"position": {"x": 10, "y": 20}}}], "edges": []}
    text = build_design_request("Also notify the sales team", "ENV", ["Score demo requests"], current)
    assert text.index("ENV") < text.index("EARLIER REQUESTS") < text.index("CURRENT WORKFLOW") < text.index("REQUEST:\n")
    assert "1. Score demo requests" in text and '"label": "Settings"' in text
    assert "position" not in text


# --------------------------------------------------------------------------------------------- generator
def test_design_analysis_is_returned_and_cleaned():
    llm = MagicMock(spec=LLMService)
    llm.generate_workflow_json.return_value = _answer()
    result = WorkflowGenerator(llm_service=llm, settings=_settings()).generate("Score leads", enable_review=False)
    design = result["design"]
    assert design["goal"] and [r["id"] for r in design["requirements"]] == ["R1", "R2", "R3", "R4"]
    assert design["settings"][0] == {"name": "hot_lead_score", "value": 70,
                                     "why": "Leads scoring 70 or more (out of 100) count as hot."}
    assert result["mode"] == "new"  # nothing on the canvas: always a new workflow


def test_clean_design_bounds_and_normalises_untrusted_model_output():
    cleaned = _clean_design({"goal": "x" * 900, "requirements": ["plain text", {"text": "with id", "id": "R9",
                                                                                "nodes": "not a list"}, {"no": 1}],
                             "settings": [{"name": "limit", "value": {"nested": True}}], "assumptions": "nope"})
    assert len(cleaned["goal"]) == 300
    assert cleaned["requirements"] == [{"id": "R1", "text": "plain text", "nodes": []},
                                       {"id": "R9", "text": "with id", "nodes": []}]
    assert cleaned["settings"][0]["value"] == "{'nested': True}" and cleaned["assumptions"] == []


def test_update_mode_sends_the_canvas_and_history_and_is_reported():
    llm = MagicMock(spec=LLMService)
    llm.generate_workflow_json.return_value = _answer(mode="update")
    canvas = copy.deepcopy(DESIGN_EXAMPLE)
    result = WorkflowGenerator(llm_service=llm, settings=_settings()).generate(
        "Raise the hot lead score to 80", enable_review=False, history=["Score demo requests", "  "],
        current_workflow=canvas)
    kwargs = llm.generate_workflow_json.call_args.kwargs
    assert kwargs["history"] == ["Score demo requests"] and kwargs["current_workflow"] is canvas
    assert result["mode"] == "update"


def test_reviewer_gets_the_whole_conversation_and_the_designers_interpretation():
    llm = MagicMock(spec=LLMService)
    llm.generate_workflow_json.return_value = _answer()
    llm.generate_review_json.return_value = json.dumps({"status": "passed", "summary": "ok", "issues": [],
                                                        "requirement_coverage": []})
    WorkflowGenerator(llm_service=llm, settings=_settings(review=True)).generate(
        "Also add an approval", history=["Score demo requests"])
    sent = llm.generate_review_json.call_args.kwargs["user_prompt"]
    assert "Earlier requests" in sent and "Score demo requests" in sent and "Also add an approval" in sent
    assert "DESIGNER'S INTERPRETATION" in sent and "hot_lead_score" in sent


def test_low_severity_review_remarks_do_not_trigger_a_costly_correction():
    low = WorkflowReview(status=ReviewStatus.FAILED, summary="naming", issues=[
        {"issue_type": "naming", "severity": "low", "description": "Label could be clearer"}])
    high = WorkflowReview(status=ReviewStatus.FAILED, summary="missing", issues=[
        {"issue_type": "missing_operation", "severity": "high", "description": "No approval step"}])
    missing = WorkflowReview(status=ReviewStatus.FAILED, requirement_coverage=[
        {"requirement_id": "R2", "status": "missing", "description": "approval"}])
    assert not _worth_correcting(low) and _worth_correcting(high) and _worth_correcting(missing)
    # A reviewer that could not run found nothing: no redesign just because it was busy.
    busy = WorkflowReview(status=ReviewStatus.FAILED, summary="Reviewer API call failed", unavailable=True)
    assert not _worth_correcting(busy)

    llm = MagicMock(spec=LLMService)
    llm.generate_workflow_json.return_value = _answer()
    llm.generate_review_json.return_value = low.model_dump_json()
    WorkflowGenerator(llm_service=llm, settings=_settings(review=True, corrections=2)).generate("Score leads")
    llm.fix_workflow_json.assert_not_called()


def test_a_busy_reviewer_is_reported_as_unavailable_and_does_not_trigger_a_redesign():
    llm = MagicMock(spec=LLMService)
    llm.generate_workflow_json.return_value = _answer()
    llm.generate_review_json.side_effect = LLMGenerationError("Gemini is temporarily unavailable (HTTP 503).")
    result = WorkflowGenerator(llm_service=llm, settings=_settings(review=True, corrections=2)).generate("Score")
    assert result["review_status"] == "failed" and result["review_available"] is False
    llm.fix_workflow_json.assert_not_called()


def test_correction_round_sends_missing_requirements_and_keeps_the_design_block():
    llm = MagicMock(spec=LLMService)
    llm.generate_workflow_json.return_value = _answer()
    llm.fix_workflow_json.return_value = _answer(label_suffix=" v2")
    failing = WorkflowReview(status=ReviewStatus.FAILED, summary="gap", requirement_coverage=[
        {"requirement_id": "R5", "status": "missing", "description": "Notify the sales team",
         "explanation": "No step informs sales."}])
    passing = WorkflowReview(status=ReviewStatus.PASSED, summary="ok")
    llm.generate_review_json.side_effect = [failing.model_dump_json(), passing.model_dump_json()]
    result = WorkflowGenerator(llm_service=llm, settings=_settings(review=True, corrections=2)).generate("Score")
    kwargs = llm.fix_workflow_json.call_args.kwargs
    assert any("Requirement R5 is missing: Notify the sales team" in p for p in kwargs["validation_errors"])
    assert '"design"' in kwargs["previous_output"]  # the designer corrects its whole answer, analysis included
    assert result["review_status"] == "passed" and result["nodes"][1]["label"] == "Settings v2"


def test_reviewer_sees_planner_warnings_as_non_blocking_advice():
    llm = MagicMock(spec=LLMService)
    llm.generate_review_json.return_value = json.dumps({"status": "passed", "summary": "ok"})
    data = copy.deepcopy(DESIGN_EXAMPLE)
    data["nodes"][4]["config"]["output"]["score"] = "{{nodes.ai_generate_1.output.result.scor}}"
    review = WorkflowReviewer(llm_service=llm).review("Score leads", WorkflowSchema.model_validate(data))
    sent = llm.generate_review_json.call_args.kwargs["user_prompt"]
    assert "PLANNER WARNINGS" in sent and "result.scor" in sent
    assert review.status == ReviewStatus.PASSED  # advice never overrides the verdict on its own


# ------------------------------------------------------------------------------------------- failover speed
def test_an_overloaded_model_fails_over_without_a_slow_sdk_retry(monkeypatch):
    monkeypatch.setattr(get_settings(), "GEMINI_API_KEY", "test-key")
    service = LLMService()
    calls = []

    def rest(model, *args, **kwargs):
        calls.append(model)
        if model == "gemma-overloaded":
            raise GeminiHTTPError(503, "UNAVAILABLE", "This model is currently experiencing high demand.")
        return '{"status": "passed"}'

    monkeypatch.setattr(service, "_call_rest", rest)
    monkeypatch.setattr(service, "_get_client", lambda: (_ for _ in ()).throw(AssertionError("SDK must not run")))
    monkeypatch.setattr(service._settings, "GEMINI_REVIEWER_MODEL", "gemma-overloaded")
    assert service.generate_review_json("sys", "user") == '{"status": "passed"}'
    assert calls == ["gemma-overloaded", "gemini-3-flash-preview"]


def test_when_every_model_is_briefly_overloaded_the_list_is_retried_once_after_a_pause(monkeypatch):
    monkeypatch.setattr(get_settings(), "GEMINI_API_KEY", "test-key")
    service = LLMService()
    calls, pauses = [], []
    busy = {"left": 2}  # both models overloaded in the first round, then the first one recovers

    def rest(model, *args, **kwargs):
        calls.append(model)
        if busy["left"] > 0:
            busy["left"] -= 1
            raise GeminiHTTPError(503, "UNAVAILABLE", "high demand")
        return '{"ok": true}'

    monkeypatch.setattr(service, "_call_rest", rest)
    monkeypatch.setattr(service, "_sleep", pauses.append)
    monkeypatch.setattr(service._settings, "GEMINI_REVIEWER_MODEL", "gemma")
    assert service.generate_review_json("sys", "user") == '{"ok": true}'
    assert calls == ["gemma", "gemini-3-flash-preview", "gemma"] and pauses == [4]


def test_a_permanent_error_is_not_retried(monkeypatch):
    monkeypatch.setattr(get_settings(), "GEMINI_API_KEY", "test-key")
    service = LLMService()
    pauses = []

    def rest(model, *args, **kwargs):
        raise GeminiHTTPError(400, "API_KEY_INVALID", "API key not valid.")

    monkeypatch.setattr(service, "_call_rest", rest)
    monkeypatch.setattr(service, "_sleep", pauses.append)
    try:
        service.generate_review_json("sys", "user")
        raise AssertionError("expected an error")
    except LLMGenerationError:
        pass
    assert pauses == []
