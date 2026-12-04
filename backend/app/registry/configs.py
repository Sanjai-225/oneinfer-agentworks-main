"""Configuration models for executable node operations.

These models are part of the *definition* layer: the registry exposes them as
JSON Schema to the editor and the planner validates raw node configs against
them. Executors (``app.executors``) receive validated instances.

String fields may contain ``{{...}}`` expressions; they are resolved by the
engine before the executor runs (except fields listed in a definition's
``lazy_config_fields``, which the executor evaluates itself, e.g. per item).
"""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.conditions import ConditionGroup


class _StrictConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Shared field rules. Before a run a field may hold a {{reference}} (resolved later); after resolution the same
# rules run again on the real value, so a reference that resolves to the wrong kind of data is reported too.
# ---------------------------------------------------------------------------

def is_reference(value: Any) -> bool:
    return isinstance(value, str) and "{{" in value and "}}" in value


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "true/false"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, dict):
        return "an object"
    return type(value).__name__


def array_or_reference(value: Any, name: str) -> Any:
    """A list, or a {{reference}} that resolves to one. Empty values are reported as missing."""
    if isinstance(value, list) or is_reference(value):
        return value
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"{name} is required: use a {{{{reference}}}} to a list, e.g. {{{{trigger.items}}}}")
    raise ValueError(f"{name} must resolve to an array (a list), but it is {_kind(value)}"
                     + (f" ('{value[:40]}')" if isinstance(value, str) else "")
                     + ". Use a {{reference}} to a list, or a JSON list")


def text_or_reference(value: Any, name: str) -> Any:
    """Non-empty text: a literal or a {{reference}} that resolves to text."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"{name} is required")
    if not isinstance(value, str):
        raise ValueError(f"{name} must be text, but it is {_kind(value)}"
                         + (" (it is already structured data, so it needs no parsing)"
                            if isinstance(value, (dict, list)) else ""))
    return value


def http_url(value: str) -> str:
    """A complete http(s) URL, or one that contains a {{reference}} (checked again once resolved)."""
    text = value.strip()
    if is_reference(text):
        return text
    from urllib.parse import urlparse

    try:
        parsed = urlparse(text)
        host = parsed.hostname
    except ValueError:
        parsed, host = None, None
    if parsed is None or parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"URL must start with http:// or https:// (got '{text[:60]}')")
    if not host:
        raise ValueError(f"URL '{text[:60]}' has no host name; use a full address such as "
                         "https://api.example.com/items")
    return text


class ManualTriggerConfig(_StrictConfig):
    """Click Trigger (core.manual_trigger): the run payload becomes this node's output."""

    sample_payload: Dict[str, Any] = Field(
        default_factory=dict, description="Default payload used by the editor's Run dialog."
    )


CHAT_MESSAGE_MAX_CHARS = 32_000


class ChatTriggerConfig(_StrictConfig):
    """Chat Trigger: the message the user sends becomes ``{{trigger.message}}``."""

    placeholder: str = Field(default="Type a message…", max_length=200,
                             description="Hint shown in the chat box.")
    sample_message: str = Field(default="", max_length=CHAT_MESSAGE_MAX_CHARS,
                                description="Pre-filled message for the chat box (optional).")


def normalize_chat_input(payload: Any) -> Any:
    """A chat run payload is ``{"message": "..."}``; a bare string is accepted as the message."""
    return {"message": payload} if isinstance(payload, str) else payload


def chat_message_problem(payload: Any) -> Optional[str]:
    """User-facing reason a chat run payload cannot start a run, or ``None`` when it is valid."""
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, str) or not message.strip():
        return "Enter a message before sending."
    if len(message) > CHAT_MESSAGE_MAX_CHARS:
        return f"The message is too long ({len(message)} characters; the limit is {CHAT_MESSAGE_MAX_CHARS})."
    return None


class WebhookTriggerConfig(_StrictConfig):
    """Webhook trigger: requests to the workflow webhook URL start an execution."""

    method: Literal["POST", "GET", "PUT"] = "POST"


