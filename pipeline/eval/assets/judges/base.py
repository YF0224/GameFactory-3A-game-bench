"""Shared judge-response contract and capability declaration for evaluation.

One thin wrapper per judge model: no task semantics, generation dependencies,
or output-path ownership. Every call returns the raw
text plus full provenance (model, version, params, latency) so the pipeline
can record request/response hashes without leaking keys.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class JudgeResponse:
    """Raw judgment text + provenance. Parsing/validation lives in metrics."""
    text: str
    provenance: dict[str, Any] = field(default_factory=dict)

    def __getitem__(self, key: str) -> Any:  # Mapping-style access for metrics
        if key == "text":
            return self.text
        if key == "provenance":
            return self.provenance
        raise KeyError(key)


class JudgeModel:
    """Base: subclasses declare ``capabilities`` and implement ``judge``."""

    #: frozenset subset of {"image", "video", "audio", "text", "code"}
    capabilities: frozenset[str] = frozenset()

    def judge(self, *, prompt: str, **inputs: Any) -> JudgeResponse:
        raise NotImplementedError

    # ── shared HTTP core (stdlib only; no vendor SDK) ───────────────────────
    def _chat_completions(self, *, base_url: str, api_key: str, model: str,
                          messages: list[dict[str, Any]],
                          temperature: float, max_tokens: int,
                          timeout_s: float, extra_params: dict[str, Any] | None = None,
                          ) -> tuple[str, dict[str, Any]]:
        import json
        import urllib.error
        import urllib.request

        url = f"{(base_url or '').rstrip('/')}/chat/completions"
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if extra_params:
            payload.update(extra_params)
        request = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {api_key}"},
            method="POST")
        started = time.time()
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace").replace(api_key, "[REDACTED]")[:400]
            if (exc.code in {400, 422} and extra_params
                    and "response_format" in extra_params
                    and any(term in detail.lower()
                            for term in ("response_format", "json_object"))):
                # some compatible endpoints reject response_format — retry
                # once without it; the metrics still validate the reply
                payload.pop("response_format", None)
                retry = urllib.request.Request(
                    url, data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json",
                             "Authorization": f"Bearer {api_key}"},
                    method="POST")
                try:
                    with urllib.request.urlopen(retry, timeout=timeout_s) as response:
                        data = json.loads(response.read().decode("utf-8"))
                except urllib.error.HTTPError as exc2:
                    detail2 = exc2.read().decode("utf-8", errors="replace").replace(api_key, "[REDACTED]")[:400]
                    raise RuntimeError(
                        f"judge API HTTP {exc2.code}: {detail2}") from exc2
                except urllib.error.URLError as exc2:
                    raise RuntimeError(f"judge API unreachable: {exc2}") from exc2
            else:
                raise RuntimeError(f"judge API HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"judge API unreachable: {exc}") from exc
        latency_s = time.time() - started
        choice = (data.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length":
            raise RuntimeError("judge response truncated: increase max_tokens")
        content = (choice.get("message") or {}).get("content") or ""
        usage = data.get("usage") or {}
        prompt_head = _first_text(messages)
        provenance = {
            "model": model,
            "response_model": data.get("model"),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "enable_thinking": payload.get("enable_thinking"),
            "response_format": payload.get("response_format"),
            "reasoning_effort": payload.get("reasoning_effort"),
            "modalities": payload.get("modalities"),
            "finish_reason": choice.get("finish_reason"),
            "latency_s": round(latency_s, 2),
            "usage": usage,
            "endpoint": (base_url or "").rstrip("/"),
            "request_sha256_short": _short_hash(json.dumps(
                {"model": model, "temperature": temperature,
                 "max_tokens": max_tokens, "prompt_head": prompt_head},
                ensure_ascii=False)),
        }
        return str(content), provenance


def _first_text(messages: list[dict[str, Any]]) -> str:
    for message in messages:
        content = message.get("content")
        if isinstance(content, str) and content:
            return content[:200]
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    return str(part.get("text", ""))[:200]
    return ""


def _short_hash(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


__all__ = ["JudgeModel", "JudgeResponse"]
