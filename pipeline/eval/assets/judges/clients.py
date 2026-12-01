"""Image, audio, and text/code judge clients for compatible evaluation endpoints."""
from __future__ import annotations

import os
from typing import Any

from .base import JudgeModel, JudgeResponse

DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"


def _optional_bool(name: str) -> bool | None:
    value = os.environ.get(name)
    if value is None:
        return None
    if value.lower() in {"true", "1"}:
        return True
    if value.lower() in {"false", "0"}:
        return False
    raise ValueError(f"{name} must be true or false")


class VLMJudgeModel(JudgeModel):
    """Image-capable judge (e.g. dashscope qwen-vl via compatible mode)."""

    capabilities = frozenset({"image", "text"})

    def __init__(self, *, model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, temperature: float | None = None,
                 max_tokens: int | None = None, timeout_s: float | None = None) -> None:
        self.model = model or os.environ.get("A3GAME_VLM_MODEL") or ""
        self.api_key = (api_key or os.environ.get("A3GAME_VLM_API_KEY")
                        or os.environ.get("DASHSCOPE_API_KEY") or "")
        self.base_url = base_url or os.environ.get("A3GAME_VLM_BASE_URL") \
            or os.environ.get("DASHSCOPE_BASE_URL") or DEFAULT_BASE_URL
        self.temperature = float(temperature if temperature is not None
                                 else os.environ.get("A3GAME_VLM_TEMPERATURE", 0.0))
        self.max_tokens = int(max_tokens if max_tokens is not None
                              else os.environ.get("A3GAME_VLM_MAX_TOKENS", 1024))
        self.timeout_s = float(timeout_s if timeout_s is not None
                               else os.environ.get("A3GAME_VLM_TIMEOUT_S", 120))
        if not self.model or not self.api_key:
            raise RuntimeError(
                "VLM judge is not configured: set A3GAME_VLM_MODEL and "
                "A3GAME_VLM_API_KEY (or DASHSCOPE_API_KEY; A3GAME_VLM_BASE_URL optional)")

    def judge(self, *, prompt: str, images_b64: list[str] | None = None,
              **_: Any) -> JudgeResponse:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for image in images_b64 or []:
            content.append({"type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{image}"}})
        extra_params: dict[str, Any] = {"response_format": {"type": "json_object"}}
        thinking = _optional_bool("A3GAME_VLM_ENABLE_THINKING")
        if thinking is not None:
            extra_params["enable_thinking"] = thinking
        text, provenance = self._chat_completions(
            base_url=self.base_url, api_key=self.api_key, model=self.model,
            messages=[{"role": "user", "content": content}],
            temperature=self.temperature, max_tokens=self.max_tokens,
            timeout_s=self.timeout_s,
            extra_params=extra_params,
        )
        return JudgeResponse(text=text, provenance=provenance)


class AudioJudgeModel(JudgeModel):
    """Audio-capable judge (e.g. dashscope qwen2-audio via compatible mode).

    The judge must actually *hear* the clips it rates — audio quality, voice
    identity and reference-fidelity comparisons are unobservable to a
    text-only model. Configuration: ``A3GAME_AUDIO_JUDGE_MODEL`` plus
    ``A3GAME_AUDIO_JUDGE_API_KEY`` (falling back to ``DASHSCOPE_API_KEY``
    then ``A3GAME_VLM_API_KEY``); ``A3GAME_AUDIO_JUDGE_BASE_URL`` optional.
    """

    capabilities = frozenset({"audio", "text", "image"})

    def __init__(self, *, model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, temperature: float | None = None,
                 max_tokens: int | None = None, timeout_s: float | None = None) -> None:
        self.model = model or os.environ.get("A3GAME_AUDIO_JUDGE_MODEL") or ""
        self.api_key = (api_key
                       or os.environ.get("A3GAME_AUDIO_JUDGE_API_KEY")
                       or os.environ.get("DASHSCOPE_API_KEY")
                       or os.environ.get("A3GAME_VLM_API_KEY") or "")
        self.base_url = base_url or os.environ.get("A3GAME_AUDIO_JUDGE_BASE_URL") \
            or os.environ.get("DASHSCOPE_BASE_URL") or DEFAULT_BASE_URL
        self.temperature = float(temperature if temperature is not None
                                 else os.environ.get("A3GAME_AUDIO_JUDGE_TEMPERATURE", 0.0))
        self.max_tokens = int(max_tokens if max_tokens is not None
                              else os.environ.get("A3GAME_AUDIO_JUDGE_MAX_TOKENS", 2048))
        self.timeout_s = float(timeout_s if timeout_s is not None
                              else os.environ.get("A3GAME_AUDIO_JUDGE_TIMEOUT_S", 180))
        if not self.model or not self.api_key:
            raise RuntimeError(
                "audio judge is not configured: set A3GAME_AUDIO_JUDGE_MODEL and "
                "A3GAME_AUDIO_JUDGE_API_KEY (or DASHSCOPE_API_KEY)")

    def judge(self, *, prompt: str, audio_b64: list[tuple[str, str]] | None = None,
              images_b64: list[str] | None = None, **_: Any) -> JudgeResponse:
        """``audio_b64`` is a list of ``(format, base64_data)`` clips."""
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for image in images_b64 or []:
            content.append({"type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{image}"}})
        for clip_format, data in audio_b64 or []:
            content.append({"type": "input_audio",
                            "input_audio": {"data": (data if data.startswith("data:") else
                                f"data:audio/{clip_format or 'wav'};base64,{data}"),
                                            "format": clip_format or "wav"}})
        extra_params: dict[str, Any] = {}
        if self.model.startswith("qwen3.8-omni-flash"):
            extra_params = {"modalities": ["text"], "reasoning_effort": "none",
                            "response_format": {"type": "json_object"}, "stream": False}
        text, provenance = self._chat_completions(
            base_url=self.base_url, api_key=self.api_key, model=self.model,
            messages=[{"role": "user", "content": content}],
            temperature=self.temperature, max_tokens=self.max_tokens,
            timeout_s=self.timeout_s, extra_params=extra_params,
        )
        return JudgeResponse(text=text, provenance=provenance)

    def transcribe(self, audio_b64: tuple[str, str]) -> str:
        """Speech-to-text through the audio-capable model (ASR path).

        Returns the transcript text; a model that cannot transcribe raises,
        and the caller keeps the affected assertions honestly UNKNOWN.
        """
        response = self.judge(
            prompt=("Transcribe all speech in this audio clip verbatim. "
                    'Answer ONLY with JSON: {"transcript": str, "has_speech": bool}'),
            audio_b64=[audio_b64])
        return response.text


