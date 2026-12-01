#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Score the CLI on real PDFs against each article's JATS gold links.

PDF text offsets differ from the JATS text, so citations are compared as
multisets: a predicted reference is mapped to the gold reference with the
most similar text, each predicted citation becomes the set of gold reference
ids it links to, and
  group F1 = multiset match of whole citation groups (every member must match)
  link  F1 = multiset match of individual (citation -> work) mentions.
"""
from __future__ import annotations
import argparse, json, re, sys, time, unicodedata
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]

def toks(text: str) -> set[str]:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    words = re.findall(r"[a-z]{3,}|\d{2,}", text[:260])
    stop = {"the","and","for","with","from","that","this","doi","org","https","http","www","journal"}
    return {w for w in words if w not in stop}

def map_refs(pred_refs, gold_refs):
    gt = [(g["rid"], toks(g["text"])) for g in gold_refs]
    pairs = []
    for p in pred_refs:
        pt = toks(p["text"])
        if len(pt) < 3:
            continue
        for rid, g in gt:
            if len(g) < 3:
                continue
            sim = len(pt & g) / min(len(pt), len(g))
            if sim >= 0.5:
                pairs.append((sim, p["index"], rid))
    pairs.sort(reverse=True)
    used_p, used_g, out = set(), set(), {}
    for sim, pi, rid in pairs:
        if pi in used_p or rid in used_g:
            continue
        used_p.add(pi); used_g.add(rid); out[pi] = rid
    return out

def prf(tp, npred, ngold):
    p = tp / npred if npred else 0.0
    r = tp / ngold if ngold else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return [round(p, 3), round(r, 3), round(f, 3)]

def score(result, gold):
    ref_map = map_refs(result["references"], gold["references"])
    pred_groups, pred_links = Counter(), Counter()
    for c in result["citations"]:
        rids = []
        for link in c.get("links") or []:
            rids.append(ref_map.get(link["reference_index"], f"?{link['reference_index']}"))
        if not rids:
            pred_groups[frozenset({f"?cite{c['start']}"})] += 1
            continue
        pred_groups[frozenset(rids)] += 1
        for rid in set(rids):
            pred_links[rid] += 1
    gold_groups, gold_links = Counter(), Counter()
    for c in gold["citations"]:
        rids = frozenset(c["rids"])
        if not rids:
            continue
        gold_groups[rids] += 1
        for rid in rids:
            gold_links[rid] += 1
    g_tp = sum((pred_groups & gold_groups).values())
    l_tp = sum((pred_links & gold_links).values())
    return {
        "group": prf(g_tp, sum(pred_groups.values()), sum(gold_groups.values())),
        "link": prf(l_tp, sum(pred_links.values()), sum(gold_links.values())),
        "pred_cites": sum(pred_groups.values()), "gold_cites": sum(gold_groups.values()),
        "pred_refs": len(result["references"]), "gold_refs": len(gold["references"]),
        "refs_mapped": len(ref_map),
    }

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", nargs="*", default=None)
    ap.add_argument("--data", default=str(ROOT / "data" / "gold_v0.jsonl"))
    ap.add_argument("--model", action="store_true")
    ap.add_argument("--engine", default="auto")
    ap.add_argument("--output", default="")
    ap.add_argument("--code", default=str(ROOT), help="repo root whose citelink package is used")
    args = ap.parse_args()
    sys.path.insert(0, args.code)
    from citelink.pipeline import link_path
    model = None
    if args.model:
        from citelink.tagger import OnnxTagger
        model = OnnxTagger()
    cases = json.load(open(ROOT / "eval" / "pdf_cases.json"))
    meta = {c["pmcid"]: c for c in cases}
    ids = args.ids or [c["pmcid"] for c in cases]
    wanted = {i.replace("PMC", "") for i in ids}
    gold = {}
    for line in open(args.data, encoding="utf-8"):
        d = json.loads(line)
        if d["pmcid"] in wanted:
            gold["PMC" + d["pmcid"]] = d
    rows = []
    for pmcid in ids:
        pdf = ROOT / "data" / "pdfs" / f"{pmcid}.pdf"
        if pmcid not in gold or not pdf.exists():
            print(pmcid, "skipped (no gold or pdf)"); continue
        known = {r["rid"] for r in gold[pmcid]["references"]}
        cited = [rid for c in gold[pmcid]["citations"] for rid in c["rids"]]
        if cited and sum(rid in known for rid in cited) < 0.5 * len(cited):
            print(pmcid, "skipped (gold cites point at notes absent from gold references)"); continue
        t0 = time.time()
        res = link_path(str(pdf), engine=args.engine, model=model, use_model=model is not None)
        row = score(res, gold[pmcid])
        row.update({"pmcid": pmcid, "journal": gold[pmcid]["journal"], "style": meta.get(pmcid, {}).get("style", ""),
                    "seconds": round(time.time() - t0, 2)})
        rows.append(row)
        print(f"{pmcid:13s} {row['journal'][:26]:26s} group={row['group'][2]:.3f} link={row['link'][2]:.3f} "
              f"cites {row['pred_cites']}/{row['gold_cites']} refs {row['pred_refs']}/{row['gold_refs']} mapped={row['refs_mapped']} {row['seconds']}s", flush=True)
    if rows:
        mg = sum(r["group"][2] for r in rows) / len(rows); ml = sum(r["link"][2] for r in rows) / len(rows)
        print(f"MEAN group F1 {mg:.3f} link F1 {ml:.3f} over {len(rows)} PDFs")
    if args.output:
        Path(args.output).write_text(json.dumps(rows, indent=1))

if __name__ == "__main__":
    main()
