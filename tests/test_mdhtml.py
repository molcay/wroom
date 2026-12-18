"""The exports' Markdown → XHTML converter."""

from __future__ import annotations

import xml.dom.minidom

import pytest

from wroom.mdhtml import inline, slugify, to_html


def html(md: str) -> str:
    out, _ = to_html(md)
    xml.dom.minidom.parseString(f"<div>{out}</div>")  # always well-formed (EPUB needs XHTML)
    return out


def test_headings_get_unique_ids():
    out, heads = to_html("# The *Valley*\n## Rules\n## Rules\n", prefix="c1-")
    assert '<h1 id="c1-the-valley">The <em>Valley</em></h1>' in out
    assert [h[2] for h in heads] == ["c1-the-valley", "c1-rules", "c1-rules-2"]
    assert heads[0][:2] == (1, "The *Valley*")


@pytest.mark.parametrize("md, want", [
    ("**bold** and __bold__", "<strong>bold</strong> and <strong>bold</strong>"),
    ("*it* and _it_ but snake_case_name", "<em>it</em> and <em>it</em> but snake_case_name"),
    ("~~gone~~", "<del>gone</del>"),
    ("`a < b` and **`x`**", "<code>a &lt; b</code> and <strong><code>x</code></strong>"),
    ("[site](https://example.com)", '<a href="https://example.com">site</a>'),
    ("[jump](#rules)", '<a href="#rules">jump</a>'),
    ("[bad](javascript:alert)", "bad"),
    ("![a map](map.png)", "a map"),
    ("<script>alert(1)</script> & co", "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co"),
    ("2 * 3 * 4", "2 * 3 * 4"),
])
def test_inline(md, want):
    assert inline(md) == want


def test_raw_html_is_never_passed_through():
    out = html('<img src=x onerror="alert(1)">\n\n<div>hi</div>')
    assert "<img" not in out and "<div>" not in out and "&lt;img" in out


def test_lists_nest_and_number():
    out = html("- one\n- two\n  - a\n  - b\n- three\n\n3. c\n4. d\n")
    assert out == ("<ul><li>one</li><li>two<ul><li>a</li><li>b</li></ul></li><li>three</li></ul>\n"
                   '<ol start="3"><li>c</li><li>d</li></ol>')


def test_list_items_can_run_over_lines_and_blank_lines():
    out = html("- first line\n  goes on\n\n- second\n")
    assert out.count("<li>") == 2 and "first line\ngoes on" in out


def test_quotes_code_rules_and_paragraphs():
    out = html("> Status: empty\n> still\n\npara one\nline two\n\n```python\nif a < b:\n    pass\n```\n\n---\n")
    assert "<blockquote><p>Status: empty\nstill</p></blockquote>" in out
    assert "<p>para one\nline two</p>" in out
    assert '<pre><code class="language-python">if a &lt; b:\n    pass</code></pre>' in out
    assert out.endswith("<hr/>")


def test_markdown_inside_a_code_fence_stays_text():
    out = html("```\n# not a heading\n- not a list\n```\n")
    assert "<h1" not in out and "<li>" not in out


def test_tables():
    out = html("| Term | Meaning |\n|:--|--:|\n| Glow | life *force* |\n| one |\n")
    assert out.startswith('<table><thead><tr><th style="text-align:left">Term</th>')
    assert '<td style="text-align:right">life <em>force</em></td>' in out
    assert out.count("<tr>") == 3 and out.count("<td") == 4  # a short row is padded


def test_a_heading_ends_a_paragraph():
    assert html("text\n## Next\nmore") == '<p>text</p>\n<h2 id="next">Next</h2>\n<p>more</p>'


def test_slugify():
    assert slugify("Protagonist (want · need · flaw · arc)") == "protagonist-want-need-flaw-arc"
    assert slugify("???") == "section"
