"""Orchestrates workflow generation, validation, semantic review, correction, and re-review."""

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.registry.node_registry import NodeRegistry, get_default_registry
from app.schemas.review import ReviewStatus, WorkflowReview
from app.schemas.workflow import WorkflowSchema
from app.services.llm_service import LLMService
from app.services.workflow_reviewer import WorkflowReviewer
from app.validators.graph_validator import GraphValidator

logger = logging.getLogger(__name__)


class WorkflowGenerationError(RuntimeError):
    """Raised when a valid workflow cannot be produced after all retries."""

    def __init__(self, message: str, errors: Optional[List[str]] = None) -> None:
        super().__init__(message)
        self.errors = errors or []


AI_OPERATIONS = {"ai.generate", "ai.agent"}
MAX_HISTORY = 8  # earlier requests of a conversation sent with a follow-up request
_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}


def _worth_correcting(review: WorkflowReview) -> bool:
    """A failed review is worth a correction round when it reports a real problem (not only low remarks).

    A reviewer that could not review (model unavailable) found nothing: only the planner's facts merged into it
    (if any) can justify a correction.
    """
    if review.unavailable:
        return bool(review.issues)
    if any(str(i.severity).lower() in ("high", "medium") for i in review.issues):
        return True
    if any(c.status.value in ("missing", "partially_covered") for c in review.requirement_coverage):
        return True
    return not review.issues  # failed without details (e.g. planner override): try once more


def _clean_design(design: Dict[str, Any]) -> Dict[str, Any]:
    """The designer's analysis in a fixed, bounded shape (it is shown to the user and sent to the reviewer)."""
    def text(value: Any, limit: int = 300) -> str:
        return str(value or "").strip()[:limit]

    def items(key: str, limit: int = 12) -> List[Any]:
        value = design.get(key)
        return value[:limit] if isinstance(value, list) else []

    requirements = []
    for r in items("requirements", 20):
        if isinstance(r, dict) and text(r.get("text")):
            nodes = r.get("nodes") if isinstance(r.get("nodes"), list) else []
            requirements.append({"id": text(r.get("id"), 10) or f"R{len(requirements) + 1}",
                                 "text": text(r.get("text")), "nodes": [text(n, 60) for n in nodes][:10]})
        elif isinstance(r, str) and r.strip():
            requirements.append({"id": f"R{len(requirements) + 1}", "text": text(r), "nodes": []})
    settings = []
    for s in items("settings"):
        if isinstance(s, dict) and text(s.get("name"), 60):
            value = s.get("value")
            settings.append({"name": text(s.get("name"), 60),
                             "value": value if isinstance(value, (int, float, bool)) else text(value, 120),
                             "why": text(s.get("why"), 200)})
    return {
        "goal": text(design.get("goal")),
        "trigger": text(design.get("trigger")),
        "requirements": requirements,
        "settings": settings,
        "assumptions": [text(a) for a in items("assumptions") if text(a)],
        "limitations": [text(a) for a in items("limitations") if text(a)],
    }


@dataclass
class DesignerContext:
    """What the requesting user can run: their credentials and whether the server's Gemini key may be used.

    Used to make generated workflows runnable (the designer may only reference these credential ids) and to
    compute an honest execution-readiness report for this user.
    """

    credentials: Dict[str, str] = field(default_factory=dict)        # credential id -> type
    credential_names: Dict[str, str] = field(default_factory=dict)   # credential id -> display name
    platform_ai_keys: Dict[str, bool] = field(default_factory=dict)  # provider -> platform key usable

    def ids_of_type(self, credential_type: str) -> List[str]:
        return [cid for cid, ctype in self.credentials.items() if ctype == credential_type]

    def describe(self) -> str:
        from app.ai.catalog import PROVIDERS

        lines = ["EXECUTION ENVIRONMENT (what this user can run right now):"]
        for provider, info in PROVIDERS.items():
            ids = self.ids_of_type(info.credential_type)
            if ids:
                listed = ", ".join(f"{cid} ({self.credential_names.get(cid, info.label)})" for cid in ids)
                lines.append(f"- {info.label}: use credential_id \"{ids[0]}\" in AI nodes (available: {listed}).")
            elif self.platform_ai_keys.get(provider):
                lines.append(f"- {info.label}: available through the server key; leave credential_id empty.")
            else:
                lines.append(f"- {info.label}: NOT configured. Avoid AI nodes unless the requirement needs them; "
                             "if you use one, leave credential_id empty (the user will be asked to add a key).")
        http = [cid for cid, ctype in self.credentials.items() if ctype.startswith("http_")]
        lines.append(f"- HTTP credentials: {', '.join(http) if http else 'none'}.")
        return "\n".join(lines)


