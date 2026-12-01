# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Load a PDF or plain-text file into a single string with layout hints.

PDF reading order is column-aware. Superscript spans are recovered from
PDFium glyph sizes and baselines so Nature-style citations survive extraction. pdftotext
(poppler, an external GPL program, never bundled) runs only with ``--engine pdftotext``.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from citelink.schema import Document

_CHROME_FRACTION = 0.45


def load_path(path: str | Path, engine: str = "auto") -> Document:
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(source)
    suffix = source.suffix.lower()
    kind = _sniff(source, suffix)
    pdf_engines = {"pdfium", "pdftotext", "pypdf"}
    if kind != "pdf" and engine not in pdf_engines:
        loaded = _load_other(source, kind)
        if loaded is not None:
            return loaded
    if suffix == ".pdf" or kind == "pdf" or engine in pdf_engines:
        if engine == "pdftotext":
            return _load_pdftotext(source)
        if engine == "pdfium":
            return _load_pdfium(source)
        if engine == "pypdf":
            return _load_pypdf(source)
        # auto: PDFium (glyph boxes, best layout), then pypdf (pure Python), then pdftotext.
        errors = []
        for loader in (_load_pdfium, _load_pypdf):
            try:
                return loader(source)
            except ImportError as exc:
                errors.append(str(exc))
        # pdftotext (poppler, GPL) is an external program and runs only when
        # asked for with engine="pdftotext"; auto stays on permissive libraries.
        raise RuntimeError("no PDF engine available: install pypdfium2 or pypdf (" + "; ".join(errors) + ")")
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    pages = max(1, text.count("\f") + 1)
    text = text.replace("\f", "\n")
    return Document(text=text, pages=pages, source_path=str(source), engine="text", format="text")


SUPPORTED = {
    "pdf": [".pdf"],
    "docx": [".docx", ".docm", ".dotx", ".dotm"],
    "odt": [".odt", ".ott"],
    "rtf": [".rtf"],
    "legacy (LibreOffice)": [".doc", ".dot", ".wpd", ".wps", ".sxw", ".fodt", ".pages"],
    "html": [".html", ".htm", ".xhtml"],
    "markdown": [".md", ".markdown"],
    "json": [".json"],
    "text": [".txt", "(anything else)"],
}


def _sniff(source: Path, suffix: str) -> str:
    try:
        head = source.open("rb").read(8)
    except OSError:
        return "text"
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"{\\rtf"):
        return "rtf"
    if head.startswith(b"PK"):
        import zipfile

        try:
            with zipfile.ZipFile(source) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile:
            return "text"
        if "word/document.xml" in names:
            return "docx"
        if "content.xml" in names:
            return "odt"
        return "zip"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "legacy"  # OLE2: .doc, .wps, old .xls
    if suffix in {".doc", ".dot", ".wpd", ".wps", ".sxw", ".fodt", ".pages"}:
        return "legacy"
    if suffix in {".html", ".htm", ".xhtml"}:
        return "html"
    if suffix in {".md", ".markdown"}:
        return "markdown"
    if suffix == ".json":
        return "json"
    return "text"


def _load_other(source: Path, kind: str) -> Document | None:
    from citelink import office

    if kind == "docx":
        document = office.load_docx(source)
        document.format = source.suffix.lower().lstrip(".") or "docx"
        return document
    if kind == "odt":
        return office.load_odt(source)
    if kind == "rtf":
        return office.load_rtf(source)
    if kind == "legacy":
        return office.load_legacy(source)
    if kind == "html":
        return office.load_html(source)
    if kind == "json":
        import json

        from citelink.jsoninput import document_from_json

        return document_from_json(json.loads(source.read_text(encoding="utf-8-sig")), source=str(source))
    if kind == "markdown":
        return load_markdown(source.read_text(encoding="utf-8-sig", errors="replace"), str(source))
    if kind == "zip":
        raise ValueError(f"{source.name}: zip archive that is neither a Word nor an OpenDocument file")
    return None


