"""Fail-closed validation for generated report HTML."""

import re
from html.parser import HTMLParser

from bs4 import BeautifulSoup

from ReportEngine.errors import ReportEngineError


class _DocumentLexer(HTMLParser):
    """Record real document-boundary tokens without repairing the HTML."""

    _BOUNDARY_TAGS = frozenset(("html", "head", "body"))
    _VOID_TAGS = frozenset(
        (
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        )
    )
    _RAW_TEXT_TAGS = frozenset(
        (
            "script",
            "style",
            "title",
            "textarea",
            "xmp",
            "iframe",
            "noembed",
            "noframes",
            "noscript",
            "plaintext",
        )
    )

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.boundary_events = []
        self.doctypes = []
        self.trailing_content = False
        self.invalid = False
        self.stack = []
        self.phase = "before_html"
        self._after_html = False
        self._raw_text_tag = None

    def handle_starttag(self, tag, attrs):
        if self._raw_text_tag is not None:
            return
        self._mark_trailing_markup()
        self._start_tag(tag)

    def handle_endtag(self, tag):
        if self._raw_text_tag is not None:
            if tag == self._raw_text_tag and tag != "plaintext":
                self._raw_text_tag = None
                self._end_tag(tag)
            return
        self._mark_trailing_markup()
        self._end_tag(tag)

    def handle_startendtag(self, tag, attrs):
        if self._raw_text_tag is not None:
            return
        self._mark_trailing_markup()
        if tag in self._BOUNDARY_TAGS:
            self.boundary_events.append(("startend", tag))
            self.invalid = True
            return
        if tag in self._RAW_TEXT_TAGS:
            self.invalid = True
            return
        if tag in self._VOID_TAGS:
            self._validate_nonboundary_context()
            return
        if not self._inside_svg():
            self.invalid = True

    def handle_data(self, data):
        if self._raw_text_tag is not None:
            return
        if self._after_html and data.strip():
            self.trailing_content = True
        elif self._at_document_root() and data.replace("\ufeff", "").strip():
            self.invalid = True

    def handle_comment(self, data):
        if self._raw_text_tag is not None:
            return
        self._mark_trailing_markup()
        if self._at_document_root():
            self.invalid = True

    def handle_decl(self, decl):
        if self._raw_text_tag is not None:
            return
        self._mark_trailing_markup()
        if decl.strip().lower().startswith("doctype"):
            self.doctypes.append(decl)
            if self.stack or self.phase != "before_html":
                self.invalid = True
        else:
            self.invalid = True

    def handle_pi(self, data):
        if self._raw_text_tag is not None:
            return
        self._mark_trailing_markup()
        self.invalid = True

    def unknown_decl(self, data):
        if self._raw_text_tag is not None:
            return
        self._mark_trailing_markup()
        self.invalid = True

    def _start_tag(self, tag):
        if tag == "html":
            self.boundary_events.append(("start", tag))
            if self.stack or self.phase != "before_html":
                self.invalid = True
                return
            self.stack.append(tag)
            self.phase = "before_head"
            return
        if tag == "head":
            self.boundary_events.append(("start", tag))
            if self.stack != ["html"] or self.phase != "before_head":
                self.invalid = True
                return
            self.stack.append(tag)
            self.phase = "in_head"
            return
        if tag == "body":
            self.boundary_events.append(("start", tag))
            if self.stack != ["html"] or self.phase != "after_head":
                self.invalid = True
                return
            self.stack.append(tag)
            self.phase = "in_body"
            return

        self._validate_nonboundary_context()
        if tag not in self._VOID_TAGS:
            self.stack.append(tag)
            if tag in self._RAW_TEXT_TAGS:
                self._raw_text_tag = tag

    def _end_tag(self, tag):
        if tag in self._BOUNDARY_TAGS:
            self.boundary_events.append(("end", tag))
        if tag in self._VOID_TAGS or not self.stack or self.stack[-1] != tag:
            self.invalid = True
            return

        self.stack.pop()
        if tag == "head":
            if self.phase != "in_head" or self.stack != ["html"]:
                self.invalid = True
            self.phase = "after_head"
        elif tag == "body":
            if self.phase != "in_body" or self.stack != ["html"]:
                self.invalid = True
            self.phase = "after_body"
        elif tag == "html":
            if self.phase != "after_body" or self.stack:
                self.invalid = True
            self.phase = "after_html"
            self._after_html = True

    def _validate_nonboundary_context(self):
        if not self.stack or self.stack == ["html"]:
            self.invalid = True

    def _at_document_root(self):
        return not self.stack or self.stack == ["html"]

    def _inside_svg(self):
        return "svg" in self.stack

    def _mark_trailing_markup(self):
        if self._after_html:
            self.trailing_content = True


