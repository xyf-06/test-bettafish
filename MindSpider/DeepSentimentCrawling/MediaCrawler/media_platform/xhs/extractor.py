# -*- coding: utf-8 -*-
# Copyright (c) 2025 relakkes@gmail.com
#
# This file is part of MediaCrawler project.
# Repository: https://github.com/NanmiCoder/MediaCrawler/blob/main/media_platform/xhs/extractor.py
# GitHub: https://github.com/NanmiCoder
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1
#

# 声明：本代码仅供学习和研究目的使用。使用者应遵守以下原则：
# 1. 不得用于任何商业用途。
# 2. 使用时应遵守目标平台的使用条款和robots.txt规则。
# 3. 不得进行大规模爬取或对平台造成运营干扰。
# 4. 应合理控制请求频率，避免给目标平台带来不必要的负担。
# 5. 不得用于任何非法或不当的用途。
#
# 详细许可条款请参阅项目根目录下的LICENSE文件。
# 使用本代码即表示您同意遵守上述原则和LICENSE中的所有条款。

import json
import re
from typing import Dict, Optional

import humps


class XiaoHongShuExtractor:
    def __init__(self):
        pass

    @staticmethod
    def _extract_initial_state_literal(html: str) -> Optional[str]:
        marker = "window.__INITIAL_STATE__"
        marker_index = html.find(marker)
        if marker_index < 0:
            return None

        equals_index = html.find("=", marker_index + len(marker))
        if equals_index < 0:
            return None

        start_index = html.find("{", equals_index + 1)
        if start_index < 0:
            return None

        depth = 0
        quote_char = ""
        escaped = False
        for index in range(start_index, len(html)):
            char = html[index]
            if quote_char:
                if escaped:
                    escaped = False
                    continue
                if char == "\\":
                    escaped = True
                    continue
                if char == quote_char:
                    quote_char = ""
                continue

            if char in ("'", '"'):
                quote_char = char
                continue
            if char == "{":
                depth += 1
                continue
            if char == "}":
                depth -= 1
                if depth == 0:
                    return html[start_index : index + 1]
        return None

    @staticmethod
    def _clean_initial_state_literal(state: str) -> str:
        cleaned = re.sub(r"(?<=[:\[,])\s*undefined\b", "null", state)
        cleaned = re.sub(r"(?<=[:\[,])\s*(?:NaN|-?Infinity)\b", "null", cleaned)
        cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
        return cleaned

    def extract_note_detail_from_html(self, note_id: str, html: str) -> Optional[Dict]:
        """Extract note details from HTML

        Args:
            html (str): HTML string

        Returns:
            Dict: Note details dictionary
        """
        if "noteDetailMap" not in html:
            # Either a CAPTCHA appeared or the note doesn't exist
            return None

        state = self._extract_initial_state_literal(html)
        if not state or state == "{}":
            return None

        note_dict = humps.decamelize(
            json.loads(self._clean_initial_state_literal(state), strict=False)
        )
        try:
            return note_dict["note"]["note_detail_map"][note_id]["note"]
        except (KeyError, TypeError):
            return None
        return None

    def extract_creator_info_from_html(self, html: str) -> Optional[Dict]:
        """Extract user information from HTML

        Args:
            html (str): HTML string

        Returns:
            Dict: User information dictionary
        """
        match = re.search(
            r"<script>window.__INITIAL_STATE__=(.+)<\/script>", html, re.M
        )
        if match is None:
            return None
        info = json.loads(match.group(1).replace(":undefined", ":null"), strict=False)
        if info is None:
            return None
        return info.get("user").get("userPageData")
