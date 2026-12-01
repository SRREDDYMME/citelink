# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Word processor and markup inputs: DOCX family, ODT, RTF, legacy DOC, HTML.

Everything here uses the standard library. Legacy binary formats (.doc,
.wpd and similar) are converted to .docx first with LibreOffice running
headless, which works offline; ``antiword`` is a text-only fallback.

What is kept from the file, beyond the plain text:
  * superscript runs (``w:vertAlign w:val="superscript"``, superscript
    character styles, ODT ``style:text-position="super"``, RTF ``\\super``,
    HTML ``<sup>``) as citation signals;
  * real footnotes and endnotes, appended after the body as ``N<TAB>text``
    blocks, with their in-text marks inserted as superscript numbers;
  * reference-manager field codes: Zotero and Mendeley CSL citations,
    EndNote ``ADDIN EN.CITE`` and Word's own ``CITATION`` fields, with the
    span of the visible citation text and the cited items as CSL-JSON.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

from citelink.schema import Document

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
B = "{http://schemas.openxmlformats.org/officeDocument/2006/bibliography}"

DOCX_SUFFIXES = {".docx", ".docm", ".dotx", ".dotm"}
CONVERT_SUFFIXES = {".doc", ".dot", ".wpd", ".wps", ".pages", ".sxw", ".fodt"}
HTML_SUFFIXES = {".html", ".htm", ".xhtml"}


