"""
Unified OpenAI-compatible LLM client for the Report Engine, with retry support.
"""

import inspect
import os
import sys
from dataclasses import dataclass
from typing import Any, Dict, Generator, Mapping, Optional
from loguru import logger

from openai import OpenAI
from ReportEngine.errors import ReportEngineError, llm_error

current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(os.path.dirname(current_dir))
utils_dir = os.path.join(project_root, "utils")
if utils_dir not in sys.path:
    sys.path.append(utils_dir)

try:
    from retry_helper import with_retry, LLM_RETRY_CONFIG
except ImportError:
    def with_retry(config=None):
        def decorator(func):
            return func
        return decorator

    LLM_RETRY_CONFIG = None


@dataclass(frozen=True)
class LLMGenerationResult:
    """A completed streaming LLM response with terminal metadata."""

    text: str
    finish_reason: Optional[str]
    input_tokens: Optional[int]
    output_tokens: Optional[int]
    request_id: Optional[str]


class LLMClient:
    """Minimal wrapper around the OpenAI-compatible chat completion API."""

    def __init__(self, api_key: str, model_name: str, base_url: Optional[str] = None):
        if not api_key:
            raise ValueError("Report Engine LLM API key is required.")
        if not model_name:
            raise ValueError("Report Engine model name is required.")

        self.api_key = api_key
        self.base_url = base_url
        self.model_name = model_name
        self.provider = model_name
        timeout_fallback = os.getenv("LLM_REQUEST_TIMEOUT") or os.getenv("REPORT_ENGINE_REQUEST_TIMEOUT") or "3000"
        try:
            self.timeout = float(timeout_fallback)
        except ValueError:
            self.timeout = 3000.0

        client_kwargs: Dict[str, Any] = {
            "api_key": api_key,
            "max_retries": 0,
        }
        if base_url:
            client_kwargs["base_url"] = base_url
        self.client = OpenAI(**client_kwargs)

    @with_retry(LLM_RETRY_CONFIG)
    def invoke(self, system_prompt: str, user_prompt: str, **kwargs) -> str:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        allowed_keys = {"temperature", "top_p", "presence_penalty", "frequency_penalty", "stream"}
        extra_params = {key: value for key, value in kwargs.items() if key in allowed_keys and value is not None}

        timeout = kwargs.pop("timeout", self.timeout)

        response = self.client.chat.completions.create(
            model=self.model_name,
            messages=messages,
            timeout=timeout,
            extra_body={"thinking": {"type": "disabled"}},
            **extra_params,
        )

        if response.choices and response.choices[0].message:
            return self.validate_response(response.choices[0].message.content)
        return ""

    def _create_stream(self, system_prompt: str, user_prompt: str, **kwargs):
        """Create an OpenAI-compatible stream with supported options only."""
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        allowed_keys = {
            "temperature",
            "top_p",
            "presence_penalty",
            "frequency_penalty",
            "max_tokens",
            "stream_options",
        }
        extra_params = {
            key: value for key, value in kwargs.items()
            if key in allowed_keys and value is not None
        }
        stream_options = {"include_usage": True}
        stream_options.update(extra_params.pop("stream_options", {}) or {})
        extra_params["stream"] = True
        timeout = kwargs.get("timeout", self.timeout)
        create = self.client.chat.completions.create
        extra_body = {"thinking": {"type": "disabled"}}
        if self._create_accepts_stream_options(create):
            extra_params["stream_options"] = stream_options
        else:
            extra_body["stream_options"] = stream_options

        return create(
            model=self.model_name,
            messages=messages,
            timeout=timeout,
            extra_body=extra_body,
            **extra_params,
        )

    @staticmethod
    def _create_accepts_stream_options(create: Any) -> bool:
        """Return whether the OpenAI-compatible create callable accepts this kwarg."""
        try:
            parameters = inspect.signature(create).parameters.values()
        except (TypeError, ValueError):
            return False
        return any(
            parameter.name == "stream_options"
            or parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters
        )

    def stream_invoke(self, system_prompt: str, user_prompt: str, **kwargs) -> Generator[str, None, None]:
        """
        流式调用LLM，逐步返回响应内容
        
        Args:
            system_prompt: 系统提示词
            user_prompt: 用户提示词
            **kwargs: 额外参数（temperature, top_p等）
            
        Yields:
            响应文本块（str）
        """
        try:
            stream = self._create_stream(system_prompt, user_prompt, **kwargs)
            
            for chunk in stream:
                if chunk.choices and len(chunk.choices) > 0:
                    delta = chunk.choices[0].delta
                    if delta and delta.content:
                        yield delta.content
        except Exception as e:
            logger.error(f"流式请求失败: {str(e)}")
            raise e

    def stream_invoke_to_result(
        self, system_prompt: str, user_prompt: str, **kwargs
    ) -> LLMGenerationResult:
        """Collect a complete stream and retain its terminal completion metadata."""
        text_parts = []
        finish_reason = None
        input_tokens = None
        output_tokens = None
        request_id = None

        try:
            stream = self._create_stream(system_prompt, user_prompt, **kwargs)
            request_id = self._stream_response_request_id(stream)
            for chunk in stream:
                if request_id is None:
                    request_id = self._chunk_request_id(chunk)
                chunk_input_tokens, chunk_output_tokens = self._chunk_usage(chunk)
                input_tokens = chunk_input_tokens if chunk_input_tokens is not None else input_tokens
                output_tokens = chunk_output_tokens if chunk_output_tokens is not None else output_tokens

                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                choice = choices[0]
                chunk_finish_reason = getattr(choice, "finish_reason", None)
                if chunk_finish_reason is not None:
                    finish_reason = chunk_finish_reason
                delta = getattr(choice, "delta", None)
                content = getattr(delta, "content", None) if delta else None
                if content:
                    text_parts.append(content)
        except ReportEngineError:
            raise
        except Exception as error:
            raise llm_error(
                "LLM_STREAM_INCOMPLETE",
                retryable=self._is_retryable_stream_error(error),
                details=self._stream_error_details(error),
            ) from error

        result = LLMGenerationResult(
            text="".join(text_parts),
            finish_reason=finish_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            request_id=request_id,
        )
        if finish_reason in (None, "stop"):
            return result
        if finish_reason == "length":
            raise llm_error(
                "LLM_OUTPUT_TRUNCATED",
                retryable=True,
                details={
                    "finish_reason": finish_reason,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "request_id": request_id,
                },
            )
        if finish_reason == "content_filter":
            raise llm_error("LLM_CONTENT_FILTERED")
        raise llm_error("LLM_FINISH_REASON_UNKNOWN")

    def stream_invoke_to_string(self, system_prompt: str, user_prompt: str, **kwargs) -> str:
        """
        流式调用LLM并安全地拼接为完整字符串（避免UTF-8多字节字符截断）
        
        Args:
            system_prompt: 系统提示词
            user_prompt: 用户提示词
            **kwargs: 额外参数（temperature, top_p等）
            
        Returns:
            完整的响应字符串
        """
        return self.stream_invoke_to_result(system_prompt, user_prompt, **kwargs).text

    @staticmethod
    def _chunk_request_id(chunk: Any) -> Optional[str]:
        request_id = getattr(chunk, "_request_id", None)
        if request_id is not None:
            return request_id
        return getattr(chunk, "request_id", None)

    @staticmethod
    def _stream_response_request_id(stream: Any) -> Optional[str]:
        response = getattr(stream, "response", None)
        headers = getattr(response, "headers", None)
        if headers is None:
            return None
        for header_name in ("x-request-id", "X-Request-ID"):
            try:
                request_id = headers.get(header_name)
            except AttributeError:
                break
            if request_id is not None:
                return request_id
        try:
            header_items = headers.items()
        except AttributeError:
            return None
        for header_name, request_id in header_items:
            if isinstance(header_name, str) and header_name.lower() == "x-request-id":
                return request_id
        return None

    @staticmethod
    def _chunk_usage(chunk: Any):
        usage = getattr(chunk, "usage", None)
        if usage is None:
            return None, None
        return (
            LLMClient._usage_value(usage, "prompt_tokens", "input_tokens"),
            LLMClient._usage_value(usage, "completion_tokens", "output_tokens"),
        )

    @staticmethod
    def _usage_value(usage: Any, primary_key: str, fallback_key: str):
        if isinstance(usage, Mapping):
            value = usage.get(primary_key)
            return value if value is not None else usage.get(fallback_key)
        value = getattr(usage, primary_key, None)
        return value if value is not None else getattr(usage, fallback_key, None)

    @staticmethod
    def _stream_error_status(error: Exception) -> Optional[int]:
        status = getattr(error, "status_code", None)
        if status is None:
            response = getattr(error, "response", None)
            status = getattr(response, "status_code", None)
        return status if isinstance(status, int) else None

    @classmethod
    def _is_retryable_stream_error(cls, error: Exception) -> bool:
        status = cls._stream_error_status(error)
        return status is None or status in {408, 409, 429} or status >= 500

    @classmethod
    def _stream_error_details(cls, error: Exception) -> Dict[str, Any]:
        status = cls._stream_error_status(error)
        return {"status_code": status} if status is not None else {}

    @staticmethod
    def validate_response(response: Optional[str]) -> str:
        if response is None:
            return ""
        return response.strip()

    def get_model_info(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model_name,
            "api_base": self.base_url or "default",
        }
