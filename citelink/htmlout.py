# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Annotated HTML view of a linked document. No external assets."""

from __future__ import annotations

import html

from citelink.schema import Citation, Reference


def render_html(text: str, citations: list[Citation], references: list[Reference], title: str) -> str:
    citations = sorted(citations, key=lambda item: item.start)
    pieces: list[str] = []
    cursor = 0
    for index, citation in enumerate(citations):
        if citation.start < cursor:
            continue
        pieces.append(html.escape(text[cursor:citation.start]))
        target = ""
        if citation.links:
            target = f"#r{citation.links[0]['reference_index']}"
        tip = _tooltip(citation)
        body = html.escape(text[citation.start:citation.end])
        href = f' href="{target}"' if target else ""
        pieces.append(
            f'<a class="cite cite-{html.escape(citation.style)}" id="c{index}"{href} title="{html.escape(tip)}">{body}</a>'
        )
        cursor = citation.end
    pieces.append(html.escape(text[cursor:]))
    body_html = "".join(pieces)
    ref_items = []
    for ref in references:
        meta = " ".join(
            part
            for part in [ref.label and f"[{ref.label}]", ref.year, ref.doi]
            if part
        )
        ref_items.append(
            f'<li id="r{ref.index}"><span class="meta">{html.escape(meta)}</span> '
            f'{html.escape(ref.text)}</li>'
        )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{html.escape(title)}</title>
<style>
  body {{ margin: 0; font: 16px/1.5 "Iowan Old Style", Palatino, Georgia, serif; color: #1c1915; background: #f7f4ee; }}
  main {{ max-width: 820px; margin: 0 auto; padding: 32px 20px 80px; }}
  h1 {{ font-size: 1.4rem; font-weight: 650; letter-spacing: -0.02em; }}
  .lead {{ color: #5c564c; }}
  pre {{ white-space: pre-wrap; font: inherit; background: white; border: 1px solid #e4ddd0; border-radius: 12px; padding: 18px; }}
  a.cite {{ text-decoration: none; border-radius: 3px; padding: 0 2px; background: #f3d48a; color: inherit; }}
  a.cite-author_year, a.cite-narrative {{ background: #cfe3c8; }}
  a.cite-superscript, a.cite-footnote, a.cite-note {{ background: #f3c1b8; }}
  a.cite-alphanumeric, a.cite-mla_author_page {{ background: #c9d7f2; }}
  h2 {{ margin-top: 2rem; font-size: 1.15rem; }}
  ol.refs {{ padding-left: 1.4rem; }}
  ol.refs li {{ margin: 0.55rem 0; background: white; border-radius: 8px; padding: 8px 10px; }}
  .meta {{ color: #6b645b; font-size: 0.85rem; }}
</style>
</head>
<body>
<main>
  <h1>{html.escape(title)}</h1>
  <p class="lead">{len(citations)} in-text citations linked to {len(references)} reference entries.</p>
  <pre>{body_html}</pre>
  <h2>References</h2>
  <ol class="refs">
    {''.join(ref_items)}
  </ol>
</main>
</body>
</html>
"""


def _tooltip(citation: Citation) -> str:
    if not citation.links:
        return f"{citation.style} · unlinked · {citation.confidence:.2f}"
    bits = []
    for link in citation.links[:4]:
        bits.append(f"[{link['reference_index']}] {link.get('key', '')} ({link['confidence']:.2f})")
    extra = "" if len(citation.links) <= 4 else f" +{len(citation.links) - 4}"
    return f"{citation.style}: " + "; ".join(bits) + extra
