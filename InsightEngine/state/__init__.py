"""
状态管理模块
定义Deep Search Agent的状态数据结构
"""

from .state import DEGRADED_SUMMARY, State, Paragraph, Research, Search
from .evidence_catalog import (
    EVIDENCE_CATALOG_SCHEMA_VERSION,
    EvidenceCatalog,
    EvidenceCatalogEntry,
    EvidenceCatalogError,
    EvidenceRegistration,
    build_evidence_key,
)

__all__ = [
    "DEGRADED_SUMMARY",
    "EVIDENCE_CATALOG_SCHEMA_VERSION",
    "EvidenceCatalog",
    "EvidenceCatalogEntry",
    "EvidenceCatalogError",
    "EvidenceRegistration",
    "Paragraph",
    "Research",
    "Search",
    "State",
    "build_evidence_key",
]
