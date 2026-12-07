"""把模型返回的 Markdown 渲染进 tkinter Text。

只做"看得懂"这一层，不追求完整 CommonMark：

* 标题 `# / ## / ###` → 大一号粗体
* 无序列表 `- / * / ·`、有序列表 `1.` → 行首换成 ·，缩进对齐
* 引用 `>` → 灰字 + 左侧缩进
* 代码块 ``` ``` ``` → 等宽 + 浅底
* 行内 `**粗体**`、`` `代码` ``、`[文字](链接)` → 对应 tag
* 表格 `| a | b |` → 等宽显示（不画边框，Tk 里画表格不划算）

流式输出时不渲染（半截 Markdown 会闪），只在结束时整段重排 —— 见 ChatPage._finish_reply。
``parse`` 是纯函数，单测不用开窗口。
"""

from __future__ import annotations

import re
import tkinter as tk
from typing import Dict, List, Tuple

#: 行内标记：**粗体**、`代码`、[文字](url)
INLINE = re.compile(r"(\*\*.+?\*\*|`[^`\n]+`|\[[^\]\n]+\]\([^)\s]+\))")
HEADING = re.compile(r"^(#{1,4})\s+(.*)$")
BULLET = re.compile(r"^(\s*)[-*·•]\s+(.*)$")
ORDERED = re.compile(r"^(\s*)\d+[.、)]\s+(.*)$")
QUOTE = re.compile(r"^>\s?(.*)$")
FENCE = re.compile(r"^```")
TABLE = re.compile(r"^\s*\|.*\|\s*$")
HR = re.compile(r"^\s*([-*_])\1{2,}\s*$")

BULLET_CHAR = "· "
Segment = Tuple[str, str]


def _inline_segments(line: str, base_tag: str) -> List[Segment]:
    """切出 (文本, tag) 片段；普通文本用 base_tag。"""
    parts: List[Segment] = []
    for piece in INLINE.split(line):
        if not piece:
            continue
        if piece.startswith("**") and piece.endswith("**") and len(piece) > 4:
            parts.append((piece[2:-2], "bold"))
        elif piece.startswith("`") and piece.endswith("`") and len(piece) > 2:
            parts.append((piece[1:-1], "code"))
        elif piece.startswith("[") and "](" in piece and piece.endswith(")"):
            label, _, url = piece[1:-1].partition("](")
            parts.append((label, "link"))
            parts.append((f"（{url}）", "link_url"))
        else:
            parts.append((piece, base_tag))
    return parts


def parse(markdown: str, *, base_tag: str = "assistant") -> List[Segment]:
    """Markdown → [(文本片段, tag)]，供 Text.insert 顺序写入。"""
    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: List[Segment] = []
    in_fence = False
    fence_lines: List[str] = []

    def flush_fence() -> None:
        if fence_lines:
            out.append(("\n".join(fence_lines) + "\n", "codeblock"))
            fence_lines.clear()

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()

        if FENCE.match(stripped):
            if in_fence:
                flush_fence()
                in_fence = False
            else:
                in_fence = True
            continue
        if in_fence:
            fence_lines.append(line)
            continue

        if not stripped:
            out.append(("\n", base_tag))
            continue

        heading = HEADING.match(line)
        if heading:
            out.append((heading.group(2).strip() + "\n",
                        f"h{min(len(heading.group(1)), 4)}"))
            continue

        if HR.match(line):
            out.append(("─" * 28 + "\n", "hr"))
            continue

        quote = QUOTE.match(line)
        if quote:
            out.append((quote.group(1) + "\n", "quote"))
            continue

        bullet = BULLET.match(line)
        if bullet:
            indent = "  " * (len(bullet.group(1).expandtabs(4)) // 2)
            out.append((f"{indent}{BULLET_CHAR}", "bullet"))
            out.extend(_inline_segments(bullet.group(2), base_tag))
            out.append(("\n", base_tag))
            continue

        ordered = ORDERED.match(line)
        if ordered:
            indent = "  " * (len(ordered.group(1).expandtabs(4)) // 2)
            number = re.match(r"\s*(\d+)", line)
            out.append((f"{indent}{number.group(1) if number else '1'}. ", "bullet"))
            out.extend(_inline_segments(ordered.group(2), base_tag))
            out.append(("\n", base_tag))
            continue

        if TABLE.match(line):
            out.append((stripped + "\n", "table"))
            continue

        out.extend(_inline_segments(line, base_tag))
        out.append(("\n", base_tag))

    if in_fence:
        flush_fence()
    return out


def render_markdown(
    widget: tk.Text,
    markdown: str,
    *,
    base_tag: str = "assistant",
    clear_from: str | None = None,
) -> None:
    """把 ``markdown`` 写进 ``widget``；给了 ``clear_from`` 就先删到末尾。"""
    widget.configure(state="normal")
    if clear_from is not None:
        widget.delete(clear_from, "end-1c")
    for piece, tag in parse(markdown, base_tag=base_tag):
        widget.insert("end", piece, tag)
    widget.configure(state="disabled")


def configure_tags(widget: tk.Text, palette: Dict[str, str]) -> None:
    """按当前配色重设所有渲染 tag（切主题时调用）。"""
    text = palette["text"]
    muted = palette["muted"]
    card_alt = palette["card_alt"]
    accent = palette["accent"]
    widget.configure(bg=palette["card"], fg=text)
    widget.tag_configure("user", foreground=accent, font=palette["font_h2"])
    widget.tag_configure("assistant", foreground=text, font=palette["font_body"])
    widget.tag_configure("meta", foreground=muted, font=palette["font_tiny"])
    widget.tag_configure("cite", foreground=palette["amber"], font=palette["font_tiny"])
    widget.tag_configure("h1", foreground=text, font=palette["font_h1"], spacing1=6, spacing3=4)
    widget.tag_configure("h2", foreground=text, font=palette["font_h2"], spacing1=4, spacing3=2)
    widget.tag_configure("h3", foreground=text, font=palette["font_body"], spacing1=2)
    widget.tag_configure("h4", foreground=muted, font=palette["font_body"])
    widget.tag_configure("bold", foreground=text, font=palette["font_h2"])
    widget.tag_configure("code", foreground=accent, background=card_alt,
                         font=palette["font_mono"])
    widget.tag_configure("codeblock", foreground=text, background=card_alt,
                         font=palette["font_mono"], lmargin1=10, lmargin2=10,
                         spacing1=4, spacing3=4)
    widget.tag_configure("quote", foreground=muted, lmargin1=14, lmargin2=14)
    widget.tag_configure("bullet", foreground=text, lmargin1=8, lmargin2=20)
    widget.tag_configure("table", foreground=text, font=palette["font_mono"])
    widget.tag_configure("link", foreground=accent, underline=True)
    widget.tag_configure("link_url", foreground=muted, font=palette["font_tiny"])
    widget.tag_configure("hr", foreground=palette["border"], justify="center")