class _Builder:
    """Accumulates text with superscript spans, notes and field spans."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.length = 0
        self.supers: list[tuple[int, int]] = []

    def add(self, text: str, superscript: bool = False) -> None:
        if not text:
            return
        if superscript and text.strip():
            self.supers.append((self.length, self.length + len(text)))
        self.parts.append(text)
        self.length += len(text)

    def newline(self) -> None:
        if self.parts and not self.parts[-1].endswith("\n"):
            self.add("\n")

    def text(self) -> str:
        return "".join(self.parts)


# --------------------------------------------------------------------- DOCX

def load_docx(path: Path) -> Document:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())

        def read(name: str) -> ET.Element | None:
            if name not in names:
                return None
            return ET.fromstring(archive.read(name))

        body = read("word/document.xml")
        if body is None:
            raise ValueError(f"{path.name}: no word/document.xml; not a Word file")
        styles = read("word/styles.xml")
        footnotes = read("word/footnotes.xml")
        endnotes = read("word/endnotes.xml")
        sources = _word_sources([ET.fromstring(archive.read(n)) for n in names if n.startswith("customXml/item") and n.endswith(".xml") and "Props" not in n])
    reader = _DocxReader(_super_styles(styles), sources)
    notes: dict[str, dict[str, ET.Element]] = {"footnote": {}, "endnote": {}}
    for kind, root in (("footnote", footnotes), ("endnote", endnotes)):
        if root is None:
            continue
        for note in root.findall(f"{W}{kind}"):
            note_type = note.get(f"{W}type")
            if note_type in {"separator", "continuationSeparator", "continuationNotice"}:
                continue
            notes[kind][note.get(f"{W}id") or ""] = note
    reader.notes = notes
    reader.walk(body.find(f"{W}body") if body.find(f"{W}body") is not None else body)
    return reader.finish(str(path), "docx")


def _super_styles(styles: ET.Element | None) -> set[str]:
    found: set[str] = set()
    if styles is None:
        return found
    for style in styles.findall(f"{W}style"):
        rpr = style.find(f"{W}rPr")
        if rpr is None:
            continue
        align = rpr.find(f"{W}vertAlign")
        if align is not None and align.get(f"{W}val") == "superscript":
            found.add(style.get(f"{W}styleId") or "")
    return found


class _DocxReader:
    def __init__(self, super_styles: set[str], sources: dict[str, dict]):
        self.out = _Builder()
        self.super_styles = super_styles
        self.sources = sources
        self.notes: dict[str, dict[str, ET.Element]] = {}
        self.note_order: list[tuple[str, str, int]] = []  # kind, id, number
        self.fields: list[dict] = []
        self.stack: list[dict] = []
        self.number = 0
        self.controls: list[dict] = []

    # Fields: begin -> instr text -> separate -> visible result -> end.
    def _field_char(self, kind: str) -> None:
        if kind == "begin":
            self.stack.append({"instr": "", "phase": "instr", "start": None})
        elif kind == "separate" and self.stack:
            self.stack[-1]["phase"] = "result"
            self.stack[-1]["start"] = self.out.length
        elif kind == "end" and self.stack:
            field = self.stack.pop()
            start = field["start"] if field["start"] is not None else self.out.length
            self._record_field(field["instr"], start, self.out.length)

    def _record_field(self, instr: str, start: int, end: int) -> None:
        parsed = parse_field_instruction(instr, self.sources)
        if parsed and end > start:
            parsed.update({"start": start, "end": end})
            self.fields.append(parsed)

    def _in_instr(self) -> bool:
        return bool(self.stack) and self.stack[-1]["phase"] == "instr"

    def walk(self, element: ET.Element, superscript: bool = False) -> None:
        for child in list(element):
            tag = child.tag
            if tag == f"{W}p":
                self.walk(child)
                self.out.newline()
            elif tag == f"{W}r":
                self._run(child)
            elif tag == f"{W}sdt":
                self._content_control(child)
            elif tag == f"{W}fldSimple":
                start = self.out.length
                self.walk(child)
                self._record_field(child.get(f"{W}instr") or "", start, self.out.length)
            elif tag in {f"{W}del", f"{W}moveFrom", f"{W}sectPr", f"{W}pPr", f"{W}rPr", f"{W}commentRangeStart"}:
                continue
            elif tag == f"{MC}AlternateContent":
                choice = child.find(f"{MC}Choice")
                if choice is None:
                    choice = child.find(f"{MC}Fallback")
                if choice is not None:
                    self.walk(choice)
            elif tag == f"{W}tc":
                self.walk(child)
                self.out.add("\t")
            elif tag == f"{W}tr":
                self.walk(child)
                self.out.newline()
            else:
                self.walk(child)

    def _content_control(self, sdt: ET.Element) -> None:
        """Structured document tags: Mendeley Cite v3 citations and RefMateX/RefMaster controls."""
        props = sdt.find(f"{W}sdtPr")
        tag = alias = ""
        if props is not None:
            node = props.find(f"{W}tag")
            tag = (node.get(f"{W}val") or "") if node is not None else ""
            node = props.find(f"{W}alias")
            alias = (node.get(f"{W}val") or "") if node is not None else ""
        content = sdt.find(f"{W}sdtContent")
        start = self.out.length
        if content is not None:
            self.walk(content)
        end = self.out.length
        if not tag or end <= start:
            return
        self.controls.append({"start": start, "end": end, "tag": tag, "title": alias, "text": self.out.text()[start:end]})
        parsed = parse_content_control_tag(tag)
        if parsed:
            parsed.update({"start": start, "end": end})
            self.fields.append(parsed)

    def _run(self, run: ET.Element) -> None:
        rpr = run.find(f"{W}rPr")
        superscript = False
        if rpr is not None:
            align = rpr.find(f"{W}vertAlign")
            if align is not None and align.get(f"{W}val") == "superscript":
                superscript = True
            style = rpr.find(f"{W}rStyle")
            if style is not None and style.get(f"{W}val") in self.super_styles:
                superscript = True
        for child in list(run):
            tag = child.tag
            if tag == f"{W}fldChar":
                self._field_char(child.get(f"{W}fldCharType") or "")
            elif tag == f"{W}instrText":
                if self.stack:
                    self.stack[-1]["instr"] += child.text or ""
            elif self._in_instr():
                continue
            elif tag == f"{W}t":
                self.out.add(child.text or "", superscript)
            elif tag == f"{W}tab":
                self.out.add("\t")
            elif tag in {f"{W}br", f"{W}cr"}:
                self.out.add("\n")
            elif tag == f"{W}noBreakHyphen":
                self.out.add("-")
            elif tag == f"{W}sym":
                char = child.get(f"{W}char")
                if char:
                    try:
                        self.out.add(chr(int(char, 16) & 0xFFFF if int(char, 16) < 0xF000 else int(char, 16) - 0xF000))
                    except ValueError:
                        pass
            elif tag in {f"{W}footnoteReference", f"{W}endnoteReference"}:
                kind = "footnote" if tag == f"{W}footnoteReference" else "endnote"
                note_id = child.get(f"{W}id") or ""
                if child.get(f"{W}customMarkFollows") in {"1", "true"}:
                    # The visible mark is the next w:t in this run.
                    self.number += 1
                    self.note_order.append((kind, note_id, self.number))
                    continue
                self.number += 1
                self.note_order.append((kind, note_id, self.number))
                self.out.add(str(self.number), superscript=True)
            elif tag in {f"{W}footnoteRef", f"{W}endnoteRef", f"{W}delText", f"{W}lastRenderedPageBreak"}:
                continue
            elif tag == f"{MC}AlternateContent" or tag.endswith("}drawing") or tag.endswith("}pict"):
                # Text boxes: read their paragraphs once.
                for box in child.iter(f"{W}txbxContent"):
                    self.walk(box)
                    break

    def finish(self, path: str, fmt: str) -> Document:
        footnotes: list[tuple[int, int]] = []
        if self.note_order:
            self.out.newline()
            self.out.add("\n")
            for kind, note_id, number in self.note_order:
                note = self.notes.get(kind, {}).get(note_id)
                if note is None:
                    continue
                start = self.out.length
                self.out.add(f"{number}\t")
                inner = _DocxReader(self.super_styles, self.sources)
                inner.walk(note)
                body = inner.out.text().strip()
                base = self.out.length
                self.out.add(body)
                # Fields inside notes (Zotero in footnotes) keep their spans.
                lead = len(inner.out.text()) - len(inner.out.text().lstrip())
                for field in inner.fields:
                    shifted = dict(field)
                    shifted["start"] = base + field["start"] - lead
                    shifted["end"] = base + field["end"] - lead
                    if shifted["start"] >= base and shifted["end"] <= self.out.length:
                        self.fields.append(shifted)
                footnotes.append((start, self.out.length))
                self.out.add("\n")
        text = self.out.text()
        return Document(
            text=text,
            pages=1,
            superscript=self.out.supers,
            footnotes=footnotes,
            source_path=path,
            engine=fmt,
            format=fmt,
            field_citations=self.fields,
            content_controls=self.controls,
        )


# ------------------------------------------------------------ field codes


def parse_content_control_tag(tag: str) -> dict | None:
    """Mendeley Cite (v3) keeps CSL-JSON, base64-encoded, in the control's tag."""
    import base64

    upper = tag.upper()
    if not upper.startswith("MENDELEY_CITATION"):
        return None
    payload = tag.split("_", 3)[-1] if upper.startswith("MENDELEY_CITATION_V3_") else tag.split("_", 2)[-1]
    data = None
    for candidate in (payload, payload + "=" * (-len(payload) % 4)):
        try:
            data = json.loads(base64.b64decode(candidate, altchars=b"-_" if "-" in candidate or "_" in candidate else None).decode("utf-8"))
            break
        except Exception:
            continue
    if not isinstance(data, dict):
        return None
    items = []
    for item in data.get("citationItems") or []:
        record = dict(item.get("itemData") or {})
        if not record:
            continue
        if item.get("locator"):
            record["_locator"] = item["locator"]
        items.append(record)
    return {"manager": "mendeley", "items": items} if items else None

