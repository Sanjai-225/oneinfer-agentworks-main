"""Validation quality: field-level messages, stable codes, graph checks that point at nodes/edges, reference
field checks, limits, de-duplication and run-time re-validation that names the reference."""

import copy

import pytest
from builders import demo_workflow, edge, node, single_node_after_trigger, workflow
from conftest import wait_for_execution
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.engine.planner import MAX_NODES, path_is_known, plan_workflow
from app.registry.node_registry import get_default_registry
from app.schemas.workflow import WorkflowSchema
from app.services.workflow_upgrade import upgrade_workflow
from app.validators.config_errors import describe_config_errors


def plan(defn, **kw):
    return plan_workflow(upgrade_workflow(WorkflowSchema.model_validate(defn)), **kw)


def issues_for(p, node_id):
    return [i for i in p.issues if i.node_id == node_id]


# ------------------------------------------------------------------------------------- config messages
def test_missing_required_field_uses_the_editor_label():
    p = plan(single_node_after_trigger("http.request", {"method": "GET"}))
    issue = next(i for i in p.errors if i.field == "url")
    assert issue.code == "config.required" and issue.field_label == "URL"
    assert issue.message == "URL is required."


def test_unknown_setting_suggests_the_closest_name():
    p = plan(single_node_after_trigger("http.request", {"url": "https://api.test/x", "timeout_secs": 5}))
    issue = next(i for i in p.errors if i.field == "timeout_secs")
    assert issue.code == "config.unknown_field"
    assert "'timeout_secs' is not a setting of HTTP Request" in issue.message
    assert issue.suggestion == "Did you mean 'timeout_seconds'?"


def test_invalid_option_lists_the_allowed_values_and_the_value_given():
    p = plan(single_node_after_trigger("http.request", {"url": "https://api.test/x", "method": "FETCH"}))
    issue = next(i for i in p.errors if i.field == "method")
    assert issue.code == "config.invalid_option"
    assert "Method must be one of" in issue.message and "'GET'" in issue.message and "(got 'FETCH')" in issue.message


def test_number_range_and_type_errors_are_readable():
    p = plan(single_node_after_trigger("http.request", {"url": "https://api.test/x", "timeout_seconds": 900}))
    issue = next(i for i in p.errors if i.field == "timeout_seconds")
    assert issue.code == "config.out_of_range" and issue.message == "Timeout (seconds) must be at most 120 (got 900)."
    p = plan(single_node_after_trigger("core.loop", {"items": "{{trigger.list}}", "max_items": "many"}))
    issue = next(i for i in p.errors if i.field == "max_items")
    assert issue.code == "config.wrong_type" and "must be a whole number" not in issue.message
    assert "must be a number (got 'many')" in issue.message


def test_nested_fields_use_bracket_paths_and_item_numbers():
    p = plan(single_node_after_trigger("core.set", {"fields": [{"name": "ok", "value": 1},
                                                               {"name": "  ", "value": 2}]}))
    issue = next(i for i in p.errors if i.node_id == "step")
    assert issue.field == "fields[1].name" and issue.field_label == "Fields › item 2 › name"


def test_list_fields_reject_text_and_accept_lists_or_references():
    bad = plan(single_node_after_trigger("core.loop", {"items": "apples"}))
    issue = next(i for i in bad.errors if i.field == "items")
    assert "must resolve to an array" in issue.message and "'apples'" in issue.message
    empty = plan(single_node_after_trigger("core.filter", {"items": "", "conditions": {
        "rules": [{"left": "{{item.a}}", "operator": "eq", "right": 1}]}}))
    assert any(i.field == "items" and "Items is required" in i.message for i in empty.errors)
    for good in ([1, 2], "{{trigger.list}}"):
        assert plan(single_node_after_trigger("core.loop", {"items": good})).valid


@pytest.mark.parametrize("url,fragment", [("https://", "has no host name"),
                                          ("ftp://files.test/a", "must start with http:// or https://"),
                                          ("api.test/items", "must start with http:// or https://")])
def test_http_url_must_be_a_complete_address(url, fragment):
    p = plan(single_node_after_trigger("http.request", {"url": url}))
    assert any(i.field == "url" and fragment in i.message for i in p.errors)


def test_every_issue_has_a_code_and_non_field_issues_a_suggestion():
    defn = workflow("x", [node("t", "core.manual_trigger"), node("a", "core.set", {"bogus": 1}),
                          node("b", "http.request", {"url": "https://"}), node("orphan", "core.set")],
                    [edge("e1", "t", "a"), edge("e2", "a", "b")])
    p = plan(defn)
    assert p.issues and all(i.code for i in p.issues)
    assert all(i.suggestion for i in p.issues if not (i.code.startswith("config.") and i.field))
    # Field-level config problems carry a suggestion only when it is concrete (no generic "fix this field").
    assert next(i for i in p.issues if i.field == "bogus").suggestion.startswith("Remove it.")
    assert next(i for i in p.issues if i.field == "url").suggestion is None


