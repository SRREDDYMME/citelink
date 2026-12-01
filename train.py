#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Fine-tune two small BERT taggers and export the better one as int8 ONNX.

Training reads data/gold.jsonl plus synthetic documents. The test split is
never loaded. Checkpoints stay under runs/. The shipped model is
models/citelink-int8/ and is what the CLI loads offline.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path

import numpy as np
import torch
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModelForTokenClassification, AutoTokenizer

from citelink.synth import synthetic_documents

LABELS = ["O", "B-CIT", "I-CIT", "B-REF", "I-REF"]
LABEL_TO_ID = {name: index for index, name in enumerate(LABELS)}
BACKBONES = {
    "tiny": "google/bert_uncased_L-2_H-128_A-2",
    "mini": "google/bert_uncased_L-4_H-256_A-4",
}


class WindowDataset(Dataset):
    def __init__(self, rows: list[dict]):
        self.rows = rows

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict:
        row = self.rows[index]
        return {
            "input_ids": torch.tensor(row["input_ids"], dtype=torch.long),
            "attention_mask": torch.tensor(row["attention_mask"], dtype=torch.long),
            "labels": torch.tensor(row["labels"], dtype=torch.long),
        }


def load_split(path: Path, split: str) -> list[dict]:
    docs = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            doc = json.loads(line)
            if doc.get("split") == split and not doc.get("synthetic"):
                docs.append(doc)
    return docs


def char_tags(doc: dict) -> list[int]:
    tags = [0] * len(doc["text"])
    for ref in doc["references"]:
        _paint(tags, ref["start"], ref["end"], LABEL_TO_ID["B-REF"], LABEL_TO_ID["I-REF"])
    for cite in doc["citations"]:
        _paint(tags, cite["start"], cite["end"], LABEL_TO_ID["B-CIT"], LABEL_TO_ID["I-CIT"])
    return tags


def _paint(tags: list[int], start: int, end: int, begin: int, inside: int) -> None:
    if start < 0 or end > len(tags) or end <= start:
        return
    tags[start] = begin
    for index in range(start + 1, end):
        tags[index] = inside


def windows_for_doc(doc: dict, tokenizer, max_len: int, stride: int) -> list[dict]:
    text = doc["text"]
    if not text.strip():
        return []
    tags = char_tags(doc)
    encoded = tokenizer(
        text,
        add_special_tokens=False,
        return_offsets_mapping=True,
        truncation=False,
    )
    ids = encoded["input_ids"]
    offsets = encoded["offset_mapping"]
    tok_labels = []
    for (start, end) in offsets:
        if end <= start:
            tok_labels.append(0)
            continue
        label = tags[start]
        if label == 0:
            label = next((tags[pos] for pos in range(start, min(end, len(tags))) if tags[pos]), 0)
        tok_labels.append(label)
    rows = []
    step = max(1, max_len - stride)
    # Keep every window that contains a citation or reference, plus some empty ones.
    empty_kept = 0
    for begin in range(0, max(1, len(ids)), step):
        chunk_ids = ids[begin : begin + max_len]
        chunk_labels = tok_labels[begin : begin + max_len]
        if len(chunk_ids) < 8:
            continue
        interesting = any(label != 0 for label in chunk_labels)
        if not interesting:
            empty_kept += 1
            if empty_kept > 2:
                continue
        rows.append(_pad(chunk_ids, chunk_labels, max_len, tokenizer))
        if begin + max_len >= len(ids):
            break
    return rows


def _pad(ids: list[int], labels: list[int], max_len: int, tokenizer) -> dict:
    cls = tokenizer.cls_token_id
    sep = tokenizer.sep_token_id
    ids = [cls] + ids[: max_len - 2] + [sep]
    labels = [-100] + labels[: max_len - 2] + [-100]
    attention = [1] * len(ids)
    while len(ids) < max_len:
        ids.append(tokenizer.pad_token_id)
        labels.append(-100)
        attention.append(0)
    return {"input_ids": ids, "attention_mask": attention, "labels": labels}


