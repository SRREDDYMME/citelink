# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Shared records for citations, references, and parsed keys."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Key:
    """One work mentioned inside a citation span."""

    kind: str
    raw: str = ""
    numbers: list[int] = field(default_factory=list)
    authors: list[str] = field(default_factory=list)
    year: str | None = None
    et_al: bool = False
    label: str | None = None
    pages: str | None = None


@dataclass
class Citation:
    start: int
    end: int
    text: str
    style: str
    confidence: float
    source: str
    keys: list[Key] = field(default_factory=list)
    links: list[dict] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "style": self.style,
            "confidence": round(float(self.confidence), 4),
            "links": self.links,
        }


@dataclass
class Reference:
    start: int
    end: int
    text: str
    label: str | None = None
    year: str | None = None
    authors: list[str] = field(default_factory=list)
    doi: str | None = None
    url: str | None = None
    index: int = 0
    kind: str = "bibliography"  # bibliography | note | supplied | field
    csl: dict | None = None  # CSL-JSON given by the caller or a field code
    ref_id: str | None = None  # caller id, kept in the output

    def to_json(self) -> dict:
        return {
            "index": self.index,
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "label": self.label,
            "year": self.year,
            "authors": self.authors,
            "doi": self.doi,
            "url": self.url,
            "kind": self.kind,
        }


@dataclass
class Document:
    text: str
    pages: int = 1
    superscript: list[tuple[int, int]] = field(default_factory=list)
    footnotes: list[tuple[int, int]] = field(default_factory=list)
    source_path: str = ""
    engine: str = "text"
    # Input format ("pdf", "docx", "odt", "rtf", "html", "json", "text", ...).
    format: str = "text"
    # References given by the caller (JSON input). When set, bibliography
    # detection is skipped and citations are linked to these entries.
    supplied_references: list | None = None
    # Citations recorded by a reference manager inside the file (Zotero,
    # Mendeley, EndNote, Word CITATION fields): dicts with start, end,
    # manager, and items (CSL-JSON dicts).
    field_citations: list = field(default_factory=list)
    # True when the extractor finds only some superscripts (pypdf merges runs).
    superscript_partial: bool = False
    # Word content controls (w:sdt) with a tag: dicts with start, end, tag,
    # title, text. RefMateX/RefMaster keep their library ids in the title.
    content_controls: list = field(default_factory=list)
    # Caller sections (JSON input): dicts with title, start, end.
    sections: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
