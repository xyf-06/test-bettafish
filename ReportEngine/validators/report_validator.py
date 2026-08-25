"""Fail-closed validation for generated report HTML."""

import re

from bs4 import BeautifulSoup

from ReportEngine.errors import ReportEngineError


class ReportIntegrityValidator:
    """Reject incomplete or unsafe report HTML before publication."""

    _DOCTYPE_RE = re.compile(r"<!doctype\s+html(?:\s+[^>]*)?\s*>", re.IGNORECASE)
    _OPEN_HTML_RE = re.compile(r"<html(?=\s|/?>)[^>]*>", re.IGNORECASE)
    _CLOSE_HTML_RE = re.compile(r"</html\s*>", re.IGNORECASE)
    _OPEN_HEAD_RE = re.compile(r"<head(?=\s|/?>)[^>]*>", re.IGNORECASE)
    _CLOSE_HEAD_RE = re.compile(r"</head\s*>", re.IGNORECASE)
    _OPEN_BODY_RE = re.compile(r"<body(?=\s|/?>)[^>]*>", re.IGNORECASE)
    _CLOSE_BODY_RE = re.compile(r"</body\s*>", re.IGNORECASE)
    _MARKDOWN_FENCE_RE = re.compile(r"(?:\A|\n)\s*```")
    _TEMPLATE_PLACEHOLDER_RE = re.compile(r"\{\{\s*[^{}]+\s*\}\}")
    _LEGACY_PLACEHOLDER_RE = re.compile(
        r"\{\s*(?:event_time|event_nature|event_scope|sentiment_analysis|"
        r"opinion_distribution|media_analysis|report_focus|direct_impact|"
        r"potential_impact|immediate_actions|long_term_strategy|conclusion|"
        r"generation_time)\s*\}",
        re.IGNORECASE,
    )
    _URL_ATTRIBUTES = frozenset(
        (
            "src",
            "href",
            "xlink:href",
            "srcset",
            "data",
            "action",
            "formaction",
            "poster",
            "background",
        )
    )
    _CSS_URL_RE = re.compile(
        r"url\s*\(\s*(?:'([^']*)'|\"([^\"]*)\"|([^\s)]+))\s*\)",
        re.IGNORECASE,
    )
    _CSS_IMPORT_RE = re.compile(r"@import\b", re.IGNORECASE)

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
        if (
            cls._TEMPLATE_PLACEHOLDER_RE.search(html_text)
            or cls._LEGACY_PLACEHOLDER_RE.search(html_text)
        ):
            cls._reject("HTML contains unresolved placeholder")

        document = BeautifulSoup(html_text, "lxml")
        if document.find("canvas") is not None:
            cls._reject("HTML contains unsupported canvas")

        cls._reject_resource_references(document)
        cls._reject_event_attributes(document)

    @classmethod
    def _require_raw_boundaries(cls, html_text):
        boundary_matches = (
            cls._single_match(html_text, cls._DOCTYPE_RE),
            cls._single_match(html_text, cls._OPEN_HTML_RE),
            cls._single_match(html_text, cls._OPEN_HEAD_RE),
            cls._single_match(html_text, cls._CLOSE_HEAD_RE),
            cls._single_match(html_text, cls._OPEN_BODY_RE),
            cls._single_match(html_text, cls._CLOSE_BODY_RE),
            cls._single_match(html_text, cls._CLOSE_HTML_RE),
        )
        if any(match is None for match in boundary_matches):
            cls._reject("HTML document boundaries are invalid")

        doctype, _, _, _, _, _, closing_html = boundary_matches
        if html_text[:doctype.start()].replace("\ufeff", "").strip():
            cls._reject("HTML doctype is misplaced")
        if [match.start() for match in boundary_matches] != sorted(
            match.start() for match in boundary_matches
        ):
            cls._reject("HTML document order is invalid")
        if html_text[closing_html.end() :].strip():
            cls._reject("HTML document has trailing content")

    @staticmethod
    def _single_match(html_text, pattern):
        matches = tuple(pattern.finditer(html_text))
        if len(matches) == 1:
            return matches[0]
        return None

    @classmethod
    def _reject_resource_references(cls, document):
        for tag in document.find_all(True):
            for attribute_name, value in tag.attrs.items():
                normalized_name = attribute_name.lower()
                if normalized_name in cls._URL_ATTRIBUTES:
                    cls._reject_external_url(value)
                elif normalized_name == "style":
                    cls._reject_css_resources(value)

            if tag.name == "style":
                cls._reject_css_resources(tag.get_text())
            if tag.name == "meta" and tag.get("http-equiv", "").lower() == "refresh":
                cls._reject("HTML contains unsupported redirect")

    @classmethod
    def _reject_css_resources(cls, css_text):
        if cls._CSS_IMPORT_RE.search(str(css_text)):
            cls._reject("HTML contains stylesheet import")
        for match in cls._CSS_URL_RE.finditer(str(css_text)):
            cls._reject_external_url(next(value for value in match.groups() if value is not None))

    @classmethod
    def _reject_external_url(cls, resource):
        normalized = str(resource).strip().lower()
        if normalized and not normalized.startswith("#"):
            cls._reject("HTML contains external resource")

    @classmethod
    def _reject_event_attributes(cls, document):
        for tag in document.find_all(True):
            for attribute_name in tag.attrs:
                if attribute_name.lower().startswith("on"):
                    cls._reject("HTML contains inline event handler")

    @staticmethod
    def _reject(message):
        raise ReportEngineError("HTML_ASSEMBLY_INVALID", message)