def load_markdown(raw: str, path: str = "") -> Document:
    """Markdown: pandoc ``^1^`` and ``<sup>1</sup>`` become superscripts; ``[^1]`` notes become footnotes."""
    import re

    supers: list[tuple[int, int]] = []
    notes: dict[str, str] = {}

    def keep_note(match: "re.Match") -> str:
        notes[match.group(1)] = match.group(2).strip()
        return ""

    body = re.sub(r"(?m)^\[\^([^\]]+)\]:\s*(.+(?:\n(?:    |\t).+)*)", keep_note, raw)
    order: list[str] = []
    out: list[str] = []
    cursor = 0
    position = 0
    pattern = re.compile(r"\^([^\^\s]{1,40})\^|<sup>(.{1,40}?)</sup>|\[\^([^\]]+)\]")
    for match in pattern.finditer(body):
        out.append(body[position:match.start()])
        cursor += match.start() - position
        if match.group(3) is not None:
            if match.group(3) not in order:
                order.append(match.group(3))
            mark = str(order.index(match.group(3)) + 1)
        else:
            mark = match.group(1) or match.group(2)
        out.append(mark)
        supers.append((cursor, cursor + len(mark)))
        cursor += len(mark)
        position = match.end()
    out.append(body[position:])
    text = "".join(out)
    footnotes: list[tuple[int, int]] = []
    if order:
        text = text.rstrip("\n") + "\n\n"
        for number, key in enumerate(order, 1):
            start = len(text)
            text += f"{number}\t{notes.get(key, '')}"
            footnotes.append((start, len(text)))
            text += "\n"
    return Document(text=text, superscript=supers, footnotes=footnotes, source_path=path, engine="markdown", format="markdown")


def _load_pdfium(path: Path) -> Document:
    """PDFium engine (pypdfium2: Apache-2.0 / BSD-3-Clause, PDFium BSD-3-Clause).

    PDFium gives every glyph its box, baseline origin and transformation
    matrix. Glyphs are grouped into runs of one size on one baseline; a run
    that is smaller and raised above its line is a superscript. The runs then
    go through the same line grouping, column ordering, footnote and
    running-header logic as the pypdf engine.
    """
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(str(path))
    pages_lines: list[list[dict]] = []
    try:
        for index in range(len(document)):
            page = document[index]
            try:
                width, height = (float(v) for v in page.get_size())
                textpage = page.get_textpage()
                try:
                    by_orientation = _pdfium_segments(textpage, width, height)
                finally:
                    textpage.close()
            finally:
                page.close()
            lines = _lines_from_blocks(_segments_to_blocks(by_orientation.pop(0, []), width), width, height)
            for orient, segments in sorted(by_orientation.items()):
                if sum(len(seg[3]) for seg in segments) < 200:
                    continue  # axis labels, margin stamps
                w, h = (height, width) if orient in (90, 270) else (width, height)
                rotated = _lines_from_blocks(_segments_to_blocks(segments, w), w, h)
                for line in rotated:
                    line["footnote"] = False
                lines.extend(rotated)
            pages_lines.append(lines)
        count = len(document)
    finally:
        document.close()
    _drop_chrome(pages_lines)
    return _assemble(pages_lines, str(path), "pdfium", count)