_CSL_JSON = re.compile(r"\{.*\}", re.S)


def parse_field_instruction(instr: str, sources: dict[str, dict] | None = None) -> dict | None:
    """Turn a field instruction into ``{"manager", "items"}`` or None."""
    code = instr.strip()
    if not code:
        return None
    upper = code.upper()
    if "CSL_CITATION" in upper or "ZOTERO_ITEM" in upper:
        manager = "zotero" if "ZOTERO" in upper else "mendeley"
        match = _CSL_JSON.search(code)
        if not match:
            return None
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError:
            payload = _loose_json(match.group(0))
            if payload is None:
                return None
        items = []
        for item in payload.get("citationItems", []):
            data = dict(item.get("itemData") or {})
            if not data and item.get("uris"):
                data = {"id": item.get("id"), "URL": item["uris"][0]}
            if item.get("locator"):
                data["_locator"] = item["locator"]
            items.append(data)
        if "mendeley" in json.dumps(payload.get("properties", {})).lower() or "mendeley" in code.lower():
            manager = "mendeley"
        return {"manager": manager, "items": items} if items else None
    if upper.startswith("ADDIN EN.CITE"):
        return _endnote_field(code)
    if upper.startswith("CITATION "):
        parts = code.split()
        tags = [parts[1]] if len(parts) > 1 else []
        for index, part in enumerate(parts):
            if part.lower() == "\\m" and index + 1 < len(parts):
                tags.append(parts[index + 1])
        items = [dict((sources or {}).get(tag) or {"id": tag}) for tag in tags]
        return {"manager": "word", "items": items} if items else None
    return None