class SetField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, description="Field name; dots create nested objects (a.b.c).")
    value: Any = Field(default=None, description="Literal or {{...}} expression.")
    type: Literal["auto", "string", "number", "boolean", "object", "array"] = "auto"

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, v: str) -> str:
        name = v.strip()
        if not name:
            raise ValueError("Field name must not be blank")
        if any(not part.strip() for part in name.split(".")):
            raise ValueError(f"Field name '{name}' has an empty segment; use names like 'a.b.c'")
        return name

    @model_validator(mode="after")
    def _value_not_empty(self) -> "SetField":
        # An empty value is only meaningful when the user explicitly wants empty text.
        empty = self.value is None or (isinstance(self.value, str) and not self.value.strip())
        if empty and self.type != "string":
            raise ValueError(
                f"Field '{self.name}' has no value. Enter a value or a {{{{...}}}} reference, "
                "or set its type to 'string' to store empty text"
            )
        return self


class SetConfig(_StrictConfig):
    fields: List[SetField] = Field(default_factory=list)
    keep_input: bool = Field(default=False, description="Merge the upstream output into the result.")


class JsonParseConfig(_StrictConfig):
    source: Any = Field(..., description="JSON text to parse, usually a {{...}} expression.")

    @field_validator("source")
    @classmethod
    def _source(cls, v: Any) -> Any:
        return text_or_reference(v, "JSON source")


class FilterConfig(_StrictConfig):
    items: Any = Field(..., description="Array to filter, usually a {{...}} expression.")
    conditions: ConditionGroup = Field(..., description="Rules evaluated per item; use {{item.<field>}}.")

    @field_validator("items")
    @classmethod
    def _items(cls, v: Any) -> Any:
        return array_or_reference(v, "Items")


class IfConfig(_StrictConfig):
    conditions: ConditionGroup


class TransformConfig(_StrictConfig):
    mappings: Dict[str, Any] = Field(
        default_factory=dict, description="Target path -> literal or {{...}} expression."
    )


class HttpAuthConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["none", "bearer", "basic", "header"] = "none"
    credential_id: Optional[str] = Field(default=None, description="Stored credential reference.")


class HttpRequestConfig(_StrictConfig):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"] = "GET"
    url: str = Field(..., min_length=1)
    query: Dict[str, Any] = Field(default_factory=dict)
    headers: Dict[str, Any] = Field(default_factory=dict)
    body_type: Literal["none", "json", "form", "raw"] = "none"
    body: Any = None
    auth: HttpAuthConfig = Field(default_factory=HttpAuthConfig)
    timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    response_format: Literal["auto", "json", "text"] = "auto"
    ignore_http_errors: bool = False
    follow_redirects: bool = True

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        return http_url(v)


class EndConfig(_StrictConfig):
    output: Any = Field(
        default=None, description="Final workflow output (expression). Defaults to the upstream output."
    )


class ApprovalConfig(_StrictConfig):
    """Human Approval: pauses the run until a person approves or rejects the request."""

    title: str = Field(..., min_length=1, max_length=200, description="Short title of the request.")
    description: str = Field(default="", max_length=5000, description="What the reviewer should check.")
    review_data: Any = Field(default=None, description="Data shown to the reviewer (expressions allowed).")
    on_reject: Literal["branch", "fail"] = Field(
        default="branch",
        description="branch: continue on the 'rejected' output; fail: stop the run as failed.")


# ---------------------------------------------------------------------------
# AI nodes (Milestone 2)
# ---------------------------------------------------------------------------

from app.ai.targets import ModelTarget, model_target_issues  # noqa: E402  (kept next to the AI configs)


def _check_model(target: Optional[ModelTarget], prefix: str) -> None:
    if target is None:
        return
    issues = model_target_issues(target, prefix)
    if issues:
        raise ValueError(issues[0][1])


def _check_schema(schema: Optional[Dict[str, Any]]) -> None:
    if schema is None:
        return
    from app.ai.structured import schema_problems

    problems = schema_problems(schema)
    if problems:
        raise ValueError(problems[0])


class AIGenerateConfig(_StrictConfig):
    """AI Generate: one bounded model call (text or schema-validated JSON). Never calls tools, never falls back."""

    model: ModelTarget
    system_prompt: str = Field(default="", max_length=20_000)
    prompt: str = Field(..., min_length=1, max_length=100_000,
                        description="User prompt; may contain {{...}} references.")
    inputs: Dict[str, Any] = Field(default_factory=dict,
                                   description="Named values (usually {{...}} references) appended to the prompt as JSON.")
    output_format: Literal["text", "json"] = "text"
    output_schema: Optional[Dict[str, Any]] = Field(default=None, description="JSON Schema for output_format=json.")
    max_retries: int = Field(default=2, ge=0, le=5, description="Retries for transient provider errors only.")
    max_repair_attempts: int = Field(default=1, ge=0, le=3)
    max_input_chars: int = Field(default=50_000, ge=100, le=500_000)

    @model_validator(mode="after")
    def _validate(self) -> "AIGenerateConfig":
        _check_model(self.model, "model")
        if self.output_format == "json" and not self.output_schema:
            raise ValueError("output_format 'json' requires an output schema")
        _check_schema(self.output_schema)
        return self


