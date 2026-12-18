"""A small Markdown → XHTML converter for exports, with no dependencies.

It covers what the bible, the brief, story drafts and DECISIONS.md use: ATX headings, paragraphs,
bullet and numbered lists (nested by indentation), block quotes, fenced code, horizontal rules,
pipe tables, and inline **bold**, *italic*, ~~struck~~, `code` and [links](url). The output is
well-formed XHTML (EPUB needs that). Raw HTML in the text is escaped, never passed through: it
comes from AI agents. Link targets other than http(s), mailto and in-document anchors are dropped.
"""

from __future__ import annotations

import re
from html import escape

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t#]*$")
_HR = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([\w+-]*)")
_ITEM = re.compile(r"^( *)([-*+]|\d{1,9}[.)])[ \t]+(.*)$")
_QUOTE = re.compile(r"^ {0,3}> ?(.*)$")
_TABLE_SEP = re.compile(r"^ *\|? *:?-{2,}:? *(\| *:?-{2,}:? *)*\|? *$")
_SAFE_URL = re.compile(r"^(https?://|mailto:|#)", re.I)


def slugify(text: str) -> str:
    s = re.sub(r"[^\w\s-]", "", text.lower(), flags=re.UNICODE)
    return re.sub(r"[\s_-]+", "-", s).strip("-") or "section"


# --- inline ------------------------------------------------------------------------------------

_CODE_SPAN = re.compile(r"(`+)(.+?)\1")
_LINK = re.compile(r"!?\[([^\]]*)\]\(([^)\s]*)(?:\s+\"[^\"]*\")?\)")
_STRONG = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_EM = re.compile(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?!\*)|(?<![\w_])_(?=\S)(.+?)(?<=\S)_(?!\w)")
_STRIKE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")


def inline(text: str) -> str:
    """One line (or a paragraph's joined lines) of Markdown → XHTML."""
    slots: list[str] = []

    def keep(html: str) -> str:
        slots.append(html)
        return f"\x00{len(slots) - 1}\x00"

    text = _CODE_SPAN.sub(lambda m: keep(f"<code>{escape(m.group(2).strip(), quote=False)}</code>"), text)

    def link(m: re.Match) -> str:
        label, url = m.group(1), m.group(2)
        if m.group(0).startswith("!"):  # images are not exported: keep their description
            return keep(escape(label, quote=False))
        inner = inline(label)
        if not _SAFE_URL.match(url):
            return keep(inner)
        return keep(f'<a href="{escape(url, quote=True)}">{inner}</a>')

    text = _LINK.sub(link, text)
    text = escape(text, quote=False)
    text = _STRONG.sub(lambda m: f"<strong>{m.group(2)}</strong>", text)
    text = _EM.sub(lambda m: f"<em>{m.group(1) or m.group(2)}</em>", text)
    text = _STRIKE.sub(lambda m: f"<del>{m.group(1)}</del>", text)
    text = re.sub(r"(?: {2,}|\\)\n", "<br/>\n", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: slots[int(m.group(1))], text)


# --- blocks ------------------------------------------------------------------------------------

def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


def _starts_block(line: str) -> bool:
    return bool(_HEADING.match(line) or _HR.match(line) or _FENCE.match(line) or _QUOTE.match(line)
                or _ITEM.match(line))


