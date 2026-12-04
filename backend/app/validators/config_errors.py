"""User-facing messages for node configuration errors.

Pydantic reports problems in developer terms ("Field required", "Extra inputs are not permitted",
"Input should be 'GET', 'POST' or 'PUT'", locations like ``('fields', 0, 'name')``). Every node definition
knows the label the editor shows for each config field (its ``ui_fields``), so each error is rewritten here as:

- ``field``   an expression-style path the editor can match to its inputs (``fields[0].name``, ``auth.type``)
- ``label``   what the user sees in the editor (``Fields › item 1 › name``)
- ``message`` what is wrong, with the offending value (``Method must be one of 'GET', ... (got 'FETCH').``)
- ``code``    a stable machine-readable code (``config.required``, ``config.unknown_field``, ...)
- ``suggestion`` how to fix it, when there is something concrete to say (``Did you mean 'timeout_seconds'?``)

The same renderer is used before a run (static validation in the planner) and during a run (the config is
validated again after ``{{...}}`` references are filled in), so a problem reads the same in both places.
"""

from __future__ import annotations

import difflib
import re
import types
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError

from app.schemas.registry import NodeDefinition

# Internal tags Pydantic may put into an error location (union members, validator wrappers).
_SCHEMA_TAG = re.compile(r"^(function-(before|after|wrap|plain)|json-or-python|tagged-union|union|nullable|"
                         r"lax-or-strict|definition-ref|chain|default)\b|\[")


@dataclass
class ConfigProblem:
    field: str
    label: str
    message: str
    code: str
    suggestion: Optional[str] = None


def clean_loc(loc: Sequence[Any]) -> Tuple[Any, ...]:
    """Drop Pydantic's internal schema tags from an error location."""
    return tuple(p for p in loc if isinstance(p, int) or not _SCHEMA_TAG.search(str(p)))


def field_path(loc: Sequence[Any]) -> str:
    """``('fields', 0, 'name')`` -> ``fields[0].name`` (the path style used by expressions and the editor)."""
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += ("." if out else "") + str(part)
    return out


def _humanize(key: str) -> str:
    text = key.replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else key


def field_label(definition: Optional[NodeDefinition], loc: Sequence[Any]) -> str:
    """The editor label of the field at ``loc``; nested parts are appended (``Fields › item 2 › name``)."""
    loc = clean_loc(loc)
    if not loc:
        return definition.label if definition else "Configuration"
    labels: Dict[str, str] = {f.key: f.label for f in (definition.ui_fields if definition else [])}
    keys = [p for p in loc if isinstance(p, str)]
    # Longest dotted prefix of the string parts that the editor shows as one field ("auth.credential_id").
    for k in range(len(keys), 0, -1):
        dotted = ".".join(keys[:k])
        if dotted in labels:
            consumed, base, rest = 0, labels[dotted], []
            for part in loc:
                if consumed < k and isinstance(part, str):
                    consumed += 1
                    continue
                if consumed < k:
                    continue  # an index between the joined keys (not expected for ui_fields)
                rest.append(f"item {part + 1}" if isinstance(part, int) else part.replace("_", " "))
            return " › ".join([base, *rest])
    parts = [f"item {p + 1}" if isinstance(p, int) else p.replace("_", " ") for p in loc]
    return " › ".join([_humanize(str(loc[0])) if isinstance(loc[0], str) else parts[0], *parts[1:]])


def _unwrap_model(annotation: Any) -> Optional[type[BaseModel]]:
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        for arg in get_args(annotation):
            found = _unwrap_model(arg)
            if found is not None:
                return found
        return None
    if origin in (list, List, tuple, set):
        args = get_args(annotation)
        return _unwrap_model(args[0]) if args else None
    if origin in (dict, Dict):
        args = get_args(annotation)
        return _unwrap_model(args[1]) if len(args) == 2 else None
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None


def model_at(model: Optional[type[BaseModel]], loc: Sequence[Any]) -> Optional[type[BaseModel]]:
    """The (nested) config model that owns the fields at ``loc`` (list indexes are skipped)."""
    current = model
    for part in clean_loc(loc):
        if isinstance(part, int):
            continue
        if current is None:
            return None
        info = current.model_fields.get(str(part))
        if info is None:
            return None
        current = _unwrap_model(info.annotation)
    return current


def _number(value: Any) -> Any:
    """120.0 -> 120 (limits read like the user typed them)."""
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _preview(value: Any) -> str:
    if value is None:
        return "nothing"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return "empty text" if not value.strip() else repr(value if len(value) <= 40 else value[:37] + "...")
    if isinstance(value, dict):
        return "an object"
    if isinstance(value, list):
        return f"a list of {len(value)}"
    return type(value).__name__


_COMPARE = {"greater_than": ("greater than", "gt"), "greater_than_equal": ("at least", "ge"),
            "less_than": ("less than", "lt"), "less_than_equal": ("at most", "le")}
_NUMBER_TYPES = {"int_parsing", "int_type", "float_parsing", "float_type", "decimal_parsing", "decimal_type",
                 "int_parsing_size", "finite_number"}