class AgentLimits(_StrictConfig):
    max_iterations: int = Field(default=6, ge=1, le=20, description="Maximum model calls in the tool loop.")
    max_tool_calls: int = Field(default=10, ge=0, le=50)
    max_tool_errors: int = Field(default=3, ge=1, le=10,
                                 description="Rejected/failed tool calls tolerated before the agent stops.")
    tool_timeout_seconds: float = Field(default=15, gt=0, le=120)
    timeout_seconds: float = Field(default=120, gt=0, le=600, description="Overall agent timeout.")
    max_input_chars: int = Field(default=50_000, ge=100, le=500_000)
    max_output_chars: int = Field(default=20_000, ge=100, le=200_000)
    max_total_tokens: Optional[int] = Field(default=None, ge=100, le=5_000_000,
                                            description="Stop when provider-reported tokens exceed this budget.")
    max_repair_attempts: int = Field(default=1, ge=0, le=3)


class AgentConfig(_StrictConfig):
    """AI Agent: instructions + mapped inputs + explicitly allowed tools + optional output schema."""

    model: ModelTarget
    fallback_model: Optional[ModelTarget] = None
    instructions: str = Field(..., min_length=1, max_length=20_000)
    task: str = Field(default="", max_length=100_000, description="Task message; may contain {{...}} references.")
    inputs: Dict[str, Any] = Field(default_factory=dict)
    tools: List[str] = Field(default_factory=list, description="Explicit tool allowlist (empty = no tools).")
    output_schema: Optional[Dict[str, Any]] = None
    limits: AgentLimits = Field(default_factory=AgentLimits)

    @model_validator(mode="after")
    def _validate(self) -> "AgentConfig":
        _check_model(self.model, "model")
        _check_model(self.fallback_model, "fallback_model")
        if self.fallback_model and (self.fallback_model.provider, self.fallback_model.model) == \
                (self.model.provider, self.model.model):
            raise ValueError("The fallback model must differ from the primary model")
        from app.ai.tools import get_tool_registry

        registry = get_tool_registry()
        unknown = [t for t in self.tools if registry.get(t) is None]
        if unknown:
            known = ", ".join(t.id for t in registry.list_tools())
            raise ValueError(f"Unknown tool(s): {', '.join(unknown)}. Available tools: {known}")
        if len(set(self.tools)) != len(self.tools):
            raise ValueError("Each tool may be listed only once")
        _check_schema(self.output_schema)
        return self


# ---------------------------------------------------------------------------
# Form Submission Trigger (Milestone 2)
# ---------------------------------------------------------------------------

FormFieldType = Literal["text", "email", "number", "textarea", "select", "checkbox"]


class FormFieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(..., pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$",
                     description="Field name in the submission (letters, digits, underscore).")
    label: str = Field(..., min_length=1, max_length=200)
    type: FormFieldType = "text"
    required: bool = False
    placeholder: Optional[str] = Field(default=None, max_length=200)
    help: Optional[str] = Field(default=None, max_length=500)
    options: List[str] = Field(default_factory=list, description="Choices for select fields.")
    min: Optional[float] = None
    max: Optional[float] = None
    min_length: Optional[int] = Field(default=None, ge=0, le=10_000)
    max_length: Optional[int] = Field(default=None, ge=1, le=10_000)

    @model_validator(mode="after")
    def _validate(self) -> "FormFieldSpec":
        if self.type == "select":
            options = [o.strip() for o in self.options if o.strip()]
            if not options:
                raise ValueError(f"Select field '{self.key}' needs at least one option")
            if len(set(options)) != len(options):
                raise ValueError(f"Select field '{self.key}' has duplicate options")
            self.options = options
        elif self.options:
            raise ValueError(f"Field '{self.key}': options are only allowed for select fields")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"Field '{self.key}': min is greater than max")
        if self.min_length is not None and self.max_length is not None and self.min_length > self.max_length:
            raise ValueError(f"Field '{self.key}': min_length is greater than max_length")
        return self


