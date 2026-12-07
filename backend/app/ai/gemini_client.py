"""Backend Gemini API client with env-based config, retries, fallback models, usage logging & monitoring."""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Type

from dotenv import load_dotenv
from pydantic import BaseModel

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
# Load workspace .env cleanly if present without overriding explicit process environment variables
load_dotenv(os.path.join(ROOT, ".env"), override=False)

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


class GeminiClient:
    """Thread-safe wrapper around the official `google-genai` SDK."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        fallback_models: Optional[List[str]] = None,
        reports_dir: Optional[str] = None,
        timeout_ms: int = 8000,
    ):
        self.api_key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
        self.primary_model = (model or os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")).strip()
        env_fb = os.environ.get("GEMINI_FALLBACK_MODELS", "gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite")
        self.fallback_models = fallback_models if fallback_models is not None else [m.strip() for m in env_fb.split(",") if m.strip()]
        self.timeout_ms = timeout_ms
        self.reports_dir = reports_dir or os.path.join(ROOT, "data", "reports")
        os.makedirs(self.reports_dir, exist_ok=True)

        self._lock = threading.Lock()
        self._client = None
        self._model_cooldowns: Dict[str, float] = {}
        self.metrics: Dict[str, Any] = {
            "requests_total": 0,
            "requests_succeeded": 0,
            "requests_failed": 0,
            "fallback_invocations": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "last_model_used": None,
            "last_error": None,
            "last_latency_ms": None,
        }

    def is_enabled(self) -> bool:
        if os.environ.get("PUNEBUS_DISABLE_GEMINI", "0") == "1":
            return False
        return bool(self.api_key and self.api_key != "your_gemini_api_key_here")

    def _get_client(self):
        if self._client is not None:
            return self._client
        from google import genai
        from google.genai import types

        self._client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(
                timeout=self.timeout_ms,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        return self._client

    def _model_candidates(self) -> List[str]:
        now = time.time()
        all_mdls: List[str] = []
        for m in [self.primary_model, *self.fallback_models]:
            if m and m not in all_mdls:
                all_mdls.append(m)
        with self._lock:
            ready = [m for m in all_mdls if self._model_cooldowns.get(m, 0.0) <= now]
        return ready or all_mdls

    def _record_model_failure(self, mdl: str, exc: Exception) -> None:
        s = str(exc)
        s_low = s.lower()
        now = time.time()
        ttl = 0.0
        if "404" in s or "NOT_FOUND" in s:
            ttl = 3600.0
        elif "429" in s or "RESOURCE_EXHAUSTED" in s or "quota" in s_low:
            ttl = 180.0
        elif (
            "503" in s
            or "502" in s
            or "504" in s
            or "500" in s
            or "unavailable" in s_low
            or "timeout" in s_low
            or "timed out" in s_low
            or "deadline" in s_low
        ):
            ttl = 120.0
        if ttl > 0.0:
            with self._lock:
                self._model_cooldowns[mdl] = now + ttl

    def _log_usage(self, rec: Dict[str, Any]) -> None:
        day = dt.datetime.now(IST).strftime("%Y-%m-%d")
        path = os.path.join(self.reports_dir, f"ai-usage-{day}.jsonl")
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        except Exception:
            pass

    def generate_structured(
        self,
        prompt: str,
        system_instruction: str,
        schema: Type[BaseModel],
        task_name: str = "structured_task",
        temperature: float = 0.1,
    ) -> Tuple[Optional[BaseModel], Dict[str, Any]]:
        """Invoke Gemini with strict JSON response schema and clean transient failover."""
        t0 = time.time()
        with self._lock:
            self.metrics["requests_total"] += 1

        if not self.is_enabled():
            meta = {"ok": False, "reason": "gemini_disabled_or_no_key", "model": None, "latency_ms": 0}
            return None, meta

        from google.genai import types

        client = self._get_client()
        candidates = self._model_candidates()
        errors: List[str] = []

        for idx, mdl in enumerate(candidates):
            try:
                resp = client.models.generate_content(
                    model=mdl,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        response_mime_type="application/json",
                        response_schema=schema,
                        temperature=temperature,
                    ),
                )
                latency_ms = int(round((time.time() - t0) * 1000))
                um = getattr(resp, "usage_metadata", None)
                p_tok = int(getattr(um, "prompt_token_count", 0) or 0)
                c_tok = int(getattr(um, "candidates_token_count", 0) or 0)
                t_tok = int(getattr(um, "total_token_count", p_tok + c_tok) or 0)

                parsed = resp.parsed
                if parsed is None and getattr(resp, "text", None):
                    parsed = schema.model_validate_json(resp.text)
                if parsed is None:
                    raise ValueError("Empty structured response from Gemini")

                with self._lock:
                    self.metrics["requests_succeeded"] += 1
                    self.metrics["prompt_tokens"] += p_tok
                    self.metrics["completion_tokens"] += c_tok
                    self.metrics["total_tokens"] += t_tok
                    if idx > 0:
                        self.metrics["fallback_invocations"] += 1
                    self.metrics["last_model_used"] = mdl
                    self.metrics["last_latency_ms"] = latency_ms
                    self.metrics["last_error"] = None

                self._log_usage({
                    "ts": dt.datetime.now(IST).isoformat(),
                    "task": task_name,
                    "model": mdl,
                    "primary_model": self.primary_model,
                    "fallback_used": idx > 0,
                    "latency_ms": latency_ms,
                    "prompt_tokens": p_tok,
                    "completion_tokens": c_tok,
                    "total_tokens": t_tok,
                    "ok": True,
                })
                return parsed, {
                    "ok": True,
                    "model": mdl,
                    "fallback_used": idx > 0,
                    "latency_ms": latency_ms,
                    "tokens": t_tok,
                }
            except Exception as exc:
                self._record_model_failure(mdl, exc)
                msg = f"{mdl}: {type(exc).__name__}: {str(exc)[:180]}"
                errors.append(msg)
                # Only fail over on transient overload/deadline/not-found errors
                continue

        latency_ms = int(round((time.time() - t0) * 1000))
        err_summary = " | ".join(errors)
        with self._lock:
            self.metrics["requests_failed"] += 1
            self.metrics["last_latency_ms"] = latency_ms
            self.metrics["last_error"] = err_summary
        self._log_usage({
            "ts": dt.datetime.now(IST).isoformat(),
            "task": task_name,
            "model": self.primary_model,
            "latency_ms": latency_ms,
            "ok": False,
            "error": err_summary[:300],
        })
        return None, {"ok": False, "reason": "gemini_upstream_unavailable", "error": err_summary, "latency_ms": latency_ms}

    def generate_with_tools(
        self,
        prompt: str,
        system_instruction: str,
        declarations: List[Any],
        tool_executor: Any,
        max_rounds: int = 3,
    ) -> Tuple[Optional[str], List[Dict[str, Any]], Dict[str, Any]]:
        """Execute validated multi-turn manual function calling loop using Google Gen AI SDK."""
        t0 = time.time()
        with self._lock:
            self.metrics["requests_total"] += 1

        if not self.is_enabled():
            return None, [], {"ok": False, "reason": "gemini_disabled_or_no_key"}

        from google.genai import types

        client = self._get_client()
        candidates = self._model_candidates()
        tool_trace: List[Dict[str, Any]] = []
        errors: List[str] = []

        for idx, mdl in enumerate(candidates):
            try:
                contents: List[Any] = [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])]
                tot_tok = 0
                for _ in range(max_rounds):
                    resp = client.models.generate_content(
                        model=mdl,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            system_instruction=system_instruction,
                            tools=[types.Tool(function_declarations=declarations)],
                            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                            temperature=0.1,
                        ),
                    )
                    um = getattr(resp, "usage_metadata", None)
                    tot_tok += int(getattr(um, "total_token_count", 0) or 0)
                    cand_content = resp.candidates[0].content if resp.candidates else None
                    fcalls = [p.function_call for p in (cand_content.parts if cand_content else []) if getattr(p, "function_call", None)]
                    if not fcalls:
                        latency_ms = int(round((time.time() - t0) * 1000))
                        with self._lock:
                            self.metrics["requests_succeeded"] += 1
                            self.metrics["total_tokens"] += tot_tok
                            self.metrics["last_model_used"] = mdl
                            self.metrics["last_latency_ms"] = latency_ms
                        return (resp.text or "").strip(), tool_trace, {"ok": True, "model": mdl, "tokens": tot_tok, "latency_ms": latency_ms}

                    contents.append(cand_content)
                    resp_parts = []
                    for fc in fcalls:
                        fn_name = str(fc.name or "")
                        fn_args = dict(fc.args or {})
                        out_obj = tool_executor(fn_name, fn_args)
                        tool_trace.append({"tool": fn_name, "args": fn_args, "ok": not bool(out_obj.get("error"))})
                        resp_parts.append(types.Part.from_function_response(name=fn_name, response={"result": out_obj}))
                    contents.append(types.Content(role="tool", parts=resp_parts))
                break
            except Exception as exc:
                self._record_model_failure(mdl, exc)
                errors.append(f"{mdl}: {type(exc).__name__}: {str(exc)[:140]}")
                continue

        with self._lock:
            self.metrics["requests_failed"] += 1
            self.metrics["last_error"] = " | ".join(errors)
        return None, tool_trace, {"ok": False, "error": " | ".join(errors)}

    def health_summary(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.is_enabled(),
                "configured_model": self.primary_model,
                "fallback_models": self.fallback_models,
                "api_key_present": bool(self.api_key and self.api_key != "your_gemini_api_key_here"),
                **self.metrics,
            }