def _loose_json(raw: str) -> dict | None:
    # Some writers double the quotes or leave trailing text after the JSON.
    for end in range(len(raw), 0, -1):
        if raw[end - 1] != "}":
            continue
        try:
            return json.loads(raw[:end])
        except json.JSONDecodeError:
            continue
    return None


def _endnote_field(code: str) -> dict | None:
    xml = code[code.find("<"):] if "<" in code else ""
    if not xml:
        return None
    items = []
    for cite in re.findall(r"<Cite\b.*?</Cite>", xml, re.S):
        item: dict = {}
        author = re.search(r"<Author>(.*?)</Author>", cite, re.S)
        year = re.search(r"<Year>(.*?)</Year>", cite, re.S)
        rec = re.search(r"<RecNum>(.*?)</RecNum>", cite, re.S)
        title = re.search(r"<title>(?:<style[^>]*>)?(.*?)(?:</style>)?</title>", cite, re.S)
        journal = re.search(r"<secondary-title>(?:<style[^>]*>)?(.*?)(?:</style>)?</secondary-title>", cite, re.S)
        doi = re.search(r"<electronic-resource-num>(?:<style[^>]*>)?(.*?)(?:</style>)?</electronic-resource-num>", cite, re.S)
        authors = re.findall(r"<author>(?:<style[^>]*>)?(.*?)(?:</style>)?</author>", cite, re.S)
        if rec:
            item["id"] = f"endnote-{rec.group(1).strip()}"
        names = authors or ([author.group(1)] if author else [])
        if names:
            item["author"] = [_split_name(html.unescape(name)) for name in names]
        if year and year.group(1).strip().isdigit():
            item["issued"] = {"date-parts": [[int(year.group(1).strip())]]}
        if title:
            item["title"] = html.unescape(title.group(1).strip())
        if journal:
            item["container-title"] = html.unescape(journal.group(1).strip())
        if doi:
            item["DOI"] = html.unescape(doi.group(1).strip())
        if item:
            items.append(item)
    return {"manager": "endnote", "items": items} if items else None


def _split_name(name: str) -> dict:
    name = name.strip()
    if "," in name:
        family, given = name.split(",", 1)
        return {"family": family.strip(), "given": given.strip()}
    pieces = name.split()
    if len(pieces) > 1:
        return {"family": pieces[-1], "given": " ".join(pieces[:-1])}
    return {"literal": name}


def _word_sources(roots: list[ET.Element]) -> dict[str, dict]:
    """Word's own bibliography store (customXml b:Sources) as CSL-JSON."""
    found: dict[str, dict] = {}
    for root in roots:
        if root.tag != f"{B}Sources":
            continue
        for source in root.findall(f"{B}Source"):
            tag = (source.findtext(f"{B}Tag") or "").strip()
            if not tag:
                continue
            item: dict = {"id": tag}
            kind = (source.findtext(f"{B}SourceType") or "").strip()
            item["type"] = {"JournalArticle": "article-journal", "Book": "book", "BookSection": "chapter",
                            "ConferenceProceedings": "paper-conference", "InternetSite": "webpage",
                            "Report": "report"}.get(kind, "article")
            people = []
            for person in source.iter(f"{B}Person"):
                people.append({"family": person.findtext(f"{B}Last") or "", "given": " ".join(
                    x for x in [person.findtext(f"{B}First"), person.findtext(f"{B}Middle")] if x)})
            corporate = source.find(f".//{B}Author/{B}Author/{B}Corporate")
            if corporate is not None and corporate.text:
                people.append({"literal": corporate.text})
            if people:
                item["author"] = people
            for field, key in (("Title", "title"), ("JournalName", "container-title"), ("BookTitle", "container-title"),
                               ("Volume", "volume"), ("Issue", "issue"), ("Pages", "page"), ("DOI", "DOI"),
                               ("URL", "URL"), ("Publisher", "publisher")):
                value = source.findtext(f"{B}{field}")
                if value and key not in item:
                    item[key] = value.strip()
            year = source.findtext(f"{B}Year")
            if year and year.strip()[:4].isdigit():
                item["issued"] = {"date-parts": [[int(year.strip()[:4])]]}
            found[tag] = item
    return found


