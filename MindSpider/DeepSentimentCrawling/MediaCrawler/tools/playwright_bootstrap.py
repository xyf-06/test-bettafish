# -*- coding: utf-8 -*-
# Copyright (c) 2025 relakkes@gmail.com
#
# This file is part of MediaCrawler project.
# Repository: https://github.com/NanmiCoder/MediaCrawler/blob/main/tools/playwright_bootstrap.py
# GitHub: https://github.com/NanmiCoder
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1
#

from __future__ import annotations

import os
import shutil
from pathlib import Path


def _candidate_node_paths() -> list[str]:
    candidates: list[str] = []

    node_on_path = shutil.which("node")
    if node_on_path:
        candidates.append(node_on_path)

    if os.name == "nt":
        candidates.extend(
            [
                r"C:\\Program Files\\nodejs\\node.exe",
                r"C:\\Program Files (x86)\\nodejs\\node.exe",
            ]
        )

    return candidates


def configure_playwright_nodejs_path() -> str | None:
    """
    Prefer a system Node.js executable for Playwright when no explicit override
    is already configured.
    """

    existing = os.getenv("PLAYWRIGHT_NODEJS_PATH")
    if existing:
        return existing

    for candidate in _candidate_node_paths():
        if Path(candidate).is_file():
            os.environ["PLAYWRIGHT_NODEJS_PATH"] = candidate
            return candidate

    return None
