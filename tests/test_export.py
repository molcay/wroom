"""`wr export`: gathering the project, and the Markdown, HTML, EPUB and PDF (fake pandoc) outputs."""

from __future__ import annotations

import datetime as dt
import os
import sys
import xml.dom.minidom
import zipfile
from dataclasses import replace

import pytest

from wroom import export
from wroom.decisions import lock_decision, revoke_decision

DAY = dt.date(2026, 12, 18)


@pytest.fixture
def written(config, project_dir):
    """The sample project with two bible chapters and a story draft written, and two decisions (one revoked)."""
    (project_dir / "bible" / "01-world.md").write_text(
        "# World\n\n> Status: draft\n\n## Geography\nThe valley is **narrow**.\n\n## Rules\nTBD\n", encoding="utf-8")
    (project_dir / "bible" / "04-characters.md").write_text(
        "# Characters\n\n## Protagonist\n- Ayla, a smith\n- wants <revenge> & more\n", encoding="utf-8")
    (project_dir / "bible" / "CHANGELOG.md").write_text("# Changelog\n- stuff\n", encoding="utf-8")
    (project_dir / "story" / "synopsis.md").write_text("No heading here, just the story so far.\n", encoding="utf-8")
    lock_decision(config, "The valley has three states.", "x.md")
    lock_decision(config, "Lamp nights run ten minutes.", "x.md")
    revoke_decision(config, "D-002")
    return config


def test_gather_takes_written_chapters_in_order(written):
    book = export.gather(written, today=DAY)
    assert [(c.part, c.source) for c in book.chapters] == [
        ("bible", "bible/01-world.md"), ("bible", "bible/04-characters.md"),
        ("story", "story/synopsis.md"), ("decisions", "DECISIONS.md")]
    assert "bible/00-overview.md" in book.skipped and "bible/01-world.md" not in book.skipped
    assert book.title == "Lantern Coast" and book.date == "2026-12-18" and book.identifier.startswith("urn:uuid:")
    synopsis = book.chapters[2]
    assert synopsis.title == "Synopsis" and synopsis.markdown.startswith("# Synopsis\n")
    decisions = book.chapters[3].markdown
    assert "D-001" in decisions and "D-002" not in decisions  # only what is in force


def test_parts_and_empty_chapters(written):
    book = export.gather(written, ("decisions", "brief"), today=DAY)
    assert [c.part for c in book.chapters] == ["brief", "decisions"]  # always in the book's order
    book = export.gather(written, ("bible",), include_empty=True, today=DAY)
    assert len(book.chapters) == 11 and not book.skipped
    with pytest.raises(export.ExportError, match="takes"):
        export.gather(written, ("bible", "nope"))


def test_nothing_to_export(config):
    with pytest.raises(export.ExportError, match="still TBD"):
        export.gather(config, ("bible",))


def test_is_empty():
    assert export.is_empty("# X\n\n> Status: empty\n\n## A\nTBD\n\n## B\n- TBD.\n")
    assert not export.is_empty("# X\n\n## A\nThe valley.\n")


def test_markdown_has_a_title_block_and_every_chapter(written):
    md = export.render_markdown(export.gather(written, today=DAY))
    assert md.startswith('---\ntitle: "Lantern Coast"\n') and 'date: "2026-12-18"' in md
    assert md.count("\n# ") == 4 and "The valley is **narrow**." in md


def test_html_is_one_printable_page_with_contents(written):
    page = export.render_html(export.gather(written, today=DAY))
    assert "<title>Lantern Coast</title>" in page and "@page" in page and "Save as PDF" in page
    assert '<a href="#c1-world">World</a>' in page and '<a href="#c1-geography">Geography</a>' in page
    assert 'id="c2-protagonist"' in page and "&lt;revenge&gt; &amp; more" in page
    assert "<revenge>" not in page


def test_epub_is_a_valid_package(written, tmp_path):
    data = export.render_epub(export.gather(written, today=DAY), now=dt.datetime(2026, 12, 18, 12, tzinfo=dt.UTC))
    path = tmp_path / "b.epub"
    path.write_bytes(data)
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        assert infos[0].filename == "mimetype" and infos[0].compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == b"application/epub+zip"
        names = z.namelist()
        for name in names:
            if name.endswith((".xhtml", ".opf", ".ncx", ".xml")):
                xml.dom.minidom.parseString(z.read(name))  # every document is well-formed XML
        opf = z.read("OEBPS/content.opf").decode()
        chapters = sorted(n for n in names if n.startswith("OEBPS/chapter-"))
        assert len(chapters) == 4
        for n in chapters:
            assert f'href="{n[6:]}"' in opf and f'idref="c{n[-8:-6]}"' in opf
        assert "2026-12-18T12:00:00Z" in opf and "<dc:title>Lantern Coast</dc:title>" in opf
        nav = z.read("OEBPS/nav.xhtml").decode()
        assert 'epub:type="toc"' in nav and 'href="chapter-01.xhtml#world"' in nav


def test_export_writes_the_files(written, tmp_path):
    book, made = export.export(written, today=DAY)
    folder = written.home / "exports" / "lantern-coast"
    assert made == [folder / f"lantern-coast-2026-12-18.{ext}" for ext in ("md", "html", "epub")]
    assert all(p.stat().st_size > 0 for p in made) and not list(folder.glob(".*"))
    _, made = export.export(written, ("epub",), out_dir=tmp_path / "out", today=DAY)
    assert made == [tmp_path / "out" / "lantern-coast-2026-12-18.epub"]


def _fake_pandoc(tmp_path, ok: bool = True):
    script = tmp_path / "pandoc"
    body = ("import sys\nargs = sys.argv[1:]\nout = args[args.index('-o') + 1]\n"
            "src = open(args[0]).read()\nopen(out, 'w').write('%PDF fake\\n' + src)\n") if ok else \
        "import sys\nsys.stderr.write('pdflatex not found\\n')\nsys.exit(43)\n"
    script.write_text(f"#!{sys.executable}\n{body}")
    script.chmod(0o755)
    return str(script)


def test_pdf_through_pandoc(written, tmp_path):
    cfg = replace(written, pandoc_bin=_fake_pandoc(tmp_path))
    _, [pdf] = export.export(cfg, ("pdf",), today=DAY)
    assert pdf.read_text().startswith("%PDF fake\n---\ntitle:")
    with pytest.raises(export.ExportError, match="pdflatex not found"):
        (tmp_path / "bad").mkdir()
        export.export(replace(written, pandoc_bin=_fake_pandoc(tmp_path / "bad", ok=False)), ("pdf",), today=DAY)
    with pytest.raises(export.ExportError, match="Save as PDF"):
        export.export(replace(written, pandoc_bin="no-such-pandoc"), ("pdf",), today=DAY)


def test_wr_export(run_wr, written, project_dir, tmp_path):
    r = run_wr("export", "--format", "md,epub", "-o", str(tmp_path / "x"))
    assert r.code == 0 and "Lantern Coast: 4 chapter(s)" in r.out and "Left out 9 bible chapter(s)" in r.out
    assert sorted(p.suffix for p in (tmp_path / "x").iterdir()) == [".epub", ".md"]
    r = run_wr("export", "--format", "docx")
    assert r.code == 1 and "--format takes" in r.err
    r = run_wr("export", "--parts", "brief", "--format", "all", "-o", str(tmp_path / "y"))
    assert r.code == 0 and sorted(p.suffix for p in (tmp_path / "y").iterdir()) == [".epub", ".html", ".md"]
    assert "Save as PDF" in r.out
    assert os.environ.get("PANDOC_BIN") is None
