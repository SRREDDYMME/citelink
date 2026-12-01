# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Offline int8 ONNX token classifier.

The runtime imports onnxruntime and numpy only. Tokenization uses the bundled
vocab.txt. It never imports torch or transformers and never contacts the network.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

from citelink.schema import Citation, Key

LABELS_DEFAULT = ["O", "B-CIT", "I-CIT", "B-REF", "I-REF"]


def model_search_paths() -> list[Path]:
    """Where the int8 model may live, in order.

    1. ``$CITELINK_MODEL`` (explicit override),
    2. ``citelink/models/citelink-int8`` inside the package (wheel / vendored copy),
    3. ``<sys._MEIPASS>/citelink/models/citelink-int8`` and ``<_MEIPASS>/models/citelink-int8``
       (PyInstaller one-folder or one-file bundles),
    4. ``models/citelink-int8`` beside the package (source checkout).
    """
    import sys

    paths: list[Path] = []
    env = os.environ.get("CITELINK_MODEL")
    if env:
        paths.append(Path(env))
    here = Path(__file__).resolve().parent
    paths.append(here / "models" / "citelink-int8")
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        paths += [Path(bundle) / "citelink" / "models" / "citelink-int8", Path(bundle) / "models" / "citelink-int8"]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        paths += [exe_dir / "citelink" / "models" / "citelink-int8", exe_dir / "_internal" / "citelink" / "models" / "citelink-int8"]
    paths.append(here.parent / "models" / "citelink-int8")
    return paths


def default_model_dir() -> Path:
    paths = model_search_paths()
    for path in paths:
        if (path / "model.onnx").exists():
            return path
    return paths[0]


class OnnxTagger:
    def __init__(self, model_dir: str | Path | None = None, threads: int | None = None):
        import onnxruntime as ort

        from citelink.wordpiece import WordPieceTokenizer

        self.model_dir = Path(model_dir) if model_dir else default_model_dir()
        config_path = self.model_dir / "config.json"
        if not config_path.exists():
            raise FileNotFoundError(f"missing {config_path}")
        self.config = json.loads(config_path.read_text())
        self.labels: list[str] = self.config.get("labels") or LABELS_DEFAULT
        self.max_length = int(self.config.get("max_length", 160))
        self.threshold = float(self.config.get("citation_threshold", 0.55))
        self.parameters = int(self.config.get("parameters", 0))
        self.tokenizer = WordPieceTokenizer(self.model_dir / "vocab.txt")
        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        so.intra_op_num_threads = 0 if threads is None else int(threads)
        so.inter_op_num_threads = 1
        model_path = self.model_dir / "model.onnx"
        self.session = ort.InferenceSession(str(model_path), sess_options=so, providers=["CPUExecutionProvider"])
        self.input_names = [item.name for item in self.session.get_inputs()]

    def predict(self, text: str) -> tuple[list[Citation], list[tuple[int, int, float]]]:
        if not text.strip():
            return [], []
        scores = np.zeros((len(text), len(self.labels)), dtype=np.float32)
        counts = np.zeros(len(text), dtype=np.float32)
        windows = list(_char_windows(text, size=max(80, self.max_length * 3), overlap=60))
        batch_size = 8
        for start in range(0, len(windows), batch_size):
            batch = windows[start : start + batch_size]
            self._accumulate(text, batch, scores, counts)
        citations, ref_spans = _decode(text, scores, counts, self.labels, self.threshold)
        return citations, ref_spans

    def _accumulate(self, text: str, windows: list[tuple[int, int]], scores: np.ndarray, counts: np.ndarray) -> None:
        encodings = []
        bases = []
        for begin, end in windows:
            chunk = text[begin:end]
            encoding = self.tokenizer.encode(chunk)
            ids = encoding.ids
            if len(ids) > self.max_length:
                # Shrink the character window and retry once.
                shrink = max(20, int(len(chunk) * self.max_length / max(len(ids), 1)))
                chunk = chunk[:shrink]
                end = begin + len(chunk)
                encoding = self.tokenizer.encode(chunk)
                ids = encoding.ids[: self.max_length]
            if len(ids) < 3:
                continue
            encodings.append(encoding)
            bases.append(begin)
        if not encodings:
            return
        width = max(len(item.ids) for item in encodings)
        input_ids = np.zeros((len(encodings), width), dtype=np.int64)
        attention = np.zeros((len(encodings), width), dtype=np.int64)
        types = np.zeros((len(encodings), width), dtype=np.int64)
        for row, encoding in enumerate(encodings):
            ids = encoding.ids[:width]
            input_ids[row, : len(ids)] = ids
            attention[row, : len(ids)] = 1
        feeds = {}
        for name in self.input_names:
            if "mask" in name:
                feeds[name] = attention
            elif "type" in name:
                feeds[name] = types
            else:
                feeds[name] = input_ids
        logits = self.session.run(None, feeds)[0]
        for row, encoding in enumerate(encodings):
            base = bases[row]
            probs = _softmax(logits[row, : len(encoding.ids)])
            for index, (start, end) in enumerate(encoding.offsets):
                if end <= start:
                    continue
                g0, g1 = base + start, base + end
                if g0 < 0 or g1 > len(scores):
                    continue
                scores[g0:g1] += probs[index]
                counts[g0:g1] += 1.0


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=-1, keepdims=True)


