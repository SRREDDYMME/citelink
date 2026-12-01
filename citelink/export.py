# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Stable, versioned output: ``citelink.result`` schema version 1.

See INTEGRATION.md and ``schema/citelink-result-v1.schema.json``. Within a
major version, fields are only added, never renamed or removed. Offsets are
Python string indices (Unicode code points) into ``document.text``.
"""

from __future__ import annotations

import hashlib

from citelink.refparse import parse_reference

SCHEMA_NAME = "citelink.result"
SCHEMA_VERSION = "1.1.0"


def to_schema(result: dict, include_text: bool = False) -> dict:
    from citelink import __version__

    objects = result.get("_objects") or {}
    text = objects.get("text", "")
    references = objects.get("references") or []
    citations = objects.get("citations") or []
    sections = result.get("sections") or []

    ref_ids: dict[int, str] = {}
    out_refs = []
    used: set[str] = set()
    for ref in references:
        rid = ref.ref_id or f"ref-{ref.index + 1}"
        while rid in used:
            rid += "_"
        used.add(rid)
        ref_ids[ref.index] = rid
        parsed = parse_reference(ref)
        csl = dict(parsed["csl"])
        parse_conf = parsed["confidence"]
        if ref.csl:
            # Caller or field-code metadata wins over the text parse.
            csl.update({k: v for k, v in ref.csl.items() if not str(k).startswith("_")})
            parse_conf = 1.0
        csl["id"] = rid
        if ref.label:
            csl.setdefault("citation-label", ref.label)
        out_refs.append({
            "id": rid,
            "index": ref.index,
            "label": ref.label,
            "kind": ref.kind,
            "source": {"bibliography": "detected", "note": "detected", "supplied": "supplied", "field": "field_code"}.get(ref.kind, "detected"),
            "text": ref.text,
            "span": _span(ref.start, ref.end, sections) if ref.start is not None and ref.start >= 0 else None,
            "csl": csl,
            "parse_confidence": parse_conf,
            "cited_count": 0,
        })
    by_id = {r["id"]: r for r in out_refs}
    out_cites = []
    for number, cite in enumerate(citations, 1):
        links = []
        for link in cite.links or []:
            rid = ref_ids.get(link["reference_index"])
            if rid is None:
                continue
            links.append({"reference_id": rid, "confidence": link.get("confidence"), "via": link.get("key")})
            by_id[rid]["cited_count"] += 1
        out_cites.append({
            "id": f"cit-{number}",
            "text": cite.text,
            "span": _span(cite.start, cite.end, sections),
            "style": cite.style,
            "confidence": round(float(cite.confidence), 4),
            "detector": cite.source,
            "reference_ids": [link["reference_id"] for link in links],
            "links": links,
        })
    styles: dict[str, int] = {}
    for cite in out_cites:
        styles[cite["style"]] = styles.get(cite["style"], 0) + 1
    document = {
        "source": result.get("source") or None,
        "format": result.get("format"),
        "engine": result.get("engine"),
        "pages": result.get("pages"),
        "characters": len(text),
        "sha256": hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest(),
        "sections": sections,
        "references_supplied": bool(result.get("references_supplied")),
    }
    if result.get("content_controls"):
        document["content_controls"] = [
            {"start": int(c["start"]), "end": int(c["end"]), "tag": c.get("tag", ""), "title": c.get("title", ""), "text": c.get("text", "")}
            for c in result["content_controls"]
        ]
    if include_text:
        document["text"] = text
    model = result.get("model")
    return {
        "schema": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "generator": {"name": "citelink", "version": __version__, "model": model},
        "document": document,
        "references": out_refs,
        "citations": out_cites,
        "summary": {
            "references": len(out_refs),
            "citations": len(out_cites),
            "linked_citations": sum(1 for c in out_cites if c["reference_ids"]),
            "uncited_references": [r["id"] for r in out_refs if r["cited_count"] == 0],
            "styles": styles,
        },
        "warnings": list(result.get("warnings") or []),
    }


def _span(start: int, end: int, sections: list[dict]) -> dict:
    span = {"start": int(start), "end": int(end)}
    for index, section in enumerate(sections or []):
        if section["start"] <= start < section["end"] or (start == section["end"] == end):
            span["section"] = index
            span["section_start"] = int(start - section["start"])
            span["section_end"] = int(end - section["start"])
            break
    return span