# ---------------------------------------------------------------------- ODT

TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
STYLE = "{urn:oasis:names:tc:opendocument:xmlns:style:1.0}"
OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"


def load_odt(path: Path) -> Document:
    with zipfile.ZipFile(path) as archive:
        content = ET.fromstring(archive.read("content.xml"))
        styles = ET.fromstring(archive.read("styles.xml")) if "styles.xml" in archive.namelist() else None
    supers: set[str] = set()
    for root in (content, styles):
        if root is None:
            continue
        for style in root.iter(f"{STYLE}style"):
            props = style.find(f"{STYLE}text-properties")
            if props is not None and (props.get(f"{STYLE}text-position") or "").startswith(("super", "33%")):
                supers.add(style.get(f"{STYLE}name") or "")
    out = _Builder()
    notes: list[tuple[int, ET.Element]] = []
    fields: list[dict] = []
    open_marks: dict[str, tuple[int, dict]] = {}
    counter = [0]

    def walk(element: ET.Element, superscript: bool = False) -> None:
        if element.text and element.tag not in {f"{TEXT}note"}:
            out.add(element.text, superscript)
        for child in list(element):
            tag = child.tag
            child_super = superscript or (child.get(f"{TEXT}style-name") or "") in supers
            if tag in {f"{TEXT}p", f"{TEXT}h"}:
                walk(child, child_super)
                out.newline()
            elif tag == f"{TEXT}s":
                out.add(" " * int(child.get(f"{TEXT}c") or 1))
            elif tag == f"{TEXT}tab":
                out.add("\t")
            elif tag == f"{TEXT}line-break":
                out.add("\n")
            elif tag == f"{TEXT}note":
                counter[0] += 1
                out.add(str(counter[0]), superscript=True)
                body = child.find(f"{TEXT}note-body")
                if body is not None:
                    notes.append((counter[0], body))
            elif tag in {f"{TEXT}reference-mark-start", f"{TEXT}bookmark-start"}:
                name = child.get(f"{TEXT}name") or ""
                parsed = parse_field_instruction(_odt_field_name(name))
                if parsed:
                    open_marks[name] = (out.length, parsed)
            elif tag in {f"{TEXT}reference-mark-end", f"{TEXT}bookmark-end"}:
                name = child.get(f"{TEXT}name") or ""
                if name in open_marks:
                    start, parsed = open_marks.pop(name)
                    parsed.update({"start": start, "end": out.length})
                    fields.append(parsed)
            elif tag in {f"{TEXT}tracked-changes", f"{OFFICE}annotation"}:
                pass
            else:
                walk(child, child_super)
            if child.tail:
                out.add(child.tail, superscript)

    body = content.find(f"{OFFICE}body")
    walk(body if body is not None else content)
    footnotes: list[tuple[int, int]] = []
    if notes:
        out.newline()
        out.add("\n")
        for number, note_body in notes:
            start = out.length
            out.add(f"{number}\t")
            inner = _Builder()
            _odt_plain(note_body, inner)
            out.add(inner.text().strip())
            footnotes.append((start, out.length))
            out.add("\n")
    return Document(text=out.text(), superscript=out.supers, footnotes=footnotes, source_path=str(path),
                    engine="odt", format="odt", field_citations=fields)


def _odt_field_name(name: str) -> str:
    # Zotero stores "ZOTERO_ITEM CSL_CITATION {...} RNDxxxx" in the mark name.
    return re.sub(r"\s+RND\w+$", "", name)


