# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""JSON input: plain text, sections, and optionally the reference list.

Accepted shapes (all keys optional except some text):

    {"text": "..."}
    {"sections": ["...", {"title": "Introduction", "text": "..."}],
     "references": ["1. Smith J. Title. J Biol. 2020;1:1-2.",
                    {"id": "smith2020", "type": "article-journal",
                     "author": [{"family": "Smith", "given": "J."}],
                     "issued": {"date-parts": [[2020]]}, "title": "..."}],
     "numbering": "order" | "labels" | "auto",
     "superscript": [[start, end], ...]}

References may be strings, CSL-JSON items, or ``{"text": ..., "id": ...,
"label": ...}``. When references are given, bibliography detection is
skipped and citations are linked to these entries.
"""

from __future__ import annotations

import re

from citelink.references import _make_reference
from citelink.schema import Document, Reference


def document_from_json(payload: dict | list | str, source: str = "") -> Document:
    if isinstance(payload, str):
        payload = {"text": payload}
    if isinstance(payload, list):
        payload = {"sections": payload}
    if not isinstance(payload, dict):
        raise ValueError("JSON input must be an object, a list of sections, or a string")
    parts: list[str] = []
    sections: list[dict] = []
    cursor = 0
    if payload.get("text") is not None:
        text = str(payload["text"])
        parts.append(text)
        sections.append({"title": payload.get("title"), "start": 0, "end": len(text)})
        cursor = len(text)
    for item in payload.get("sections") or []:
        if isinstance(item, str):
            title, body = None, item
        else:
            title, body = item.get("title") or item.get("heading"), str(item.get("text") or item.get("content") or "")
        if parts:
            parts.append("\n\n")
            cursor += 2
        start = cursor
        if title:
            parts.append(f"{title}\n")
            cursor += len(title) + 1
        parts.append(body)
        cursor += len(body)
        sections.append({"title": title, "start": start, "end": cursor})
    text = "".join(parts)
    if not text.strip():
        raise ValueError("JSON input has no text (use \"text\" or \"sections\")")
    supers = [(int(a), int(b)) for a, b in payload.get("superscript") or []]
    refs = None
    if payload.get("references") is not None:
        refs = supplied_references(payload["references"], text, payload.get("numbering", "auto"), supers)
    return Document(text=text, superscript=supers, source_path=source, engine="json", format="json",
                    supplied_references=refs, sections=sections)


def supplied_references(items: list, text: str = "", numbering: str = "auto", supers=None) -> list[Reference]:
    refs: list[Reference] = []
    for position, item in enumerate(items):
        if isinstance(item, str):
            ref = _make_reference(item, -1, -1, label=_leading_label(item), kind="supplied")
        elif isinstance(item, dict) and ("text" in item and not _looks_csl(item)):
            ref = _make_reference(str(item["text"]), -1, -1, label=item.get("label") or _leading_label(str(item["text"])), kind="supplied")
            ref.ref_id = str(item["id"]) if item.get("id") is not None else None
            if item.get("csl"):
                _apply_csl(ref, item["csl"])
        elif isinstance(item, dict):
            ref = reference_from_csl(item)
        else:
            raise ValueError(f"reference {position}: expected a string or an object")
        ref.index = position
        refs.append(ref)
    if numbering == "order" or (numbering == "auto" and not any(r.label for r in refs) and _numeric_text(text, supers)):
        for position, ref in enumerate(refs):
            ref.label = str(position + 1)
    return refs


def reference_from_csl(item: dict) -> Reference:
    label = item.get("citation-label") or (str(item["citation-number"]) if item.get("citation-number") else None)
    ref = Reference(start=-1, end=-1, text=format_csl(item), label=label, kind="supplied")
    _apply_csl(ref, item)
    return ref


def _apply_csl(ref: Reference, item: dict) -> None:
    ref.csl = dict(item)
    ref.ref_id = str(item["id"]) if item.get("id") is not None else ref.ref_id
    names = item.get("author") or item.get("editor") or []
    surnames = []
    for name in names:
        family = name.get("family") or name.get("literal") or ""
        if name.get("non-dropping-particle"):
            family = f"{name['non-dropping-particle']} {family}"
        if family:
            surnames.append(family)
    if surnames:
        ref.authors = surnames
    year = csl_year(item)
    if year:
        ref.year = year + (item.get("year-suffix") or "")
    ref.doi = item.get("DOI") or ref.doi
    ref.url = item.get("URL") or ref.url


def csl_year(item: dict) -> str | None:
    issued = item.get("issued") or {}
    parts = issued.get("date-parts") if isinstance(issued, dict) else None
    if parts and parts[0] and parts[0][0]:
        return str(parts[0][0])
    raw = issued.get("raw") or issued.get("literal") if isinstance(issued, dict) else None
    match = re.search(r"\b(1[5-9]|20)\d{2}\b", str(raw or ""))
    return match.group(0) if match else None


def format_csl(item: dict) -> str:
    names = []
    for name in item.get("author") or []:
        family = name.get("family") or name.get("literal") or ""
        given = name.get("given") or ""
        names.append(f"{family}, {given}".strip(", ") if given else family)
    year = csl_year(item) or "n.d."
    bits = [", ".join(names) if names else (item.get("publisher") or ""), f"({year})."]
    if item.get("title"):
        bits.append(str(item["title"]).rstrip(".") + ".")
    if item.get("container-title"):
        tail = str(item["container-title"])
        if item.get("volume"):
            tail += f" {item['volume']}"
        if item.get("issue"):
            tail += f"({item['issue']})"
        if item.get("page"):
            tail += f": {item['page']}"
        bits.append(tail + ".")
    if item.get("DOI"):
        bits.append(f"https://doi.org/{item['DOI']}")
    elif item.get("URL"):
        bits.append(str(item["URL"]))
    return " ".join(bit for bit in bits if bit).strip()


def _looks_csl(item: dict) -> bool:
    return any(key in item for key in ("author", "issued", "container-title", "type", "DOI"))


def _leading_label(text: str) -> str | None:
    match = re.match(r"^\s*\[?(\d{1,4})[\].)]?\s+\S", text)
    if match:
        return match.group(1)
    match = re.match(r"^\s*\[([A-Za-z][A-Za-z+]{0,10}\d{2,4}[a-z]?)\]", text)
    return match.group(1) if match else None


def _numeric_text(text: str, supers) -> bool:
    brackets = len(re.findall(r"\[\s*\d{1,3}(?:\s*[,\-–]\s*\d{1,3})*\s*\]", text))
    return brackets >= 1 or len(supers or []) >= 1
