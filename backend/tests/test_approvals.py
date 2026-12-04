"""Human Approval (hitl.approval): a run pauses, and a decision resumes the SAME execution."""

import time

from builders import edge, node, workflow
from conftest import register, wait_for_execution
from sqlalchemy import update

from app.db.models import Approval
from app.db.session import get_sessionmaker
from app.engine.worker import ExecutionManager


def approval_workflow(on_reject: str = "branch") -> dict:
    """Click -> Set -> Approval -> (approved) Set -> End / (rejected) End."""
    return workflow("Refund approval", [
        node("manual_trigger_1", "core.manual_trigger", {"sample_payload": {"customer": "Ada", "amount": 120}}),
        node("set_1", "core.set", {"fields": [
            {"name": "customer", "value": "{{trigger.customer}}", "type": "string"},
            {"name": "amount", "value": "{{trigger.amount}}", "type": "number"}]}),
        node("approval_1", "hitl.approval", {
            "title": "Refund {{nodes.set_1.output.customer}}?",
            "description": "Amount: {{nodes.set_1.output.amount}}",
            "review_data": {"customer": "{{nodes.set_1.output.customer}}", "amount": "{{nodes.set_1.output.amount}}"},
            "on_reject": on_reject}),
        node("set_ok", "core.set", {"fields": [
            {"name": "paid", "value": "{{nodes.set_1.output.amount}}", "type": "number"},
            {"name": "by", "value": "{{nodes.approval_1.output.decided_by}}", "type": "string"},
            {"name": "note", "value": "{{input.comment}}", "type": "string"}]}),
        node("end_ok", "core.end", {"output": "{{nodes.set_ok.output}}"}),
        node("end_rejected", "core.end", {"output": {"refused": "{{nodes.approval_1.output.decision}}",
                                                     "why": "{{nodes.approval_1.output.comment}}"}}),
    ], [edge("e1", "manual_trigger_1", "set_1"), edge("e2", "set_1", "approval_1"),
        edge("e3", "approval_1", "set_ok", "approved"), edge("e4", "set_ok", "end_ok"),
        edge("e5", "approval_1", "end_rejected", "rejected")])


def create(client, headers, definition) -> str:
    res = client.post("/api/workflows", json={"definition": definition}, headers=headers)
    assert res.status_code == 201, res.text
    assert res.json()["validation"]["valid"], res.json()["validation"]["issues"]
    return res.json()["id"]


