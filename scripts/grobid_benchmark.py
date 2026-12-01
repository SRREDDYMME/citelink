#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Run GROBID (local service, default :8070) on the benchmark PDFs and score its
in-text bibliography links with the same scorer as pdf_benchmark.py.

GROBID emits one <ref type="bibr"> per number; adjacent refs separated only by
spaces/commas/semicolons/dashes are merged into one citation group so group F1
is not penalised for that.  A range "1-3" written as one <ref> with one target
is kept as GROBID produced it."""
from __future__ import annotations
import argparse, json, re, sys, time, urllib.request, uuid
import xml.etree.ElementTree as ET
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from pdf_benchmark import score  # noqa: E402
TEI = "{http://www.tei-c.org/ns/1.0}"
XMLID = "{http://www.w3.org/XML/1998/namespace}id"

def grobid(pdf: Path, url: str) -> tuple[str, float]:
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in (("includeRawCitations", "1"), ("consolidateCitations", "0"), ("consolidateHeader", "0")):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="input"; filename="{pdf.name}"\r\n'
                 f'Content-Type: application/pdf\r\n\r\n'.encode() + pdf.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(url + "/api/processFulltextDocument", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=600) as r:
        return r.read().decode("utf-8"), time.time() - t0

def tei_to_result(tei: str) -> dict:
    root = ET.fromstring(tei)
    refs, idx = [], {}
    for i, b in enumerate(root.iter(TEI + "biblStruct")):
        bid = b.get(XMLID)
        if not bid:
            continue
        raw = b.find(f"{TEI}note[@type='raw_reference']")
        text = "".join(raw.itertext()) if raw is not None else " ".join("".join(b.itertext()).split())
        idx[bid] = len(refs)
        refs.append({"index": len(refs), "text": text})
    cites = []
    text_root = root.find(f"{TEI}text")
    pos = 0
    for parent in text_root.iter():
        kids = list(parent)
        group, last_tail_ok = [], False
        def flush():
            nonlocal group
            if group:
                links = [{"reference_index": idx[t]} for t in group if t in idx]
                cites.append({"start": len(cites), "links": links})
            group = []
        for k in kids:
            if k.tag == TEI + "ref" and k.get("type") == "bibr":
                if not last_tail_ok:
                    flush()
                tgt = (k.get("target") or "").lstrip("#")
                group.append(tgt if tgt else f"__none{len(cites)}_{len(group)}")
                last_tail_ok = re.fullmatch(r"[\s,;\u2013\u2014-]*", k.tail or "") is not None
            else:
                flush(); last_tail_ok = False
        flush()
    return {"references": refs, "citations": cites}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data" / "gold_v0.jsonl"))
    ap.add_argument("--url", default="http://localhost:8070")
    ap.add_argument("--output", default="")
    ap.add_argument("--tei-dir", default=str(ROOT / "eval" / "grobid" / "tei"))
    args = ap.parse_args()
    cases = json.load(open(ROOT / "eval" / "pdf_cases.json"))
    ids = [c["pmcid"] for c in cases]; meta = {c["pmcid"]: c for c in cases}
    gold = {}
    for line in open(args.data, encoding="utf-8"):
        d = json.loads(line)
        if "PMC" + d["pmcid"] in ids:
            gold["PMC" + d["pmcid"]] = d
    tdir = Path(args.tei_dir); tdir.mkdir(parents=True, exist_ok=True)
    rows = []
    for pmcid in ids:
        pdf = ROOT / "data" / "pdfs" / f"{pmcid}.pdf"
        tf = tdir / f"{pmcid}.tei.xml"
        if tf.exists():
            tei, secs = tf.read_text(encoding="utf-8"), float("nan")
        else:
            tei, secs = grobid(pdf, args.url); tf.write_text(tei, encoding="utf-8")
        res = tei_to_result(tei)
        row = score(res, gold[pmcid])
        row.update({"pmcid": pmcid, "journal": gold[pmcid]["journal"], "style": meta[pmcid].get("style", ""), "seconds": round(secs, 2)})
        rows.append(row)
        print(f"{pmcid:13s} {row['journal'][:26]:26s} group={row['group'][2]:.3f} link={row['link'][2]:.3f} "
              f"cites {row['pred_cites']}/{row['gold_cites']} refs {row['pred_refs']}/{row['gold_refs']} mapped={row['refs_mapped']} {row['seconds']}s", flush=True)
    mg = sum(r["group"][2] for r in rows) / len(rows); ml = sum(r["link"][2] for r in rows) / len(rows)
    print(f"MEAN group F1 {mg:.3f} link F1 {ml:.3f} over {len(rows)} PDFs")
    if args.output:
        Path(args.output).write_text(json.dumps(rows, indent=1))

if __name__ == "__main__":
    main()
