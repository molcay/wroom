"""`wr export`: the project as one document, to read, share or print.

    wr export                           # Markdown, print-ready HTML and EPUB of the bible, story and decisions
    wr export --format epub             # only the EPUB
    wr export --parts brief,bible       # choose what goes in (brief, bible, story, decisions)
    wr export --format pdf              # PDF through pandoc, if it is installed

Written to <home>/exports/<project>/<project>-<date>.<ext> (or -o <folder>). Everything is made
here, with the standard library: Markdown (one merged file, with a title block pandoc reads),
HTML (one page, styled for printing: the browser's Print → Save as PDF makes the PDF) and EPUB 3
(zipped XHTML). Only PDF needs an outside tool: pandoc (and the PDF engine it uses).

Bible chapters still entirely TBD (the template as `wr new` made it) are left out unless
`--include-empty`: an export lists what the room has written, not the empty form.
"""

from __future__ import annotations

import datetime as dt
import io
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from html import escape
from pathlib import Path

from wroom.config import Config
from wroom.mdhtml import to_html

PARTS = ("brief", "bible", "story", "decisions")
DEFAULT_PARTS = ("bible", "story", "decisions")
FORMATS = ("md", "html", "epub", "pdf")
DEFAULT_FORMATS = ("md", "html", "epub")
SKIP_FILES = {"README.md", "CHANGELOG.md"}
PANDOC_TIMEOUT = 300.0

_TBD = re.compile(r"^[-*\s]*(TBD|TODO)\.?\s*$", re.I)
_H1 = re.compile(r"^#[ \t]+(.+?)[ \t#]*$", re.M)
_TAGS = re.compile(r"<[^>]+>")


class ExportError(Exception):
    pass


@dataclass
class Chapter:
    title: str
    markdown: str
    part: str
    source: str  # the file it came from, relative to the project


@dataclass
class Book:
    title: str
    subtitle: str
    date: str
    chapters: list[Chapter]
    skipped: list[str]      # empty bible chapters left out
    identifier: str


# --- gathering -----------------------------------------------------------------------------------

def is_empty(markdown: str) -> bool:
    """Only headings, quotes (the "Status: empty" note) and TBD lines: nothing written yet."""
    body = [line for line in markdown.splitlines()
            if line.strip() and not line.lstrip().startswith(("#", ">", "<!--", "-->"))]
    return all(_TBD.match(line) for line in body)


def _chapter(path: Path, part: str, project: Path) -> Chapter:
    text = path.read_text(encoding="utf-8").strip() + "\n"
    m = _H1.search(text)
    title = m.group(1).strip() if m else path.stem.replace("-", " ").strip().capitalize()
    if not m:
        text = f"# {title}\n\n{text}"
    return Chapter(title, text, part, path.relative_to(project).as_posix())


def _decisions(cfg: Config) -> Chapter | None:
    from wroom.decisions import parse_decisions
    if not cfg.decisions_file.exists():
        return None
    found = [d for d in parse_decisions(cfg.decisions_file.read_text(encoding="utf-8")) if d.status == "active"]
    if not found:
        return None
    lines = ["# Decisions", "", "The locked decisions in force (canon), in the order they were made.", ""]
    lines += [f"- **{d.id}** ({d.date}): {d.text}" for d in found]
    return Chapter("Decisions", "\n".join(lines) + "\n", "decisions", "DECISIONS.md")