def _odt_plain(element: ET.Element, out: _Builder) -> None:
    if element.text:
        out.add(element.text)
    for child in list(element):
        if child.tag == f"{TEXT}s":
            out.add(" ")
        elif child.tag == f"{TEXT}tab":
            out.add("\t")
        else:
            _odt_plain(child, out)
            if child.tag in {f"{TEXT}p", f"{TEXT}h"}:
                out.add(" ")
        if child.tail:
            out.add(child.tail)


# ---------------------------------------------------------------------- RTF

_RTF_SKIP = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer", "headerl", "headerr",
             "footerl", "footerr", "listtable", "listoverridetable", "rsidtbl", "generator", "xmlnstbl",
             "themedata", "colorschememapping", "latentstyles", "datastore", "fldinst", "object", "filetbl",
             "revtbl", "pgdsctbl", "mmathPr", "wgrffmtfilter"}


def load_rtf(path: Path) -> Document:
    raw = path.read_bytes().decode("latin-1")
    return parse_rtf(raw, str(path))


def parse_rtf(raw: str, path: str = "") -> Document:
    """Small RTF reader: text, \\super runs, \\footnote groups, Zotero fields."""
    out = _Builder()
    notes: list[tuple[int, str]] = []
    fields: list[dict] = []
    # Each group state: skip flag, superscript flag, uc skip count, footnote buffer.
    stack: list[dict] = []
    state = {"skip": False, "super": False, "uc": 1, "note": None, "fldinst": None, "fldrslt": None}
    index = 0
    pending_skip = 0
    length = len(raw)
    current_field: dict | None = None
    counter = 0

    def emit(text: str) -> None:
        if state["skip"]:
            if state.get("fldinst") is not None:
                state["fldinst"].append(text)
            return
        if state["note"] is not None:
            state["note"].append(text)
            return
        out.add(text, state["super"])

    while index < length:
        char = raw[index]
        if char == "{":
            stack.append(dict(state))
            if state.get("fldinst") is not None:
                state["fldinst"] = state["fldinst"]
            index += 1
            continue
        if char == "}":
            closing = state
            state = stack.pop() if stack else state
            if closing.get("note") is not None and state.get("note") is None:
                notes.append((closing["note_number"], "".join(closing["note"])))
            if closing.get("fldinst") is not None and state.get("fldinst") is None and closing.get("is_inst"):
                current_field = {"instr": "".join(closing["fldinst"]), "start": None}
            if closing.get("is_rslt") and current_field is not None:
                parsed = parse_field_instruction(current_field["instr"])
                if parsed and current_field["start"] is not None and out.length > current_field["start"]:
                    parsed.update({"start": current_field["start"], "end": out.length})
                    fields.append(parsed)
                current_field = None
            index += 1
            continue
        if char == "\\":
            if index + 1 < length and raw[index + 1] in "\\{}":
                emit(raw[index + 1])
                index += 2
                continue
            if index + 1 < length and raw[index + 1] == "'":
                hexcode = raw[index + 2:index + 4]
                index += 4
                if pending_skip:
                    pending_skip -= 1
                    continue
                try:
                    emit(bytes([int(hexcode, 16)]).decode("cp1252", "replace"))
                except ValueError:
                    pass
                continue
            if index + 1 < length and raw[index + 1] == "*":
                state["skip"] = True
                state["star"] = True
                index += 2
                continue
            match = re.match(r"\\([a-zA-Z]+)(-?\d+)? ?", raw[index:])
            if not match:
                if index + 1 < length and raw[index + 1] == "~":
                    emit("\u00a0")
                elif index + 1 < length and raw[index + 1] == "-":
                    pass
                elif index + 1 < length and raw[index + 1] in "\r\n":
                    emit("\n")
                index += 2
                continue
            word, arg = match.group(1), match.group(2)
            index += match.end()
            if word in _RTF_SKIP:
                state["skip"] = True
                if word == "fldinst":
                    state["fldinst"] = []
                    state["is_inst"] = True
                continue
            if word == "fldrslt":
                state["is_rslt"] = True
                if current_field is not None:
                    current_field["start"] = out.length
                continue
            if word in {"par", "line", "sect", "page"}:
                emit("\n")
            elif word == "tab":
                emit("\t")
            elif word == "cell":
                emit("\t")
            elif word == "row":
                emit("\n")
            elif word == "super":
                state["super"] = arg != "0"
            elif word in {"nosupersub", "sub", "plain"}:
                state["super"] = False
            elif word == "up" and arg and arg != "0":
                state["super"] = True
            elif word == "uc":
                state["uc"] = int(arg or 1)
            elif word == "u":
                code = int(arg or 0)
                if code < 0:
                    code += 65536
                emit(chr(code))
                pending_skip = state["uc"]
            elif word == "footnote":
                state["skip"] = False  # written as {\*\footnote ...}
                counter += 1
                # \chftn usually printed the mark already; write our own number.
                out.add(str(counter), superscript=True)
                state["note"] = []
                state["note_number"] = counter
                state["super"] = False
            elif word == "chftn":
                pass
            elif word in {"emdash"}:
                emit("\u2014")
            elif word in {"endash"}:
                emit("\u2013")
            elif word in {"lquote"}:
                emit("\u2018")
            elif word in {"rquote"}:
                emit("\u2019")
            elif word in {"ldblquote"}:
                emit("\u201c")
            elif word in {"rdblquote"}:
                emit("\u201d")
            elif word == "bin":
                index += int(arg or 0)
            continue
        if char in "\r\n":
            index += 1
            continue
        if pending_skip:
            pending_skip -= 1
            index += 1
            continue
        emit(char)
        index += 1
    footnotes: list[tuple[int, int]] = []
    if notes:
        out.newline()
        out.add("\n")
        for number, body in notes:
            start = out.length
            out.add(f"{number}\t{re.sub(r'\s+', ' ', body).strip()}")
            footnotes.append((start, out.length))
            out.add("\n")
    # The footnote mark run printed by \chftn can leave a stray superscript
    # digit next to ours; the merged span handles "11" vs "1" only if equal.
    return Document(text=out.text(), superscript=out.supers, footnotes=footnotes, source_path=path,
                    engine="rtf", format="rtf", field_citations=fields)


