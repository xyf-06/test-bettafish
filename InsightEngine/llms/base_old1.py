"""
Unified OpenAI-compatible LLM client for the Insight Engine, with retry support.
"""

import os
import sys
import re
from datetime import datetime
from typing import Any, Dict, Optional, Iterator, Generator
from loguru import logger

from openai import OpenAI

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
        timeout_fallback = os.getenv("LLM_REQUEST_TIMEOUT") or os.getenv("INSIGHT_ENGINE_REQUEST_TIMEOUT") or "1800"
        try:
            self.timeout = float(timeout_fallback)
        except ValueError:
            self.timeout = 1800.0

        # Token限制配置
        self.max_context_length = 5000  # 模型最大上下文长度
        self.max_allowed_tokens = 4000  # 允许的最大token数（留出空间给生成）
        self.max_generation_tokens = 1500  # 最大生成token数

        client_kwargs: Dict[str, Any] = {
            "api_key": api_key,
            "max_retries": 0,
        }
        if base_url:
            client_kwargs["base_url"] = base_url
        self.client = OpenAI(**client_kwargs)

    def _estimate_tokens(self, text: str) -> int:
        """
        估算文本的token数量（简单估算：中文字符1token，英文字符0.25token）
        
        Args:
            text: 输入文本
            
        Returns:
            估算的token数量
        """
        if not text:
            return 0
        
        # 中文字符数量（每个中文字符约1token）
        chinese_chars = len(re.findall(r'[\u4e00-\u9fff]', text))
        
        # 英文字符数量（每4个英文字符约1token）
        english_chars = len(re.findall(r'[a-zA-Z]', text))
        
        # 其他字符（空格、标点等，每4个约1token）
        other_chars = len(text) - chinese_chars - english_chars
        
        estimated_tokens = chinese_chars + (english_chars // 4) + (other_chars // 4)
        
        # 确保至少为1
        return max(1, estimated_tokens)

    def _truncate_content(self, content: str, max_tokens: int) -> str:
        """
        截断内容到指定的token限制
        
        Args:
            content: 原始内容
            max_tokens: 最大token数
            
        Returns:
            截断后的内容
        """
        if not content:
            return ""
        
        current_tokens = self._estimate_tokens(content)
        if current_tokens <= max_tokens:
            return content
        
        # 计算需要保留的比例
        keep_ratio = max_tokens / current_tokens
        target_length = int(len(content) * keep_ratio * 0.9)  # 稍微保守一点
        
        # 在句子边界处截断
        truncated = content[:target_length]
        
        # 找到最后一个完整的句子
        sentence_endings = re.finditer(r'[。！？.!?]\s*', truncated)
        last_sentence_end = None
        for match in sentence_endings:
            last_sentence_end = match.end()
        
        if last_sentence_end:
            truncated = truncated[:last_sentence_end]
        
        # 添加截断提示
        truncated_tokens = self._estimate_tokens(truncated)
        if truncated_tokens < current_tokens:
            truncated += f"\n\n[内容因长度限制被截断，原始内容约{current_tokens}token，当前保留{truncated_tokens}token]"
        
        return truncated

    def _prepare_messages_with_token_limit(self, system_prompt: str, user_prompt: str, **kwargs) -> tuple:
        """
        准备消息，确保总token数不超过限制
        
        Args:
            system_prompt: 系统提示词
            user_prompt: 用户提示词
            **kwargs: 额外参数
            
        Returns:
            (messages, max_tokens) 元组
        """
        # 估算系统提示词的token数
        system_tokens = self._estimate_tokens(system_prompt)
        user_tokens = self._estimate_tokens(user_prompt)
        
        total_input_tokens = system_tokens + user_tokens
        logger.info(f"InsightEngine: 估算token数量: {total_input_tokens}, 模型限制: {self.max_context_length}")
        
        # 如果总token数超过允许的最大值，需要截断用户提示词
        if total_input_tokens > self.max_allowed_tokens:
            # 计算需要截断的token数
            tokens_to_cut = total_input_tokens - self.max_allowed_tokens
            
            # 截断用户提示词
            user_prompt = self._truncate_content(user_prompt, user_tokens - tokens_to_cut)
            user_tokens = self._estimate_tokens(user_prompt)
            total_input_tokens = system_tokens + user_tokens
            
            logger.info(f"InsightEngine: 截断后估算token数量: {total_input_tokens}")
        
        # 动态计算生成token限制
        available_tokens = self.max_context_length - total_input_tokens
        max_tokens = min(self.max_generation_tokens, available_tokens - 100)  # 留出100token缓冲
        
        # 确保max_tokens至少为100
        max_tokens = max(100, max_tokens)
        
        logger.info(f"InsightEngine: 设置生成token限制: {max_tokens}")
        
        # 添加时间前缀
        current_time = datetime.now().strftime("%Y年%m月%d日%H时%M分")
        time_prefix = f"今天的实际时间是{current_time}"
        if user_prompt:
            user_prompt = f"{time_prefix}\n{user_prompt}"
        else:
            user_prompt = time_prefix
        
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        
        return messages, max_tokens

    @with_retry(LLM_RETRY_CONFIG)
    def invoke(self, system_prompt: str, user_prompt: str, **kwargs) -> str:
        # 准备消息并应用token限制
        messages, max_tokens = self._prepare_messages_with_token_limit(system_prompt, user_prompt, **kwargs)
        
        allowed_keys = {"temperature", "top_p", "presence_penalty", "frequency_penalty", "stream"}
        extra_params = {key: value for key, value in kwargs.items() if key in allowed_keys and value is not None}
        
        # 添加max_tokens参数
        extra_params["max_tokens"] = max_tokens
        
        timeout = kwargs.pop("timeout", self.timeout)

        response = self.client.chat.completions.create(
            model=self.model_name,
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
        # 准备消息并应用token限制
        messages, max_tokens = self._prepare_messages_with_token_limit(system_prompt, user_prompt, **kwargs)
        
        allowed_keys = {"temperature", "top_p", "presence_penalty", "frequency_penalty"}
        extra_params = {key: value for key, value in kwargs.items() if key in allowed_keys and value is not None}
        # 强制使用流式
        extra_params["stream"] = True
        extra_params["max_tokens"] = max_tokens

        timeout = kwargs.pop("timeout", self.timeout)

        try:
            stream = self.client.chat.completions.create(
                model=self.model_name,
                messages=messages,
                timeout=timeout,
                **extra_params,
            )
            
            for chunk in stream:
                if chunk.choices and len(chunk.choices) > 0:
                    delta = chunk.choices[0].delta
                    if delta and delta.content:
                        yield delta.content
        except Exception as e:
            logger.error(f"流式请求失败: {str(e)}")
            raise e
    
    @with_retry(LLM_RETRY_CONFIG)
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