class _Converter:
    def __init__(self, heading_ids: bool, prefix: str):
        self.heading_ids, self.prefix = heading_ids, prefix
        self.ids: dict[str, int] = {}
        self.headings: list[tuple[int, str, str]] = []  # (level, text, id)

    def heading_id(self, text: str) -> str:
        base = self.prefix + slugify(text)
        n = self.ids.get(base, 0)
        self.ids[base] = n + 1
        return base if n == 0 else f"{base}-{n + 1}"

    def blocks(self, lines: list[str]) -> list[str]:
        out: list[str] = []
        i = 0
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            if m := _FENCE.match(line):
                fence, lang = m.group(1), m.group(2)
                body = []
                i += 1
                while i < len(lines) and not lines[i].lstrip().startswith(fence):
                    body.append(lines[i])
                    i += 1
                i += 1
                cls = f' class="language-{escape(lang)}"' if lang else ""
                out.append(f"<pre><code{cls}>{escape(chr(10).join(body), quote=False)}</code></pre>")
                continue
            if m := _HEADING.match(line):
                level, text = len(m.group(1)), m.group(2)
                hid = self.heading_id(text)
                self.headings.append((level, text, hid))
                attr = f' id="{hid}"' if self.heading_ids else ""
                out.append(f"<h{level}{attr}>{inline(text)}</h{level}>")
                i += 1
                continue
            if _HR.match(line):
                out.append("<hr/>")
                i += 1
                continue
            if _QUOTE.match(line):
                body = []
                while i < len(lines) and (q := _QUOTE.match(lines[i])):
                    body.append(q.group(1))
                    i += 1
                out.append("<blockquote>" + "".join(self.blocks(body)) + "</blockquote>")
                continue
            if _ITEM.match(line):
                i = self.list_block(lines, i, out)
                continue
            if "|" in line and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
                i = self.table(lines, i, out)
                continue
            para = []
            while i < len(lines) and lines[i].strip() and not (para and _starts_block(lines[i])):
                para.append(lines[i].strip() if not lines[i].endswith("  ") else lines[i].lstrip())
                i += 1
            out.append("<p>" + inline("\n".join(para)) + "</p>")
        return out

    def list_block(self, lines: list[str], i: int, out: list[str]) -> int:
        first = _ITEM.match(lines[i])
        indent = len(first.group(1))
        ordered = first.group(2)[0].isdigit()
        tag = "ol" if ordered else "ul"
        start = int(first.group(2)[:-1]) if ordered else 1
        items: list[list[str]] = []
        while i < len(lines):
            line = lines[i]
            m = _ITEM.match(line)
            if m and len(m.group(1)) == indent and m.group(2)[0].isdigit() == ordered:
                items.append([m.group(3)])
                i += 1
                continue
            if not line.strip():
                # a blank line ends the list unless the next line continues it
                nxt = lines[i + 1] if i + 1 < len(lines) else ""
                nm = _ITEM.match(nxt)
                if (nm and len(nm.group(1)) >= indent) or (nxt.startswith(" " * (indent + 2)) and nxt.strip()):
                    items[-1].append("")
                    i += 1
                    continue
                break
            lead = len(line) - len(line.lstrip(" "))
            if lead > indent or (not m and not _starts_block(line)):
                items[-1].append(line[min(lead, indent + 2):] if lead > indent else line.strip())
                i += 1
                continue
            break
        attr = f' start="{start}"' if ordered and start != 1 else ""
        html = [f"<{tag}{attr}>"]
        for body in items:
            if len(body) == 1 or not any(b.strip() for b in body[1:]):
                html.append(f"<li>{inline(body[0])}</li>")
                continue
            # the first line is the item's text; the rest (nested lists, more text) are blocks
            head, rest = body[0], body[1:]
            j = 0
            while j < len(rest) and rest[j].strip() and not _starts_block(rest[j]):
                head += "\n" + rest[j].strip()
                j += 1
            html.append(f"<li>{inline(head)}{''.join(self.blocks(rest[j:]))}</li>")
        html.append(f"</{tag}>")
        out.append("".join(html))
        return i

    def table(self, lines: list[str], i: int, out: list[str]) -> int:
        head = _cells(lines[i])
        aligns = []
        for c in _cells(lines[i + 1]):
            left, right = c.startswith(":"), c.endswith(":")
            aligns.append("center" if left and right else "right" if right else "left" if left else "")
        i += 2
        rows = []
        while i < len(lines) and "|" in lines[i] and lines[i].strip():
            rows.append(_cells(lines[i]))
            i += 1

        def cell(tag: str, text: str, n: int) -> str:
            a = aligns[n] if n < len(aligns) else ""
            style = f' style="text-align:{a}"' if a else ""
            return f"<{tag}{style}>{inline(text)}</{tag}>"

        html = ["<table><thead><tr>", *(cell("th", c, n) for n, c in enumerate(head)), "</tr></thead><tbody>"]
        for r in rows:
            r = (r + [""] * len(head))[:len(head)]
            html += ["<tr>", *(cell("td", c, n) for n, c in enumerate(r)), "</tr>"]
        html.append("</tbody></table>")
        out.append("".join(html))
        return i


def to_html(markdown: str, heading_ids: bool = True, prefix: str = "") -> tuple[str, list[tuple[int, str, str]]]:
    """Markdown → (XHTML body fragment, the headings as (level, text, id)). `prefix` starts every
    heading id, to keep them unique when several documents share one page."""
    conv = _Converter(heading_ids, prefix)
    lines = markdown.replace("\r\n", "\n").replace("\t", "    ").split("\n")
    return "\n".join(conv.blocks(lines)), conv.headings
