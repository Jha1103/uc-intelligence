"""Gemini REST client — stdlib only, credential-safe.

Security properties:
* The API key is read from ``.env`` / environment and sent only in the
  ``x-goog-api-key`` header — never in URLs, never in exception messages,
  never logged.
* All exceptions carry bounded Google error messages only (no headers).
* Timeouts raise ``GeminiTimeout`` so callers can fall back deterministically.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


class GeminiError(RuntimeError):
    """Gemini API returned an error (message never contains the key)."""


class GeminiTimeout(GeminiError):
    """Gemini request timed out — callers should use the fallback path."""


class GeminiQuotaError(GeminiError):
    """Rate limit or quota exhaustion (separate from missing evidence)."""


class GeminiTruncated(GeminiError):
    """Generation did not finish cleanly; partial text must never be displayed."""


def load_env(path: str | Path | None = None) -> dict[str, str]:
    """Parse a .env file into a dict. Values are never printed or logged."""
    env_path = Path(path) if path else ROOT / ".env"
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


class GeminiClient:
    """Minimal generateContent client with timeout and bounded errors."""

    def __init__(self, api_key: str, model: str, *,
                 timeout: float = 20.0, base_url: str = DEFAULT_BASE_URL):
        if not api_key:
            raise GeminiError("empty API key")
        self._api_key = api_key
        self.model = model
        self.timeout = float(timeout)
        self.base_url = base_url.rstrip("/")
        self.last_latency_ms: int | None = None

    @classmethod
    def from_env(cls, path: str | Path | None = None) -> "GeminiClient | None":
        """Build from .env (process env takes precedence). Returns None if unset."""
        file_values = load_env(path)
        api_key = os.environ.get("GEMINI_API_KEY") or file_values.get("GEMINI_API_KEY")
        model = (os.environ.get("GEMINI_MODEL")
                 or file_values.get("GEMINI_MODEL")
                 or "gemini-3.5-flash-lite")
        timeout = float(os.environ.get("GEMINI_TIMEOUT")
                        or file_values.get("GEMINI_TIMEOUT")
                        or 20.0)
        if not api_key:
            return None
        return cls(api_key, model, timeout=timeout)

    def generate(self, prompt: str, *, system: str | None = None,
                 max_output_tokens: int = 1024, temperature: float = 0.2,
                 response_schema: dict | None = None, image: dict | None = None) -> str:
        """Single-turn text generation. Raises GeminiError/GeminiTimeout."""
        from .public_release import enabled
        if enabled():
            from .public_limits import gemini_call, quota_exhausted
            with gemini_call():
                try:
                    return self._generate(prompt, system=system, max_output_tokens=max_output_tokens,
                                          temperature=temperature, response_schema=response_schema, image=image)
                except GeminiQuotaError:
                    quota_exhausted()
                    raise
        return self._generate(prompt, system=system, max_output_tokens=max_output_tokens,
                              temperature=temperature, response_schema=response_schema, image=image)

    def _generate(self, prompt, *, system=None, max_output_tokens=1024, temperature=0.2, response_schema=None, image=None):
        parts=[{"text":prompt}]
        if image:
            parts.append({"inlineData":{"mimeType":image['mime_type'],"data":image['data']}})
        body: dict = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "maxOutputTokens": max_output_tokens,
                "temperature": temperature,
            },
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
            if "Return ONLY JSON" in system:
                body["generationConfig"]["responseMimeType"] = "application/json"
        if response_schema:
            body["generationConfig"]["responseMimeType"] = "application/json"
            body["generationConfig"]["responseJsonSchema"] = response_schema
        url = f"{self.base_url}/models/{self.model}:generateContent"
        request = urllib.request.Request(
            url,
            method="POST",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "x-goog-api-key": self._api_key,   # key stays in the header
                "Content-Type": "application/json",
            },
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            self.last_latency_ms = int((time.monotonic() - started) * 1000)
            # Never echo provider bodies: they may repeat prompts/credentials.
            if e.code == 429:
                raise GeminiQuotaError("quota_exhausted") from None
            raise GeminiError(f"provider_http_{e.code}") from None
        except TimeoutError:
            self.last_latency_ms = int((time.monotonic() - started) * 1000)
            raise GeminiTimeout(f"timeout after {self.timeout}s") from None
        except urllib.error.URLError as e:
            self.last_latency_ms = int((time.monotonic() - started) * 1000)
            reason = getattr(e, "reason", e)
            if isinstance(reason, TimeoutError) or "timed out" in str(reason):
                raise GeminiTimeout(f"timeout after {self.timeout}s") from None
            raise GeminiError(f"connection error: {type(reason).__name__}") from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise GeminiError("malformed_provider_response") from None
        self.last_latency_ms = int((time.monotonic() - started) * 1000)
        try:
            finish = payload["candidates"][0].get("finishReason")
            if finish != "STOP":
                raise GeminiTruncated("generation_incomplete")
            parts = payload["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts).strip()
        except (KeyError, IndexError, TypeError):
            raise GeminiError("malformed generateContent response") from None
        if not text:
            raise GeminiError("empty model response")
        return text

    def generate_json(self, prompt: str, *, system: str, schema: dict,
                      max_output_tokens: int = 1800, image: dict | None = None) -> str:
        """Constrained JSON output plus independent application validation."""
        # Nested bounded array counters multiply decoder states. Enforce all
        # array lengths in Python instead; retain structural/type constraints.
        def serving_schema(value):
            if isinstance(value, dict):
                return {k: serving_schema(v) for k, v in value.items()
                        if k not in ("maxItems", "minItems")}
            if isinstance(value, list):
                return [serving_schema(v) for v in value]
            return value
        return self.generate(prompt, system=system, max_output_tokens=max_output_tokens,
                             response_schema=serving_schema(schema), image=image)

    def describe(self) -> dict:
        """Non-secret descriptor for health endpoints (no key material)."""
        return {"model": self.model, "timeout_s": self.timeout,
                "configured": True}