# --------------------------------------------------------------------- HTML

class _HtmlText(HTMLParser):
    """HTML to text, keeping <sup> (or CSS vertical-align: super) and notes.

    Footnote bodies (LibreOffice ``sdfootnoteN``, pandoc/Word ``fnN`` list
    items, ``role="doc-footnote"``/``doc-endnote``, ``class="footnote"``)
    become footnote spans that start with their number.
    """

    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "aside",
             "blockquote", "pre", "table", "ul", "ol", "dd", "dt", "header", "footer", "figcaption"}
    SKIP = {"script", "head", "noscript", "svg", "math", "title"}
    NOTE_ID = re.compile(r"^(?:sdfootnote|sdendnote|fn|footnote|endnote|ftn|edn|note)[-_]?(\d{1,4})$", re.I)

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out = _Builder()
        self.skip = 0
        self.stack: list[tuple[str, bool, bool]] = []  # tag, superscript, opened a note
        self.super_classes: set[str] = set()
        self.in_style = False
        self.style_text = ""
        self.note_start: int | None = None
        self.notes: list[tuple[int, int]] = []
        self.note_depth = 0

    def _is_super(self, tag: str, attrs: dict) -> bool:
        if tag == "sup":
            return True
        style = (attrs.get("style") or "").replace(" ", "").lower()
        if "vertical-align:super" in style:
            return True
        return any(c in self.super_classes for c in (attrs.get("class") or "").split())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "style":
            self.in_style = True
            return
        if tag in self.SKIP:
            self.skip += 1
            return
        if tag in {"br"}:
            self.out.add("\n")
            return
        parent_super = self.stack[-1][1] if self.stack else False
        superscript = parent_super or self._is_super(tag, attrs)
        note = False
        ident = attrs.get("id") or attrs.get("name") or ""
        role = (attrs.get("role") or "") + " " + (attrs.get("epub:type") or "")
        classes = attrs.get("class") or ""
        match = self.NOTE_ID.match(ident)
        if self.note_start is None and tag in {"div", "li", "aside", "p", "section"} and (
            (match and "anc" not in ident.lower() and "ref" not in ident.lower())
            or re.search(r"doc-(?:foot|end)note\b|\b(?:foot|end)note\b", role)
            or (tag != "section" and re.search(r"\b(?:footnote|endnote)\b", classes) and "ref" not in classes)
        ):
            self.out.newline()
            self.note_start = self.out.length
            self.note_depth = 0
            note = True
            if match:
                self.out.add(f"{int(match.group(1))}\t")
                self.note_label = str(int(match.group(1)))
        if self.note_start is not None and not note:
            self.note_depth += 1
        if tag in self.BLOCK and not note:
            self.out.newline()
        elif tag in {"td", "th"}:
            self.out.add("\t")
        self.stack.append((tag, superscript, note))

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False
            for match in re.finditer(r"\.([\w-]+)\s*\{[^}]*vertical-align\s*:\s*super", self.style_text):
                self.super_classes.add(match.group(1))
            return
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        # Pop to the matching tag (HTML in the wild is not always balanced).
        while self.stack:
            open_tag, _sup, note = self.stack.pop()
            if note and self.note_start is not None:
                self.notes.append((self.note_start, self.out.length))
                self.note_start = None
            elif self.note_start is not None:
                self.note_depth -= 1
            if open_tag == tag:
                break
        if tag in self.BLOCK:
            self.out.newline()

    def handle_data(self, data):
        if self.in_style:
            self.style_text += data
            return
        if self.skip:
            return
        data = re.sub(r"[ \t\r\n]+", " ", data)
        if not self.out.parts or self.out.parts[-1].endswith(("\n", "\t")):
            data = data.lstrip()
        label = getattr(self, "note_label", None)
        if label and data.strip():
            self.note_label = None
            if data.strip() == label:
                return  # the printed note number; ours is already there
        superscript = self.stack[-1][1] if self.stack else False
        if superscript and self.note_start is not None and self.out.length - self.note_start <= 6:
            superscript = False  # the number that opens a note body
        self.out.add(data, superscript)