def wait_for_status(client, headers, execution_id, wanted: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(f"/api/executions/{execution_id}", headers=headers).json()
        if body["status"] == wanted:
            return body
        assert body["status"] not in {"completed", "failed", "cancelled"} or wanted == body["status"], body
        time.sleep(0.05)
    raise AssertionError(f"execution {execution_id} never reached {wanted}")


def start_paused(client, headers, on_reject: str = "branch") -> tuple[str, str, dict]:
    wf_id = create(client, headers, approval_workflow(on_reject))
    res = client.post(f"/api/workflows/{wf_id}/run", json={"input": {"customer": "Ada", "amount": 120}},
                      headers=headers)
    assert res.status_code == 202, res.text
    exec_id = res.json()["execution_id"]
    return wf_id, exec_id, wait_for_status(client, headers, exec_id, "paused")


def nodes_by_id(detail: dict) -> dict:
    return {n["node_id"]: n for n in detail["nodes"]}


def test_run_pauses_with_a_resolved_approval_request(app_client, auth_headers):
    wf_id, exec_id, paused = start_paused(app_client, auth_headers)
    nodes = nodes_by_id(paused)
    assert nodes["set_1"]["status"] == "success"
    assert nodes["approval_1"]["status"] == "waiting"
    assert nodes["set_ok"]["status"] == "pending" and nodes["end_rejected"]["status"] == "pending"
    approval = paused["approval"]
    assert approval["status"] == "pending" and approval["node_id"] == "approval_1"
    assert approval["title"] == "Refund Ada?" and approval["description"] == "Amount: 120"
    assert approval["data"] == {"customer": "Ada", "amount": 120}
    pending = app_client.get("/api/approvals", headers=auth_headers).json()
    assert [a["id"] for a in pending] == [approval["id"]]
    assert app_client.get(f"/api/approvals?workflow_id={wf_id}&status=all", headers=auth_headers).json()


def test_approve_resumes_the_same_execution_on_the_approved_branch(app_client, auth_headers):
    wf_id, exec_id, paused = start_paused(app_client, auth_headers)
    res = app_client.post(f"/api/approvals/{paused['approval']['id']}/approve", json={"comment": "Looks fine"},
                          headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "approved" and res.json()["comment"] == "Looks fine"
    final = wait_for_execution(app_client, auth_headers, exec_id)
    assert final["id"] == exec_id and final["status"] == "completed", final
    nodes = nodes_by_id(final)
    assert nodes["approval_1"]["status"] == "success" and nodes["approval_1"]["route"] == ["approved"]
    assert nodes["approval_1"]["output"]["approved"] is True
    assert nodes["approval_1"]["output"]["data"] == {"customer": "Ada", "amount": 120}
    assert nodes["end_rejected"]["status"] == "skipped"
    me = app_client.get("/api/auth/me", headers=auth_headers).json()
    assert final["output"] == {"paid": 120, "by": me["email"], "note": "Looks fine"}
    # No second execution was created.
    assert len(app_client.get(f"/api/workflows/{wf_id}/executions", headers=auth_headers).json()) == 1
    assert app_client.get("/api/approvals", headers=auth_headers).json() == []


def test_reject_continues_on_the_rejected_branch(app_client, auth_headers):
    _, exec_id, paused = start_paused(app_client, auth_headers)
    res = app_client.post(f"/api/approvals/{paused['approval']['id']}/reject", json={"comment": "Too high"},
                          headers=auth_headers)
    assert res.status_code == 200
    final = wait_for_execution(app_client, auth_headers, exec_id)
    assert final["status"] == "completed"
    assert final["output"] == {"refused": "rejected", "why": "Too high"}
    nodes = nodes_by_id(final)
    assert nodes["set_ok"]["status"] == "skipped" and nodes["end_ok"]["status"] == "skipped"


def test_reject_with_fail_stops_the_run(app_client, auth_headers):
    _, exec_id, paused = start_paused(app_client, auth_headers, on_reject="fail")
    app_client.post(f"/api/approvals/{paused['approval']['id']}/reject", headers=auth_headers)
    final = wait_for_execution(app_client, auth_headers, exec_id)
    assert final["status"] == "failed"
    assert final["error"]["message"].startswith("Rejected by")
    nodes = nodes_by_id(final)
    assert nodes["approval_1"]["status"] == "failed"
    assert all(nodes[n]["status"] == "skipped" for n in ["set_ok", "end_ok", "end_rejected"])


def test_a_request_can_only_be_decided_once(app_client, auth_headers):
    _, exec_id, paused = start_paused(app_client, auth_headers)
    approval_id = paused["approval"]["id"]
    assert app_client.post(f"/api/approvals/{approval_id}/approve", headers=auth_headers).status_code == 200
    second = app_client.post(f"/api/approvals/{approval_id}/reject", headers=auth_headers)
    assert second.status_code == 409
    assert wait_for_execution(app_client, auth_headers, exec_id)["status"] == "completed"


def test_cancel_while_paused_cancels_the_request(app_client, auth_headers):
    _, exec_id, paused = start_paused(app_client, auth_headers)
    res = app_client.post(f"/api/executions/{exec_id}/cancel", headers=auth_headers)
    assert res.status_code == 200 and res.json()["status"] == "cancelled"
    detail = app_client.get(f"/api/executions/{exec_id}", headers=auth_headers).json()
    assert detail["status"] == "cancelled" and detail["approval"]["status"] == "cancelled"
    assert nodes_by_id(detail)["approval_1"]["status"] == "skipped"
    assert app_client.post(f"/api/approvals/{paused['approval']['id']}/approve",
                           headers=auth_headers).status_code == 409


def test_other_users_cannot_see_or_decide_the_request(app_client, auth_headers):
    _, _, paused = start_paused(app_client, auth_headers)
    other = register(app_client)
    assert app_client.get("/api/approvals", headers=other).json() == []
    assert app_client.post(f"/api/approvals/{paused['approval']['id']}/approve", headers=other).status_code == 404


def test_paused_runs_survive_a_restart_and_a_recorded_decision_is_applied(app_client, auth_headers):
    _, exec_id, paused = start_paused(app_client, auth_headers)
    approval_id = paused["approval"]["id"]

    async def restart_with_decision():
        sm = get_sessionmaker()
        manager = ExecutionManager(sm)
        await manager.reconcile_interrupted()  # must leave the paused run alone
        async with sm() as s:  # a decision recorded just before the old process stopped
            await s.execute(update(Approval).where(Approval.id == approval_id)
                            .values(status="approved", decided_by="ops@example.com"))
            await s.commit()
        return await manager.resume_decided()

    assert app_client.portal.call(restart_with_decision) == 1
    final = wait_for_execution(app_client, auth_headers, exec_id)
    assert final["status"] == "completed" and final["output"]["by"] == "ops@example.com"


def test_approval_inside_a_loop_body_is_rejected_before_running(app_client, auth_headers):
    definition = workflow("loop approval", [
        node("manual_trigger_1", "core.manual_trigger"),
        node("loop_1", "core.loop", {"items": "{{trigger.items}}"}),
        node("approval_1", "hitl.approval", {"title": "Item?"}),
        node("end_1", "core.end"),
    ], [edge("e1", "manual_trigger_1", "loop_1"), edge("e2", "loop_1", "approval_1", "item"),
        edge("e3", "loop_1", "end_1", "done")])
    res = app_client.post("/api/workflows", json={"definition": definition}, headers=auth_headers)
    issues = res.json()["validation"]["issues"]
    assert any(i["node_id"] == "approval_1" and "approval once per item" in i["message"] for i in issues)
