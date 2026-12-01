# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""End-to-end citation linking: rules, optional ONNX tagger, linker."""

from __future__ import annotations

import re
from pathlib import Path

from citelink.citations import detect_citations, interpret_span
from citelink.htmlout import render_html
from citelink.ingest import load_path
from citelink.linking import drop_unlinked, link_citations
from citelink.references import parse_alnum_clusters, parse_bibliography, parse_footnotes, parse_notes_section
from citelink.schema import Citation, Document, Reference


def link_path(path: str | Path, engine: str = "auto", model=None, threads: int | None = None, use_model: bool = True) -> dict:
    document = load_path(path, engine=engine)
    if use_model and model is None:
        model = _load_model(threads)
    result = link_document(document, model=model)
    result["source"] = str(path)
    return result


def link_text(text: str, model=None, superscript: list[tuple[int, int]] | None = None, footnotes: list[tuple[int, int]] | None = None) -> dict:
    document = Document(
        text=text,
        pages=max(1, text.count("\f") + 1),
        superscript=superscript or [],
        footnotes=footnotes or [],
        engine="text",
    )
    return link_document(document, model=model)


def link_document(document: Document, model=None) -> dict:
    text = document.text
    bibliography, section = parse_bibliography(text)
    supplied = document.supplied_references
    if supplied is not None:
        # The caller gave the reference list: link to it, and keep any list
        # that is also in the text out of the citation search.
        references = list(supplied)
        notes, notes_section = [], None
    else:
        layout_notes = parse_footnotes(text, document.footnotes)
        section_notes, notes_section = parse_notes_section(text)
        notes = layout_notes or section_notes
        extra = parse_alnum_clusters(text)
        if extra:
            have = {ref.label for ref in bibliography if ref.label}
            bibliography.extend(ref for ref in extra if ref.label not in have)
        references = _choose_references(bibliography, notes, text)
    if document.field_citations:
        references = _add_field_references(references, document.field_citations)
    for index, ref in enumerate(references):
        ref.index = index

    mask: list[tuple[int, int]] = []
    if section and (supplied is not None or (references and references[0].kind in {"bibliography", "field"})):
        mask.append(section)
    if notes_section and references and references[0].kind == "note":
        mask.append(notes_section)
    elif references and references[0].kind == "note":
        # Keep ibid visible (the detector ignores the mask for ibid) but hide
        # the note bodies from author-year matching.
        mask.extend((ref.start, ref.end) for ref in references)

    note_style = bool(references) and references[0].kind == "note"
    rule_cites = detect_citations(
        text,
        refs=[] if note_style else references,
        superscript=document.superscript,
        mask=mask,
        notes=references if note_style else [],
        superscript_partial=getattr(document, "superscript_partial", False),
    )

    citations = rule_cites
    if model is not None:
        model_cites, model_refs = model.predict(text)
        if supplied is None and len(references) < 3 and model_refs:
            # Only when the rules found (almost) no list: never replace a
            # caller-supplied list or a better rule split with the tagger's.
            candidates = _refs_from_model(text, model_refs)
            if len(candidates) > len(references):
                references = candidates
                for index, ref in enumerate(references):
                    ref.index = index
        strong = [cite for cite in model_cites if cite.confidence >= 0.8]
        citations = _merge_model(text, rule_cites, strong, references, mask)

    link_citations(citations, references)
    citations = drop_unlinked(citations)
    if document.field_citations:
        citations = _apply_field_citations(text, citations, document.field_citations, references)
    citations.sort(key=lambda item: (item.start, -(item.end - item.start)))
    citations = _nonoverlapping(citations)

    return {
        "source": document.source_path,
        "pages": document.pages,
        "engine": document.engine,
        "format": document.format,
        "sections": document.sections,
        "warnings": list(document.warnings),
        "references_supplied": supplied is not None,
        "content_controls": list(document.content_controls or []),
        "model": _model_meta(model),
        "citations": [item.to_json() for item in citations],
        "references": [item.to_json() for item in references],
        "_objects": {"citations": citations, "references": references, "text": text},
    }


def render_result_html(result: dict, title: str | None = None) -> str:
    objects = result.get("_objects")
    if objects:
        text = objects["text"]
        citations = objects["citations"]
        references = objects["references"]
    else:
        text = result.get("text") or ""
        citations = []
        references = []
    return render_html(text, citations, references, title or result.get("source") or "Citations")


