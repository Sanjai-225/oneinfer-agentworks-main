"""Wait node (core.wait): inline delays, durable pauses resumed by a timer (same execution), cancel, restart."""

import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from builders import edge, node, workflow
from conftest import register, wait_for_execution
from sqlalchemy import select, update

from app.core.config import get_settings
from app.db.models import WaitTimer
from app.db.session import get_sessionmaker
from app.engine.worker import ExecutionManager
from app.registry.configs import WaitConfig


@contextmanager
def inline_limit(seconds: float):
    """Temporarily change WAIT_INLINE_MAX_SECONDS (read at run time from the shared settings)."""
    settings = get_settings()
    old = settings.WAIT_INLINE_MAX_SECONDS
    settings.WAIT_INLINE_MAX_SECONDS = seconds
    try:
        yield
    finally:
        settings.WAIT_INLINE_MAX_SECONDS = old


def wait_workflow(wait_config: dict) -> dict:
    """Click -> Set -> Wait -> Set (reads {{input}} after the wait) -> End."""
    return workflow("Wait test", [
        node("manual_trigger_1", "core.manual_trigger", {"sample_payload": {"name": "Ada"}}),
        node("set_1", "core.set", {"fields": [{"name": "who", "value": "{{trigger.name}}", "type": "string"}]}),
        node("wait_1", "core.wait", wait_config),
        node("set_2", "core.set", {"fields": [
            {"name": "after", "value": "{{input.who}}", "type": "string"},
            {"name": "before", "value": "{{nodes.set_1.output.who}}", "type": "string"}]}),
        node("end_1", "core.end"),
    ], [edge("e1", "manual_trigger_1", "set_1"), edge("e2", "set_1", "wait_1"), edge("e3", "wait_1", "set_2"),
        edge("e4", "set_2", "end_1")])


def create(client, headers, definition) -> str:
    res = client.post("/api/workflows", json={"definition": definition}, headers=headers)
    assert res.status_code == 201, res.text
    assert res.json()["validation"]["valid"], res.json()["validation"]["issues"]
    return res.json()["id"]


def run(client, headers, wf_id, payload=None) -> str:
    res = client.post(f"/api/workflows/{wf_id}/run", json={"input": payload or {"name": "Ada"}}, headers=headers)
    assert res.status_code == 202, res.text
    return res.json()["execution_id"]