def _char_windows(text: str, size: int, overlap: int):
    if len(text) <= size:
        yield 0, len(text)
        return
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            split = text.rfind(" ", start + size // 2, end)
            if split > start:
                end = split
        yield start, end
        if end >= len(text):
            break
        start = max(0, end - overlap)


def _decode(text, scores, counts, labels, threshold):
    averaged = np.zeros_like(scores)
    mask = counts > 0
    averaged[mask] = scores[mask] / counts[mask, None]
    scores = averaged
    pred = scores.argmax(axis=1)
    pred[counts == 0] = 0
    # Paint whitespace that sits inside a tagged span.
    label_ids = pred.tolist()
    for index, char in enumerate(text):
        if counts[index] != 0 or not char.isspace():
            continue
        left = index - 1
        right = index + 1
        while left >= 0 and counts[left] == 0:
            left -= 1
        while right < len(text) and counts[right] == 0:
            right += 1
        if left >= 0 and right < len(text):
            left_name = labels[label_ids[left]]
            right_name = labels[label_ids[right]]
            if left_name[2:] == right_name[2:] and left_name != "O" and right - left <= 3:
                if not (text[left] in "])" and text[right] in "[("):
                    label_ids[index] = label_ids[right] if labels[label_ids[right]].startswith("I-") else label_ids[left]
    citations: list[Citation] = []
    ref_spans: list[tuple[int, int, float]] = []
    index = 0
    n = len(text)
    while index < n:
        name = labels[label_ids[index]]
        if name == "O":
            index += 1
            continue
        kind = name.split("-", 1)[1]
        start = index
        index += 1
        while index < n:
            nxt = labels[label_ids[index]]
            if nxt == f"I-{kind}":
                index += 1
                continue
            break
        end = index
        while end > start and text[end - 1].isspace():
            end -= 1
        if end - start < 1:
            continue
        conf_slice = scores[start:end]
        count_slice = counts[start:end]
        if count_slice.sum() <= 0:
            continue
        # Average probability of this kind's B/I labels.
        kind_cols = [i for i, lab in enumerate(labels) if lab.endswith(kind)]
        conf = float((conf_slice[:, kind_cols].sum(axis=1) * (count_slice > 0)).sum() / max(1.0, (count_slice > 0).sum()))
        if kind == "CIT" and conf >= threshold:
            snippet = text[start:end]
            citations.append(
                Citation(
                    start=start,
                    end=end,
                    text=snippet,
                    style="model",
                    confidence=conf,
                    source="model",
                    keys=[],
                )
            )
        elif kind == "REF" and conf >= threshold:
            ref_spans.append((start, end, conf))
    return _merge_touching(citations), ref_spans


def _merge_touching(cites: list[Citation]) -> list[Citation]:
    if not cites:
        return []
    cites = sorted(cites, key=lambda item: item.start)
    merged = [cites[0]]
    for cite in cites[1:]:
        prev = merged[-1]
        if cite.start <= prev.end + 1:
            prev.end = max(prev.end, cite.end)
            prev.text = prev.text  # rebuilt by caller if needed
            prev.confidence = max(prev.confidence, cite.confidence)
        else:
            merged.append(cite)
    return merged
