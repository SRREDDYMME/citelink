#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Score Word/ODT/RTF/HTML inputs against JATS gold, like pdf_benchmark.py."""
from __future__ import annotations
import argparse, json, sys, time
from collections import defaultdict
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
from pdf_benchmark import score  # noqa: E402

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT / "data" / "office"))
    ap.add_argument("--model", action="store_true")
    ap.add_argument("--output", default="")
    args = ap.parse_args()
    from citelink.pipeline import link_document, link_text
    from citelink.ingest import load_path
    model = None
    if args.model:
        from citelink.tagger import OnnxTagger
        model = OnnxTagger()
    manifest = json.load(open(Path(args.dir) / "manifest.json"))
    golds = {}
    ids = {m["id"] for m in manifest}
    for line in open(ROOT / "data" / "gold_v1.jsonl", encoding="utf-8"):
        d = json.loads(line)
        if d["id"] in ids:
            golds[d["id"]] = d
    rows = []
    for m in manifest:
        gold = golds[m["id"]]
        t0 = time.time()
        base = link_text(gold["text"], model=model)
        rows.append({"id": m["id"], "journal": gold["journal"], "file": "(JATS text)", "format": "text", **score(base, gold), "seconds": round(time.time() - t0, 2)})
        for name in [m["file"]] + m["converted"]:
            t0 = time.time()
            doc = load_path(Path(args.dir) / name)
            res = link_document(doc, model=model)
            row = {"id": m["id"], "journal": gold["journal"], "file": name, "format": doc.format, "engine": doc.engine,
                   "superscripts": len(doc.superscript), "footnotes": len(doc.footnotes), "fields": len(doc.field_citations),
                   **score(res, gold), "seconds": round(time.time() - t0, 2)}
            rows.append(row)
    for r in rows:
        print(f"{r['id']:12s} {r['journal'][:22]:22s} {r['file'][:28]:28s} group={r['group'][2]:.3f} link={r['link'][2]:.3f} "
              f"cites {r['pred_cites']}/{r['gold_cites']} refs {r['pred_refs']}/{r['gold_refs']} sup={r.get('superscripts','-')} fn={r.get('footnotes','-')} fld={r.get('fields','-')} {r['seconds']}s")
    agg = defaultdict(list)
    for r in rows:
        key = r["file"].split(".", 1)[1] if r["file"] != "(JATS text)" else "JATS text"
        agg[key].append(r)
    print("\nmean by input type:")
    for key, items in agg.items():
        print(f"  {key:12s} n={len(items)} group F1 {sum(i['group'][2] for i in items)/len(items):.3f} link F1 {sum(i['link'][2] for i in items)/len(items):.3f}")
    if args.output:
        Path(args.output).write_text(json.dumps(rows, indent=1))

if __name__ == "__main__":
    main()