def public_result(result: dict) -> dict:
    """JSON-safe view without the internal object cache."""
    return {key: value for key, value in result.items() if key != "_objects"}


def _choose_references(bibliography: list[Reference], notes: list[Reference], text: str) -> list[Reference]:
    has_ibid = bool(re.search(r"(?i)(?<![a-z])ibid(?:em)?\b|\bop\.\s*cit\.", text))
    # Chicago notes-bibliography papers put the works in the notes. A trailing
    # block of prose can look like a short bibliography and must not win.
    if notes and has_ibid and len(notes) >= 8 and len(notes) > len(bibliography):
        return notes
    if bibliography and len(bibliography) >= 3:
        return bibliography
    if notes and (has_ibid or not bibliography):
        return notes
    return bibliography or notes


def _merge_model(
    text: str,
    rules: list[Citation],
    model_cites: list[Citation],
    references: list[Reference],
    mask: list[tuple[int, int]],
) -> list[Citation]:
    labels = {}
    for ref in references:
        if ref.label:
            labels[ref.label.strip()] = ref.index
            if ref.label.strip().isdigit():
                labels[str(int(ref.label))] = ref.index
    kept = list(rules)
    for cite in model_cites:
        if cite.end <= cite.start:
            continue
        if _covered(cite.start, cite.end, mask):
            continue
        if any(_overlap(cite.start, cite.end, other.start, other.end) > 0.3 for other in kept):
            continue
        snippet = text[cite.start:cite.end]
        parsed = interpret_span(snippet, labels)
        if not parsed:
            continue
        style, keys = parsed
        cite.text = snippet
        cite.style = style
        cite.keys = keys
        cite.source = "model"
        kept.append(cite)
    kept.sort(key=lambda item: item.start)
    return kept


def _refs_from_model(text: str, spans: list[tuple[int, int, float]]) -> list[Reference]:
    from citelink.references import _make_reference

    refs = []
    for start, end, _conf in spans:
        snippet = text[start:end].strip()
        if len(snippet) < 20:
            continue
        refs.append(_make_reference(snippet, start, end, label=None, kind="bibliography"))
    for index, ref in enumerate(refs):
        ref.index = index
        if ref.label is None:
            ref.label = str(index + 1)
    return refs


def _field_item_key(item: dict) -> tuple:
    doi = (item.get("DOI") or "").lower().strip()
    if doi:
        return ("doi", doi)
    title = re.sub(r"\W+", " ", str(item.get("title") or "")).strip().lower()
    if title:
        return ("title", title[:120])
    return ("id", str(item.get("id")))


def _match_field_item(item: dict, references: list[Reference]) -> Reference | None:
    """Find the reference a field-code item points at."""
    from citelink.jsoninput import csl_year

    doi = (item.get("DOI") or "").lower().strip()
    if doi:
        for ref in references:
            if ref.doi and ref.doi.lower().rstrip(".") == doi:
                return ref
    names = item.get("author") or []
    family = (names[0].get("family") or names[0].get("literal") or "").lower() if names else ""
    year = csl_year(item) or ""
    title_words = set(re.findall(r"[a-z]{4,}", str(item.get("title") or "").lower()))
    best, best_score = None, 0.0
    for ref in references:
        score = 0.0
        if family and ref.authors and ref.authors[0].lower().endswith(family.split()[-1]):
            score += 1.0
        elif family and family.split()[-1] in ref.text[:200].lower():
            score += 0.5
        if year and ref.year and ref.year[:4] == year:
            score += 1.0
        if title_words:
            ref_words = set(re.findall(r"[a-z]{4,}", ref.text.lower()))
            score += 2.0 * len(title_words & ref_words) / len(title_words)
        if score > best_score:
            best, best_score = ref, score
    return best if best_score >= 2.2 else None


