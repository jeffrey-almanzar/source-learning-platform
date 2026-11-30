"""HTML helpers shared by adapters (stdlib only)."""

from __future__ import annotations

import html
import re


def text_of(fragment: str) -> str:
    fragment = re.sub(r"<(br|/p|/li|/tr|/td|/th)[^>]*>", " ", fragment)
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def table_rows(fragment: str) -> list[list[str]]:
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", fragment, flags=re.S):
        rows.append([text_of(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, flags=re.S)])
    return rows