def load_html(path: Path) -> Document:
    raw = path.read_bytes()
    match = re.search(rb"charset=[\"']?([\w-]+)", raw[:2000])
    encoding = match.group(1).decode() if match else "utf-8"
    return parse_html(raw.decode(encoding, errors="replace"), str(path))


def parse_html(markup: str, path: str = "") -> Document:
    parser = _HtmlText()
    parser.feed(markup)
    parser.close()
    text = parser.out.text()
    # A note body that is only a back-link arrow or empty is dropped.
    notes = [(a, b) for a, b in parser.notes if len(text[a:b].strip()) > 3]
    return Document(text=text, superscript=parser.out.supers, footnotes=notes, source_path=path, engine="html", format="html")


# ------------------------------------------------------------ conversions

def convert_with_libreoffice(path: Path, target: str = "docx") -> Path:
    """Convert a legacy file with LibreOffice headless (offline)."""
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        raise RuntimeError(
            f"{path.name}: reading {path.suffix} files needs LibreOffice (soffice) on PATH; "
            "or save the file as .docx first"
        )
    workdir = Path(tempfile.mkdtemp(prefix="citelink-"))
    profile = workdir / "profile"
    cmd = [binary, f"-env:UserInstallation=file://{profile}", "--headless", "--norestore",
           "--convert-to", target, "--outdir", str(workdir), str(path)]
    proc = subprocess.run(cmd, capture_output=True, timeout=180)
    produced = workdir / (path.stem + "." + target)
    if proc.returncode != 0 or not produced.exists():
        raise RuntimeError(f"LibreOffice could not convert {path.name}: {proc.stderr.decode('utf-8', 'replace')[:300]}")
    return produced


def load_legacy(path: Path) -> Document:
    try:
        converted = convert_with_libreoffice(path, "docx")
    except RuntimeError as error:
        antiword = shutil.which("antiword") if path.suffix.lower() == ".doc" else None
        if not antiword:
            raise
        proc = subprocess.run([antiword, "-w", "0", str(path)], capture_output=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(f"antiword failed on {path.name}") from error
        text = proc.stdout.decode("utf-8", "replace")
        return Document(text=text, source_path=str(path), engine="antiword", format=path.suffix.lower().lstrip("."),
                        warnings=["read with antiword: superscripts, footnote marks and field codes are lost"])
    try:
        document = load_docx(converted)
    finally:
        shutil.rmtree(converted.parent, ignore_errors=True)
    document.source_path = str(path)
    document.format = path.suffix.lower().lstrip(".")
    document.engine = "libreoffice+docx"
    return document