def _add_field_references(references: list[Reference], fields: list[dict]) -> list[Reference]:
    """Make sure every item cited through a field code has a reference.

    Items that match a detected bibliography entry are attached to it (their
    CSL-JSON is kept); the rest become references of kind "field".
    """
    from citelink.jsoninput import format_csl, reference_from_csl

    refs = list(references)
    seen: dict[tuple, Reference] = {}
    for field in fields:
        for item in field.get("items") or []:
            key = _field_item_key(item)
            if key in seen:
                continue
            target = _match_field_item(item, refs)
            if target is None:
                if not (item.get("title") or item.get("author") or item.get("DOI")):
                    continue
                target = reference_from_csl({k: v for k, v in item.items() if not k.startswith("_")})
                target.kind = "field"
                target.label = None
                target.text = format_csl(item)
                refs.append(target)
            elif target.csl is None:
                target.csl = {k: v for k, v in item.items() if not k.startswith("_")}
            seen[key] = target
    return refs


def _apply_field_citations(text: str, citations: list[Citation], fields: list[dict], references: list[Reference]) -> list[Citation]:
    """Field codes are what the author's reference manager inserted: trust them."""
    from citelink.citations import interpret_span
    from citelink.linking import _pack

    kept = [c for c in citations if not any(c.start < f["end"] and c.end > f["start"] for f in fields)]
    lookup = {_field_item_key(item): None for f in fields for item in f.get("items") or []}
    for ref in references:
        if ref.csl:
            lookup[_field_item_key(ref.csl)] = ref
    for field in fields:
        start, end = field["start"], field["end"]
        snippet = text[start:end]
        lead = len(snippet) - len(snippet.lstrip())
        trail = len(snippet) - len(snippet.rstrip())
        start, end = start + lead, end - trail
        if end <= start:
            continue
        parsed = interpret_span(text[start:end], {})
        if parsed:
            style = parsed[0]
        elif re.fullmatch(r"\[[\d,\s\-–]+\]", text[start:end]):
            style = "numeric_bracket"
        elif re.fullmatch(r"\(?[\d,\s\-–]+\)?", text[start:end]):
            style = "superscript" if not text[start:end].startswith("(") else "numeric_paren"
        else:
            style = "author_year"
        cite = Citation(start=start, end=end, text=text[start:end], style=style, confidence=0.99,
                        source=f"field:{field.get('manager', 'unknown')}")
        links = []
        for item in field.get("items") or []:
            ref = lookup.get(_field_item_key(item)) or _match_field_item(item, references)
            if ref is not None and all(link["reference_index"] != ref.index for link in links):
                links.append(_pack(ref, "field", 0.99))
        cite.links = links
        kept.append(cite)
    kept.sort(key=lambda c: (c.start, -(c.end - c.start)))
    return kept


def _covered(start: int, end: int, mask: list[tuple[int, int]]) -> bool:
    for a, b in mask:
        inter = min(end, b) - max(start, a)
        if inter > 0 and inter >= 0.5 * (end - start):
            return True
    return False


def _overlap(a0: int, a1: int, b0: int, b1: int) -> float:
    inter = min(a1, b1) - max(a0, b0)
    if inter <= 0:
        return 0.0
    union = max(a1, b1) - min(a0, b0)
    return inter / union if union else 0.0


def _nonoverlapping(citations: list[Citation]) -> list[Citation]:
    kept: list[Citation] = []
    for cite in citations:
        if any(_overlap(cite.start, cite.end, other.start, other.end) > 0.5 for other in kept):
            continue
        kept.append(cite)
    return kept


def _load_model(threads: int | None):
    try:
        from citelink.tagger import OnnxTagger, default_model_dir

        path = default_model_dir()
        if not (path / "model.onnx").exists():
            return None
        return OnnxTagger(path, threads=threads)
    except Exception:
        return None


def _model_meta(model) -> dict | None:
    if model is None:
        return None
    config = getattr(model, "config", {}) or {}
    directory = getattr(model, "model_dir", None)
    size = None
    if directory:
        model_file = Path(directory) / "model.onnx"
        if model_file.exists():
            size = model_file.stat().st_size
    public_dir = None
    if directory:
        path = Path(directory)
        if path.name == "citelink-int8" and path.parent.name == "models":
            public_dir = "models/citelink-int8"
        else:
            public_dir = str(directory)
    return {
        "directory": public_dir,
        "backbone": config.get("backbone"),
        "parameters": config.get("parameters"),
        "quantization": config.get("quantization", "int8"),
        "model_bytes": size,
        "citation_threshold": config.get("citation_threshold"),
    }