# ---------------------------------------------------------------------------------------- connections
def test_self_loop_is_reported_once_and_not_again_as_a_cycle():
    defn = workflow("x", [node("t", "core.manual_trigger"), node("a", "core.set")],
                    [edge("e1", "t", "a"), edge("e2", "a", "a")])
    p = plan(defn)
    codes = [i.code for i in p.errors]
    assert codes.count("graph.self_loop") == 1 and "graph.cycle" not in codes
    assert next(i for i in p.errors if i.code == "graph.self_loop").edge_id == "e2"


def test_duplicate_connection_is_an_error_on_the_second_edge():
    defn = workflow("x", [node("t", "core.manual_trigger"), node("a", "core.set")],
                    [edge("e1", "t", "a"), edge("e2", "t", "a")])
    issue = next(i for i in plan(defn).errors if i.code == "graph.duplicate_edge")
    assert issue.edge_id == "e2" and "'e1'" in issue.message


def test_each_loop_is_reported_with_its_path():
    defn = workflow("x", [node("t", "core.manual_trigger"), node("a", "core.set"), node("b", "core.set"),
                          node("c", "core.set"), node("d", "core.set")],
                    [edge("e1", "t", "a"), edge("e2", "a", "b"), edge("e3", "b", "a"),
                     edge("e4", "t", "c"), edge("e5", "c", "d"), edge("e6", "d", "c")])
    cycles = [i for i in plan(defn).errors if i.code == "graph.cycle"]
    assert {i.edge_id for i in cycles} == {"e3", "e6"}
    assert "'a' → 'b' → 'a'" in next(i for i in cycles if i.edge_id == "e3").message


def test_unreachable_node_is_reported_once_with_its_node_id():
    defn = workflow("x", [node("t", "core.manual_trigger"), node("a", "core.set"), node("orphan", "core.set")],
                    [edge("e1", "t", "a")])
    unreachable = [i for i in plan(defn).errors if i.code == "graph.unreachable"]
    assert [i.node_id for i in unreachable] == ["orphan"]


def test_wrong_port_name_gets_a_did_you_mean():
    defn = demo_workflow("http://x")
    defn["edges"][2]["source_port"] = "ture"
    issue = next(i for i in plan(defn).errors if i.code == "graph.invalid_source_port")
    assert issue.suggestion.startswith("Did you mean 'true'?")


# ----------------------------------------------------------------------------------------- references
def _set_then(config_of_next, next_op="core.set"):
    return workflow("x", [
        node("t", "core.manual_trigger", {"sample_payload": {"name": "Ada"}}),
        node("set_1", "core.set", {"fields": [{"name": "total", "value": 5}, {"name": "customer.name", "value": "A"}]}),
        node("step", next_op, config_of_next),
    ], [edge("e1", "t", "set_1"), edge("e2", "set_1", "step")])


def test_reference_to_a_field_the_source_does_not_produce_is_a_warning_with_a_suggestion():
    p = plan(_set_then({"fields": [{"name": "x", "value": "{{nodes.set_1.output.totl}}"}]}))
    issue = next(i for i in p.issues if i.code == "ref.unknown_field")
    assert issue.severity == "warning" and p.valid  # warnings never block a run
    assert issue.field == "fields[0].value" and issue.suggestion.startswith("Did you mean 'total'?")


@pytest.mark.parametrize("ref", ["{{nodes.set_1.output.total}}", "{{nodes.set_1.output.customer}}",
                                 "{{nodes.set_1.output.customer.name}}", "{{nodes.set_1.output.nope | default(0)}}",
                                 "{{input.total}}", "{{trigger.anything}}"])
def test_known_fields_parents_defaults_and_sample_payloads_are_not_flagged(ref):
    p = plan(_set_then({"fields": [{"name": "x", "value": ref}]}))
    assert not [i for i in p.issues if i.code == "ref.unknown_field"], ref


def test_input_and_trigger_references_are_checked_against_the_source():
    p = plan(_set_then({"fields": [{"name": "x", "value": "{{input.totals}}"}]}))
    assert any(i.code == "ref.unknown_field" for i in p.issues)
    chat = workflow("x", [node("c", "core.chat_trigger"),
                          node("s", "core.set", {"fields": [{"name": "m", "value": "{{trigger.mesage}}"}]})],
                    [edge("e1", "c", "s")])
    issue = next(i for i in plan(chat).issues if i.code == "ref.unknown_field")
    assert issue.suggestion.startswith("Did you mean 'message'?")


def test_http_body_below_a_known_leaf_is_accepted():
    defn = workflow("x", [node("t", "core.manual_trigger"), node("h", "http.request", {"url": "https://a.test"}),
                          node("s", "core.set", {"fields": [{"name": "v", "value": "{{nodes.h.output.body.items[3].id}}"},
                                                            {"name": "w", "value": "{{nodes.h.output.data}}"}]})],
                    [edge("e1", "t", "h"), edge("e2", "h", "s")])
    flagged = [i.field for i in plan(defn).issues if i.code == "ref.unknown_field"]
    assert flagged == ["fields[1].value"]


