# -*- coding: utf-8 -*-

import pytest

from media_platform.xhs.extractor import XiaoHongShuExtractor


def test_extract_note_detail_handles_script_spacing_semicolon_and_js_values():
    html = """
    <html><body>
      <script>
        window.__INITIAL_STATE__ = {
          "note": {
            "noteDetailMap": {
              "note-1": {
                "note": {
                  "noteId": "note-1",
                  "displayTitle": "星巴克新品",
                  "desc": undefined,
                  "likedCount": NaN,
                }
              }
            }
          }
        };
      </script>
    </body></html>
    """

    detail = XiaoHongShuExtractor().extract_note_detail_from_html("note-1", html)

    assert detail["note_id"] == "note-1"
    assert detail["display_title"] == "星巴克新品"
    assert detail["desc"] is None
    assert detail["liked_count"] is None


def test_extract_note_detail_returns_none_when_initial_state_is_absent():
    html = "<html><body>noteDetailMap appears in unrelated text</body></html>"

    assert XiaoHongShuExtractor().extract_note_detail_from_html("note-1", html) is None