class FormTriggerConfig(_StrictConfig):
    """Form Submission Trigger: a public form; each valid submission starts one execution."""

    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    fields: List[FormFieldSpec] = Field(..., min_length=1, max_length=30)
    submit_label: str = Field(default="Submit", min_length=1, max_length=60)
    success_message: str = Field(default="Thank you! Your response has been received.", min_length=1,
                                 max_length=500)

    @model_validator(mode="after")
    def _unique_keys(self) -> "FormTriggerConfig":
        keys = [f.key for f in self.fields]
        duplicates = sorted({k for k in keys if keys.count(k) > 1})
        if duplicates:
            raise ValueError(f"Form field keys must be unique (duplicate: {', '.join(duplicates)})")
        return self


# ---------------------------------------------------------------------------
# Flow and data nodes (Milestone 2): Switch, Merge, Loop Over Items, Date & Time, Array
# ---------------------------------------------------------------------------

RESERVED_SWITCH_PORTS = {"default", "main"}


class SwitchCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(..., pattern=r"^[a-z][a-z0-9_]{0,39}$",
                     description="Output port name for this case (lowercase letters, digits, underscore).")
    label: str = Field(default="", max_length=100)
    conditions: ConditionGroup


class SwitchConfig(_StrictConfig):
    """Switch: routes to the first matching case (or every matching case), else to 'default'."""

    cases: List[SwitchCase] = Field(..., min_length=1, max_length=20)
    mode: Literal["first", "all"] = "first"

    @model_validator(mode="after")
    def _validate(self) -> "SwitchConfig":
        keys = [c.key for c in self.cases]
        dupes = sorted({k for k in keys if keys.count(k) > 1})
        if dupes:
            raise ValueError(f"Case keys must be unique (duplicate: {', '.join(dupes)})")
        reserved = sorted(set(keys) & RESERVED_SWITCH_PORTS)
        if reserved:
            raise ValueError(f"'{reserved[0]}' is reserved; choose another case key")
        return self


class MergeConfig(_StrictConfig):
    """Merge: waits for its inputs (sequential synchronisation) and combines them."""

    inputs: int = Field(default=2, ge=2, le=5, description="Number of input ports (input_1 ... input_N).")
    mode: Literal["by_input", "append", "merge_objects"] = "by_input"
    require: Literal["all", "any"] = Field(
        default="all", description="all: fail when an input's branch did not run; any: merge what arrived.")


class LoopConfig(_StrictConfig):
    """Loop Over Items: runs the nodes connected to the 'item' output once per array element."""

    items: Any = Field(..., description="Array to iterate, usually a {{...}} reference.")
    max_items: int = Field(default=100, ge=1, le=10_000)
    on_item_error: Literal["stop", "continue"] = "stop"
    timeout_seconds: float = Field(default=300, gt=0, le=3600, description="Limit for the whole loop.")

    @field_validator("items")
    @classmethod
    def _items(cls, v: Any) -> Any:
        return array_or_reference(v, "Items")


class DateTimeConfig(_StrictConfig):
    operation: Literal["now", "format", "parse", "add", "subtract", "diff", "start_of"] = "now"
    value: Any = Field(default=None, description="ISO-8601 date/time or reference (not used by 'now').")
    other: Any = Field(default=None, description="Second date for 'diff' (other - value).")
    amount: Optional[float] = Field(default=None, ge=-1_000_000, le=1_000_000)
    unit: Literal["seconds", "minutes", "hours", "days", "weeks"] = "days"
    start_of: Literal["hour", "day", "week", "month"] = "day"
    timezone: str = Field(default="UTC", max_length=64)
    format: Optional[str] = Field(default=None, max_length=64, description="strftime format for 'format'.")

    @model_validator(mode="after")
    def _validate(self) -> "DateTimeConfig":
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown time zone '{self.timezone}'") from exc
        if self.operation in ("add", "subtract") and self.amount is None:
            raise ValueError(f"'{self.operation}' needs an amount")
        if self.operation in ("format", "parse", "add", "subtract", "diff", "start_of") and self.value in (None, ""):
            raise ValueError(f"'{self.operation}' needs a value")
        if self.operation == "diff" and self.other in (None, ""):
            raise ValueError("'diff' needs a second date in 'other'")
        return self