def wait_for_status(client, headers, execution_id, wanted: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(f"/api/executions/{execution_id}", headers=headers).json()
        if body["status"] == wanted:
            return body
        assert body["status"] not in {"completed", "failed", "cancelled"}, body
        time.sleep(0.05)
    raise AssertionError(f"execution {execution_id} never reached {wanted}")


def nodes_by_id(detail: dict) -> dict:
    return {n["node_id"]: n for n in detail["nodes"]}


# ------------------------------------------------------------------------------------------------ config
def test_wait_config_validation():
    assert WaitConfig.model_validate({"amount": "5", "unit": "minutes"}).amount == 5.0
    assert WaitConfig.model_validate({"amount": "{{trigger.delay}}"}).amount == "{{trigger.delay}}"
    for bad, text in [({"mode": "duration"}, "needs an amount"), ({"amount": -1}, "cannot be negative"),
                      ({"mode": "until"}, "needs a value"), ({"amount": 1, "timezone": "Mars/Base"}, "time zone"),
                      ({"amount": "soon"}, "number or a")]:
        with pytest.raises(ValueError, match=text):
            WaitConfig.model_validate(bad)


def test_invalid_wait_config_is_reported_before_running(app_client, auth_headers):
    res = app_client.post("/api/workflows", json={"definition": wait_workflow({"mode": "until"})},
                          headers=auth_headers)
    issues = res.json()["validation"]["issues"]
    assert any(i["node_id"] == "wait_1" and "needs a value in 'until'" in i["message"] for i in issues)


# ------------------------------------------------------------------------------------------------ inline
def test_short_wait_runs_inline_and_passes_its_input_through(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, wait_workflow({"amount": 0.3, "unit": "seconds"}))
    started = time.time()
    final = wait_for_execution(app_client, auth_headers, run(app_client, auth_headers, wf_id))
    assert final["status"] == "completed", final
    assert time.time() - started >= 0.3
    assert final["output"] == {"after": "Ada", "before": "Ada"}
    wait = nodes_by_id(final)["wait_1"]
    assert wait["status"] == "success" and wait["output"] == {"who": "Ada"}
    assert wait["metadata"]["wait"]["paused"] is False and wait["metadata"]["wait"]["seconds"] == 0.3
    assert final["wait"] is None  # no timer was needed


def test_amount_can_come_from_a_reference(app_client, auth_headers):
    definition = wait_workflow({"amount": "{{trigger.delay}}", "unit": "seconds"})
    wf_id = create(app_client, auth_headers, definition)
    final = wait_for_execution(app_client, auth_headers, run(app_client, auth_headers, wf_id,
                                                             {"name": "Ada", "delay": 0}))
    assert final["status"] == "completed"
    bad = wait_for_execution(app_client, auth_headers, run(app_client, auth_headers, wf_id,
                                                           {"name": "Ada", "delay": "later"}))
    error = nodes_by_id(bad)["wait_1"]["error"]
    assert bad["status"] == "failed" and "must be a number" in error["message"] and error["field"] == "amount"


def test_wait_until_a_past_time_continues_immediately_and_bad_dates_fail_clearly(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, wait_workflow({"mode": "until", "until": "{{trigger.at}}"}))
    final = wait_for_execution(app_client, auth_headers, run(app_client, auth_headers, wf_id,
                                                             {"name": "Ada", "at": "2020-01-01T00:00:00Z"}))
    assert final["status"] == "completed"
    bad = wait_for_execution(app_client, auth_headers, run(app_client, auth_headers, wf_id,
                                                           {"name": "Ada", "at": "next tuesday"}))
    error = nodes_by_id(bad)["wait_1"]["error"]
    assert bad["status"] == "failed" and "is not a date/time" in error["message"] and error["field"] == "until"


def test_waits_longer_than_the_limit_fail(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, wait_workflow({"amount": 400, "unit": "days"}))
    final = wait_for_execution(app_client, auth_headers, run(app_client, auth_headers, wf_id))
    assert final["status"] == "failed" and "longer than the limit" in final["error"]["message"]


# ------------------------------------------------------------------------------------------------ durable
def test_long_wait_pauses_and_the_timer_resumes_the_same_execution(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, wait_workflow({"amount": 1, "unit": "seconds"}))
    with inline_limit(0):
        exec_id = run(app_client, auth_headers, wf_id)
        paused = wait_for_status(app_client, auth_headers, exec_id, "paused")
    nodes = nodes_by_id(paused)
    assert nodes["wait_1"]["status"] == "waiting" and nodes["set_2"]["status"] == "pending"
    assert paused["wait"]["status"] == "pending" and paused["wait"]["node_id"] == "wait_1"
    assert paused["approval"] is None
    final = wait_for_execution(app_client, auth_headers, exec_id)
    assert final["id"] == exec_id and final["status"] == "completed", final
    assert final["output"] == {"after": "Ada", "before": "Ada"}
    wait = nodes_by_id(final)["wait_1"]
    assert wait["status"] == "success" and wait["output"] == {"who": "Ada"} and wait["route"] == ["main"]
    assert wait["metadata"]["wait"]["paused"] is True and "resumed_at" in wait["metadata"]["wait"]
    assert final["wait"]["status"] == "fired"
    messages = [log["message"] for log in final["logs"]]
    assert any(m.startswith("Paused: waiting until") for m in messages) and "Execution resumed" in messages
    assert len(app_client.get(f"/api/workflows/{wf_id}/executions", headers=auth_headers).json()) == 1


def test_cancel_while_waiting_cancels_the_timer(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, wait_workflow({"amount": 1, "unit": "seconds"}))
    with inline_limit(0):
        exec_id = run(app_client, auth_headers, wf_id)
        wait_for_status(app_client, auth_headers, exec_id, "paused")
    res = app_client.post(f"/api/executions/{exec_id}/cancel", headers=auth_headers)
    assert res.status_code == 200 and res.json()["status"] == "cancelled"
    time.sleep(1.6)  # past the resume time: the timer must not resume a cancelled run
    detail = app_client.get(f"/api/executions/{exec_id}", headers=auth_headers).json()
    assert detail["status"] == "cancelled" and detail["wait"]["status"] == "cancelled"
    assert nodes_by_id(detail)["wait_1"]["status"] == "skipped"


def test_a_wait_that_fell_due_during_a_restart_is_resumed(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, wait_workflow({"amount": 2, "unit": "hours"}))
    with inline_limit(0):
        exec_id = run(app_client, auth_headers, wf_id)
        wait_for_status(app_client, auth_headers, exec_id, "paused")

    async def restart_after_due():
        sm = get_sessionmaker()
        manager = ExecutionManager(sm)
        await manager.reconcile_interrupted()  # must leave the paused run alone
        async with sm() as s:  # the server was down while the wait fell due
            await s.execute(update(WaitTimer).where(WaitTimer.execution_id == exec_id)
                            .values(resume_at=datetime.now(UTC) - timedelta(minutes=1)))
            await s.commit()
        return await manager.resume_due_timers()

    assert app_client.portal.call(restart_after_due) in (0, 1)  # the app's own timer loop may claim it first
    final = wait_for_execution(app_client, auth_headers, exec_id)
    assert final["status"] == "completed" and final["output"] == {"after": "Ada", "before": "Ada"}


def test_a_claimed_timer_not_yet_applied_is_resumed_on_startup(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, wait_workflow({"amount": 2, "unit": "hours"}))
    with inline_limit(0):
        exec_id = run(app_client, auth_headers, wf_id)
        wait_for_status(app_client, auth_headers, exec_id, "paused")

    async def crash_after_claim():
        sm = get_sessionmaker()
        async with sm() as s:  # the old process claimed the timer, then stopped before resuming
            await s.execute(update(WaitTimer).where(WaitTimer.execution_id == exec_id)
                            .values(status="fired", fired_at=datetime.now(UTC)))
            await s.commit()
        return await ExecutionManager(sm).resume_decided()

    assert app_client.portal.call(crash_after_claim) == 1
    assert wait_for_execution(app_client, auth_headers, exec_id)["status"] == "completed"


def test_each_timer_is_claimed_exactly_once(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, wait_workflow({"amount": 2, "unit": "hours"}))
    with inline_limit(0):
        exec_id = run(app_client, auth_headers, wf_id)
        wait_for_status(app_client, auth_headers, exec_id, "paused")

    async def claim_twice():
        sm = get_sessionmaker()
        async with sm() as s:
            await s.execute(update(WaitTimer).where(WaitTimer.execution_id == exec_id)
                            .values(resume_at=datetime.now(UTC) - timedelta(seconds=1)))
            await s.commit()
        from app.services.execution_store import ExecutionStore

        store = ExecutionStore(sm)
        first = await store.claim_due_timers(datetime.now(UTC))
        second = await store.claim_due_timers(datetime.now(UTC))
        async with sm() as s:
            status = (await s.execute(select(WaitTimer.status).where(WaitTimer.execution_id == exec_id))).scalar()
        if exec_id in first:  # we claimed it (not the app's loop): apply it like the loop would
            app_client.app.state.execution_manager.resume(exec_id)
        return first, second, status

    first, second, status = app_client.portal.call(claim_twice)
    assert exec_id not in second and status == "fired"
    assert wait_for_execution(app_client, auth_headers, exec_id)["status"] == "completed"


def test_other_users_cannot_see_the_wait(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, wait_workflow({"amount": 2, "unit": "hours"}))
    with inline_limit(0):
        exec_id = run(app_client, auth_headers, wf_id)
        wait_for_status(app_client, auth_headers, exec_id, "paused")
    other = register(app_client)
    assert app_client.get(f"/api/executions/{exec_id}", headers=other).status_code == 404
    assert app_client.post(f"/api/executions/{exec_id}/cancel", headers=other).status_code == 404
    app_client.post(f"/api/executions/{exec_id}/cancel", headers=auth_headers)


# ------------------------------------------------------------------------------------------------ loops
def loop_wait_workflow(amount: float) -> dict:
    return workflow("loop wait", [
        node("manual_trigger_1", "core.manual_trigger"),
        node("loop_1", "core.loop", {"items": "{{trigger.items}}"}),
        node("wait_1", "core.wait", {"amount": amount, "unit": "seconds"}),
        node("end_1", "core.end", {"output": "{{nodes.loop_1.output.results}}"}),
    ], [edge("e1", "manual_trigger_1", "loop_1"), edge("e2", "loop_1", "wait_1", "item"),
        edge("e3", "loop_1", "end_1", "done")])


def test_short_waits_work_inside_a_loop_body(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, loop_wait_workflow(0.05))
    final = wait_for_execution(app_client, auth_headers, run(app_client, auth_headers, wf_id, {"items": [1, 2]}))
    assert final["status"] == "completed" and final["output"] == [1, 2]


def test_a_wait_that_would_pause_inside_a_loop_body_fails_clearly(app_client, auth_headers):
    wf_id = create(app_client, auth_headers, loop_wait_workflow(5))
    with inline_limit(1):
        final = wait_for_execution(app_client, auth_headers, run(app_client, auth_headers, wf_id,
                                                                 {"items": [1]}))
    assert final["status"] == "failed"
    assert "cannot pause once per item" in final["error"]["message"]
