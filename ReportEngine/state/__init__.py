"""
Report Engine状态管理模块
定义报告生成过程中的简化状态数据结构
"""

from .state import ReportMetadata, ReportState, SectionRunState

__all__ = ["ReportState", "ReportMetadata", "SectionRunState"]
