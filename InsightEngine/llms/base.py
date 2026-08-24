"""
Unified OpenAI-compatible LLM client for the Insight Engine, with retry support.
"""

import os
import re
import time
from datetime import datetime
from typing import Any, Dict, Optional, Iterator, Generator
from loguru import logger

from openai import OpenAI

try:
    from openai import APIConnectionError, APITimeoutError
except ImportError:
    APIConnectionError = None  # type: ignore
    APITimeoutError = None  # type: ignore


RETRYABLE_STATUS_CODES = {408, 409, 425, 429}
CONNECTION_ERROR_MARKERS = (
    "server disconnected without sending a response",
    "connection error",
    "remoteprotocolerror",
    "read timeout",
    "timed out",
    "temporarily unavailable",
    "connection reset",
    "eof occurred in violation of protocol",
)
RETRYABLE_CONNECTION_EXCEPTIONS = tuple(
    exception_type
    for exception_type in (APIConnectionError, APITimeoutError)
    if isinstance(exception_type, type)
)


def _status_code(exc: Exception) -> Optional[int]:
    value = getattr(exc, "status_code", None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class LLMClient:
    """Minimal wrapper around the OpenAI-compatible chat completion API."""

    def __init__(self, api_key: str, model_name: str, base_url: Optional[str] = None):
        if not api_key:
            raise ValueError("Insight Engine INSIGHT_ENGINE_API_KEY is required.")
        if not model_name:
            raise ValueError("Insight Engine INSIGHT_ENGINE_MODEL_NAME is required.")

        self.api_key = api_key
        self.base_url = base_url
        self.model_name = model_name
        self.provider = model_name
        timeout_fallback = os.getenv("LLM_REQUEST_TIMEOUT") or os.getenv("INSIGHT_ENGINE_REQUEST_TIMEOUT") or "90"
        try:
            self.timeout = float(timeout_fallback)
        except ValueError:
            self.timeout = 90.0
        self.connection_retry_attempts = int(os.getenv("INSIGHT_ENGINE_CONNECTION_RETRIES", "2"))
        self.connection_retry_initial_delay = float(os.getenv("INSIGHT_ENGINE_CONNECTION_RETRY_INITIAL_DELAY", "1.0"))
        self.connection_retry_max_delay = float(os.getenv("INSIGHT_ENGINE_CONNECTION_RETRY_MAX_DELAY", "4.0"))
        self.max_context_tokens = int(os.getenv("INSIGHT_ENGINE_MAX_CONTEXT_TOKENS", "32768"))
        self.max_input_tokens = int(os.getenv("INSIGHT_ENGINE_MAX_INPUT_TOKENS", "24000"))
        self.max_generation_tokens = int(os.getenv("INSIGHT_ENGINE_MAX_GENERATION_TOKENS", "2048"))
        self.context_safety_tokens = int(os.getenv("INSIGHT_ENGINE_CONTEXT_SAFETY_TOKENS", "512"))

        client_kwargs: Dict[str, Any] = {
            "api_key": api_key,
            "max_retries": 0,
        }
        if base_url:
            client_kwargs["base_url"] = base_url
        self.client = OpenAI(**client_kwargs)

    def _retry_delay(
        self, attempt: int, exc: Optional[Exception] = None
    ) -> float:
        response = getattr(exc, "response", None)
        headers = getattr(response, "headers", {}) or {}
        retry_after = headers.get("retry-after") or headers.get("Retry-After")
        if retry_after is not None:
            try:
                return min(
                    max(float(retry_after), 0.0),
                    self.connection_retry_max_delay,
                )
            except (TypeError, ValueError):
                pass
        return min(
            self.connection_retry_initial_delay * (2 ** attempt),
            self.connection_retry_max_delay,
        )

    def _is_retryable_connection_error(self, exc: Exception) -> bool:
        status_code = _status_code(exc)
        if status_code is not None:
            return status_code in RETRYABLE_STATUS_CODES or status_code >= 500

        if RETRYABLE_CONNECTION_EXCEPTIONS and isinstance(
            exc, RETRYABLE_CONNECTION_EXCEPTIONS
        ):
            return True

        message = str(exc).lower()
        return any(marker in message for marker in CONNECTION_ERROR_MARKERS)

    def _create_completion(
        self, *, messages: Any, timeout: float, **extra_params
    ):
        return self.client.chat.completions.create(
            model=self.model_name,
            messages=messages,
            timeout=timeout,
            extra_body={"thinking": {"type": "disabled"}},
            **extra_params,
        )

    def _create_completion_with_retry(self, *, messages: Any, timeout: float, **extra_params):
        attempts = max(1, self.connection_retry_attempts + 1)
        last_exception: Optional[Exception] = None

        for attempt in range(attempts):
            try:
                return self._create_completion(
                    messages=messages,
                    timeout=timeout,
                    **extra_params,
                )
            except Exception as exc:
                last_exception = exc
                should_retry = self._is_retryable_connection_error(exc) and attempt < attempts - 1
                if not should_retry:
                    raise
                delay = self._retry_delay(attempt, exc)
                logger.warning(
                    f"LLM请求连接异常，第 {attempt + 1}/{attempts} 次尝试失败，将在 {delay:.1f}s 后重试: {exc}"
                )
                time.sleep(delay)

        if last_exception is not None:
            raise last_exception

    def _estimate_tokens(self, text: str) -> int:
        if not text:
            return 0
        cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
        other_chars = len(text) - cjk_chars
        return max(1, cjk_chars + other_chars)

    def _truncate_to_token_budget(self, text: str, max_tokens: int) -> str:
        if max_tokens <= 0:
            return ""
        current_tokens = self._estimate_tokens(text)
        if current_tokens <= max_tokens:
            return text

        marker = f"\n[内容已因上下文长度限制截断，原始估算 token={current_tokens}]"
        marker_tokens = self._estimate_tokens(marker)
        content_budget = max(1, max_tokens - marker_tokens)

        low = 0
        high = len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if self._estimate_tokens(text[:mid]) <= content_budget:
                low = mid
            else:
                high = mid - 1

        return text[:low].rstrip() + marker

    def _prepare_messages_with_context_guard(self, system_prompt: str, user_prompt: str) -> tuple:
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M")
        time_prefix = f"今天的实际时间是{current_time}"
        if user_prompt:
            user_prompt = f"{time_prefix}\n{user_prompt}"
        else:
            user_prompt = time_prefix

        target_input_tokens = min(
            self.max_input_tokens,
            max(1, self.max_context_tokens - self.max_generation_tokens - self.context_safety_tokens),
        )
        system_tokens = self._estimate_tokens(system_prompt)
        user_budget = max(1, target_input_tokens - system_tokens)
        guarded_user_prompt = self._truncate_to_token_budget(user_prompt, user_budget)

        total_input_tokens = system_tokens + self._estimate_tokens(guarded_user_prompt)
        available_output_tokens = self.max_context_tokens - total_input_tokens - self.context_safety_tokens
        if available_output_tokens < 100:
            user_budget = max(1, self.max_context_tokens - system_tokens - self.context_safety_tokens - 100)
            guarded_user_prompt = self._truncate_to_token_budget(user_prompt, user_budget)
            total_input_tokens = system_tokens + self._estimate_tokens(guarded_user_prompt)
            available_output_tokens = self.max_context_tokens - total_input_tokens - self.context_safety_tokens

        max_tokens = max(1, min(self.max_generation_tokens, available_output_tokens))
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": guarded_user_prompt},
        ]
        if guarded_user_prompt != user_prompt:
            logger.warning(
                "InsightEngine LLM prompt was truncated before request: "
                f"estimated_input_tokens={total_input_tokens}, max_tokens={max_tokens}"
            )
        return messages, max_tokens

    def invoke(self, system_prompt: str, user_prompt: str, **kwargs) -> str:
        messages, max_tokens = self._prepare_messages_with_context_guard(system_prompt, user_prompt)

        allowed_keys = {"temperature", "top_p", "presence_penalty", "frequency_penalty", "stream"}
        extra_params = {key: value for key, value in kwargs.items() if key in allowed_keys and value is not None}
        extra_params["max_tokens"] = max_tokens

        timeout = kwargs.pop("timeout", self.timeout)

        response = self._create_completion_with_retry(
            messages=messages,
            timeout=timeout,
            **extra_params,
        )

        if response.choices and response.choices[0].message:
            return self.validate_response(response.choices[0].message.content)
        return ""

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
        messages, max_tokens = self._prepare_messages_with_context_guard(system_prompt, user_prompt)

        allowed_keys = {"temperature", "top_p", "presence_penalty", "frequency_penalty"}
        extra_params = {key: value for key, value in kwargs.items() if key in allowed_keys and value is not None}
        # 强制使用流式
        extra_params["stream"] = True
        extra_params["max_tokens"] = max_tokens

        timeout = kwargs.pop("timeout", self.timeout)

        attempts = max(1, self.connection_retry_attempts + 1)
        last_exception: Optional[Exception] = None

        for attempt in range(attempts):
            emitted_any = False
            try:
                stream = self._create_completion(
                    messages=messages,
                    timeout=timeout,
                    **extra_params,
                )

                for chunk in stream:
                    if chunk.choices and len(chunk.choices) > 0:
                        delta = chunk.choices[0].delta
                        if delta and delta.content:
                            emitted_any = True
                            yield delta.content
                return
            except Exception as e:
                last_exception = e
                should_retry = (
                    not emitted_any
                    and self._is_retryable_connection_error(e)
                    and attempt < attempts - 1
                )
                if not should_retry:
                    logger.error(f"流式请求失败: {str(e)}")
                    raise e
                delay = self._retry_delay(attempt, e)
                logger.warning(
                    f"流式LLM请求连接异常，第 {attempt + 1}/{attempts} 次尝试失败，将在 {delay:.1f}s 后重试: {e}"
                )
                time.sleep(delay)

        if last_exception is not None:
            raise last_exception
    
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
        # 以字节形式收集所有块
        byte_chunks = []
        for chunk in self.stream_invoke(system_prompt, user_prompt, **kwargs):
            byte_chunks.append(chunk.encode('utf-8'))
        
        # 拼接所有字节，然后一次性解码
        if byte_chunks:
            return b''.join(byte_chunks).decode('utf-8', errors='replace')
        return ""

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

    def close(self) -> None:
        """Best-effort close for the underlying OpenAI-compatible client."""
        close_method = getattr(self.client, "close", None)
        if callable(close_method):
            close_method()