def describe_error(definition: Optional[NodeDefinition], err: Dict[str, Any]) -> ConfigProblem:
    """One Pydantic error (from ``ValidationError.errors()``) as a :class:`ConfigProblem`."""
    loc = clean_loc(err.get("loc") or ())
    path = field_path(loc)
    label = field_label(definition, loc)
    kind = str(err.get("type") or "")
    ctx = err.get("ctx") or {}
    value = err.get("input")
    model = definition.config_model if definition else None

    def problem(message: str, code: str, suggestion: Optional[str] = None) -> ConfigProblem:
        return ConfigProblem(field=path, label=label, message=message, code=code, suggestion=suggestion)

    if kind == "missing":
        return problem(f"{label} is required.", "config.required")
    if kind == "extra_forbidden":
        key = str(loc[-1]) if loc else "?"
        owner = model_at(model, loc[:-1])
        allowed = sorted(owner.model_fields) if owner is not None else []
        where = field_label(definition, loc[:-1]) if len(loc) > 1 else (definition.label if definition else "this node")
        close = difflib.get_close_matches(key, allowed, n=1, cutoff=0.6)
        hint = (f"Did you mean '{close[0]}'?" if close
                else f"Remove it. Allowed settings: {', '.join(allowed)}." if allowed else "Remove it.")
        return problem(f"'{key}' is not a setting of {where}.", "config.unknown_field", hint)
    if kind in ("literal_error", "enum"):
        expected = ctx.get("expected", "one of the listed options")
        return problem(f"{label} must be one of {expected} (got {_preview(value)}).", "config.invalid_option",
                       "Pick one of the listed options.")
    if kind == "string_too_short":
        minimum = int(ctx.get("min_length", 1))
        if minimum <= 1:
            return problem(f"{label} cannot be empty.", "config.required")
        return problem(f"{label} must be at least {minimum} characters long.", "config.too_short")
    if kind == "string_too_long":
        return problem(f"{label} is too long: at most {ctx.get('max_length')} characters "
                       f"(got {len(value) if isinstance(value, str) else '?'}).", "config.too_long")
    if kind == "too_short":
        minimum = ctx.get("min_length", 1)
        return problem(f"{label} needs at least {minimum} item{'s' if minimum != 1 else ''}.", "config.too_few")
    if kind == "too_long":
        return problem(f"{label} allows at most {ctx.get('max_length')} items (got {ctx.get('actual_length', '?')}).",
                       "config.too_many")
    if kind in _COMPARE:
        words, key = _COMPARE[kind]
        limit = _number(ctx.get(key))
        return problem(f"{label} must be {words} {limit} (got {_preview(value)}).", "config.out_of_range")
    if kind == "int_from_float":
        return problem(f"{label} must be a whole number (got {_preview(value)}).", "config.wrong_type")
    if kind in _NUMBER_TYPES:
        return problem(f"{label} must be a number (got {_preview(value)}).", "config.wrong_type",
                       "Enter a number" + (" or a {{reference}} to a number." if isinstance(value, str) else "."))
    if kind in ("bool_parsing", "bool_type"):
        return problem(f"{label} must be true or false (got {_preview(value)}).", "config.wrong_type")
    if kind == "string_type":
        return problem(f"{label} must be text (got {_preview(value)}).", "config.wrong_type")
    if kind in ("dict_type", "model_type", "model_attributes_type", "mapping_type"):
        return problem(f"{label} must be an object (got {_preview(value)}).", "config.wrong_type")
    if kind in ("list_type", "tuple_type", "set_type"):
        return problem(f"{label} must be a list (got {_preview(value)}).", "config.wrong_type")
    if kind == "string_pattern_mismatch":
        owner = model_at(model, loc[:-1])
        info = owner.model_fields.get(str(loc[-1])) if owner is not None and loc else None
        rule = f" Expected: {info.description}" if info is not None and info.description else ""
        return problem(f"{label} {_preview(value)} has an invalid format.{rule}".rstrip(), "config.invalid_format")
    if kind in ("value_error", "assertion_error"):
        detail = str(err.get("msg") or "").removeprefix("Value error, ").removeprefix("Assertion failed, ").strip()
        detail = detail[:1].upper() + detail[1:] if detail else f"{label} is invalid"
        return problem(detail if detail.endswith((".", "?", "!")) else f"{detail}.", "config.invalid_value")
    if kind in ("json_invalid", "json_type"):
        return problem(f"{label} must be valid JSON.", "config.wrong_type")
    msg = str(err.get("msg") or "is invalid")
    return problem(f"{label}: {msg[:1].lower() + msg[1:]}.", "config.invalid_value")


def describe_config_errors(definition: Optional[NodeDefinition], exc: ValidationError) -> List[ConfigProblem]:
    """Every error of a config ``ValidationError`` as a :class:`ConfigProblem` (duplicates removed)."""
    seen: set[Tuple[str, str]] = set()
    problems: List[ConfigProblem] = []
    for err in exc.errors():
        problem = describe_error(definition, err)
        key = (problem.field, problem.message)
        if key not in seen:
            seen.add(key)
            problems.append(problem)
    return problems
