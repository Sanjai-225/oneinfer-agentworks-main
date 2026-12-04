"""Gemini API integration using REST and official google-genai SDK."""

import json
import logging
import re
import time
from typing import Optional
import urllib.error
import urllib.request

from google import genai
from google.genai import types

from app.core.config import Settings, get_settings
from app.registry.node_registry import NodeRegistry, get_default_registry
from app.services.llm_errors import (
    GeminiHTTPError,
    LLMErrorInfo,
    classify_llm_error,
    most_relevant,
    scrub_secrets,
)

logger = logging.getLogger(__name__)


class LLMConfigurationError(RuntimeError):
    """Raised when the Gemini API key or client configuration is missing/invalid."""


class LLMGenerationError(RuntimeError):
    """Raised when the Gemini API call fails.

    ``info`` (an ``LLMErrorInfo``) carries the user-facing category, message and
    suggestion; ``str(exc)`` is always the scrubbed user-facing message.
    """

    def __init__(self, message: str, info: Optional["LLMErrorInfo"] = None) -> None:
        super().__init__(scrub_secrets(message))
        self.info = info


def build_architect_system_prompt(registry: Optional[NodeRegistry] = None) -> str:
    """The AI Designer's system prompt (see ``app.services.designer_prompts``)."""
    from app.services.designer_prompts import build_designer_system_prompt

    return build_designer_system_prompt(registry)


# Time limits per call. Designing a complete workflow (analysis + graph) takes longer than a short answer; a
# too-short limit made slow-but-good answers fail over to a weaker fallback model.
GENERATOR_TIMEOUT_SECONDS = 90
REVIEWER_TIMEOUT_SECONDS = 75
# Overloaded / rate-limited models usually recover within seconds: retry the model list once after a short pause.
TRANSIENT_CATEGORIES = {"provider_unavailable", "quota_exceeded"}
OVERLOAD_RETRY_ROUNDS = 1
OVERLOAD_RETRY_DELAY_SECONDS = 4
# Some creativity for the first design, precision for repairs and reviews.
DESIGN_TEMPERATURE = 0.4
REPAIR_TEMPERATURE = 0.1


WORKFLOW_ARCHITECT_SYSTEM_PROMPT = build_architect_system_prompt()


def _strip_markdown_fences(text: str) -> str:
    """Remove accidental markdown code fences around JSON responses."""
    cleaned = text.strip()
    fence_match = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