class ArrayConfig(_StrictConfig):
    items: Any = Field(..., description="Array, usually a {{...}} reference.")
    operation: Literal["sort", "limit", "unique", "pluck", "sum", "avg", "min", "max", "count", "flatten",
                       "chunk", "reverse"] = "count"
    field: Optional[str] = Field(default=None, max_length=200, description="Dot path inside each item.")
    order: Literal["asc", "desc"] = "asc"
    limit: Optional[int] = Field(default=None, ge=0, le=100_000)
    size: Optional[int] = Field(default=None, ge=1, le=10_000)

    @field_validator("items")
    @classmethod
    def _items(cls, v: Any) -> Any:
        return array_or_reference(v, "Items")

    @model_validator(mode="after")
    def _validate(self) -> "ArrayConfig":
        if self.operation == "pluck" and not self.field:
            raise ValueError("'pluck' needs a field")
        if self.operation == "limit" and self.limit is None:
            raise ValueError("'limit' needs a limit")
        if self.operation == "chunk" and not self.size:
            raise ValueError("'chunk' needs a size")
        return self


# ---------------------------------------------------------------------------
# Wait and Code nodes
# ---------------------------------------------------------------------------

WAIT_UNITS = {"seconds": 1, "minutes": 60, "hours": 3600, "days": 86400}


def _number_or_reference(value: Any, name: str) -> Any:
    """A number, or a string holding a {{...}} reference (resolved before the executor runs)."""
    if value is None or isinstance(value, bool):
        return value if value is None else float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if "{{" in text:
            return text
        try:
            return float(text)
        except ValueError:
            raise ValueError(f"{name} must be a number or a {{{{...}}}} reference (got '{text[:40]}')") from None
    raise ValueError(f"{name} must be a number")


class WaitConfig(_StrictConfig):
    """Wait: pauses the run for a duration or until a date/time, then continues with the input unchanged."""

    mode: Literal["duration", "until"] = "duration"
    amount: Any = Field(default=None, description="How long to wait (number or {{...}} reference).")
    unit: Literal["seconds", "minutes", "hours", "days"] = "seconds"
    until: Any = Field(default=None, description="ISO-8601 date/time to wait until, or a {{...}} reference.")
    timezone: str = Field(default="UTC", max_length=64,
                          description="Time zone for an 'until' value without an explicit offset.")

    @field_validator("amount", mode="before")
    @classmethod
    def _amount(cls, v: Any) -> Any:
        return _number_or_reference(v, "Amount")

    @model_validator(mode="after")
    def _validate(self) -> "WaitConfig":
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown time zone '{self.timezone}'") from exc
        if self.mode == "duration":
            if self.amount is None or self.amount == "":
                raise ValueError("Wait for a duration needs an amount")
            if isinstance(self.amount, float) and self.amount < 0:
                raise ValueError("The wait amount cannot be negative")
        elif self.until in (None, ""):
            raise ValueError("Wait until a date/time needs a value in 'until'")
        return self


CODE_LANGUAGES = ("python",)


class CodeConfig(_StrictConfig):
    """Code: user-written Python run in the isolated code-runner service.

    ``code`` is never treated as a {{...}} expression (it is a raw config field). The code reads ``input``,
    ``nodes``, ``trigger``, ``execution`` (and ``item``/``loop`` inside a loop body) and ``return``s the output.
    """

    language: Literal["python"] = "python"
    code: str = Field(..., description="Python source. Use `return` to produce the node output.")
    timeout_seconds: float = Field(default=30, gt=0, le=600, description="Wall-clock limit for one run.")

    @field_validator("code")
    @classmethod
    def _code(cls, v: str) -> str:
        import ast

        from app.core.config import get_settings

        if not v.strip():
            raise ValueError("The code is empty; write the Python to run and `return` the node output")
        limit = get_settings().CODE_MAX_SOURCE_BYTES
        if len(v.encode("utf-8")) > limit:
            raise ValueError(f"The code is larger than the {limit // 1024} KB limit")
        try:
            ast.parse(v, mode="exec")  # parse only: nothing is compiled or run here
        except SyntaxError as exc:
            where = f"line {exc.lineno}" if exc.lineno else "the code"
            raise ValueError(f"Python syntax error on {where}: {exc.msg}") from None
        except (RecursionError, MemoryError, ValueError):
            raise ValueError("The code could not be parsed (too deeply nested or contains invalid characters)") \
                from None
        return v