def test_reference_to_own_output_is_explained():
    p = plan(single_node_after_trigger("core.set", {"fields": [{"name": "x", "value": "{{nodes.step.output.x}}"}]}))
    assert any(i.code == "ref.self" for i in p.errors)


def test_path_is_known_rules():
    known = [".a", ".a.b", ".list", ".list[0]", ".list[0].id", ".body"]
    assert path_is_known(".a.b", known) and path_is_known(".a", known) and path_is_known(".list[5].id", known)
    assert path_is_known(".body.deep.x", known)  # below an undescribed leaf
    assert not path_is_known(".a.c", known) and not path_is_known(".zzz", known)


# -------------------------------------------------------------------------------- limits and ordering
def test_node_count_limit():
    nodes = [node("t", "core.manual_trigger")] + [node(f"s{i}", "core.set") for i in range(MAX_NODES)]
    edges = [edge(f"e{i}", "t", f"s{i}") for i in range(MAX_NODES)]
    assert any(i.code == "limits.too_many_nodes" for i in plan(workflow("big", nodes, edges)).errors)


def test_errors_come_first_and_duplicates_are_removed():
    defn = _set_then({"fields": [{"name": "x", "value": "{{nodes.set_1.output.totl}}"},
                                 {"name": "y", "value": "{{nodes.ghost.output.a}}"}]})
    defn["nodes"].append(node("orphan", "core.set"))
    p = plan(defn)
    severities = [i.severity for i in p.issues]
    assert severities == sorted(severities, key=lambda s: s != "error")
    keys = [(i.code, i.node_id, i.edge_id, i.field, i.message) for i in p.issues]
    assert len(keys) == len(set(keys))
    assert p.to_dict()["error_count"] == len(p.errors) and p.to_dict()["warning_count"] == len(p.warnings)


# ------------------------------------------------------------------------ registry consistency (field level)
def test_every_required_editor_field_is_enforced_by_validation():
    """A field the editor marks as required must produce a field-level issue when it is missing or empty."""
    for d in get_default_registry().list_executable():
        for ui in [f for f in d.ui_fields if f.required]:
            config = copy.deepcopy(d.example_config)
            parts = ui.key.split(".")
            target = config
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            # An empty list is a real value for "Items" (zero items); list *editors* (form fields) need entries.
            empties = (None, "", []) if isinstance(target.get(parts[-1]), list) and ui.widget != "expression" \
                else (None, "")
            for empty in empties:
                target.pop(parts[-1], None) if empty is None else target.__setitem__(parts[-1], empty)
                with pytest.raises(ValidationError) as exc:
                    d.config_model.model_validate(config)
                problems = describe_config_errors(d, exc.value)
                assert any(p.field == ui.key or p.field.startswith((ui.key + ".", ui.key + "[")) or
                           (p.field == "" and ui.label.split(" ")[0].lower() in p.message.lower())
                           for p in problems), (d.operation_id, ui.key, empty, [(p.field, p.message) for p in problems])


def test_every_editor_field_exists_in_the_config_model():
    from app.validators.config_errors import model_at

    for d in get_default_registry().list_executable():
        for ui in d.ui_fields:
            parts = ui.key.split(".")
            owner = model_at(d.config_model, parts[:-1])
            assert owner is not None and parts[-1] in owner.model_fields, (d.operation_id, ui.key)


# ------------------------------------------------------------------------------- run-time re-validation
def test_reference_resolving_to_the_wrong_type_names_the_reference(app_client: TestClient, auth_headers):
    defn = single_node_after_trigger("core.loop", {"items": "{{trigger.list}}"})
    wf_id = app_client.post("/api/workflows", json={"definition": defn}, headers=auth_headers).json()["id"]
    started = app_client.post(f"/api/workflows/{wf_id}/run", json={"input": {"list": "not a list"}},
                              headers=auth_headers)
    assert started.status_code == 202, started.text
    detail = wait_for_execution(app_client, auth_headers, started.json()["execution_id"])
    err = next(n for n in detail["nodes"] if n["node_id"] == "step")["error"]
    assert err["category"] == "SCHEMA_VALIDATION" and err["field"] == "items"
    assert "must resolve to an array" in err["message"] and "The value came from {{trigger.list}}" in err["message"]
    assert err["details"]["errors"][0]["code"] == "config.invalid_value"


def test_validate_endpoint_returns_codes_labels_and_counts(app_client: TestClient, auth_headers):
    res = app_client.post("/api/workflows/validate", json={"definition": single_node_after_trigger(
        "http.request", {"method": "GET"})}, headers=auth_headers).json()
    assert res["valid"] is False and res["error_count"] >= 1 and "warning_count" in res
    issue = next(i for i in res["issues"] if i["field"] == "url")
    assert issue["code"] == "config.required" and issue["field_label"] == "URL"
