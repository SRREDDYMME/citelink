# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Command line: ``citelink FILE`` / ``python -m citelink FILE`` / ``citelink serve``.

Examples
--------
citelink paper.pdf -o cites.json --html cites.html
citelink paper.docx --no-model
citelink notes.json            # {"text": ..., "references": [...]}
citelink paper.txt --references refs.json   # link to a known reference list
cat paper.txt | citelink - --format txt
citelink serve --port 8766      # local HTTP API for other languages
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# Inference must stay offline even if a training environment is configured.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_DATASETS_OFFLINE", "1")

FORMATS = ["auto", "pdf", "docx", "docm", "dotx", "dotm", "doc", "dot", "odt", "rtf", "html", "md", "txt", "json"]


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "serve":
        from citelink.server import main as serve_main

        return serve_main(argv[1:])
    parser = argparse.ArgumentParser(prog="citelink", description="Detect citations and references and link them (offline).")
    parser.add_argument("input", help="File (PDF, Word .docx/.docm/.dotx/.dotm/.doc, .odt, .rtf, .html, .md, .txt, .json) or - for stdin")
    parser.add_argument("-o", "--output", help="Write JSON here (default: stdout)")
    parser.add_argument("--html", help="Write an annotated HTML report")
    parser.add_argument("--format", choices=FORMATS, default="auto", help="Force the input format (needed for stdin)")
    parser.add_argument("--references", help="JSON file with a reference list (strings or CSL-JSON); skips reference detection")
    parser.add_argument("--legacy", action="store_true", help="Old 1.0 output instead of the citelink.result v1 schema")
    parser.add_argument("--include-text", action="store_true", help="Put the extracted text in document.text")
    parser.add_argument("--engine", choices=["auto", "pdfium", "pypdf", "pdftotext"], default="auto", help="PDF text engine")
    parser.add_argument("--threads", type=int, default=None, help="ONNX intra-op threads (default: onnxruntime's). 1 = single thread.")
    parser.add_argument("--no-model", action="store_true", help="Rules only")
    parser.add_argument("--model", help="Directory with model.onnx, tokenizer.json, config.json")
    parser.add_argument("--compact", action="store_true", help="One-line JSON")
    args = parser.parse_args(argv)

    from citelink import api, pipeline
    from citelink.export import to_schema

    fmt = None if args.format == "auto" else args.format
    if args.input == "-":
        data = sys.stdin.buffer.read()
        if fmt in (None, "txt", "md", "html", "json"):
            source = data.decode("utf-8-sig", "replace")
            fmt = fmt or ("json" if source.lstrip().startswith(("{", "[")) else "txt")
            source = json.loads(source) if fmt == "json" else source
        else:
            source = data
    else:
        source = Path(args.input)
        if not source.exists():
            parser.error(f"no such file: {source}")
    model = False if args.no_model else (args.model or "auto")
    try:
        document = api.load_any(source, format=fmt, engine=args.engine)
        if args.references:
            from citelink.jsoninput import supplied_references

            items = json.loads(Path(args.references).read_text(encoding="utf-8-sig"))
            if isinstance(items, dict):
                items = items.get("references") or items.get("items") or []
            document.supplied_references = supplied_references(items, document.text, "auto", document.superscript)
        tagger = api._get_model(model, args.threads)
        if tagger is None and not args.no_model:
            print("citelink: no model found; using rules only", file=sys.stderr)
        result = pipeline.link_document(document, model=tagger)
    except (RuntimeError, ValueError, OSError) as error:
        print(f"citelink: {error}", file=sys.stderr)
        return 2
    if args.input != "-":
        result["source"] = str(args.input)
    payload = pipeline.public_result(result) if args.legacy else to_schema(result, include_text=args.include_text)
    encoded = json.dumps(payload, ensure_ascii=False, indent=None if args.compact else 2)
    if args.output:
        Path(args.output).write_text(encoded + "\n", encoding="utf-8")
    else:
        sys.stdout.write(encoded + "\n")
    if args.html:
        title = Path(args.input).name if args.input != "-" else "stdin"
        Path(args.html).write_text(pipeline.render_result_html(result, title=title), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
