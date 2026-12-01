# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Public Python API.

    from citelink import link_document
    result = link_document("paper.docx")             # a path
    result = link_document("Smith (2020) showed ...") # plain text
    result = link_document({"text": "...", "references": [...]})  # JSON input
    result = link_document(b"...", format="docx")    # bytes of a file

The return value follows the ``citelink.result`` v1 schema (INTEGRATION.md).
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from citelink.export import to_schema
from citelink.schema import Document

_MODEL_CACHE: dict = {}


def link_document(
    source,
    *,
    format: str | None = None,
    references: list | None = None,
    model: "str | bool | object" = "auto",
    threads: int | None = None,
    include_text: bool = False,
    engine: str = "auto",
) -> dict:
    """Detect citations and references and link them; return schema v1.

    source      path (str or Path), plain text (str), JSON input (dict or
                list), raw file bytes (with ``format``), or a ``Document``.
    format      force the input type: pdf, docx, docm, dotx, dotm, doc, odt,
                rtf, html, md, txt, json.
    references  a reference list to link against (strings or CSL-JSON);
                skips reference detection.
    model       "auto" uses the bundled ONNX tagger when present, False or
                None runs rules only, a path selects a model directory.
    """
    from citelink import pipeline

    document = load_any(source, format=format, engine=engine)
    if references is not None:
        from citelink.jsoninput import supplied_references

        document.supplied_references = supplied_references(references, document.text, "auto", document.superscript)
    tagger = _get_model(model, threads)
    result = pipeline.link_document(document, model=tagger)
    if document.source_path:
        result["source"] = document.source_path
    return to_schema(result, include_text=include_text)


def load_any(source, format: str | None = None, engine: str = "auto") -> Document:
    from citelink.ingest import load_path
    from citelink.jsoninput import document_from_json

    if isinstance(source, Document):
        return source
    if isinstance(source, (dict, list)):
        return document_from_json(source)
    if isinstance(source, (bytes, bytearray)):
        suffix = "." + (format or "bin").lstrip(".")
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as handle:
            handle.write(source)
            name = handle.name
        try:
            document = load_path(name, engine=engine)
        finally:
            os.unlink(name)
        document.source_path = ""
        return document
    if isinstance(source, Path) or (isinstance(source, str) and len(source) < 4096 and "\n" not in source and _is_file(source)):
        path = Path(source)
        if format == "json" or (format is None and path.suffix.lower() == ".json"):
            return document_from_json(json.loads(path.read_text(encoding="utf-8-sig")), source=str(path))
        if format and path.suffix.lower().lstrip(".") != format.lstrip("."):
            data = path.read_bytes()
            document = load_any(data, format=format, engine=engine)
            document.source_path = str(path)
            return document
        return load_path(path, engine=engine)
    if isinstance(source, str):
        if format == "json":
            return document_from_json(json.loads(source))
        if format in {"html", "htm"}:
            from citelink.office import parse_html

            return parse_html(source)
        if format in {"md", "markdown"}:
            from citelink.ingest import load_markdown

            return load_markdown(source)
        return Document(text=source, pages=max(1, source.count("\f") + 1), engine="text", format="text")
    raise TypeError(f"unsupported source type {type(source).__name__}")


def _is_file(value: str) -> bool:
    try:
        return Path(value).is_file()
    except (OSError, ValueError):
        return False


def _get_model(model, threads):
    if model is None or model is False:
        return None
    if model is not True and model != "auto" and not isinstance(model, (str, Path)):
        return model  # an OnnxTagger instance
    key = (str(model), threads)
    if key not in _MODEL_CACHE:
        from citelink.tagger import OnnxTagger, default_model_dir

        directory = default_model_dir() if model in {"auto", True} else Path(model)
        if not (Path(directory) / "model.onnx").exists():
            if model in {"auto", True}:
                _MODEL_CACHE[key] = None
                return None
            raise FileNotFoundError(f"no model.onnx in {directory}")
        _MODEL_CACHE[key] = OnnxTagger(directory, threads=threads)
    return _MODEL_CACHE[key]
