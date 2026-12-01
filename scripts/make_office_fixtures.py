#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Build Word test files from held-out JATS gold, then convert with LibreOffice.

For each article the body text goes into word/document.xml. Gold superscript
citations become superscript runs (direct vertAlign), gold footnote calls
become real Word footnotes (w:footnoteReference with the FootnoteReference
character style, note text in word/footnotes.xml), and the reference list
stays as paragraphs. With --zotero, every other citation is wrapped in a
Zotero ADDIN ZOTERO_ITEM CSL_CITATION field whose itemData comes from the
gold reference (the way Zotero's Word plugin stores it).

LibreOffice (headless, offline) then writes .doc, .odt, .rtf, .html and a
round-tripped .docx from each generated file.
"""
from __future__ import annotations

import argparse, json, subprocess, sys, zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from citelink.references import _make_reference  # noqa: E402
from citelink.refparse import parse_reference  # noqa: E402

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def run(text: str, sup: bool = False, style: str | None = None) -> str:
    props = ""
    if style:
        props += f'<w:rStyle w:val="{style}"/>'
    if sup:
        props += '<w:vertAlign w:val="superscript"/>'
    rpr = f"<w:rPr>{props}</w:rPr>" if props else ""
    out = []
    for i, piece in enumerate(text.split("\t")):
        if i:
            out.append(f"<w:r>{rpr}<w:tab/></w:r>")
        if piece:
            out.append(f'<w:r>{rpr}<w:t xml:space="preserve">{escape(piece)}</w:t></w:r>')
    return "".join(out)


def paragraphs(chunks: list[str]) -> str:
    return "".join(f"<w:p>{c}</w:p>" for c in chunks)


def build(gold: dict, out: Path, zotero: bool) -> dict:
    text, body_end = gold["text"], gold["body_end"]
    refs = {r["rid"]: r for r in gold["references"]}
    cites = sorted((c for c in gold["citations"] if c["end"] <= body_end), key=lambda c: c["start"])
    used_rids: set[str] = set()
    notes: list[tuple[int, str]] = []
    paras: list[str] = []
    current: list[str] = []
    pos = 0
    fields = 0

    def flush_text(segment: str) -> None:
        nonlocal current
        lines = segment.split("\n")
        for i, line in enumerate(lines):
            if i:
                paras.append("".join(current)); current = []
            if line:
                current.append(run(line))

    for index, c in enumerate(cites):
        if c["start"] < pos:
            continue
        flush_text(text[pos:c["start"]])
        visible = text[c["start"]:c["end"]]
        by_label = {r.get("label"): r for r in gold["references"] if r.get("label")}
        mark = visible.strip()
        if c["style"] == "footnote" and (mark in by_label or all(r in refs for r in c["rids"])):
            nid = len(notes) + 1
            # The note printed with this number (gold resolves ibid notes to
            # their target, so take the note by its label when there is one).
            chosen = [by_label[mark]] if mark in by_label else [refs[r] for r in c["rids"]]
            used_rids.update(r["rid"] for r in chosen)
            body = " ".join(r["text"] for r in chosen)
            body = body.split(" ", 1)[1] if body.split(" ", 1)[0].isdigit() and " " in body else body
            notes.append((nid, body))
            current.append(f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="{nid}"/></w:r>')
        elif c["style"] == "superscript":
            current.append(run(visible.strip(), sup=True))
        elif zotero and index % 2 == 0 and c["rids"] and all(r in refs for r in c["rids"]):
            items = []
            for r in c["rids"]:
                csl = parse_reference(_make_reference(refs[r]["text"], 0, 0, None, "bibliography"))["csl"]
                csl["id"] = f"zotero-{r}"
                items.append({"id": csl["id"], "uris": [f"http://zotero.org/users/1/items/{r}"], "itemData": csl})
            payload = {"citationID": f"c{index}", "properties": {"formattedCitation": visible, "plainCitation": visible}, "citationItems": items,
                       "schema": "https://github.com/citation-style-language/schema/raw/master/csl-citation.json"}
            instr = "ADDIN ZOTERO_ITEM CSL_CITATION " + json.dumps(payload, ensure_ascii=False)
            current.append('<w:r><w:fldChar w:fldCharType="begin"/></w:r>')
            # Zotero splits long instructions over several instrText runs.
            for k in range(0, len(instr), 200):
                current.append(f'<w:r><w:instrText xml:space="preserve">{escape(instr[k:k+200])}</w:instrText></w:r>')
            current.append('<w:r><w:fldChar w:fldCharType="separate"/></w:r>')
            current.append(run(visible.replace("\n", " ")))
            current.append('<w:r><w:fldChar w:fldCharType="end"/></w:r>')
            fields += 1
        else:
            flush_text(visible)
        pos = c["end"]
    flush_text(text[pos:body_end])
    # Tail: bibliography (notes that became footnotes are dropped).
    tail_refs = [r for r in gold["references"] if r["rid"] not in used_rids]
    if tail_refs:
        paras.append("".join(current)); current = []
        paras.append(run("References"))
        for r in tail_refs:
            paras.append(run(r["text"]))
    paras.append("".join(current))
    doc = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {W}><w:body>{paragraphs(paras)}<w:sectPr/></w:body></w:document>'
    foot = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:footnotes {W}>'
            '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
            '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
            + "".join(f'<w:footnote w:id="{n}"><w:p><w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>{run(" " + escape_free(b))}</w:p></w:footnote>' for n, b in notes)
            + "</w:footnotes>")
    styles = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {W}>'
              '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
              '<w:style w:type="character" w:styleId="FootnoteReference"><w:name w:val="footnote reference"/><w:rPr><w:vertAlign w:val="superscript"/></w:rPr></w:style>'
              '</w:styles>')
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
             '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
             '<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    docrels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
               '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/></Relationships>')
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types); z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc); z.writestr("word/_rels/document.xml.rels", docrels)
        z.writestr("word/styles.xml", styles); z.writestr("word/footnotes.xml", foot)
    return {"footnotes": len(notes), "zotero_fields": fields}


def escape_free(text: str) -> str:
    return text  # run() escapes


def convert(src: Path, target: str, outdir: Path) -> Path | None:
    filt = {"doc": "doc:MS Word 97", "rtf": "rtf", "odt": "odt", "html": "html:HTML (StarWriter)", "docx": "docx:MS Word 2007 XML"}[target]
    sub = outdir / f"lo_{target}"; sub.mkdir(exist_ok=True)
    proc = subprocess.run(["soffice", "-env:UserInstallation=file:///tmp/citelink-lo-profile", "--headless", "--norestore",
                           "--convert-to", filt, "--outdir", str(sub), str(src)], capture_output=True, timeout=300)
    produced = sub / f"{src.stem}.{target if target != 'html' else 'html'}"
    if not produced.exists():
        print("convert failed", src.name, target, proc.stderr.decode()[:200]); return None
    final = outdir / f"{src.stem}.lo.{target}"
    produced.rename(final)
    return final


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="+")
    ap.add_argument("--out", default=str(ROOT / "data" / "office"))
    ap.add_argument("--zotero", nargs="*", default=[])
    ap.add_argument("--no-convert", action="store_true")
    args = ap.parse_args()
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    wanted = set(args.ids) | set(args.zotero)
    golds = {}
    for line in open(ROOT / "data" / "gold_v1.jsonl", encoding="utf-8"):
        d = json.loads(line)
        if d["id"] in wanted:
            golds[d["id"]] = d
    manifest = []
    for pid in args.ids + [f"{z}:zotero" for z in args.zotero]:
        base, _, flag = pid.partition(":")
        gold = golds[base]
        name = base + (".zotero" if flag else "")
        path = out / f"{name}.docx"
        info = build(gold, path, zotero=bool(flag))
        entry = {"id": base, "file": path.name, "journal": gold["journal"], "split": gold["split"], **info, "converted": []}
        if not args.no_convert:
            for target in ("doc", "odt", "rtf", "html", "docx"):
                produced = convert(path, target, out)
                if produced:
                    entry["converted"].append(produced.name)
        manifest.append(entry)
        print(entry, flush=True)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))


if __name__ == "__main__":
    main()
