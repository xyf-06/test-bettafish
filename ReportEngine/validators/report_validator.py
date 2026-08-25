"""Fail-closed validation for generated report HTML."""

import re

from bs4 import BeautifulSoup

from ReportEngine.errors import ReportEngineError


class ReportIntegrityValidator:
    """Reject incomplete or unsafe report HTML before publication."""

    _DOCTYPE_RE = re.compile(r"\A\s*<!doctype\s+html(?:\s+[^>]*)?\s*>", re.IGNORECASE)
    _CLOSING_HEAD_RE = re.compile(r"</head\s*>", re.IGNORECASE)
    _OPENING_BODY_RE = re.compile(r"<body\b[^>]*>", re.IGNORECASE)
    _CLOSING_BODY_RE = re.compile(r"</body\s*>", re.IGNORECASE)
    _CLOSING_HTML_TAIL_RE = re.compile(r"</html\s*>\s*\Z", re.IGNORECASE)
    _MARKDOWN_FENCE_RE = re.compile(r"(?:\A|\n)\s*```")
    _PLACEHOLDER_RE = re.compile(r"\{\{?\s*[A-Za-z_][A-Za-z0-9_.-]*\s*\}\}?")

    @classmethod
    def validate_raw_html(cls, html_text):
        """Validate raw HTML without relying on parser recovery behavior."""
        if not isinstance(html_text, str):
            cls._reject("HTML output must be text")
        if not html_text.strip():
            cls._reject("HTML output is empty")

        cls._require_raw_boundaries(html_text)
        if cls._MARKDOWN_FENCE_RE.search(html_text):
            cls._reject("HTML contains Markdown fence")
        if cls._PLACEHOLDER_RE.search(html_text):
            cls._reject("HTML contains unresolved placeholder")

        document = BeautifulSoup(html_text, "lxml")
        if document.find("canvas") is not None:
            cls._reject("HTML contains unsupported canvas")

        cls._reject_remote_resources(document)
        cls._reject_event_attributes(document)

    @classmethod
    def _require_raw_boundaries(cls, html_text):
        required_boundaries = (
            (cls._DOCTYPE_RE, "HTML doctype is missing"),
            (cls._CLOSING_HEAD_RE, "HTML head is not closed"),
            (cls._OPENING_BODY_RE, "HTML body is missing"),
            (cls._CLOSING_BODY_RE, "HTML body is not closed"),
            (cls._CLOSING_HTML_TAIL_RE, "HTML document is not closed"),
        )
        for pattern, message in required_boundaries:
            if not pattern.search(html_text):
                cls._reject(message)

    @classmethod
    def _reject_remote_resources(cls, document):
        for tag_name, attribute_name in (
            ("script", "src"),
            ("img", "src"),
            ("link", "href"),
        ):
            for tag in document.find_all(tag_name):
                resource = tag.get(attribute_name)
                if resource and cls._is_remote_resource(resource):
                    cls._reject("HTML contains remote resource")

    @staticmethod
    def _is_remote_resource(resource):
        normalized = str(resource).strip().lower()
        return normalized.startswith(("http://", "https://", "//"))

    @classmethod
    def _reject_event_attributes(cls, document):
        for tag in document.find_all(True):
            for attribute_name in tag.attrs:
                if attribute_name.lower().startswith("on"):
                    cls._reject("HTML contains inline event handler")

    @staticmethod
    def _reject(message):
        raise ReportEngineError("HTML_ASSEMBLY_INVALID", message)
