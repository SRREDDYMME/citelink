#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Score citation detection, reference detection, and linking.

The scored documents are real articles. Synthetic rows are ignored.
Spans are compared on the same plain text the JATS converter produced, so
offsets are exact. A span match requires intersection-over-union of at least
0.5. Linking is correct when the set of gold reference ids equals the set of
predicted links after reference spans are aligned.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from citelink.pipeline import link_text


def iou(a0: int, a1: int, b0: int, b1: int) -> float:
    inter = min(a1, b1) - max(a0, b0)
    if inter <= 0:
        return 0.0
    union = max(a1, b1) - min(a0, b0)
    return inter / union if union else 0.0


def prf(tp: int, fp: int, fn: int) -> dict:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def align(gold: list[dict], pred: list[dict], threshold: float = 0.5) -> list[tuple[int, int]]:
    pairs = []
    for gi, g in enumerate(gold):
        for pi, p in enumerate(pred):
            score = iou(g["start"], g["end"], p["start"], p["end"])
            if score >= threshold:
                pairs.append((score, gi, pi))
    pairs.sort(reverse=True)
    used_g, used_p = set(), set()
    matched = []
    for score, gi, pi in pairs:
        if gi in used_g or pi in used_p:
            continue
        used_g.add(gi)
        used_p.add(pi)
        matched.append((gi, pi))
    return matched


def score_doc(gold: dict, pred: dict) -> dict:
    g_cites = gold["citations"]
    p_cites = pred["citations"]
    g_refs = gold["references"]
    p_refs = pred["references"]
    cite_match = align(g_cites, p_cites)
    ref_match = align(g_refs, p_refs)
    pred_ref_to_gold = {}
    for gi, pi in ref_match:
        pred_ref_to_gold[p_refs[pi]["index"]] = g_refs[gi]["rid"]
    rid_ok = []
    for gi, pi in cite_match:
        gold_ids = set(g_cites[gi]["rids"])
        pred_ids = set()
        for link in p_cites[pi].get("links") or []:
            rid = pred_ref_to_gold.get(link["reference_index"])
            if rid:
                pred_ids.add(rid)
        rid_ok.append(gold_ids == pred_ids and bool(gold_ids))
    # End-to-end: a prediction counts only when the span matches and the links match.
    n_link_tp = sum(1 for ok in rid_ok if ok)
    detection = prf(len(cite_match), len(p_cites) - len(cite_match), len(g_cites) - len(cite_match))
    references = prf(len(ref_match), len(p_refs) - len(ref_match), len(g_refs) - len(ref_match))
    linking = prf(n_link_tp, len(p_cites) - n_link_tp, len(g_cites) - n_link_tp)
    conditional = (n_link_tp / len(cite_match)) if cite_match else 0.0
    by_style = defaultdict(lambda: {"gold": 0, "matched": 0, "linked": 0})
    matched_gold = {gi: ok for (gi, _pi), ok in zip(cite_match, rid_ok)}
    for gi, cite in enumerate(g_cites):
        bucket = by_style[cite.get("style") or "other"]
        bucket["gold"] += 1
        if gi in matched_gold:
            bucket["matched"] += 1
            if matched_gold[gi]:
                bucket["linked"] += 1
    return {
        "detection": detection,
        "references": references,
        "linking": linking,
        "link_accuracy_on_matched": round(conditional, 4),
        "by_style": by_style,
    }


def add_counts(total: dict, part: dict) -> None:
    for key in ("detection", "references", "linking"):
        for field in ("tp", "fp", "fn"):
            total[key][field] += part[key][field]
    total["matched"] += part["detection"]["tp"]
    total["link_hits"] += round(part["link_accuracy_on_matched"] * part["detection"]["tp"])
    for style, bucket in part["by_style"].items():
        dest = total["by_style"][style]
        for field in ("gold", "matched", "linked"):
            dest[field] += bucket[field]