class WorkflowGenerator:
    """Coordinates LLM generation, schema/graph validation, retry loop, semantic review, and correction."""

    def __init__(
        self,
        llm_service: Optional[LLMService] = None,
        settings: Optional[Settings] = None,
        registry: Optional[NodeRegistry] = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._registry = registry or get_default_registry()
        self._llm_service = llm_service or LLMService(settings=self._settings, registry=self._registry)
        self._reviewer = WorkflowReviewer(llm_service=self._llm_service, registry=self._registry)

    def generate(self, prompt: str, enable_review: Optional[bool] = None,
                 context: Optional[DesignerContext] = None, history: Optional[List[str]] = None,
                 current_workflow: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Design (or update), validate, review, and if needed correct a workflow.

        ``context`` (the requesting user's credentials and AI key availability) makes the design runnable for
        that user and the readiness report honest. ``history`` (earlier requests of the conversation) and
        ``current_workflow`` (the workflow on the canvas) let a follow-up request change the existing design
        instead of starting over. Returns the workflow fields plus the design analysis and review metadata.
        """
        self._context = context
        self._history = [h.strip() for h in (history or []) if h and h.strip()][-MAX_HISTORY:]
        self._current = current_workflow if current_workflow and current_workflow.get("nodes") else None
        self._design = None
        self._mode = "new"
        environment = context.describe() if context else ""
        max_retries = max(0, self._settings.MAX_GENERATION_RETRIES)
        should_review = (
            enable_review if enable_review is not None else self._settings.ENABLE_WORKFLOW_REVIEW
        )

        # --- Mock dev mode ---
        if not self._settings.has_gemini_api_key:
            if self._settings.MOCK_DEV_MODE:
                logger.warning(
                    "GEMINI_API_KEY is not configured. Running in MOCK DEV MODE with domain-aware fallback."
                )
                from app.services.mock_workflow_generator import generate_mock_workflow

                mock_wf = generate_mock_workflow(prompt)
                graph_result = GraphValidator.validate(mock_wf)
                if not graph_result.is_valid:
                    raise WorkflowGenerationError(
                        "Mock workflow failed graph validation.", errors=graph_result.errors
                    )
                return self._with_design(self._build_response(self._apply_context(mock_wf), context))

        # --- LLM generation with retry loop ---
        last_raw_output = ""
        last_errors: List[str] = []
        workflow: Optional[WorkflowSchema] = None
        best_structural: Optional[WorkflowSchema] = None

        for attempt in range(max_retries + 1):
            if attempt == 0:
                last_raw_output = self._llm_service.generate_workflow_json(
                    prompt, environment=environment, history=self._history, current_workflow=self._current)
            else:
                logger.info(
                    "Retrying workflow generation (attempt %d/%d) due to validation errors: %s",
                    attempt,
                    max_retries,
                    last_errors,
                )
                last_raw_output = self._llm_service.fix_workflow_json(
                    original_prompt=prompt,
                    previous_output=last_raw_output,
                    validation_errors=last_errors,
                    environment=environment,
                    history=self._history,
                )

            workflow, last_errors = self._parse_and_validate(last_raw_output)
            if workflow is None:
                continue
            self._remember_design(last_raw_output)
            workflow = self._apply_context(workflow)
            best_structural = workflow
            # Structurally valid. Every node must be a registered operation with a runnable config; feed
            # problems back to the designer while (bounded) retries remain.
            last_errors = self._executability_errors(workflow)
            if not last_errors:
                break

        # Prefer a structurally valid design (its readiness report lists what cannot run yet)
        # over failing the whole request.
        workflow = best_structural

        if workflow is None:
            raise WorkflowGenerationError(
                f"Failed to generate a valid workflow after {max_retries + 1} attempts.",
                errors=last_errors,
            )

        # --- Build base response ---
        result = self._with_design(self._build_response(workflow, context))

        # --- Semantic review ---
        if should_review:
            result = self._run_review_and_correction(prompt, workflow, result)

        return result

    # ------------------------------------------------------------------ design analysis (from the designer)
    def _remember_design(self, raw: str) -> None:
        """Keep the designer's analysis ("design" block) and mode from its latest valid answer."""
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        design = data.get("design")
        if isinstance(design, dict):
            self._design = _clean_design(design)
        mode = str(data.get("mode") or "").strip().lower()
        self._mode = "update" if mode == "update" and self._current else "new"

    def _with_design(self, result: Dict[str, Any]) -> Dict[str, Any]:
        result["design"] = self._design
        result["mode"] = self._mode
        return result

    def _full_request(self, prompt: str) -> str:
        """The whole user requirement: earlier requests of the conversation plus the latest one."""
        if not self._history:
            return prompt
        earlier = "\n".join(f"- {h}" for h in self._history)
        return f"Earlier requests (still apply unless changed):\n{earlier}\n\nLatest request:\n{prompt}"

    def _answer_json(self, workflow: WorkflowSchema) -> str:
        """The current design as the designer's answer format (design block + workflow), for corrections."""
        data = {"mode": self._mode, "design": self._design or {}}
        data.update(json.loads(workflow.model_dump_json()))
        return json.dumps(data, indent=2)

    def _run_review_and_correction(
        self,
        prompt: str,
        workflow: WorkflowSchema,
        result: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Run the Gemma review; when it finds real problems, correct the design and review again.

        Only high/medium issues trigger a correction round: a design that misses nothing important is not
        regenerated for cosmetic remarks (each round costs a full design + review call).
        """
        max_corrections = self._settings.MAX_REVIEW_CORRECTION_ATTEMPTS
        correction_attempts = 0
        requirement = self._full_request(prompt)

        review = self._reviewer.review(original_prompt=requirement, workflow=workflow, design=self._design)
        result = self._attach_review(result, review, correction_attempts)

        while (review.status == ReviewStatus.FAILED and correction_attempts < max_corrections
               and _worth_correcting(review)):
            correction_attempts += 1
            logger.info(
                "Workflow review failed. Correction attempt %d/%d.",
                correction_attempts,
                max_corrections,
            )

            # Build correction prompt from reviewer issues (most important first)
            ordered = sorted(review.issues, key=lambda i: _SEVERITY_RANK.get(str(i.severity).lower(), 3))
            issues_for_correction = [
                f"Reviewer issue [{issue.severity}]"
                + (f" ({issue.requirement_id})" if issue.requirement_id else "")
                + f": {issue.description}"
                + (f" (Suggested: {issue.suggested_correction})" if issue.suggested_correction else "")
                for issue in ordered
            ]
            missing = [c for c in review.requirement_coverage if c.status.value in ("missing", "partially_covered")]
            issues_for_correction += [f"Requirement {c.requirement_id} is {c.status.value.replace('_', ' ')}: "
                                      f"{c.description}. {c.explanation}".strip() for c in missing]
            if not issues_for_correction:
                issues_for_correction = [f"Review failed: {review.summary}"]

            try:
                corrected_raw = self._llm_service.fix_workflow_json(
                    original_prompt=prompt,
                    previous_output=self._answer_json(workflow),
                    validation_errors=issues_for_correction,
                    environment=self._context.describe() if self._context else "",
                    history=self._history,
                )
            except Exception as exc:
                logger.warning("Correction LLM call failed: %s", exc)
                break

            corrected_wf, errors = self._parse_and_validate(corrected_raw)
            if corrected_wf is None:
                logger.warning("Corrected workflow failed validation: %s", errors)
                break
            corrected_wf = self._apply_context(corrected_wf)
            # A semantic correction must not make the design less runnable than the one it replaces.
            new_errors = self._executability_errors(corrected_wf)
            if new_errors and not self._executability_errors(workflow):
                logger.warning("Corrected workflow is no longer runnable; keeping the previous design: %s",
                               new_errors)
                break

            workflow = corrected_wf
            self._remember_design(corrected_raw)
            review = self._reviewer.review(original_prompt=requirement, workflow=workflow, design=self._design)
            result = self._with_design(self._build_response(workflow, self._context))
            result = self._attach_review(result, review, correction_attempts)

        return result

    _context: Optional[DesignerContext] = None
    _history: List[str] = []
    _current: Optional[Dict[str, Any]] = None
    _design: Optional[Dict[str, Any]] = None
    _mode: str = "new"

    def _apply_context(self, workflow: WorkflowSchema) -> WorkflowSchema:
        """Deterministic clean-up so AI nodes use a key the user really has.

        - A ``credential_id`` the user does not own (invented by the model) is removed.
        - When the server key cannot be used and the user has exactly the right credential type, AI node models
          without a credential get the user's first credential of that type.
        Nothing is invented: only the user's own credential ids are ever written.

        Also, always: nodes the designer may not create (``designer_allowed=False``, e.g. the Code node) keep their
        place in the graph but lose every model-written raw field (the code), so AI-written code can never run -
        the planner reports the empty code and a person has to write it.
        """
        workflow = self._strip_forbidden(workflow)
        context = self._context
        if context is None:
            return workflow
        from app.ai.catalog import PROVIDERS

        updated = workflow.model_copy(deep=True)
        for node in updated.nodes:
            if node.operation not in AI_OPERATIONS or not isinstance(node.config, dict):
                continue
            for key in ("model", "fallback_model"):
                target = node.config.get(key)
                if not isinstance(target, dict):
                    continue
                info = PROVIDERS.get(str(target.get("provider") or "").strip().lower())
                cred = target.get("credential_id")
                if cred and cred not in context.credentials:
                    target.pop("credential_id", None)
                    cred = None
                if info and not cred and not context.platform_ai_keys.get(info.id):
                    ids = context.ids_of_type(info.credential_type)
                    if ids:
                        target["credential_id"] = ids[0]
        return updated

    @staticmethod
    def _build_response(workflow: WorkflowSchema, context: Optional[DesignerContext] = None) -> Dict[str, Any]:
        """Build the base response dict from a WorkflowSchema.

        The workflow is upgraded to the canonical v2 schema (registry operations,
        ports) and annotated with a deterministic execution-readiness report for the requesting user
        (credentials and AI keys included when ``context`` is given), so "ready to run" is never claimed for a
        design that would be refused when the user clicks Run.
        """
        from app.core.errors import ErrorCategory
        from app.engine.planner import plan_workflow
        from app.services.workflow_upgrade import upgrade_workflow

        workflow = upgrade_workflow(workflow)
        data = workflow.model_dump(mode="json")
        plan = plan_workflow(workflow, credential_ids=context.credentials if context else None)
        errors = [i for i in plan.issues if i.severity == "error"]
        data["execution_readiness"] = {
            "executable": plan.valid,
            "issues": [issue.model_dump(mode="json") for issue in plan.issues],
            # What the user must set up before Run (keys/credentials), separate from design problems.
            "needs_setup": [i.model_dump(mode="json") for i in errors
                            if i.category == ErrorCategory.MISSING_CREDENTIALS],
        }
        data["review_status"] = None
        data["review_summary"] = None
        data["review_issues"] = None
        data["requirement_coverage"] = None
        data["correction_attempts"] = 0
        data["clarification_required"] = False
        return data

    @staticmethod
    def _attach_review(
        result: Dict[str, Any],
        review: WorkflowReview,
        correction_attempts: int,
    ) -> Dict[str, Any]:
        """Attach review metadata to the response dict."""
        result["review_status"] = review.status.value
        result["review_summary"] = review.summary
        result["review_issues"] = [issue.model_dump() for issue in review.issues]
        result["requirement_coverage"] = [cov.model_dump() for cov in review.requirement_coverage]
        result["correction_attempts"] = correction_attempts
        result["clarification_required"] = review.clarification_required
        result["review_available"] = not review.unavailable
        return result

    def _forbidden_definition(self, node: Any) -> Any:
        definition = self._registry.get(node.operation or node.type or "") if (node.operation or node.type) else None
        return definition if definition is not None and not definition.designer_allowed else None

    def _strip_forbidden(self, workflow: WorkflowSchema) -> WorkflowSchema:
        if not any(self._forbidden_definition(n) for n in workflow.nodes):
            return workflow
        updated = workflow.model_copy(deep=True)
        for node in updated.nodes:
            definition = self._forbidden_definition(node)
            if definition is not None and isinstance(node.config, dict):
                for key in definition.raw_config_fields:
                    if key in node.config:
                        node.config[key] = ""
        return updated

    def _executability_errors(self, workflow: WorkflowSchema) -> List[str]:
        """Planner problems the designer can fix: unsupported/unregistered operations (replace them with
        registered ones), config shape, ports, mappings and placeholder URLs. Missing credentials / API keys are
        left to the user (reported in the readiness report), never "fixed" with invented values."""
        from app.core.errors import ErrorCategory
        from app.engine.planner import plan_workflow
        from app.services.workflow_upgrade import upgrade_workflow

        upgraded = upgrade_workflow(workflow)
        context = getattr(self, "_context", None)
        plan = plan_workflow(upgraded, credential_ids=context.credentials if context else None)
        fixable = {ErrorCategory.SCHEMA_VALIDATION, ErrorCategory.INVALID_MAPPING, ErrorCategory.GRAPH_VALIDATION,
                   ErrorCategory.UNSUPPORTED_CAPABILITY}
        errors: List[str] = []
        for node in upgraded.nodes:
            definition = self._forbidden_definition(node)
            if definition is not None:
                errors.append(f"[DESIGNER_FORBIDDEN] Node '{node.id}' uses '{definition.label}' "
                              f"({definition.operation_id}), which only people may add and write. Remove it and "
                              "build the logic with the registry operations listed above.")
        for issue in plan.issues:
            if issue.code == "http.placeholder_url":
                errors.append(f"[PLACEHOLDER_URL] {issue.located()} Remove this HTTP Request node or use a real "
                              "public URL that the user named; never use placeholder hosts.")
            elif issue.code == "ref.unknown_field":
                errors.append(f"[UNKNOWN_FIELD] {issue.located()} {issue.suggestion or ''}".rstrip())
        for issue in plan.errors:
            if issue.category not in fixable:
                continue
            if issue.category == ErrorCategory.UNSUPPORTED_CAPABILITY:
                errors.append(f"[{issue.category.value}] {issue.located()} Replace this node with one of the "
                              "registry operations; do not invent node types.")
                continue
            if issue.node_id and issue.node_id not in plan.definitions:
                continue  # config errors of an unsupported node are covered by its capability error
            definition = plan.definitions.get(issue.node_id or "")
            if definition is not None and not definition.designer_allowed:
                continue  # covered by DESIGNER_FORBIDDEN; never show the model a code example to copy
            hint =(f" Valid config example for {definition.operation_id}: "
                    f"{json.dumps(definition.example_config)}") if definition and issue.category == \
                ErrorCategory.SCHEMA_VALIDATION else ""
            fix = f" Fix: {issue.suggestion}" if issue.suggestion and issue.code.startswith(("config.", "ref.")) else ""
            errors.append(f"[{issue.category.value}] {issue.located()}{fix}{hint}")
        return errors

    @staticmethod
    def _parse_and_validate(raw_json: str) -> tuple[Optional[WorkflowSchema], List[str]]:
        """Parse JSON, validate Pydantic schema, and run GraphValidator."""
        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            return None, [f"Invalid JSON output from LLM: {exc}"]

        try:
            workflow = WorkflowSchema.model_validate(data)
        except ValidationError as exc:
            errors = [
                f"{'.'.join(str(part) for part in err['loc']) or 'root'}: {err['msg']}"
                for err in exc.errors()
            ]
            return None, errors

        graph_result = GraphValidator.validate(workflow)
        if not graph_result.is_valid:
            return None, graph_result.errors

        return workflow, []
