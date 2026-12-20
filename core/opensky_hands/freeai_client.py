"""
core/opensky_hands/freeai_client.py — Second Brain Client for FreeAI (freeai.com/docs).

Uses FreeAI's OpenAI-compatible Chat Completions API:
  - Base URL: https://www.freeai.com/api/v1
  - Endpoint: POST /chat/completions
  - Auth:     Authorization: Bearer <freeai_api_key>
  - Default:  auto/reasoning:free (or configured `freeai_model`)
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Dict, List, Optional

import requests

FREEAI_BASE_URL = "https://www.freeai.com/api/v1"
DEFAULT_FREEAI_MODEL = "auto/reasoning:free"


def _load_api_keys_file() -> dict:
    try:
        from memory.config_manager import load_api_keys
        return load_api_keys()
    except Exception:
        return {}


def get_freeai_key(config_loader: Optional[Callable[[], dict]] = None) -> str:
    """Resolve FreeAI API key from config/api_keys.json or FREEAI_API_KEY env var."""
    cfg = (config_loader or _load_api_keys_file)()
    key = cfg.get("freeai_api_key") or os.environ.get("FREEAI_API_KEY") or ""
    return str(key).strip()


def get_freeai_model(config_loader: Optional[Callable[[], dict]] = None) -> str:
    """Resolve FreeAI model ID from config/api_keys.json or default."""
    cfg = (config_loader or _load_api_keys_file)()
    model = cfg.get("freeai_model") or os.environ.get("FREEAI_MODEL") or DEFAULT_FREEAI_MODEL
    return str(model).strip() or DEFAULT_FREEAI_MODEL


class FreeAIClient:
    """OpenAI-compatible Chat Completions client for FreeAI Second Brain."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: str = FREEAI_BASE_URL,
        timeout: float = 45.0,
        post_fn: Optional[Callable[..., Any]] = None,
    ):
        self._api_key = (api_key if api_key is not None else get_freeai_key()).strip()
        self._model = (model if model is not None else get_freeai_model()).strip()
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._post = post_fn or requests.post

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    def chat(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
    ) -> str:
        """Send a chat completion request to FreeAI and return assistant message text."""
        if not self._api_key:
            raise RuntimeError("FreeAI API key is not configured (set 'freeai_api_key' in config/api_keys.json).")

        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
        }
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                resp = self._post(url, headers=headers, json=payload, timeout=self._timeout)
                status = getattr(resp, "status_code", 200)
                if status in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                if status >= 400:
                    raise RuntimeError(f"FreeAI API error {status}: {getattr(resp, 'text', '')[:200]}")

                data = resp.json()
                choices = data.get("choices") or []
                if not choices:
                    raise RuntimeError("FreeAI returned no choices.")
                msg = choices[0].get("message") or {}
                content = msg.get("content")
                if not isinstance(content, str) or not content.strip():
                    raise RuntimeError("FreeAI returned empty content.")
                return content.strip()
            except requests.RequestException as exc:
                last_err = exc
                if attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise RuntimeError(f"FreeAI connection error after retries: {exc}") from exc
        raise RuntimeError(f"FreeAI request failed: {last_err}")
