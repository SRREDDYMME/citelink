# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""BERT WordPiece tokenizer with no torch and no Hugging Face Hub.

It loads vocab.txt from the model directory. Offsets refer to the original
string, which is what the ONNX tagger needs to paint character spans.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path


class WordPieceTokenizer:
    def __init__(self, vocab_path: str | Path, max_chars: int = 100):
        self.vocab = {}
        for index, line in enumerate(Path(vocab_path).read_text(encoding="utf-8").splitlines()):
            self.vocab[line] = index
        self.unk = "[UNK]"
        self.cls_id = self.vocab["[CLS]"]
        self.sep_id = self.vocab["[SEP]"]
        self.pad_id = self.vocab["[PAD]"]
        self.max_chars = max_chars

    def encode(self, text: str):
        ids: list[int] = []
        offsets: list[tuple[int, int]] = []
        for chars in _basic_tokenize(text):
            for piece_start, piece_end, piece in _wordpiece(chars, self.vocab, self.max_chars):
                ids.append(self.vocab.get(piece, self.vocab[self.unk]))
                offsets.append((piece_start, piece_end))
        return _Encoding(ids, offsets)


class _Encoding:
    def __init__(self, ids: list[int], offsets: list[tuple[int, int]]):
        self.ids = ids
        self.offsets = offsets


def _basic_tokenize(text: str) -> list[list[tuple[int, str]]]:
    """Yield words as lists of (original_index, normalized_char)."""
    normalized: list[tuple[int, str]] = []
    for index, char in enumerate(text):
        category = unicodedata.category(char)
        if char in {"\u0000", "\ufffd"} or category in {"Cc", "Cf", "Mn"}:
            continue
        if char.isspace() or category.startswith("Z"):
            normalized.append((index, " "))
            continue
        for piece in unicodedata.normalize("NFD", char.lower()):
            if unicodedata.category(piece) == "Mn":
                continue
            normalized.append((index, piece))
    words: list[list[tuple[int, str]]] = []
    buffer: list[tuple[int, str]] = []

    def flush() -> None:
        nonlocal buffer
        if buffer:
            words.append(buffer)
            buffer = []

    for index, char in normalized:
        if char == " ":
            flush()
        elif _is_punct(char) or _is_cjk(char):
            flush()
            words.append([(index, char)])
        else:
            buffer.append((index, char))
    flush()
    return words


def _is_cjk(char: str) -> bool:
    code = ord(char)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2A6DF
    )


def _is_punct(char: str) -> bool:
    if char in set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"):
        return True
    return unicodedata.category(char).startswith("P")


def _wordpiece(chars: list[tuple[int, str]], vocab: dict[str, int], max_chars: int):
    token = "".join(char for _, char in chars)
    if len(token) > max_chars:
        yield chars[0][0], chars[-1][0] + 1, "[UNK]"
        return
    cursor = 0
    while cursor < len(chars):
        matched = None
        for length in range(len(chars) - cursor, 0, -1):
            piece = "".join(char for _, char in chars[cursor : cursor + length])
            probe = piece if cursor == 0 else "##" + piece
            if probe in vocab:
                matched = (length, probe)
                break
        if matched is None:
            yield chars[0][0], chars[-1][0] + 1, "[UNK]"
            return
        length, probe = matched
        piece_chars = chars[cursor : cursor + length]
        yield piece_chars[0][0], piece_chars[-1][0] + 1, probe
        cursor += length
