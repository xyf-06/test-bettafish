"""
Deep Search Agent
一个无框架的深度搜索AI代理实现
"""

from .utils.config import settings, Settings

__version__ = "1.0.0"
__author__ = "Deep Search Agent Team"

__all__ = ["DeepSearchAgent", "create_agent", "settings", "Settings"]


def __getattr__(name):
    if name in {"DeepSearchAgent", "create_agent"}:
        from .agent import DeepSearchAgent, create_agent

        return {"DeepSearchAgent": DeepSearchAgent, "create_agent": create_agent}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
