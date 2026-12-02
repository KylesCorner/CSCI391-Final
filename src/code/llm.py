
"""Encore model clients: Ollama tool calling and OpenAI reasoning."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import httpx
from dotenv import load_dotenv
from openai import OpenAI
from tool_result import request_failure

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

Provider = Literal["ollama", "openai"]


class LLM:
    def __init__(self, provider: Provider):
        if provider not in ("ollama", "openai"):
            raise ValueError(f"Unknown LLM provider: {provider}")

        self.provider = provider

        if provider == "ollama":
            self.model = os.getenv("OLLAMA_MODEL", "qwen3:8b")
            self.base_url = os.getenv(
                "OLLAMA_BASE_URL",
                "http://100.90.170.73:11434",
            ).rstrip("/")
        else:
            self.model = os.getenv("OPENAI_MODEL", "gpt-6-luna")
            self.client = OpenAI(
                api_key=os.environ["OPENAI_API_KEY"],
                timeout=90.0,
            )

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
    ) -> str:
        """One-off text generation for either provider."""

        if self.provider == "openai":
            params: dict[str, Any] = {
                "model": self.model,
                "input": prompt,
            }

            if system:
                params["instructions"] = system

            effort = os.getenv(
                "OPENAI_REASONING_EFFORT", ""
            ).strip()

            if effort:
                params["reasoning"] = {"effort": effort}

            response = self.client.responses.create(**params)
            text = response.output_text.strip()

        else:
            messages = []

            if system:
                messages.append({
                    "role": "system",
                    "content": system,
                })

            messages.append({
                "role": "user",
                "content": prompt,
            })

            response = self.chat(messages)
            text = response["message"].get("content", "").strip()

        if not text:
            raise RuntimeError(
                f"{self.provider} returned empty text"
            )

        return text

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Multi-turn Ollama chat with optional function calling."""

        if self.provider != "ollama":
            raise NotImplementedError(
                "Tool chat currently uses the local Ollama model"
            )

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {
                "num_ctx": int(
                    os.getenv("OLLAMA_NUM_CTX", "8192")
                ),
            },
        }

        if tools:
            payload["tools"] = tools

        try:
            with httpx.Client(timeout=120.0) as client:
                response = client.post(
                    f"{self.base_url}/api/chat",
                    json=payload,
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise request_failure("Ollama", "generate", exc, timeout_seconds=120.0) from None
        try:
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("message"), dict):
                raise ValueError("Invalid assistant response")
        except ValueError as exc:
            raise request_failure("Ollama", "generate", exc) from None

        return data

    def close(self) -> None:
        if self.provider == "openai":
            self.client.close()