def gather(cfg: Config, parts: tuple[str, ...] = DEFAULT_PARTS, include_empty: bool = False,
           today: dt.date | None = None) -> Book:
    from wroom.home import read_project

    unknown = [p for p in parts if p not in PARTS]
    if unknown or not parts:
        raise ExportError(f"--parts takes {', '.join(PARTS)}, got {', '.join(unknown) or 'nothing'}")
    project = cfg.project_dir
    chapters: list[Chapter] = []
    skipped: list[str] = []
    for part in PARTS:  # always in this order, whatever order --parts gives
        if part not in parts:
            continue
        if part == "brief" and cfg.brief_file.exists():
            chapters.append(_chapter(cfg.brief_file, part, project))
        elif part in ("bible", "story"):
            folder = project / part
            for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
                if path.name in SKIP_FILES:
                    continue
                ch = _chapter(path, part, project)
                if part == "bible" and not include_empty and is_empty(ch.markdown):
                    skipped.append(ch.source)
                    continue
                chapters.append(ch)
        elif part == "decisions" and (ch := _decisions(cfg)):
            chapters.append(ch)
    if not chapters:
        hint = " (every bible chapter is still TBD: run wr bible, or pass --include-empty)" if skipped else ""
        raise ExportError(f"Nothing to export in {', '.join(parts)}{hint}.")
    name = read_project(cfg.home, cfg.project).name
    noun = cfg.type.noun
    return Book(title=name, subtitle=f"The {noun}'s bible" if "bible" in parts else f"A {noun} in the making",
                date=(today or dt.date.today()).isoformat(), chapters=chapters, skipped=skipped,
                identifier=f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'wroom:{cfg.project}:{name}')}")


# --- Markdown ------------------------------------------------------------------------------------