def finalize(total: dict) -> dict:
    out = {
        "documents": total["documents"],
        "citation_detection": prf(total["detection"]["tp"], total["detection"]["fp"], total["detection"]["fn"]),
        "reference_detection": prf(total["references"]["tp"], total["references"]["fp"], total["references"]["fn"]),
        "linking_end_to_end": prf(total["linking"]["tp"], total["linking"]["fp"], total["linking"]["fn"]),
        "link_accuracy_on_matched": round(total["link_hits"] / total["matched"], 4) if total["matched"] else 0.0,
        "by_style": {},
    }
    for style, bucket in sorted(total["by_style"].items()):
        gold_n = bucket["gold"]
        out["by_style"][style] = {
            "gold": gold_n,
            "detection_recall": round(bucket["matched"] / gold_n, 4) if gold_n else 0.0,
            "link_recall": round(bucket["linked"] / gold_n, 4) if gold_n else 0.0,
        }
    return out


def load_docs(path: Path, split: str) -> list[dict]:
    docs = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            doc = json.loads(line)
            if doc.get("synthetic"):
                continue
            if split != "all" and doc.get("split") != split:
                continue
            docs.append(doc)
    return docs


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate CiteLink on the gold JSONL.")
    parser.add_argument("--data", default="data/gold.jsonl")
    parser.add_argument("--split", default="test", choices=["train", "val", "test", "case", "all"])
    parser.add_argument("--system", default="rules", choices=["rules", "hybrid", "model"])
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--output", default="")
    parser.add_argument("--threads", type=int, default=1)
    args = parser.parse_args()
    docs = load_docs(Path(args.data), args.split)
    if args.limit:
        docs = docs[: args.limit]
    model = None
    if args.system != "rules":
        from citelink.tagger import OnnxTagger

        model = OnnxTagger(threads=args.threads)
    total = {
        "documents": 0,
        "detection": {"tp": 0, "fp": 0, "fn": 0},
        "references": {"tp": 0, "fp": 0, "fn": 0},
        "linking": {"tp": 0, "fp": 0, "fn": 0},
        "matched": 0,
        "link_hits": 0,
        "by_style": defaultdict(lambda: {"gold": 0, "matched": 0, "linked": 0}),
    }
    for index, doc in enumerate(docs, start=1):
        if args.system == "model":
            pred = _model_only(doc["text"], model)
        else:
            pred = link_text(doc["text"], model=model if args.system == "hybrid" else None)
        part = score_doc(doc, pred)
        add_counts(total, part)
        total["documents"] += 1
        if index % 25 == 0 or index == len(docs):
            snap = finalize(total)
            print(
                f"{index}/{len(docs)} citeF1={snap['citation_detection']['f1']} "
                f"refF1={snap['reference_detection']['f1']} linkF1={snap['linking_end_to_end']['f1']}",
                flush=True,
            )
    result = finalize(total)
    result["split"] = args.split
    result["system"] = args.system
    result["documents"] = len(docs)
    text = json.dumps(result, indent=2)
    print(text)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")


def _model_only(text: str, model) -> dict:
    """Reference and citation spans come from the tagger; linking stays rule-based."""
    from citelink.citations import interpret_span
    from citelink.linking import drop_unlinked, link_citations
    from citelink.references import _make_reference
    from citelink.schema import Citation

    cites, ref_spans = model.predict(text)
    references = []
    for start, end, _conf in ref_spans:
        snippet = text[start:end].strip()
        if len(snippet) < 20:
            continue
        references.append(_make_reference(snippet, start, end, label=None, kind="bibliography"))
    for index, ref in enumerate(references):
        ref.index = index
    labels = {}
    parsed = []
    for cite in cites:
        found = interpret_span(text[cite.start:cite.end], labels)
        if not found:
            continue
        style, keys = found
        cite.style = style
        cite.keys = keys
        cite.text = text[cite.start:cite.end]
        parsed.append(cite)
    link_citations(parsed, references)
    parsed = drop_unlinked(parsed)
    return {
        "citations": [c.to_json() for c in parsed],
        "references": [r.to_json() for r in references],
    }


if __name__ == "__main__":
    main()