def _pdfium_segments(textpage, width: float, height: float) -> dict[int, list[tuple]]:
    """(x0, baseline_from_top, size, text, x1) runs from PDFium's glyph boxes.

    Runs are keyed by orientation (0, 90, 180 or 270 degrees). Rotated text,
    such as a landscape table on a portrait page, is mapped into its own
    upright frame so it can be read line by line like the main text.
    """
    import ctypes
    import math

    import pypdfium2.raw as raw

    handle = textpage.raw
    count = raw.FPDFText_CountChars(handle)
    box = raw.FS_RECTF()
    matrix = raw.FS_MATRIX()
    ox, oy = ctypes.c_double(), ctypes.c_double()
    out: dict[int, list[tuple]] = {}
    cur: list | None = None  # [x0, base, size, chars, x1, orientation]

    def flush():
        nonlocal cur
        if cur is not None:
            text = "".join(cur[3])
            if text.strip():
                out.setdefault(cur[5], []).append((cur[0], cur[1], cur[2], text, cur[4]))
        cur = None

    # One call for the whole page's text instead of one per glyph.
    buffer = (ctypes.c_ushort * (count + 1))()
    raw.FPDFText_GetText(handle, 0, count, buffer)
    codes = buffer[:count]
    is_generated = raw.FPDFText_IsGenerated
    loose_box = raw.FPDFText_GetLooseCharBox
    char_origin = raw.FPDFText_GetCharOrigin
    get_matrix = raw.FPDFText_GetMatrix
    font_size = raw.FPDFText_GetFontSize
    # Glyphs of one text object share its matrix and font size (newer PDFium).
    text_object = getattr(raw, "FPDFText_GetTextObject", None)
    if text_object is not None:
        # Same C function, but returning a plain address that compares cheaply.
        proto = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)
        text_object = proto(ctypes.cast(text_object, ctypes.c_void_p).value)
        handle_p = ctypes.cast(handle, ctypes.c_void_p)
    last_object = None
    orient, slanted, size = 0, False, 1.0
    for i in range(count):
        code = codes[i]
        if code in (10, 13):
            flush()
            continue
        if code == 32 and is_generated(handle, i):
            if cur is not None:
                cur[3].append(" ")
            continue
        if 0xD800 <= code < 0xDC00 and i + 1 < count:
            low = codes[i + 1]
            if 0xDC00 <= low < 0xE000:
                code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)
        elif 0xDC00 <= code < 0xE000:
            continue  # low half of a pair already combined above
        if 0xD800 <= code < 0xE000:
            continue  # unpaired surrogate
        if code == 2:
            # PDFium reports a line-end hyphen (printed or soft) as U+0002.
            if cur is not None and cur[3] and cur[3][-1] in "-\u2010\xad":
                continue
            ch = "-"
        elif code < 32:
            continue
        else:
            ch = chr(code)
        key = text_object(handle_p, i) if text_object is not None else None
        if key is None or key != last_object:
            last_object = key
            get_matrix(handle, i, matrix)
            angle = math.degrees(math.atan2(matrix.b, matrix.a)) % 360
            orient = int(round(angle / 90.0)) % 4 * 90
            slanted = abs(((angle - orient + 180) % 360) - 180) > 3
            scale = abs(matrix.a * matrix.d - matrix.b * matrix.c) ** 0.5
            size = abs(font_size(handle, i)) * scale or 1.0
        if slanted:
            continue  # slanted text (watermarks, diagonal labels)
        loose_box(handle, i, box)
        char_origin(handle, i, ox, oy)
        left, right, bottom, top, oxv, oyv = box.left, box.right, box.bottom, box.top, ox.value, oy.value
        if orient == 0:
            x0, x1, base = left, right, height - oyv
        elif orient == 90:  # reads bottom to top; next line to the right
            x0, x1, base = bottom, top, oxv
        elif orient == 270:  # reads top to bottom; next line to the left
            x0, x1, base = height - top, height - bottom, width - oxv
        else:  # upside down
            x0, x1, base = width - right, width - left, oyv
        x0, x1, base = float(x0), float(x1), float(base)
        ch = ch.translate(_LIGATURES).replace("\xa0", " ")
        if cur is not None and cur[5] == orient:
            same_size = abs(size - cur[2]) <= 0.06 * max(size, cur[2])
            same_line = abs(base - cur[1]) <= 0.15 * max(size, cur[2])
            gap = x0 - cur[4]
            if same_size and same_line and -0.5 * size < gap < 0.45 * size:
                if gap > 0.12 * size and cur[3] and cur[3][-1] != " " and ch != " ":
                    cur[3].append(" ")
                cur[3].append(ch)
                cur[4] = max(cur[4], x1)
                continue
        flush()
        if ch == " ":
            continue
        cur = [x0, base, size, [ch], x1, orient]
    flush()
    return out


def _lines_from_blocks(blocks: list[dict], width: float, height: float) -> list[dict]:
    ordered = _order_blocks(blocks, width, height)
    lines: list[dict] = []
    for block in ordered:
        for line in block.get("lines", []):
            pieces: list[str] = []
            supers: list[tuple[int, int]] = []
            sizes: list[tuple[float, int]] = []
            cursor = 0
            for span in line.get("spans", []):
                raw = (span.get("text") or "").replace("\xa0", " ").replace("\u2009", " ")
                if raw == "":
                    continue
                if span.get("flags", 0) & 1:
                    supers.append((cursor, cursor + len(raw)))
                pieces.append(raw)
                sizes.append((float(span.get("size") or 0), len(raw)))
                cursor += len(raw)
            text = "".join(pieces)
            if not text.strip():
                continue
            weight = sum(size * n for size, n in sizes) / max(1, sum(n for _, n in sizes))
            bbox = line.get("bbox") or block.get("bbox") or (0, 0, 0, 0)
            lines.append(
                {
                    "text": text,
                    "supers": supers,
                    "size": weight,
                    "y0": float(bbox[1]),
                    "y1": float(bbox[3]),
                    "page_height": height,
                    "footnote": False,
                }
            )
    _mark_footnotes(lines, height)
    return lines


