# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Turn JATS / PMC XML into plain text with gold citation and reference spans.

Gold spans are expanded to the visible citation (brackets, parentheses, and
the author phrase of a narrative year-only xref) so they match what a reader
sees. Articles are split by journal, never by a random row inside a journal.
"""

from __future__ import annotations

import re
from xml.etree import ElementTree as ET

from citelink.textutil import YEAR_RE, squeeze_spaces

CASE_IDS = {
    "13805912",  # PLOS One, numeric brackets
    "13814907",  # Nature Communications, superscript
    "11167005",  # Scientific Reports, superscript
    "13815798",  # Cell Reports, superscript ranges
    "13813403",  # BMC Biology, numeric brackets
    "13814126",  # Science Advances, parenthetical numeric
    "13813048",  # Frontiers in Psychology, author-year
    "13814386",  # eLife, author-year
    "13815915",  # Ecology and Evolution, narrative
    "13752613",  # Journal of Advanced Nursing, APA narrative
    "13816097",  # PeerJ, author-year
    "13809971",  # PhytoKeys, author-year without comma
    "13815058",  # Eur J Philos Sci, narrative + ibid
    "13735515",  # Medical History, Chicago notes
    "13637992",  # JMIR Research Protocols, numeric ranges
}

TEST_JOURNALS = {
    "nature communications",
    "elife",
    "ecology and evolution",
    "science advances",
    "medical history",
    "phytokeys",
    "european journal for philosophy of science",
}
VAL_JOURNALS = {
    "scientific reports",
    "frontiers in psychology",
    "journal of advanced nursing",
    "bmc biology",
    "peerj",
    "frontiers in neuroscience",
}

_SKIP = {"tex-math", "mml:math", "inline-formula", "disp-formula", "graphic", "media", "inline-graphic"}
_BLOCK = {"p", "title", "sec", "abstract", "caption", "td", "tr", "label", "ack"}
_YEARISH = re.compile(r"^\s*(?:\(?\s*)?(?:(?:1[5-9]|20)\d{2}[a-z]?|n\.d\.|in\s+press|forthcoming)\s*(?:[,;].*)?\s*$", re.I)


def local(tag: str) -> str:
    return tag.split("}")[-1] if tag else ""


def parse_article(xml: str | bytes) -> dict | None:
    if isinstance(xml, str):
        xml = xml.encode("utf-8")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    article = root if local(root.tag) == "article" else next((el for el in root.iter() if local(el.tag) == "article"), None)
    if article is None:
        return None
    for el in article.iter():
        if "}" in el.tag:
            el.tag = local(el.tag)

    pmcid = _text_of(article.find("./front//article-id[@pub-id-type='pmc']")) or _text_of(
        article.find("./front//article-id[@pub-id-type='pmcid']")
    )
    journal = _text_of(article.find("./front//journal-title")) or ""
    title = _text_of(article.find("./front//article-title")) or ""
    numeric_id = re.sub(r"(?i)^PMC", "", pmcid or "")

    builder = _Builder()
    if title:
        builder.add(squeeze_spaces(title))
        builder.add("\n\n")
    abstract = article.find("./front/article-meta/abstract")
    if abstract is not None:
        builder.walk(abstract)
        builder.add("\n\n")
    body = article.find("./body")
    if body is not None:
        builder.walk(body)
    body_end = builder.pos

    notes = _collect_notes(article)
    references = _collect_refs(article)

    note_text_start = None
    if notes:
        builder.add("\n\nNotes\n")
        note_text_start = builder.pos
        for note in notes:
            note["start"] = builder.pos
            label = note.get("label") or ""
            prefix = f"{label} " if label and not note["text"].startswith(label) else ""
            builder.add(prefix + note["text"].strip())
            note["end"] = builder.pos
            note["text"] = squeeze_spaces((prefix + note["text"]).strip())
            builder.add("\n")

    ref_text_start = None
    if references:
        builder.add("\n\nReferences\n")
        ref_text_start = builder.pos
        for ref in references:
            ref["start"] = builder.pos
            label = ref.get("label") or ""
            body = ref["text"].strip()
            if label and not re.match(rf"^\[?{re.escape(label)}[\]).]?", body):
                body = f"{label}. {body}" if label.isdigit() else f"[{label}] {body}"
            builder.add(squeeze_spaces(body))
            ref["end"] = builder.pos
            ref["text"] = squeeze_spaces(body)
            builder.add("\n")

    text = builder.text()
    atoms = [atom for atom in builder.atoms if atom["end"] > atom["start"]]
    citations = _atoms_to_citations(text, atoms)
    # Ibid inside notes is part of the gold link chain.
    if notes:
        citations.extend(_ibid_in_notes(text, notes))

    references_out = []
    for ref in references:
        if "start" not in ref:
            continue
        references_out.append(ref)
    for note in notes:
        if note.get("bibliographic") or not references:
            references_out.append(
                {
                    "rid": note["id"],
                    "start": note["start"],
                    "end": note["end"],
                    "text": note["text"],
                    "label": note.get("label"),
                    "year": note.get("year"),
                    "authors": note.get("authors") or [],
                    "doi": note.get("doi"),
                    "kind": "note",
                }
            )

    if len(citations) < 1 or len(references_out) < 1:
        return None
    # Point footnote citations at the resolved note (ibid notes share a target).
    resolved = _resolve_note_targets(notes)
    for citation in citations:
        citation["rids"] = [resolved.get(rid, rid) for rid in citation["rids"]]

    return {
        "id": pmcid or numeric_id,
        "pmcid": numeric_id,
        "journal": journal,
        "title": squeeze_spaces(title),
        "split": assign_split(journal, numeric_id),
        "text": text,
        "citations": citations,
        "references": [
            {
                "rid": ref["rid"],
                "start": ref["start"],
                "end": ref["end"],
                "text": ref["text"],
                "label": ref.get("label"),
                "year": ref.get("year"),
                "authors": ref.get("authors") or [],
                "doi": ref.get("doi"),
            }
            for ref in references_out
            if ref.get("start") is not None
        ],
        "body_end": body_end,
        "synthetic": False,
    }


def assign_split(journal: str, pmc_numeric: str) -> str:
    if pmc_numeric in CASE_IDS:
        return "case"
    name = (journal or "").casefold().strip()
    if name in TEST_JOURNALS:
        return "test"
    if name in VAL_JOURNALS:
        return "val"
    return "train"


class _Builder:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.pos = 0
        self.atoms: list[dict] = []
        self.sup = 0
        self.ref_depth = 0

    def add(self, text: str) -> None:
        if not text:
            return
        text = (
            text.replace("\xa0", " ")
            .replace("\u2009", " ")
            .replace("\u00ad", "")
            .replace("\r", "")
            .replace("\t", " ")
        )
        # Keep offsets stable: collapse extra blank lines as the text is built.
        while text.startswith("\n") and self._trailing_newlines() >= 2:
            text = text[1:]
        if not text:
            return
        self.parts.append(text)
        self.pos += len(text)

    def text(self) -> str:
        return "".join(self.parts)

    def _trailing_newlines(self) -> int:
        count = 0
        for part in reversed(self.parts):
            for char in reversed(part):
                if char != "\n":
                    return count
                count += 1
            if count > 2:
                return count
        return count

    def walk(self, el: ET.Element) -> None:
        tag = el.tag
        if tag in _SKIP:
            if el.tail:
                self.add(el.tail)
            return
        if tag in {"ref-list", "fn-group"}:
            if el.tail:
                self.add(el.tail)
            return
        if tag == "ref":
            self.ref_depth += 1
        if tag == "sup":
            self.sup += 1
        if tag == "xref" and self.ref_depth == 0 and (el.get("ref-type") or "") in {"bibr", "fn"}:
            start = self.pos
            kind = el.get("ref-type")
            was_sup = self.sup > 0 or _ancestor_is_sup(el)
            if el.text:
                self.add(el.text)
            for child in list(el):
                self.walk(child)
            end = self.pos
            rids = (el.get("rid") or "").split()
            if end > start and rids:
                self.atoms.append(
                    {"start": start, "end": end, "rids": rids, "sup": was_sup or _inside_sup_markup(el), "kind": kind}
                )
            if tag == "sup":
                self.sup -= 1
            if el.tail:
                self.add(el.tail)
            return
        if tag in _BLOCK and self.pos and not self._endswith_break():
            self.add("\n")
        if el.text:
            self.add(el.text)
        for child in list(el):
            self.walk(child)
        if tag == "sup":
            self.sup -= 1
        if tag == "ref":
            self.ref_depth -= 1
        if tag in _BLOCK:
            self.add("\n")
        if el.tail:
            self.add(el.tail)

    def _endswith_break(self) -> bool:
        return bool(self.parts) and self.parts[-1].endswith("\n")


def _ancestor_is_sup(el: ET.Element) -> bool:
    # ElementTree does not expose parents. The caller tracks depth instead.
    return False


def _inside_sup_markup(el: ET.Element) -> bool:
    return el.tag == "sup" or any(child.tag == "sup" for child in el.iter())


def _text_of(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return squeeze_spaces("".join(el.itertext()))


def _plain(el: ET.Element) -> str:
    """Visible text with a space at element boundaries that the XML omits."""
    parts: list[str] = []

    def walk(node: ET.Element) -> None:
        if node.text:
            parts.append(node.text)
        for child in list(node):
            if _needs_space(parts, child.text):
                parts.append(" ")
            walk(child)
            if child.tail:
                if _needs_space(parts, child.tail):
                    parts.append(" ")
                parts.append(child.tail)

    walk(el)
    return squeeze_spaces("".join(parts))


def _needs_space(parts: list[str], nxt: str | None) -> bool:
    if not parts or not nxt:
        return False
    prev = parts[-1]
    if not prev or prev[-1].isspace() or nxt[:1].isspace():
        return False
    if nxt[:1] in ",.;:)]}" or prev[-1] in "([{/":
        return False
    return True


def _clean_label(label: str | None) -> str | None:
    if not label:
        return None
    label = squeeze_spaces(label).strip("[]() ")
    label = label.rstrip(".")
    return label or None


def _collect_refs(article: ET.Element) -> list[dict]:
    refs = []
    for ref in article.findall("./back//ref-list//ref"):
        rid = ref.get("id") or f"ref{len(refs)+1}"
        label = _clean_label(_text_of(ref.find("./label")) or None)
        surnames = [_text_of(el) for el in ref.findall(".//surname")]
        surnames = [s for s in surnames if s]
        years = [_text_of(el) for el in ref.findall(".//year")]
        year = years[0] if years else None
        doi = None
        for pub in ref.findall(".//pub-id"):
            if (pub.get("pub-id-type") or "").lower() == "doi" and pub.text:
                doi = pub.text.strip()
                break
        text = _plain(ref)
        if label:
            text = re.sub(rf"^{re.escape(label)}\s*", "", text).strip()
        refs.append(
            {
                "rid": rid,
                "label": label,
                "text": text,
                "year": year,
                "authors": surnames[:8],
                "doi": doi,
                "kind": "bibliography",
            }
        )
    return refs


def _collect_notes(article: ET.Element) -> list[dict]:
    notes = []
    for fn in article.findall("./back//fn"):
        fid = fn.get("id") or f"fn{len(notes)+1}"
        label = _clean_label(_text_of(fn.find("./label")) or None)
        text = _plain(fn)
        if label:
            text = re.sub(rf"^{re.escape(label)}\s*", "", text).strip()
        surnames = [_text_of(el) for el in fn.findall(".//surname")]
        years = [_text_of(el) for el in fn.findall(".//year")]
        doi = None
        for pub in fn.findall(".//pub-id"):
            if (pub.get("pub-id-type") or "").lower() == "doi" and pub.text:
                doi = pub.text.strip()
        ibid = bool(re.search(r"(?i)\bibid", text))
        bibliographic = bool(surnames or years or doi or ibid or re.search(r"(?:19|20)\d{2}", text))
        notes.append(
            {
                "id": fid,
                "label": label,
                "text": text,
                "authors": [s for s in surnames if s][:8],
                "year": years[0] if years else None,
                "doi": doi,
                "ibid": ibid,
                "bibliographic": bibliographic,
            }
        )
    return notes


def _resolve_note_targets(notes: list[dict]) -> dict[str, str]:
    resolved: dict[str, str] = {}
    previous = None
    for note in notes:
        if note.get("ibid") and previous:
            resolved[note["id"]] = previous
        else:
            resolved[note["id"]] = note["id"]
            if note.get("bibliographic", True):
                previous = note["id"]
    return resolved


def _atoms_to_citations(text: str, atoms: list[dict]) -> list[dict]:
    atoms = sorted(atoms, key=lambda atom: atom["start"])
    expanded = [_expand_atom(text, atom) for atom in atoms]
    merged = _merge_atoms(text, expanded)
    citations = []
    for atom in merged:
        start, end = _include_wrappers(text, atom["start"], atom["end"])
        snippet = text[start:end]
        if not snippet.strip():
            continue
        citations.append(
            {
                "start": start,
                "end": end,
                "text": snippet,
                "rids": atom["rids"],
                "style": _style_of(snippet, atom),
            }
        )
    return citations


def _expand_atom(text: str, atom: dict) -> dict:
    start, end = atom["start"], atom["end"]
    snippet = text[start:end]
    if atom["kind"] == "bibr" and _YEARISH.match(snippet):
        left = text[max(0, start - 90) : start]
        match = re.search(
            r"([A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+){0,2}"
            r"(?:\s+et\s+al\.?)?(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’\-]+){0,2})\s*[,()]?\s*$",
            left,
        )
        if GOLD_FIXES:
            left = text[max(0, start - 140) : start]
            match = _NAME_BEFORE_YEAR.search(left) or match
        if match:
            start = start - (len(left) - match.start(1))
    atom = dict(atom)
    atom["start"] = start
    atom["end"] = end
    return atom


# Gold v1 fixes (round 2): some publishers put the <xref> after the first part
# of the visible author name, e.g. "Brown-<xref>Deveaux et al. 2022</xref>",
# "van <xref>Daalen et al. 2024</xref>", or "International Council of
# <xref>Nurses 2020</xref>". The visible citation starts at the name, so the
# gold span is extended over that prefix. Set GOLD_FIXES = False to rebuild the
# round-1 gold exactly.
GOLD_FIXES = True
_GN = r"[A-ZÀ-ÖØ-ÞĀ-ž](?:[^\W\d_]|['’\-\u2010\u2011])+"
_GP = r"(?:(?:van|von|de|del|della|der|den|da|di|dos|du|la|le|ter|ten)\s+){0,2}"
_NAME_BEFORE_YEAR = re.compile(
    rf"(?<![\w'’\-\u2010])("
    r"(?!(?:As|In|See|The|While|Following|According|Both|Unlike|Like|Recently|Similarly|Thus|However|Also|And|But|For|From|Since|After|Before|Although|Our|This|These|When|Where|Here|Using|With)\b)"
    rf"(?:{_GN}\s+(?:(?:of|for|the|on|and|&)\s+)?){{0,6}}{_GP}{_GN}"
    r"(?:\s*,?\s+et\s+al\.?)?"
    rf"(?:\s*(?:,|and|&)\s+{_GP}{_GN}){{0,3}}(?:\s*,?\s+et\s+al\.?)?"
    r")['’]?s?\s*[,()]?\s*$"
)


def _merge_atoms(text: str, atoms: list[dict]) -> list[dict]:
    if not atoms:
        return []
    merged = [dict(atoms[0], rids=list(atoms[0]["rids"]))]
    for atom in atoms[1:]:
        prev = merged[-1]
        gap = text[prev["end"] : atom["start"]]
        if (
            atom["start"] >= prev["end"]
            and len(gap) <= 30
            and re.fullmatch(r"[\s,;:/\-–—\[\]\(\)]*(?:and|&|e\.g\.|cf\.|see)?[\s,;:/\-–—\[\]\(\)]*", gap, re.I)
        ):
            prev["end"] = atom["end"]
            prev["rids"].extend(atom["rids"])
            prev["sup"] = prev["sup"] and atom["sup"]
            prev["kind"] = atom["kind"] if prev["kind"] == atom["kind"] else "bibr"
        else:
            merged.append(dict(atom, rids=list(atom["rids"])))
    # Unique rids, stable order.
    for atom in merged:
        seen = []
        for rid in atom["rids"]:
            if rid not in seen:
                seen.append(rid)
        atom["rids"] = seen
    return merged


def _include_wrappers(text: str, start: int, end: int) -> tuple[int, int]:
    if start > 0 and text[start - 1] == "[" and end < len(text) and text[end] == "]":
        return start - 1, end + 1
    if start > 0 and text[start - 1] == "(" and end < len(text) and text[end] == ")":
        inside = text[start:end]
        # Include the parentheses when they wrap this citation and little else.
        if len(inside) < 180:
            return start - 1, end + 1
    return start, end


def _style_of(snippet: str, atom: dict) -> str:
    text = squeeze_spaces(snippet)
    if atom.get("kind") == "fn":
        return "footnote"
    if re.search(r"(?i)\bibid|\bop\.\s*cit|\bloc\.\s*cit", text):
        return "note"
    if re.match(r"^\[[A-Z][A-Za-z+]{1,12}\d{2}", text):
        return "alphanumeric"
    if text.startswith("["):
        return "numeric_bracket"
    if atom.get("sup") and re.fullmatch(r"[\d\s,;–—\-\[\]]+", text):
        return "superscript"
    if re.fullmatch(r"[\(\[]?\d[\d\s,;–—\-]*[\)\]]?", text) and not text.startswith("["):
        if text.startswith("("):
            return "numeric_paren"
        return "superscript"
    if re.match(r"^[A-Z].+\((?:19|20)\d{2}", text) or re.match(r"^[A-Z][A-Za-z'’\-]+(?:\s+et\s+al\.?)?\s+(?:19|20)\d{2}", text):
        return "narrative"
    if re.fullmatch(r"[A-Z][A-Za-z'’\-]+(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’\-]+)?\s+\d{1,4}", text) and not YEAR_RE.search(text):
        return "mla_author_page"
    if YEAR_RE.search(text) or re.search(r"(?i)n\.d\.|in\s+press|forthcoming", text):
        return "author_year"
    return "other"


def _ibid_in_notes(text: str, notes: list[dict]) -> list[dict]:
    found = []
    for note in notes:
        if "start" not in note:
            continue
        chunk_start = note["start"]
        chunk = text[chunk_start : note["end"]]
        for match in re.finditer(r"(?i)\bibid(?:em)?\.?(?:,?\s*p{1,2}\.?\s*\d+(?:\s*[-–]\s*\d+)?)?", chunk):
            found.append(
                {
                    "start": chunk_start + match.start(),
                    "end": chunk_start + match.end(),
                    "text": match.group(0),
                    "rids": [note["id"]],
                    "style": "note",
                }
            )
    return found