def build_rows(docs: list[dict], tokenizer, max_len: int, stride: int, cap: int, seed: int) -> list[dict]:
    rows: list[dict] = []
    for doc in docs:
        rows.extend(windows_for_doc(doc, tokenizer, max_len, stride))
        if len(rows) >= cap * 2:
            break
    rng = random.Random(seed)
    rng.shuffle(rows)
    return rows[:cap]


def span_f1(model, loader, device) -> float:
    model.eval()
    tp = fp = fn = 0
    with torch.no_grad():
        for batch in loader:
            batch = {key: value.to(device) for key, value in batch.items()}
            logits = model(**batch).logits
            pred = logits.argmax(dim=-1).cpu().numpy()
            gold = batch["labels"].cpu().numpy()
            for row in range(pred.shape[0]):
                gold_spans = _spans(gold[row], ignore=True)
                pred_spans = _spans(pred[row], ignore=False)
                matched = set()
                for g_span in gold_spans:
                    hit = next((index for index, p_span in enumerate(pred_spans) if p_span == g_span), None)
                    if hit is None:
                        fn += 1
                    else:
                        tp += 1
                        matched.add(hit)
                fp += len(pred_spans) - len(matched)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def _spans(labels: np.ndarray, ignore: bool) -> set[tuple[int, int, int]]:
    spans = set()
    start = None
    kind = None
    for index, label in enumerate(labels.tolist()):
        if ignore and label < 0:
            if start is not None:
                spans.add((start, index, kind))
                start = None
            continue
        if label in (1, 3):  # B-CIT, B-REF
            if start is not None:
                spans.add((start, index, kind))
            start = index
            kind = label
        elif label in (2, 4) and start is not None and (label == kind + 1):
            continue
        else:
            if start is not None:
                spans.add((start, index, kind))
                start = None
    if start is not None:
        spans.add((start, len(labels), kind))
    return spans


def train_one(name: str, backbone: str, train_rows: list[dict], val_rows: list[dict], epochs: int, batch_size: int, lr: float, out_dir: Path) -> dict:
    device = torch.device("cpu")
    tokenizer = AutoTokenizer.from_pretrained(backbone)
    model = AutoModelForTokenClassification.from_pretrained(
        backbone,
        num_labels=len(LABELS),
        id2label={i: lab for i, lab in enumerate(LABELS)},
        label2id=LABEL_TO_ID,
    )
    model.to(device)
    weights = torch.tensor([0.15, 3.0, 1.4, 2.0, 0.5], dtype=torch.float)
    loss_fn = torch.nn.CrossEntropyLoss(weight=weights, ignore_index=-100)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr)
    train_loader = DataLoader(WindowDataset(train_rows), batch_size=batch_size, shuffle=True)
    val_loader = DataLoader(WindowDataset(val_rows), batch_size=batch_size)
    best = {"f1": -1.0, "epoch": 0}
    out_dir.mkdir(parents=True, exist_ok=True)
    parameters = sum(param.numel() for param in model.parameters())
    print(f"{name} params={parameters} train_windows={len(train_rows)} val_windows={len(val_rows)}", flush=True)
    for epoch in range(1, epochs + 1):
        model.train()
        started = time.time()
        total_loss = 0.0
        steps = 0
        for batch in train_loader:
            batch = {key: value.to(device) for key, value in batch.items()}
            logits = model(input_ids=batch["input_ids"], attention_mask=batch["attention_mask"]).logits
            loss = loss_fn(logits.view(-1, len(LABELS)), batch["labels"].view(-1))
            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            total_loss += float(loss.item())
            steps += 1
            if steps == 1 or steps % 100 == 0:
                print(f"{name} step {steps} loss={total_loss / steps:.4f}", flush=True)
        score = span_f1(model, val_loader, device)
        print(
            f"{name} epoch {epoch} loss={total_loss / max(1, steps):.4f} spanF1={score:.4f} seconds={time.time() - started:.1f}",
            flush=True,
        )
        if score > best["f1"]:
            best = {"f1": score, "epoch": epoch}
            model.save_pretrained(out_dir)
            tokenizer.save_pretrained(out_dir)
    best["parameters"] = parameters
    best["backbone"] = backbone
    best["name"] = name
    (out_dir / "train_meta.json").write_text(json.dumps(best, indent=2))
    return best