def _load_pypdf(path: Path) -> Document:
    """Pure-Python PDF engine (pypdf, BSD licence).

    pypdf has no line layout, so text-show operations are grouped into printed
    lines by baseline and split at column gutters; a run that is smaller and
    raised above its line's baseline is a superscript. The result feeds the
    same column ordering, footnote and running-header logic as the PDFium engine.
    """
    import logging

    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.ERROR)  # "Rotated text discovered" etc.
    reader = PdfReader(str(path))
    pages_lines: list[list[dict]] = []
    for page in reader.pages:
        box = page.mediabox
        width = float(box.width)
        height = float(box.height)
        segments = _pypdf_layout_segments(page, reader, width, height)
        if not segments:
            segments = _pypdf_visitor_segments(page, width, height, float(box.left), float(box.bottom))
        pages_lines.append(_lines_from_blocks(_segments_to_blocks(segments, width), width, height))
    _drop_chrome(pages_lines)
    document = _assemble(pages_lines, str(path), "pypdf", len(reader.pages))
    document.superscript_partial = True
    return document


def _pypdf_layout_segments(page, reader, width: float, height: float):
    """Text runs with real start and end x from pypdf's layout-mode parser.

    Returns (x0, baseline_from_top, size, text, x1) tuples, or None when this
    pypdf version lacks the parser. Layout mode drops the page's cm
    translation, so the text block is re-centred on the page.
    """
    try:
        from pypdf._text_extraction import _layout_mode
        from pypdf.generic import ArrayObject, ContentStream, StreamObject
    except Exception:
        return None
    try:
        contents = page.get("/Contents")
        if contents is None:
            return []
        contents = contents.get_object()
        if not isinstance(contents, (ArrayObject, StreamObject)):
            return []
        fonts = page._layout_mode_fonts()
        ops = iter(ContentStream(contents, reader, "bytes").operations)
        groups = _layout_mode.text_show_operations(ops, fonts, True)
    except Exception:
        return None
    raw = []
    for group in groups:
        text = (group.get("text") or "").translate(_LIGATURES).replace("\xa0", " ")
        if not text.strip():
            continue
        # Layout mode pads runs with spaces for its fixed-width grid.
        text = re.sub(r" {2,}", " ", text)
        size = abs(float(group.get("font_height") or 0)) or 1.0
        x0 = float(group.get("tx") or 0)
        x1 = float(group.get("displaced_tx") or x0)
        raw.append([x0, height - float(group.get("ty") or 0), size, text.replace("\n", " "), max(x1, x0)])
    if not raw:
        return []
    lo = min(r[0] for r in raw)
    hi = max(r[4] for r in raw)
    shift = (width - (hi - lo)) / 2 - lo if hi - lo < width else -lo
    return [(r[0] + shift, r[1], r[2], r[3], r[4] + shift) for r in raw]


def _pypdf_visitor_segments(page, width: float, height: float, x_origin: float, y_origin: float):
    segments: list[tuple] = []

    def visit(text, cm, tm, font_dict, font_size):
        if not text or not text.strip("\n"):
            return
        a, b, c, d, e, f = _matmul(tm, cm)
        scale = (abs(b) + abs(d)) or 1.0
        size = abs(float(font_size or 1.0)) * scale
        x = e - x_origin
        y = height - (f - y_origin)
        text = text.translate(_LIGATURES)
        for k, piece in enumerate(text.split("\n")):
            if piece.strip():
                segments.append((x, y + k * size * 1.2, size, piece, x + len(piece) * size * 0.5))

    try:
        page.extract_text(visitor_text=visit)
    except Exception:
        segments.clear()
    return segments


_LIGATURES = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st"})


def _matmul(m: list, n: list) -> tuple:
    a1, b1, c1, d1, e1, f1 = (float(v) for v in m)
    a2, b2, c2, d2, e2, f2 = (float(v) for v in n)
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


_LABEL_ONLY = re.compile(r"^\s*(?:\[\d{1,4}\]|\(\d{1,4}\)|\d{1,4}[.)]?)\s*$")


def _hanging_label(piece: list[int], segments: list[tuple], gap: float, main: float) -> bool:
    """A reference number set apart from its entry by a tab ("1.    Biswas, A.")."""
    if not piece or gap > 4.0 * main:
        return False
    return bool(_LABEL_ONLY.match("".join(segments[i][3] for i in piece)))


