"""Fitting replies into chat messages: splitting long ones and Telegram's HTML."""

from __future__ import annotations

import html
import re

FENCE = re.compile(r"^\s*```")


def split_message(text: str, limit: int) -> list[str]:
    """Split text into pieces of at most `limit` characters, at paragraph or line breaks where
    possible. A code block cut in two is closed at the end of one piece and reopened in the next."""
    text = text.strip()
    if not text:
        return []
    pieces: list[str] = []
    current: list[str] = []
    size = 0
    fence = ""  # the opening line of the code block we're inside, if any
    budget = limit - 8  # room to close a code block

    def flush() -> None:
        nonlocal current, size
        if current:
            body = "\n".join(current).strip("\n")
            if fence:
                body += "\n```"
            if body.strip():
                pieces.append(body)
        current, size = ([fence] if fence else []), (len(fence) + 1 if fence else 0)

    for line in text.split("\n"):
        while len(line) > budget - len(fence) - 1:  # one very long line: hard cut
            room = budget - size - 1
            if room < 40:
                flush()
                room = budget - size - 1
            current.append(line[:room])
            size += room + 1
            line = line[room:]
            flush()
        if size + len(line) + 1 > budget:
            # Prefer to break at the last blank line of this piece.
            cut = max((i for i, ln in enumerate(current) if not ln.strip() and i > 0), default=None)
            if cut is not None and not fence and cut > len(current) // 3:
                rest = current[cut + 1:]
                current = current[:cut]
                flush()
                current, size = rest, sum(len(ln) + 1 for ln in rest)
            else:
                flush()
        current.append(line)
        size += len(line) + 1
        if FENCE.match(line):
            fence = "" if fence else line.strip()
    if fence:
        fence = ""  # an unclosed block at the very end stays as it was written
    body = "\n".join(current).strip("\n")
    if body.strip() and body.strip() != "```":
        pieces.append(body)
    return pieces


_INLINE = re.compile(
    r"(`[^`\n]+`)"                                  # inline code
    r"|(\[[^\]\n]+\]\((?:https?|mailto):[^)\s]+\))"  # [text](link)
    r"|(\*\*[^*\n]+\*\*|__[^_\n]+__)"               # bold
    r"|((?<![\w*])\*[^*\s][^*\n]*\*(?![\w*])|(?<![\w_])_[^_\s][^_\n]*_(?![\w_]))"  # italic
    r"|(~~[^~\n]+~~)"                               # strikethrough
)


def _inline(text: str) -> str:
    out: list[str] = []
    pos = 0
    for m in _INLINE.finditer(text):
        out.append(html.escape(text[pos:m.start()], quote=False))
        code, link, bold, italic, strike = m.groups()
        if code:
            out.append(f"<code>{html.escape(code[1:-1], quote=False)}</code>")
        elif link:
            label, url = link[1:].split("](", 1)
            out.append(f'<a href="{html.escape(url[:-1])}">{_inline(label)}</a>')
        elif bold:
            out.append(f"<b>{_inline(bold[2:-2])}</b>")
        elif italic:
            out.append(f"<i>{_inline(italic[1:-1])}</i>")
        elif strike:
            out.append(f"<s>{_inline(strike[2:-2])}</s>")
        pos = m.end()
    out.append(html.escape(text[pos:], quote=False))
    return "".join(out)


def telegram_html(text: str) -> str:
    """Markdown as Telegram's small HTML subset: bold, italic, code, links and code blocks.
    Headings become bold lines, list dashes become bullets and tables are shown as code."""
    out: list[str] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if FENCE.match(line):
            lang = line.strip()[3:].strip()
            body: list[str] = []
            i += 1
            while i < len(lines) and not FENCE.match(lines[i]):
                body.append(lines[i])
                i += 1
            i += 1  # the closing fence
            code = html.escape("\n".join(body), quote=False)
            cls = f' class="language-{html.escape(lang)}"' if re.fullmatch(r"[\w+#.-]{1,20}", lang) else ""
            out.append(f"<pre><code{cls}>{code}</code></pre>")
            continue
        if line.lstrip().startswith("|") and line.rstrip().endswith("|"):
            table: list[str] = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                if not re.fullmatch(r"\s*\|[\s:|-]+\|\s*", lines[i]):
                    table.append(lines[i].strip())
                i += 1
            out.append("<pre>" + html.escape("\n".join(table), quote=False) + "</pre>")
            continue
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.*)$", line)
        bullet = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
        if heading:
            out.append(f"<b>{_inline(heading.group(1))}</b>")
        elif bullet:
            out.append(f"{bullet.group(1)}• {_inline(bullet.group(2))}")
        elif re.fullmatch(r"\s*(-{3,}|\*{3,}|_{3,})\s*", line):
            out.append("")
        else:
            out.append(_inline(line))
        i += 1
    return "\n".join(out).strip()