class ReportIntegrityValidator:
    """Reject incomplete or unsafe report HTML before publication."""

    _DOCTYPE_PREFIX_RE = re.compile(
        r"\A[\ufeff\s]*<!doctype\s+html(?:\s+[^>]*)?\s*>", re.IGNORECASE
    )
    _MARKDOWN_FENCE_RE = re.compile(r"(?:\A|\n)\s*```")
    _TEMPLATE_PLACEHOLDER_RE = re.compile(r"\{\{\s*[^{}]+\s*\}\}")
    _LEGACY_PLACEHOLDER_RE = re.compile(
        r"\{\s*(?:event_time|event_nature|event_scope|sentiment_analysis|"
        r"opinion_distribution|media_analysis|report_focus|direct_impact|"
        r"potential_impact|immediate_actions|long_term_strategy|conclusion|"
        r"generation_time)\s*\}",
        re.IGNORECASE,
    )
    _RESOURCE_ATTRIBUTES = {
        "script": frozenset(("src",)),
        "img": frozenset(("src", "srcset")),
        "iframe": frozenset(("src",)),
        "video": frozenset(("src", "poster")),
        "audio": frozenset(("src",)),
        "source": frozenset(("src",)),
        "track": frozenset(("src",)),
        "embed": frozenset(("src",)),
        "input": frozenset(("src", "formaction")),
        "link": frozenset(("href",)),
        "use": frozenset(("href", "xlink:href")),
        "image": frozenset(("href", "xlink:href")),
        "object": frozenset(("data", "codebase", "archive", "classid")),
        "form": frozenset(("action",)),
        "button": frozenset(("formaction",)),
        "body": frozenset(("background",)),
        "table": frozenset(("background",)),
        "td": frozenset(("background",)),
        "th": frozenset(("background",)),
    }
    _NAVIGATION_TAGS = frozenset(("a", "area"))
    _IMAGE_DATA_ATTRIBUTES = frozenset(
        (
            ("img", "src"),
            ("image", "href"),
            ("image", "xlink:href"),
            ("feimage", "href"),
            ("feimage", "xlink:href"),
        )
    )
    _SAFE_DATA_IMAGE_RE = re.compile(
        r"\Adata:image/(?:png|jpeg|gif|webp|avif|bmp)(?:;[a-z0-9!#$&^_.+-]+=[^,;]+)*(?:;base64)?,[a-z0-9+/=_.%-]*\Z",
        re.IGNORECASE,
    )
    _CSS_URL_RE = re.compile(
        r"url\s*\(\s*(?:'([^']*)'|\"([^\"]*)\"|([^\s)]+))\s*\)",
        re.IGNORECASE,
    )
    _CSS_IMPORT_RE = re.compile(r"@import\b", re.IGNORECASE)
    _ASCII_CONTROL_RE = re.compile(r"[\x00-\x20\x7f]+")

    @classmethod
    def validate_raw_html(cls, html_text):
        """Validate raw HTML without relying on parser recovery behavior."""
        if not isinstance(html_text, str):
            cls._reject("HTML output must be text")
        try:
            from ReportEngine.renderers.html_renderer import _require_html_size

            _require_html_size(html_text)
        except ImportError as exc:
            raise ReportEngineError(
                "HTML_ASSEMBLY_INVALID", "renderer contracts unavailable"
            ) from exc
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

    def validate(self, html_text, context, manifest, state=None) -> None:
        """Validate raw HTML and its cross-object render manifest."""
        self.validate_raw_html(html_text)
        try:
            from ReportEngine.renderers.html_renderer import (
                FIXED_REPORT_CSS,
                FIXED_REPORT_SCRIPT,
                HTMLReportRenderer,
                ReportRenderContext,
                RenderManifest,
            )
            from ReportEngine.report_outline import Applicability
        except ImportError as exc:
            raise ReportEngineError("HTML_ASSEMBLY_INVALID", "renderer contracts unavailable") from exc
        if type(context) is not ReportRenderContext or type(manifest) is not RenderManifest:
            self._reject("render context or manifest is invalid")

        required_ids = tuple(
            item.section_id
            for item in context.outline.sections
            if context.decisions[item.section_id].status is Applicability.SYSTEM_REQUIRED
            or (
                context.decisions[item.section_id].status is Applicability.APPLICABLE
                and item.required_when_applicable
            )
        )
        if manifest.applicable_required_section_ids != required_ids:
            self._reject("required section manifest differs from outline decisions")
        if manifest.renderer_version != context.renderer_version:
            self._reject("renderer version manifest mismatch")

        try:
            expected_html, expected_manifest = HTMLReportRenderer(
                context.renderer_version
            ).render(context)
        except (ReportEngineError, TypeError, ValueError) as exc:
            raise ReportEngineError(
                "HTML_ASSEMBLY_INVALID", "render context cannot produce canonical HTML"
            ) from exc
        if manifest != expected_manifest:
            self._reject("render manifest differs from canonical render")

        soup = BeautifulSoup(html_text, "lxml")
        scripts = soup.find_all("script")
        if (
            len(scripts) != 1
            or scripts[0].attrs
            or scripts[0].string != FIXED_REPORT_SCRIPT
        ):
            self._reject("report script differs from fixed program asset")
        styles = soup.find_all("style")
        if len(styles) != 1 or styles[0].attrs or styles[0].string != FIXED_REPORT_CSS:
            self._reject("report style differs from fixed program asset")

        for link in soup.select("a.source-ref[data-source-ref]"):
            source_ref = link.get("data-source-ref")
            if link.get("href") != "#source-{}".format(source_ref):
                self._reject("source link target is invalid")
            target = soup.find(id="source-{}".format(source_ref))
            if (
                target is None
                or target.name != "li"
                or target.get("data-source-ref") != source_ref
            ):
                self._reject("source link target is absent")

        section_nodes = soup.select("section[data-section-id]")
        for node in section_nodes:
            section_id = node.get("data-section-id")
            try:
                outline_section = context.outline.section(section_id)
            except KeyError as exc:
                raise ReportEngineError("HTML_ASSEMBLY_INVALID", "unknown section id") from exc
            heading_name = "h2" if outline_section.parent_id is None else "h3"
            heading = node.find(heading_name, recursive=False)
            if heading is None or heading.get_text(" ", strip=True) != "{} {}".format(
                outline_section.section_id, outline_section.title
            ):
                self._reject("section heading differs from outline hierarchy")

        if html_text != expected_html:
            self._reject("HTML differs from canonical context render")

        seen_blocks = set()
        for result in context.sections.values():
            for block in result.blocks:
                if block.type not in {"fact", "interpretation"}:
                    continue
                normalized = " ".join(block.text.split()).casefold()
                if normalized in seen_blocks:
                    self._reject("duplicate factual block across sections")
                seen_blocks.add(normalized)

        if state is not None:
            try:
                state_sections = tuple(
                    item.section_id
                    for item in context.outline.sections
                    if state.section_states[item.section_id].status == "validated"
                )
            except (AttributeError, KeyError, TypeError) as exc:
                raise ReportEngineError("HTML_ASSEMBLY_INVALID", "state section manifest is invalid") from exc
            if state_sections != manifest.section_ids:
                self._reject("state section manifest mismatch")

        ids = [node.get("id") for node in soup.find_all(True) if node.get("id") is not None]
        if len(ids) != len(set(ids)):
            self._reject("duplicate DOM id")

    @classmethod
    def _require_raw_boundaries(cls, html_text):
        if not cls._DOCTYPE_PREFIX_RE.match(html_text):
            cls._reject("HTML doctype is misplaced")

        lexer = _DocumentLexer()
        lexer.feed(html_text)
        lexer.close()
        expected_boundaries = (
            ("start", "html"),
            ("start", "head"),
            ("end", "head"),
            ("start", "body"),
            ("end", "body"),
            ("end", "html"),
        )
        if (
            lexer.invalid
            or lexer.stack
            or lexer.phase != "after_html"
            or len(lexer.doctypes) != 1
            or lexer.boundary_events != list(expected_boundaries)
        ):
            cls._reject("HTML document boundaries are invalid")
        if lexer.trailing_content:
            cls._reject("HTML document has trailing content")

    @classmethod
    def _reject_resource_references(cls, document):
        for tag in document.find_all(True):
            for attribute_name, value in tag.attrs.items():
                normalized_name = attribute_name.lower()
                cls._reject_css_resources(value)
                if (
                    normalized_name in ("href", "xlink:href")
                    and tag.name in cls._NAVIGATION_TAGS
                ):
                    cls._reject_navigation_url(value)
                elif (
                    normalized_name in cls._RESOURCE_ATTRIBUTES.get(tag.name, ())
                    or normalized_name == "background"
                ):
                    cls._reject_resource_url(
                        tag.name,
                        normalized_name,
                        value,
                    )
                elif cls._is_svg_url_attribute(tag, normalized_name):
                    if tag.name == "script":
                        cls._reject("HTML contains unsupported SVG script")
                    cls._reject_resource_url(tag.name, normalized_name, value)
                elif tag.name == "iframe" and normalized_name == "srcdoc" and str(value).strip():
                    cls._reject("HTML contains unsupported iframe content")

            if tag.name == "style":
                cls._reject_css_resources(tag.get_text())
            if tag.name == "meta" and tag.get("http-equiv", "").lower() == "refresh":
                cls._reject("HTML contains unsupported redirect")

    @classmethod
    def _reject_css_resources(cls, css_text):
        if cls._CSS_IMPORT_RE.search(str(css_text)):
            cls._reject("HTML contains stylesheet import")
        for match in cls._CSS_URL_RE.finditer(str(css_text)):
            cls._reject_css_url(next(value for value in match.groups() if value is not None))

    @classmethod
    def _reject_resource_url(cls, tag_name, attribute_name, resource):
        if tag_name == "img" and attribute_name == "srcset":
            if cls._is_safe_data_srcset(resource):
                return
            cls._reject("HTML contains external resource")

        normalized = cls._normalize_url(resource)
        if not normalized or normalized.startswith("#"):
            return
        if (
            (tag_name, attribute_name) in cls._IMAGE_DATA_ATTRIBUTES
            and cls._SAFE_DATA_IMAGE_RE.match(normalized)
        ):
            return
        cls._reject("HTML contains external resource")

    @classmethod
    def _reject_css_url(cls, resource):
        normalized = cls._normalize_url(resource)
        if (
            normalized
            and not normalized.startswith("#")
            and not cls._SAFE_DATA_IMAGE_RE.match(normalized)
        ):
            cls._reject("HTML contains external resource")

    @classmethod
    def _reject_navigation_url(cls, resource):
        normalized = cls._normalize_url(resource)
        if not normalized or normalized.startswith("#"):
            return
        if normalized.startswith(("http:", "https:", "mailto:")):
            return
        cls._reject("HTML contains unsafe navigation")

    @classmethod
    def _is_svg_url_attribute(cls, tag, attribute_name):
        return (
            attribute_name in ("href", "xlink:href")
            and tag.find_parent("svg") is not None
        )

    @classmethod
    def _is_safe_data_srcset(cls, resource):
        parts = str(resource).strip().lower().rsplit(None, 1)
        return (
            len(parts) == 2
            and parts[1] == "1x"
            and cls._SAFE_DATA_IMAGE_RE.match(parts[0]) is not None
        )

    @classmethod
    def _normalize_url(cls, resource):
        return cls._ASCII_CONTROL_RE.sub("", str(resource)).lower()

    @classmethod
    def _reject_event_attributes(cls, document):
        for tag in document.find_all(True):
            for attribute_name in tag.attrs:
                if attribute_name.lower().startswith("on"):
                    cls._reject("HTML contains inline event handler")

    @staticmethod
    def _reject(message):
        raise ReportEngineError("HTML_ASSEMBLY_INVALID", message)