def _find_gutter(segments: list[tuple], width: float) -> tuple[float, float] | None:
    """The empty vertical strip between two text columns, if the page has one.

    Coverage is counted per text run over 1-pt bins in the middle 30-70% of
    the page; the widest strip that almost no run crosses, with plenty of
    text on both sides, is the gutter.
    """
    if len(segments) < 30 or width <= 0:
        return None
    lo, hi = int(width * 0.3), int(width * 0.7)
    cover = [0] * (hi - lo + 1)
    left = right = 0
    for x0, _, _, text, x1 in segments:
        if x1 <= width * 0.5:
            left += 1
        elif x0 >= width * 0.5:
            right += 1
        a, b = max(lo, int(x0)), min(hi, int(x1))
        for k in range(a, b + 1):
            cover[k - lo] += 1
    if left < 10 or right < 10:
        return None
    limit = max(1, int(0.04 * len(segments)))
    best = None
    k = 0
    while k < len(cover):
        if cover[k] <= limit:
            j = k
            while j + 1 < len(cover) and cover[j + 1] <= limit:
                j += 1
            run = (j - k + 1, k + lo, j + lo + 1)
            if run[0] >= 3 and (best is None or run[0] > best[0]):
                best = run
            k = j + 1
        else:
            k += 1
    if best is None:
        return None
    return (float(best[1]), float(best[2]))


def _segments_to_blocks(segments: list[tuple], width: float) -> list[dict]:
    """Group (x0, baseline-from-top, size, text, x1) runs into line blocks."""
    if not segments:
        return []
    gutter = _find_gutter(segments, width)
    g_mid = (gutter[0] + gutter[1]) / 2 if gutter else None
    order = sorted(range(len(segments)), key=lambda i: (segments[i][1], segments[i][0]))
    # Baseline clusters: a run joins the line whose baseline is within 0.3 of its
    # size, or sits up to 0.6 line-sizes above it while being smaller (superscript).
    rows: list[dict] = []
    for i in order:
        x, y, size, text, _ = segments[i]
        placed = False
        for row in reversed(rows[-8:]):
            base, main = row["base"], row["size"]
            if abs(y - base) <= 0.3 * min(size, main):
                row["runs"].append(i)
                placed = True
                break
            if size < 0.88 * main and 0 < base - y <= 0.6 * main:
                row["runs"].append(i)
                placed = True
                break
            if main < 0.88 * size and 0 < y - base <= 0.6 * size:
                row["runs"].append(i)
                row["base"], row["size"] = y, size
                placed = True
                break
        if not placed:
            rows.append({"base": y, "size": size, "runs": [i]})
    blocks: list[dict] = []
    for row in rows:
        runs = sorted(row["runs"], key=lambda i: segments[i][0])
        main = max(segments[i][2] for i in runs)
        base = max(segments[i][1] for i in runs if segments[i][2] >= 0.88 * main)
        pieces: list[list[int]] = [[]]
        last_end = None
        for i in runs:
            x, y, size, text, x1 = segments[i]
            crosses_gutter = g_mid is not None and last_end is not None and last_end <= g_mid <= x
            if last_end is not None and (
                (x - last_end > max(1.1 * main, 7.0) and not _hanging_label(pieces[-1], segments, x - last_end, main))
                or (crosses_gutter and x - last_end > 0.3 * main)
            ):
                pieces.append([])  # column gutter or a separate table cell
            pieces[-1].append(i)
            last_end = max(last_end or x1, x1)
        for piece in pieces:
            if not piece:
                continue
            spans = []
            prev_end = None
            prev_text = ""
            for i in piece:
                x, y, size, text, x1 = segments[i]
                if prev_end is not None and x - prev_end > 0.15 * size and not prev_text.endswith(" ") and not text.startswith(" "):
                    # A wide gap after a leading number is a note label ("3  See ..."):
                    # keep it as an en space, the way the notes parser expects.
                    wide = len(spans) == 1 and x - prev_end > 0.35 * main and re.fullmatch(r"\d{1,3}", prev_text.strip() or "x")
                    spans.append({"text": "\u2002" if wide else " ", "size": main, "flags": 0})
                raised = size < 0.88 * main and base - y > 0.15 * main
                spans.append({"text": text, "size": size, "flags": 1 if raised else 0})
                prev_end = x1
                prev_text = text
            if len(spans) > 1 and spans[0]["flags"] & 1 and re.fullmatch(r"\d{1,3}\s*", spans[0]["text"]):
                # A raised note number opening a line ("¹ Anne Baril ..."): mark
                # the label gap with an en space, as the notes parser expects.
                spans[0] = dict(spans[0], text=spans[0]["text"].rstrip() + "\u2002")
                if spans[1]["text"] == " ":
                    spans.pop(1)
            x0 = segments[piece[0]][0]
            x1 = max(segments[i][4] for i in piece)
            bbox = (x0, base - main, x1, base + 0.2 * main)
            blocks.append({"type": 0, "bbox": bbox, "lines": [{"bbox": bbox, "spans": spans}]})
    return blocks