class LLMService:
    """Wrapper for structured workflow JSON generation with dual REST and SDK execution."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        registry: Optional[NodeRegistry] = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client: Optional[genai.Client] = None
        self._registry = registry or get_default_registry()
        self._architect_system_prompt = build_architect_system_prompt(self._registry)

    def _get_client(self) -> genai.Client:
        if not self._settings.has_gemini_api_key:
            raise LLMConfigurationError(
                "GEMINI_API_KEY is not configured. Set GEMINI_API_KEY in backend/.env."
            )
        if self._client is None:
            self._client = genai.Client(
                api_key=self._settings.GEMINI_API_KEY,
                http_options=types.HttpOptions(api_version="v1beta"),
            )
        return self._client

    def _call_rest(
        self,
        model_name: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        timeout: int = 30,
    ) -> str:
        """Execute request via REST HTTP/1.1 endpoint (avoids Windows SSL/HTTP2 negotiation bugs)."""
        key = self._settings.GEMINI_API_KEY
        clean_model = model_name.replace("models/", "")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent?key={key}"
        payload = json.dumps({
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": temperature,
            },
        }).encode("utf-8")

        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            resp_cm = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            # Keep Google's structured error (status/message) for classification; the URL (with key) is dropped.
            raise GeminiHTTPError.from_http_error(exc) from None
        with resp_cm as resp:
            data = json.loads(resp.read().decode("utf-8"))
            candidates = data.get("candidates", [])
            if not candidates:
                raise LLMGenerationError(f"No candidates returned by Gemini ({clean_model}).")
            text = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
            if not text or not text.strip():
                raise LLMGenerationError(f"Empty text in Gemini response ({clean_model}).")
            return _strip_markdown_fences(text)

    def _call_model(
        self,
        model_name: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        timeout: int = 30,
    ) -> str:
        """Try REST first, then SDK for a single model. Returns raw JSON text.

        Raises ``LLMGenerationError`` whose ``info`` classifies the failure.
        """
        # 1. Try robust REST HTTP call first
        try:
            logger.info(f"Calling model: {model_name} (REST, timeout={timeout}s)")
            return self._call_rest(model_name, system_prompt, user_prompt, temperature, timeout)
        except Exception as exc:
            rest_info = classify_llm_error(exc, model_name)
            logger.warning("REST attempt failed for %s: [%s] %s", model_name, rest_info.category,
                           scrub_secrets(str(exc), [self._settings.GEMINI_API_KEY]))
        # The SDK only helps with transport problems (e.g. Windows TLS/HTTP2 quirks). It cannot fix a rejected key,
        # a missing model, an exhausted quota, an overloaded model (503) or a slow one (timeout): retrying the same
        # model through it only adds minutes before the next model is tried.
        if rest_info.category in {"invalid_api_key", "permission_denied", "quota_exceeded", "model_not_found",
                                  "provider_unavailable", "timeout", "bad_request"}:
            raise LLMGenerationError(rest_info.message, rest_info)

        # 2. Try SDK as secondary fallback
        try:
            logger.info(f"Calling model: {model_name} (SDK)")
            client = self._get_client()
            response = client.models.generate_content(
                model=model_name,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    response_mime_type="application/json",
                    temperature=temperature,
                    http_options=types.HttpOptions(timeout=timeout * 1000),  # milliseconds; never wait forever
                ),
            )
            text = getattr(response, "text", None)
            if text and text.strip():
                return _strip_markdown_fences(text)
            raise LLMGenerationError(f"Empty text in SDK response ({model_name}).")
        except Exception as exc:
            sdk_info = classify_llm_error(exc, model_name)
            logger.warning("SDK attempt failed for %s: [%s] %s", model_name, sdk_info.category,
                           scrub_secrets(str(exc), [self._settings.GEMINI_API_KEY]))
            info = most_relevant([rest_info, sdk_info]) or sdk_info
            raise LLMGenerationError(info.message, info) from None

    def generate_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        """Call Gemini across generator candidate models and return raw JSON text."""
        if not self._settings.has_gemini_api_key:
            raise LLMConfigurationError("GEMINI_API_KEY is not configured.")

        candidate_models = [self._settings.GEMINI_MODEL]
        for fb in [self._settings.GEMINI_FALLBACK_MODEL, "gemini-3-flash-preview"]:
            if fb and fb not in candidate_models:
                candidate_models.append(fb)

        return self._call_candidates(candidate_models, system_prompt, user_prompt, temperature, "generator",
                                     timeout=GENERATOR_TIMEOUT_SECONDS)

    def _call_candidates(self, models: list[str], system_prompt: str, user_prompt: str, temperature: float,
                         role: str, timeout: int = 30) -> str:
        """Try each model in order; stop early when another model cannot help (bad key, network down).

        When every model is only *temporarily* unavailable (overloaded 503 or rate limited 429 — common for the
        shared Gemini/Gemma endpoints), wait briefly and try the list once more before giving up.
        """
        infos: list[LLMErrorInfo] = []
        for round_no in range(1 + OVERLOAD_RETRY_ROUNDS):
            round_infos: list[LLMErrorInfo] = []
            for model_name in models:
                try:
                    return self._call_model(model_name, system_prompt, user_prompt, temperature, timeout=timeout)
                except Exception as exc:
                    info = classify_llm_error(exc, model_name)
                    round_infos.append(info)
                    logger.warning("%s model %s failed: [%s] %s", role, model_name, info.category, info.message)
                    if not info.retry_other_models:
                        break
            infos.extend(round_infos)
            transient = round_infos and all(i.category in TRANSIENT_CATEGORIES for i in round_infos)
            if not transient or round_no == OVERLOAD_RETRY_ROUNDS:
                break
            logger.info("All %s models are temporarily unavailable; retrying in %ss.", role, OVERLOAD_RETRY_DELAY_SECONDS)
            self._sleep(OVERLOAD_RETRY_DELAY_SECONDS)
        info = most_relevant(infos) or classify_llm_error(RuntimeError("no models configured"))
        tried = ", ".join(dict.fromkeys(i.model for i in infos if i.model)) or ", ".join(models)
        raise LLMGenerationError(f"{info.message} (tried {role} model(s): {tried})", info)

    @staticmethod
    def _sleep(seconds: float) -> None:
        time.sleep(seconds)

    def generate_review_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.1) -> str:
        """Call the reviewer model with resilient fallback."""
        if not self._settings.has_gemini_api_key:
            raise LLMConfigurationError("GEMINI_API_KEY is not configured.")

        reviewer_candidates = [self._settings.GEMINI_REVIEWER_MODEL]
        if "gemini-3-flash-preview" not in reviewer_candidates:
            reviewer_candidates.append("gemini-3-flash-preview")

        return self._call_candidates(reviewer_candidates, system_prompt, user_prompt, temperature, "reviewer",
                                     timeout=REVIEWER_TIMEOUT_SECONDS)

    def generate_workflow_json(self, prompt: str, environment: str = "", history: Optional[list[str]] = None,
                               current_workflow: Optional[dict] = None) -> str:
        """Design (or update) a workflow for ``prompt``; returns the raw JSON text (design block + workflow).

        ``environment`` describes what the requesting user can run (AI keys, credential ids); ``history`` holds
        the earlier requests of the conversation and ``current_workflow`` the workflow on the canvas.
        """
        from app.services.designer_prompts import build_design_request

        return self.generate_json(
            system_prompt=self._architect_system_prompt,
            user_prompt=build_design_request(prompt, environment, history, current_workflow),
            temperature=DESIGN_TEMPERATURE,
        )

    def fix_workflow_json(
        self,
        original_prompt: str,
        previous_output: str,
        validation_errors: list[str],
        environment: str = "",
        history: Optional[list[str]] = None,
    ) -> str:
        """Ask Gemini to correct its previous answer, given the validator's and the reviewer's findings."""
        from app.services.designer_prompts import build_repair_request

        return self.generate_json(
            system_prompt=self._architect_system_prompt,
            user_prompt=build_repair_request(original_prompt, previous_output, validation_errors, environment,
                                             history),
            temperature=REPAIR_TEMPERATURE,
        )