def resolve_vlm_judge() -> VLMJudgeModel | None:
    """Return a configured VLM judge, or None when the env is unset."""
    try:
        return VLMJudgeModel()
    except RuntimeError:
        return None


def resolve_audio_judge() -> AudioJudgeModel | None:
    """Return a configured audio-capable judge, or None when unset."""
    try:
        return AudioJudgeModel()
    except RuntimeError:
        return None


class TextJudgeModel(JudgeModel):
    """Text/code-capable judge (rubric review, code health)."""

    capabilities = frozenset({"text", "code"})

    def __init__(self, *, model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, temperature: float | None = None,
                 max_tokens: int | None = None, timeout_s: float | None = None) -> None:
        self.model = model or os.environ.get("A3GAME_TEXT_JUDGE_MODEL") or ""
        self.api_key = (api_key or os.environ.get("A3GAME_TEXT_JUDGE_API_KEY")
                        or os.environ.get("DASHSCOPE_API_KEY") or "")
        self.base_url = base_url or os.environ.get("A3GAME_TEXT_JUDGE_BASE_URL") \
            or os.environ.get("DASHSCOPE_BASE_URL") or DEFAULT_BASE_URL
        self.temperature = float(temperature if temperature is not None
                                 else os.environ.get("A3GAME_TEXT_JUDGE_TEMPERATURE", 0.0))
        self.max_tokens = int(max_tokens if max_tokens is not None
                              else os.environ.get("A3GAME_TEXT_JUDGE_MAX_TOKENS", 2048))
        self.timeout_s = float(timeout_s if timeout_s is not None
                              else os.environ.get("A3GAME_TEXT_JUDGE_TIMEOUT_S", 120))
        if not self.model or not self.api_key:
            raise RuntimeError(
                "text judge is not configured: set A3GAME_TEXT_JUDGE_MODEL and "
                "A3GAME_TEXT_JUDGE_API_KEY (or DASHSCOPE_API_KEY; base URL optional)")

    def judge(self, *, prompt: str, code_files: list[dict[str, str]] | None = None,
              **_: Any) -> JudgeResponse:
        sections = [prompt]
        for file in code_files or []:
            sections.append(f"--- FILE {file.get('path', '?')} ---\n"
                            f"{file.get('content', '')}")
        extra_params: dict[str, Any] = {"response_format": {"type": "json_object"}}
        thinking = _optional_bool("A3GAME_TEXT_JUDGE_ENABLE_THINKING")
        if thinking is not None:
            extra_params["enable_thinking"] = thinking
        text, provenance = self._chat_completions(
            base_url=self.base_url, api_key=self.api_key, model=self.model,
            messages=[{"role": "user", "content": "\n".join(sections)}],
            temperature=self.temperature, max_tokens=self.max_tokens,
            timeout_s=self.timeout_s,
            extra_params=extra_params,
        )
        return JudgeResponse(text=text, provenance=provenance)


def resolve_text_judge() -> TextJudgeModel | None:
    """Return a configured text/code judge, or None when the env is unset."""
    try:
        return TextJudgeModel()
    except RuntimeError:
        return None