def _yaml(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_markdown(book: Book) -> str:
    head = f"---\ntitle: {_yaml(book.title)}\nsubtitle: {_yaml(book.subtitle)}\ndate: {_yaml(book.date)}\nlang: en\n---\n"
    return head + "".join("\n" + ch.markdown.rstrip("\n") + "\n" for ch in book.chapters)


# --- HTML ----------------------------------------------------------------------------------------

CSS = """
body { font: 11.5pt/1.55 Georgia, "Iowan Old Style", "Times New Roman", serif; color: #1d1b18; max-width: 42em;
       margin: 2em auto; padding: 0 1.2em; }
h1, h2, h3, h4 { font-family: "Avenir Next", "Helvetica Neue", Arial, sans-serif; line-height: 1.25; }
h1 { font-size: 1.9em; margin: 0 0 .8em; } h2 { font-size: 1.3em; margin: 1.6em 0 .5em; }
h3 { font-size: 1.1em; margin: 1.3em 0 .4em; }
blockquote { margin: 1em 0; padding: .2em 1em; border-left: 3px solid #c9c2b6; color: #5d574e; }
code { font: .9em ui-monospace, Menlo, monospace; background: #f3f0ea; padding: 0 .2em; border-radius: 3px; }
pre { background: #f3f0ea; padding: .8em 1em; border-radius: 6px; overflow-x: auto; white-space: pre-wrap; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; margin: 1em 0; } th, td { border: 1px solid #d9d3c9; padding: .3em .6em; vertical-align: top; }
th { background: #f3f0ea; } hr { border: 0; border-top: 1px solid #d9d3c9; margin: 2em 0; }
a { color: #8a4b12; } del { color: #8b857c; }
.title { text-align: center; padding: 28vh 0 0; min-height: 60vh; }
.title h1 { font-size: 2.6em; margin-bottom: .3em; } .title p { color: #5d574e; margin: .3em 0; }
nav.toc ol { list-style: none; padding-left: 0; } nav.toc ol ol { padding-left: 1.4em; font-size: .95em; }
nav.toc li { margin: .25em 0; } nav.toc a { text-decoration: none; color: inherit; }
.part { color: #8b857c; font: 600 .75em "Avenir Next", Arial, sans-serif; letter-spacing: .08em; text-transform: uppercase; }
.chapter, nav.toc { break-before: page; }
.print-hint { font: 13px system-ui, sans-serif; background: #fff6e0; border: 1px solid #ecd9a5; padding: .6em .9em;
              border-radius: 6px; }
@page { size: A4; margin: 22mm 20mm 24mm; }
@media print { body { max-width: none; margin: 0; padding: 0; } .print-hint { display: none; }
               a { color: inherit; text-decoration: none; } h1, h2, h3 { break-after: avoid; } tr, pre { break-inside: avoid; } }
"""

PART_NAMES = {"brief": "Brief", "bible": "Bible", "story": "Story", "decisions": "Canon"}


def _text(html: str) -> str:
    return _TAGS.sub("", html)


def _toc_items(entries: list[tuple[str, str, list[tuple[str, str]]]]) -> str:
    """[(href, title, [(href, subtitle)…])…] → nested <ol>."""
    out = ["<ol>"]
    for href, title, subs in entries:
        inner = "".join(f'<li><a href="{escape(h)}">{escape(t)}</a></li>' for h, t in subs)
        out.append(f'<li><a href="{escape(href)}">{escape(title)}</a>' + (f"<ol>{inner}</ol>" if inner else "") + "</li>")
    out.append("</ol>")
    return "".join(out)


def _chapter_html(ch: Chapter, prefix: str) -> tuple[str, list[tuple[int, str, str]]]:
    from wroom.mdhtml import inline
    body, headings = to_html(ch.markdown, prefix=prefix)
    return body, [(level, _text(inline(text)), hid) for level, text, hid in headings]


def render_html(book: Book) -> str:
    sections, toc = [], []
    for n, ch in enumerate(book.chapters, 1):
        body, headings = _chapter_html(ch, f"c{n}-")
        top = next((h for h in headings if h[0] == 1), None)
        href = f"#{top[2]}" if top else f"#c{n}"
        toc.append((href, top[1] if top else ch.title, [(f"#{hid}", t) for level, t, hid in headings if level == 2]))
        sections.append(f'<section class="chapter" id="c{n}"><p class="part">{PART_NAMES[ch.part]}</p>\n{body}\n</section>')
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{escape(book.title)}</title><style>{CSS}</style></head>
<body>
<p class="print-hint">To make a PDF: print this page (⌘P / Ctrl+P) and choose <b>Save as PDF</b>.</p>
<header class="title"><h1>{escape(book.title)}</h1><p>{escape(book.subtitle)}</p><p>{escape(book.date)}</p></header>
<nav class="toc"><h2>Contents</h2>{_toc_items(toc)}</nav>
{chr(10).join(sections)}
</body></html>
"""


# --- EPUB ----------------------------------------------------------------------------------------

def _xhtml(title: str, body: str, css: bool = True) -> str:
    link = '<link rel="stylesheet" type="text/css" href="style.css"/>' if css else ""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en" lang="en">
<head><meta charset="utf-8"/><title>{escape(title)}</title>{link}</head>
<body>
{body}
</body></html>
"""


CONTAINER = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""

EPUB_CSS = CSS.replace("max-width: 42em;", "").replace(".chapter, nav.toc { break-before: page; }", "") + \
    "\n.title { padding-top: 30%; min-height: 0; }\n"


def render_epub(book: Book, now: dt.datetime | None = None) -> bytes:
    now = now or dt.datetime.now(dt.UTC)
    files: list[tuple[str, str, str]] = []  # (name in OEBPS/, id, content)
    title_body = f'<section class="title" epub:type="titlepage"><h1>{escape(book.title)}</h1>' \
                 f"<p>{escape(book.subtitle)}</p><p>{escape(book.date)}</p></section>"
    files.append(("title.xhtml", "title", _xhtml(book.title, title_body)))
    toc = []
    for n, ch in enumerate(book.chapters, 1):
        body, headings = _chapter_html(ch, "")
        name = f"chapter-{n:02d}.xhtml"
        top = next((h for h in headings if h[0] == 1), None)
        toc.append((name + (f"#{top[2]}" if top else ""), top[1] if top else ch.title,
                    [(f"{name}#{hid}", t) for level, t, hid in headings if level == 2]))
        files.append((name, f"c{n:02d}", _xhtml(ch.title, f'<section epub:type="chapter">\n{body}\n</section>')))

    nav = _xhtml("Contents", f'<nav epub:type="toc" id="toc"><h1>Contents</h1>{_toc_items(toc)}</nav>')
    ncx_points = "".join(
        f'<navPoint id="np{n}" playOrder="{n}"><navLabel><text>{escape(title)}</text></navLabel>'
        f'<content src="{escape(href)}"/></navPoint>' for n, (href, title, _) in enumerate(toc, 1))
    ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head><meta name="dtb:uid" content="{escape(book.identifier)}"/></head>
<docTitle><text>{escape(book.title)}</text></docTitle><navMap>{ncx_points}</navMap></ncx>
"""
    manifest = ['<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                '<item id="css" href="style.css" media-type="text/css"/>']
    manifest += [f'<item id="{fid}" href="{name}" media-type="application/xhtml+xml"/>' for name, fid, _ in files]
    spine = "".join(f'<itemref idref="{fid}"/>' for _, fid, _ in files)
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="en">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="bookid">{escape(book.identifier)}</dc:identifier>
<dc:title>{escape(book.title)}</dc:title>
<dc:language>en</dc:language>
<dc:date>{escape(book.date)}</dc:date>
<meta property="dcterms:modified">{now.strftime("%Y-%m-%dT%H:%M:%SZ")}</meta>
</metadata>
<manifest>{"".join(manifest)}</manifest>
<spine toc="ncx">{spine}</spine>
</package>
"""
    buf = io.BytesIO()
    stamp = now.timetuple()[:6]

    def put(z: zipfile.ZipFile, name: str, data: str, method: int = zipfile.ZIP_DEFLATED) -> None:
        info = zipfile.ZipInfo(name, stamp)
        info.compress_type = method
        z.writestr(info, data)

    with zipfile.ZipFile(buf, "w") as z:
        put(z, "mimetype", "application/epub+zip", zipfile.ZIP_STORED)  # first and uncompressed: the EPUB rule
        put(z, "META-INF/container.xml", CONTAINER)
        put(z, "OEBPS/content.opf", opf)
        put(z, "OEBPS/nav.xhtml", nav)
        put(z, "OEBPS/toc.ncx", ncx)
        put(z, "OEBPS/style.css", EPUB_CSS)
        for name, _, content in files:
            put(z, f"OEBPS/{name}", content)
    return buf.getvalue()


# --- PDF (pandoc) --------------------------------------------------------------------------------

def render_pdf(cfg: Config, book: Book, out: Path) -> None:
    pandoc = shutil.which(cfg.pandoc_bin)
    if not pandoc:
        raise ExportError(f"PDF needs pandoc ('{cfg.pandoc_bin}' not found). Without it: wr export --format html, "
                          "open the .html in a browser, print it and choose Save as PDF.")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "book.md"
        src.write_text(render_markdown(book), encoding="utf-8")
        try:
            r = subprocess.run([pandoc, str(src), "-o", str(out), "--toc", "--standalone"],
                               capture_output=True, text=True, timeout=PANDOC_TIMEOUT, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise ExportError(f"pandoc took longer than {PANDOC_TIMEOUT:.0f} s") from None
    if r.returncode != 0 or not out.exists():
        why = (r.stderr or r.stdout).strip().splitlines()
        raise ExportError("pandoc failed" + (f": {why[-1]}" if why else "") +
                          " (PDF also needs a PDF engine such as LaTeX; or use the HTML's Print → Save as PDF)")


# --- the command ---------------------------------------------------------------------------------

def render(book: Book, fmt: str) -> bytes:
    """md, html or epub, in memory (the web UI serves these directly)."""
    if fmt == "md":
        return render_markdown(book).encode("utf-8")
    if fmt == "html":
        return render_html(book).encode("utf-8")
    if fmt == "epub":
        return render_epub(book)
    raise ExportError(f"--format takes {', '.join(FORMATS)}, got {fmt!r}")


def export_dir(cfg: Config) -> Path:
    return cfg.home / "exports" / cfg.project


def export(cfg: Config, formats: tuple[str, ...] = DEFAULT_FORMATS, parts: tuple[str, ...] = DEFAULT_PARTS,
           out_dir: Path | None = None, include_empty: bool = False, today: dt.date | None = None) -> tuple[Book, list[Path]]:
    bad = [f for f in formats if f not in FORMATS]
    if bad or not formats:
        raise ExportError(f"--format takes {', '.join(FORMATS)} or all, got {', '.join(bad) or 'nothing'}")
    book = gather(cfg, parts, include_empty, today)
    out_dir = out_dir or export_dir(cfg)
    out_dir.mkdir(parents=True, exist_ok=True)
    made = []
    for fmt in dict.fromkeys(formats):
        out = out_dir / f"{cfg.project}-{book.date}.{fmt}"
        if fmt == "pdf":
            render_pdf(cfg, book, out)
        else:
            tmp = out.with_name(f".{out.name}.part")
            tmp.write_bytes(render(book, fmt))
            tmp.replace(out)
        made.append(out)
    return book, made