def _order_blocks(blocks: list[dict], width: float, height: float) -> list[dict]:
    """Return one pseudo-block per printed line, in reading order.

    Lines, not blocks, are ordered: a layout block can hold lines from both columns in
    one block, and one-column reference lists (Pensoft) split long URLs into
    small blocks that must go back between their neighbouring lines.
    """
    rows = []
    for block in blocks:
        bx0, by0, bx1, by1 = block["bbox"]
        if (bx1 - bx0) < 2 or (by1 - by0) < 2:
            continue
        for line in block.get("lines", []):
            bbox = line.get("bbox") or block["bbox"]
            n = sum(len(span.get("text") or "") for span in line.get("spans", []))
            if n == 0:
                continue
            rows.append({"bbox": bbox, "lines": [line], "type": 0, "_n": n})
    if not rows:
        return []
    mid = width * 0.5
    margin = width * 0.03

    def crosses(row: dict) -> bool:
        x0, _, x1, _ = row["bbox"]
        return x0 < mid - margin and x1 > mid + margin

    total = sum(r["_n"] for r in rows) or 1
    side = [r for r in rows if not crosses(r)]
    left = [r for r in side if (r["bbox"][0] + r["bbox"][2]) / 2 < mid]
    right = [r for r in side if (r["bbox"][0] + r["bbox"][2]) / 2 >= mid]
    side_chars = sum(r["_n"] for r in side)
    two = len(left) >= 3 and len(right) >= 3 and side_chars >= 0.55 * total
    if not two:
        return _rows_top_down(rows)
    # Lines that cross the gutter (title, wide captions, footer licence)
    # split the page into bands; each band is read left column, then right.
    wide = sorted((r for r in rows if crosses(r)), key=lambda r: r["bbox"][1])
    ordered: list[dict] = []
    remaining = sorted(side, key=lambda r: r["bbox"][1])
    for cut in wide + [None]:
        limit = cut["bbox"][1] if cut is not None else float("inf")
        band = [r for r in remaining if r["bbox"][1] < limit]
        remaining = [r for r in remaining if r["bbox"][1] >= limit]
        ordered.extend(_rows_top_down([r for r in band if (r["bbox"][0] + r["bbox"][2]) / 2 < mid]))
        ordered.extend(_rows_top_down([r for r in band if (r["bbox"][0] + r["bbox"][2]) / 2 >= mid]))
        if cut is not None:
            ordered.append(cut)
    return ordered


def _rows_top_down(rows: list[dict]) -> list[dict]:
    """Top to bottom; pieces of one printed line stay left to right."""
    rows = sorted(rows, key=lambda r: ((r["bbox"][1] + r["bbox"][3]) / 2, r["bbox"][0]))
    out: list[list[dict]] = []
    for row in rows:
        centre = (row["bbox"][1] + row["bbox"][3]) / 2
        if out:
            last = out[-1][0]
            if abs(centre - (last["bbox"][1] + last["bbox"][3]) / 2) < 2.0:
                out[-1].append(row)
                continue
        out.append([row])
    ordered: list[dict] = []
    for group in out:
        ordered.extend(sorted(group, key=lambda r: r["bbox"][0]))
    return ordered


