"""Encore model clients: Ollama tool calling and OpenAI reasoning."""
from __future__ import annotations

import logging
import math
import os
from pathlib import Path
import time
from typing import Any, Literal

import httpx
from dotenv import load_dotenv
from openai import OpenAI
from tool_result import request_failure

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
Provider = Literal["ollama", "openai"]
LOG = logging.getLogger("encore.ollama")


def _positive_seconds(name: str, default: float) -> float:
    raw = os.getenv(name, str(default))
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a positive finite number") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number")
    return value


def _context_length() -> int:
    value = int(os.getenv("OLLAMA_NUM_CTX", "8192"))
    if value < 1:
        raise ValueError("OLLAMA_NUM_CTX must be a positive integer")
    return value


def ollama_metrics(data: dict[str, Any], elapsed_s: float, num_ctx: int) -> dict[str, Any]:
    """Only numeric provider metrics; never log prompt, keys or generated text."""
    metrics: dict[str, Any] = {"elapsed_s": round(elapsed_s, 3), "num_ctx": num_ctx}
    for key in ("prompt_eval_count", "eval_count"):
        value = data.get(key)
        if type(value) is int and value >= 0:
            metrics[key] = value
    for key in ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration"):
        value = data.get(key)
        if type(value) is int and value >= 0:
            metrics[key + "_ms"] = round(value / 1e6, 3)
    count, duration = data.get("eval_count"), data.get("eval_duration")
    if type(count) is int and count >= 0 and type(duration) is int and duration > 0:
        metrics["generation_tokens_per_s"] = round(count * 1e9 / duration, 2)
    return metrics


class LLM:
    def __init__(self, provider: Provider):
        if provider not in ("ollama", "openai"):
            raise ValueError(f"Unknown LLM provider: {provider}")
        self.provider = provider
        self.last_metrics: dict[str, Any] = {}
        if provider == "ollama":
            self.model = os.getenv("OLLAMA_MODEL", "qwen3:8b")
            self.base_url = os.getenv("OLLAMA_BASE_URL", "http://100.90.170.73:11434").rstrip("/")
            self.read_timeout = _positive_seconds("OLLAMA_READ_TIMEOUT", 120.0)
            # Keep the original 120 s defaults for other phases unless configured.
            self.connect_timeout = _positive_seconds("OLLAMA_CONNECT_TIMEOUT", 120.0)
        else:
            self.model = os.getenv("OPENAI_MODEL", "gpt-6-luna")
            self.client = OpenAI(api_key=os.environ["OPENAI_API_KEY"], timeout=90.0)

    def generate(self, prompt: str, *, system: str | None = None) -> str:
        """One-off text generation for either provider."""
        if self.provider == "openai":
            params: dict[str, Any] = {"model": self.model, "input": prompt}
            if system:
                params["instructions"] = system
            effort = os.getenv("OPENAI_REASONING_EFFORT", "").strip()
            if effort:
                params["reasoning"] = {"effort": effort}
            response = self.client.responses.create(**params)
            text = response.output_text.strip()
        else:
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": prompt})
            response = self.chat(messages)
            text = response["message"].get("content", "").strip()
        if not text:
            raise RuntimeError(f"{self.provider} returned empty text")
        return text

    def chat(self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Multi-turn Ollama chat with optional function calling."""
        if self.provider != "ollama":
            raise NotImplementedError("Tool chat currently uses the local Ollama model")
        num_ctx = _context_length()
        payload: dict[str, Any] = {"model": self.model, "messages": messages,
                                  "stream": False, "think": False,
                                  "options": {"num_ctx": num_ctx}}
        if tools:
            payload["tools"] = tools
        timeout = httpx.Timeout(120.0, read=self.read_timeout, connect=self.connect_timeout)
        started = time.monotonic()
        self.last_metrics = {}
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(f"{self.base_url}/api/chat", json=payload)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            phase = next((name for kind, name in ((httpx.ConnectTimeout, "connect"),
                         (httpx.WriteTimeout, "write"), (httpx.PoolTimeout, "pool"))
                          if isinstance(exc, kind)), "read")
            self.last_metrics = {"status": "error", "error_type": type(exc).__name__,
                                 "elapsed_s": round(time.monotonic() - started, 3), "num_ctx": num_ctx}
            if isinstance(exc, httpx.TimeoutException):
                self.last_metrics.update(timeout_phase=phase, timeout_seconds=timeout.as_dict()[phase])
            LOG.info("Ollama inference: %s", self.last_metrics)
            raise request_failure("Ollama", "generate", exc, timeout_seconds=timeout.as_dict()[phase]) from None
        try:
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("message"), dict):
                raise ValueError("Invalid assistant response")
        except ValueError as exc:
            self.last_metrics = {"status": "invalid_response", "elapsed_s": round(time.monotonic()-started, 3), "num_ctx": num_ctx}
            LOG.info("Ollama inference: %s", self.last_metrics)
            raise request_failure("Ollama", "generate", exc) from None
        self.last_metrics = {"status": "ok", **ollama_metrics(data, time.monotonic() - started, num_ctx)}
        LOG.info("Ollama inference: %s", self.last_metrics)
        return data

    def close(self) -> None:
        if self.provider == "openai":
            self.client.close()