def export_onnx(source: Path, dest: Path, meta: dict, threshold: float) -> None:
    import onnx
    from onnxruntime.quantization import QuantType, quantize_dynamic

    tokenizer = AutoTokenizer.from_pretrained(source)
    model = AutoModelForTokenClassification.from_pretrained(source)
    model.eval()
    dest.mkdir(parents=True, exist_ok=True)
    dummy_len = 16
    ids = torch.ones(1, dummy_len, dtype=torch.long)
    mask = torch.ones(1, dummy_len, dtype=torch.long)
    types = torch.zeros(1, dummy_len, dtype=torch.long)
    fp32_path = dest / "model.fp32.onnx"
    torch.onnx.export(
        model,
        (ids, mask, types),
        fp32_path,
        input_names=["input_ids", "attention_mask", "token_type_ids"],
        output_names=["logits"],
        dynamic_axes={
            "input_ids": {0: "batch", 1: "seq"},
            "attention_mask": {0: "batch", 1: "seq"},
            "token_type_ids": {0: "batch", 1: "seq"},
            "logits": {0: "batch", 1: "seq"},
        },
        opset_version=17,
        dynamo=False,
    )
    quantize_dynamic(str(fp32_path), str(dest / "model.onnx"), weight_type=QuantType.QInt8)
    fp32_path.unlink()
    tokenizer.save_pretrained(dest)
    ordered = [None] * len(tokenizer.get_vocab())
    for token, index in tokenizer.get_vocab().items():
        ordered[index] = token
    (dest / "vocab.txt").write_text("\n".join(ordered) + "\n", encoding="utf-8")
    # The runtime loads tokenizer.json only.
    config = {
        "labels": LABELS,
        "max_length": 128,
        "backbone": meta["backbone"],
        "parameters": meta["parameters"],
        "quantization": "int8",
        "citation_threshold": threshold,
        "val_span_f1": meta["f1"],
        "model_bytes": (dest / "model.onnx").stat().st_size,
    }
    (dest / "config.json").write_text(json.dumps(config, indent=2))
    print(f"exported {dest} bytes={config['model_bytes']} params={meta['parameters']}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="data/gold.jsonl")
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--max-len", type=int, default=128)
    parser.add_argument("--train-cap", type=int, default=12000)
    parser.add_argument("--val-cap", type=int, default=2000)
    parser.add_argument("--only", choices=["tiny", "mini", "both"], default="both")
    args = parser.parse_args()
    data = Path(args.data)
    train_docs = load_split(data, "train") + synthetic_documents(240)
    val_docs = load_split(data, "val")
    random.Random(0).shuffle(train_docs)
    random.Random(1).shuffle(val_docs)
    results = []
    names = ["tiny", "mini"] if args.only == "both" else [args.only]
    for name in names:
        backbone = BACKBONES[name]
        tokenizer = AutoTokenizer.from_pretrained(backbone)
        train_rows = build_rows(train_docs, tokenizer, args.max_len, stride=48, cap=args.train_cap, seed=0)
        val_rows = build_rows(val_docs, tokenizer, args.max_len, stride=64, cap=args.val_cap, seed=1)
        batch = 16 if name == "tiny" else 8
        lr = 5e-5 if name == "tiny" else 3e-5
        meta = train_one(name, backbone, train_rows, val_rows, args.epochs, batch, lr, Path("runs") / name)
        results.append(meta)
        del tokenizer
    results.sort(key=lambda item: item["f1"], reverse=True)
    winner = results[0]
    print("winner", json.dumps(winner), flush=True)
    export_onnx(Path("runs") / winner["name"], Path("models") / "citelink-int8", winner, threshold=0.55)
    (Path("runs") / "selection.json").write_text(json.dumps({"candidates": results, "winner": winner["name"]}, indent=2))


if __name__ == "__main__":
    main()