def _mark_footnotes(lines: list[dict], height: float) -> None:
    if not lines:
        return
    import re

    long = [line["size"] for line in lines if line["size"] > 0 and len(line["text"].strip()) > 70]
    sizes = long or [line["size"] for line in lines if line["size"] > 0]
    if not sizes:
        return
    sizes = sorted(sizes)
    body = sizes[len(sizes) // 2]
    small_cut = body * 0.92
    for line in lines:
        text = line["text"].strip()
        if re.match(r"\d{1,3}\u2002?(?=[A-Z‘'\"])", text) and line["y0"] > height * 0.32:
            line["footnote"] = True
            continue
        small = 0 < line["size"] <= small_cut and line["y0"] > height * 0.58
        if small and not re.search(r"(?i)creative commons|all rights reserved|\u00a9|open access article", text):
            line["footnote"] = True
    # Wrapped note lines sit under a note and stay in the bottom band.
    for index, line in enumerate(lines):
        if line["footnote"] or index == 0 or not lines[index - 1]["footnote"]:
            continue
        if line["y0"] <= height * 0.4:
            continue
        if line["size"] <= body * 0.96:
            line["footnote"] = True


def _drop_chrome(pages: list[list[dict]]) -> None:
    if len(pages) < 2:
        return
    counts: dict[str, int] = {}
    for lines in pages:
        seen: set[str] = set()
        for line in lines[:2] + lines[-2:]:
            key = _chrome_key(line["text"])
            if not key or len(key) > 140 or key in seen:
                continue
            seen.add(key)
            counts[key] = counts.get(key, 0) + 1
    threshold = max(2, int(len(pages) * _CHROME_FRACTION))
    banned = {key for key, count in counts.items() if count >= threshold}
    for lines in pages:
        kept = []
        for line in lines:
            if _chrome_key(line["text"]) in banned:
                continue
            kept.append(line)
        lines[:] = kept


def _chrome_key(text: str) -> str:
    return " ".join(text.split()).casefold()


def _assemble(pages: list[list[dict]], path: str, engine: str, n_pages: int) -> Document:
    parts: list[str] = []
    supers: list[tuple[int, int]] = []
    footnotes: list[tuple[int, int]] = []
    cursor = 0
    foot_start: int | None = None
    for page_index, lines in enumerate(pages):
        if page_index and parts:
            parts.append("\n")
            cursor += 1
            if foot_start is not None:
                footnotes.append((foot_start, cursor - 1))
                foot_start = None
        for line in lines:
            text = line["text"].rstrip()
            if text == "":
                continue
            is_foot = line["footnote"]
            if is_foot and foot_start is None:
                foot_start = cursor
            if not is_foot and foot_start is not None:
                footnotes.append((foot_start, cursor))
                foot_start = None
            base = cursor
            parts.append(text)
            for start, end in line["supers"]:
                if is_foot and start == 0:
                    continue  # the note's own number, not a citation
                start = min(start, len(text))
                end = min(end, len(text))
                if end > start:
                    supers.append((base + start, base + end))
            parts.append("\n")
            cursor = base + len(text) + 1
    if foot_start is not None:
        footnotes.append((foot_start, cursor))
    text = "".join(parts)
    return Document(
        text=text,
        pages=n_pages,
        superscript=supers,
        footnotes=_coalesce_footnotes(text, footnotes),
        source_path=path,
        engine=engine,
        format="pdf",
    )


def _coalesce_footnotes(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge footnote lines into blocks, splitting when a new note number starts."""
    if not spans:
        return []
    # The assembler already closes a footnote run when body text resumes.
    # Split a run into numbered notes.
    blocks: list[tuple[int, int]] = []
    for start, end in spans:
        chunk = text[start:end]
        # Find note starts inside the chunk.
        starts = []
        for match in __import__("re").finditer(r"(?m)^[ \t]*(\d{1,3})(?:[.)][ \t]|(?=[A-Z]))", chunk):
            starts.append(start + match.start())
        if len(starts) <= 1:
            blocks.append((start, end))
            continue
        for index, pos in enumerate(starts):
            nxt = starts[index + 1] if index + 1 < len(starts) else end
            blocks.append((pos, nxt))
    return [(a, b) for a, b in blocks if b > a]


def _load_pdftotext(path: Path) -> Document:
    binary = shutil.which("pdftotext")
    if not binary:
        raise RuntimeError("pdftotext is not installed")
    proc = subprocess.run(
        [binary, "-enc", "UTF-8", str(path), "-"],
        check=False,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace")[:400])
    raw = proc.stdout.decode("utf-8", "replace")
    pages = raw.split("\f")
    if pages and pages[-1] == "":
        pages = pages[:-1]
    text = "\n".join(pages)
    return Document(text=text, pages=max(1, len(pages)), source_path=str(path), engine="pdftotext")
