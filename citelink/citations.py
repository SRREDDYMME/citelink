# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Rule-based in-text citation detector.

High-precision patterns cover the styles used across journals. Risky patterns
(bare numbers, parenthetical numbers, superscripts) are enabled only when the
parsed reference list makes them unambiguous.
"""

from __future__ import annotations

import re

from citelink.schema import Citation, Key, Reference
from citelink.textutil import SUP_CHARS, YEAR_OR_STATUS, squeeze_spaces

_PREFIX = re.compile(
    r"(?i)^(?:(?:but\s+)?see\s+also|see|e\.g\.|eg|cf\.|compare|reviewed\s+in|"
    r"for\s+example|i\.e\.|ie|viz\.)\s*[,:]?\s*"
)
_FIG = re.compile(
    r"(?i)^(fig(?:ure)?s?|tables?|tabs?|eq(?:uation)?s?|sec(?:tion)?s?|"
    r"appendi(?:x|ces)|schemes?|charts?|algorithms?|theorems?|lemmas?|"
    r"suppl(?:ement(?:ary)?)?|box(?:es)?|plates?)\b"
)
_YEAR = re.compile(rf"(?i)\b({YEAR_OR_STATUS})\b")
_BRACKET = re.compile(r"\[([^\[\]]{1,350})\]", re.S)
_UP = "A-ZÀ-ÖØ-ÞĀ-ž"
# One surname: capital (accents allowed) then letters, apostrophes, hyphens.
_N = rf"[{_UP}](?:[^\W\d_]|['’\-\u2010\u2011])+"
_P = r"(?:(?:van|von|de|del|della|di|da|dos|das|du|le|la|der|den|ter|ten)\s+){0,2}"
_NB = r"(?<![\w'’\-\u2010\u2011])"
_IBID = re.compile(
    rf"(?i)(?:(?P<who>{_N}),\s+)?(?P<kind>ibid(?:em)?\.?|op\.\s*cit\.?|loc\.\s*cit\.?)"
    r"(?P<tail>(?:,?\s*(?:p{1,2}\.?\s*)\d+(?:\s*[-–—]\s*\d+)?)?)"
)
_NARRATIVE = re.compile(
    rf"""(?x)
    {_NB}
    (?P<authors>
        {_P}{_N}
        (?:
            \s+et\s+al\.?['’]?s?
          | (?:\s*(?:,|&|and)\s+{_P}{_N}){{1,4}}(?:\s*,?\s+et\s+al\.?)?
        )?
    )
    (?:['’]s|['’])?
    \s*
    \(
        (?P<inside>[^()]{{1,180}})
    \)
    """
)
_STOP_AUTHORS = {
    "figure", "figures", "table", "tables", "equation", "equations", "section",
    "sections", "appendix", "chapter", "page", "pages", "volume", "vol", "ref",
    "refs", "reference", "references", "however", "although", "because", "using",
    "between", "among", "study", "studies", "paper", "these", "those", "this",
    "that", "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december", "monday", "results",
    "discussion", "introduction", "methods", "supplementary", "additional",
    "online", "copyright", "creative", "nature", "science", "springer", "elsevier",
    "wiley", "frontiers", "plos", "peerj", "as", "in", "on", "by", "we", "it",
    "at", "or", "an", "be", "to", "from", "with", "per", "via", "for",
}


def interpret_span(snippet: str, labels: dict[str, int] | None = None) -> tuple[str, list[Key]] | None:
    """Parse a model-proposed span into a style and keys, if it looks like a citation."""
    labels = labels or {}
    text = snippet.strip()
    if not text:
        return None
    if text.startswith("[") and text.endswith("]"):
        parsed = _parse_bracket_body(text[1:-1], labels)
        if parsed:
            return parsed
    if text.startswith("(") and text.endswith(")"):
        inner = text[1:-1]
        keys = _author_year_keys(inner)
        if keys:
            return "author_year", keys
        numbers = _expand_numbers(inner) if re.fullmatch(r"[\d\s,;/\-–—]+", squeeze_spaces(inner)) else []
        if numbers and (not labels or any(str(n) in labels for n in numbers)):
            return "numeric_paren", [Key(kind="numeric", raw=inner, numbers=numbers)]
    keys = _author_year_keys(text)
    if keys and re.search(r"[A-Za-z]", text):
        style = "narrative" if re.match(r"^[A-Z]", text) and "(" in text else "author_year"
        return style, keys
    if re.fullmatch(r"[\d\s,;/\-–—]+", squeeze_spaces(text)):
        numbers = _expand_numbers(text)
        if numbers and (not labels or any(str(n) in labels for n in numbers)):
            return "superscript", [Key(kind="numeric", raw=text, numbers=numbers)]
    if re.search(r"(?i)\bibid|\bop\.\s*cit", text):
        return "note", [Key(kind="ibid", raw=text)]
    return None


def detect_citations(
    text: str,
    refs: list[Reference],
    superscript: list[tuple[int, int]] | None = None,
    mask: list[tuple[int, int]] | None = None,
    notes: list[Reference] | None = None,
    superscript_partial: bool = False,
) -> list[Citation]:
    """``superscript_partial``: the extractor marks only some superscripts
    (pypdf), so the flattened-superscript guess runs alongside them."""
    labels = _label_index(refs)
    note_labels = _label_index(notes or [])
    masked = _Mask(mask or [])
    found: list[Citation] = []

    has_numeric_labels = any((ref.label or "").strip().isdigit() for ref in refs) or any(key.isdigit() for key in note_labels)
    allow_numeric = has_numeric_labels or not (refs or notes)
    found.extend(_brackets(text, labels, masked, allow_numeric=allow_numeric))
    found.extend(_parentheticals(text, labels, masked, found))
    found.extend(_narratives(text, masked, found))
    found.extend(_bare_author_years(text, masked, found))
    if _superscripts_enabled(labels, note_labels, found) or _superscripts_sequential(text, superscript or [], labels):
        found.extend(_superscripts(text, superscript or [], labels, note_labels, masked, found, notes or []))
    if note_labels:
        found.extend(_note_line_markers(text, note_labels, masked, found))
    found.extend(_unicode_superscripts(text, labels, masked, found))
    # Ibid / op. cit. stay visible inside notes and bibliographies; the other
    # detectors are masked so years inside reference entries are not citations.
    found.extend(_ibid(text, _Mask([]), found, note_mode=bool(note_labels)))
    found.extend(_inline_superscript_guess(text, labels, masked, found, [] if superscript_partial else (superscript or []), note_labels))

    found = _drop_enumerations(text, found)
    found = _drop_minor_numeric_paren(found)
    found = _resolve_overlaps(found)
    found.sort(key=lambda item: (item.start, item.end))
    return found


def _drop_minor_numeric_paren(found: list[Citation]) -> list[Citation]:
    """In a superscript paper, single "(1)" "(2)" marks are list items."""
    supers = sum(1 for cite in found if cite.style in {"superscript", "footnote"})
    paren = [cite for cite in found if cite.style == "numeric_paren"]
    if supers < 10 or len(paren) >= 0.5 * supers:
        return found
    def single(cite: Citation) -> bool:
        return all(len(key.numbers or []) <= 1 for key in cite.keys)
    return [cite for cite in found if not (cite.style == "numeric_paren" and single(cite))]


class _Mask:
    def __init__(self, spans: list[tuple[int, int]]):
        self.spans = [(a, b) for a, b in spans if b > a]

    def covers(self, start: int, end: int) -> bool:
        for a, b in self.spans:
            if start < b and end > a and min(end, b) - max(start, a) >= (end - start) * 0.5:
                return True
        return False


def _label_index(refs: list[Reference]) -> dict[str, int]:
    out: dict[str, int] = {}
    for ref in refs:
        if ref.label:
            out[ref.label.strip()] = ref.index
            out[ref.label.strip().lstrip("0") or "0"] = ref.index
    return out


def _brackets(text: str, labels: dict[str, int], mask: _Mask, allow_numeric: bool = True) -> list[Citation]:
    cites: list[Citation] = []
    for match in _BRACKET.finditer(text):
        if mask.covers(match.start(), match.end()):
            continue
        body = match.group(1)
        if _FIG.match(squeeze_spaces(body)):
            continue
        parsed = _parse_bracket_body(body, labels)
        if not parsed:
            continue
        style, keys = parsed
        # Drop numeric brackets that match no known label when we have a
        # numbered bibliography. Keep them when the bibliography has no
        # numeric labels yet (parser miss) only if every number is small
        # and at least one label exists... if labels exist, require a hit.
        if style == "numeric_bracket":
            if not allow_numeric:
                continue
            numbers = [n for key in keys for n in key.numbers]
            if labels and (not numbers or not any(str(n) in labels for n in numbers)):
                continue
        if style == "alphanumeric" and labels:
            if not any(key.label in labels for key in keys if key.label):
                # Still keep the span; the linker can recover from author+year
                # encoded in the label. Drop only if it is a single token that
                # looks like a callout such as [Fig1] which _FIG already caught.
                pass
        cites.append(Citation(
            start=match.start(),
            end=match.end(),
            text=text[match.start():match.end()],
            style=style,
            confidence=0.96 if style == "numeric_bracket" else 0.9,
            source="rules",
            keys=keys,
        ))
    return cites


def _parse_bracket_body(body: str, labels: dict[str, int]) -> tuple[str, list[Key]] | None:
    cleaned = squeeze_spaces(body.replace("\n", " "))
    cleaned = _PREFIX.sub("", cleaned).strip(" ,;")
    if not cleaned or _FIG.match(cleaned):
        return None
    if re.fullmatch(r"[\d\s,;/\-–—]+", cleaned) and re.search(r"\d", cleaned):
        numbers = _expand_numbers(cleaned)
        if not numbers:
            return None
        if any(n >= 1500 for n in numbers):
            return None
        if labels and not any(str(n) in labels for n in numbers):
            return None
        return "numeric_bracket", [Key(kind="numeric", raw=cleaned, numbers=numbers)]
    alnum_keys = _alphanumeric_keys(cleaned)
    if alnum_keys and not re.search(r"\d{3,}", cleaned):
        return "alphanumeric", alnum_keys
    if _YEAR.search(cleaned) and re.search(r"[A-Z]", cleaned):
        keys = _author_year_keys(cleaned)
        if keys:
            return "author_year", keys
    return None


def _alphanumeric_keys(body: str) -> list[Key]:
    parts = [part.strip() for part in re.split(r"\s*[;,]\s*", body) if part.strip()]
    keys: list[Key] = []
    pattern = re.compile(r"^[A-Z][A-Za-z]{1,10}\+?\d{2}(?:\d{2})?[a-z]?$")
    if not parts or not all(pattern.match(part) for part in parts):
        # A single label with no separator.
        if pattern.match(body):
            parts = [body]
        else:
            return []
    for part in parts:
        keys.append(Key(kind="alphanumeric", raw=part, label=part, year=_alnum_year(part)))
    return keys


def _alnum_year(label: str) -> str | None:
    match = re.search(r"(\d{2,4})([a-z])?$", label)
    if not match:
        return None
    digits = match.group(1)
    suffix = match.group(2) or ""
    if len(digits) == 4:
        return digits + suffix
    two = int(digits)
    year = 2000 + two if two < 40 else 1900 + two
    return f"{year}{suffix}"


def _expand_numbers(body: str) -> list[int]:
    numbers: list[int] = []
    for part in re.split(r"[,;/]", body):
        part = part.strip()
        if not part:
            continue
        range_match = re.fullmatch(r"(\d{1,3})\s*[-–—]\s*(\d{1,3})", part)
        if range_match:
            start_n, end_n = int(range_match.group(1)), int(range_match.group(2))
            if end_n < start_n or end_n - start_n > 25:
                return []
            numbers.extend(range(start_n, end_n + 1))
            continue
        if re.fullmatch(r"\d{1,3}", part):
            numbers.append(int(part))
            continue
        return []
    # Deduplicate preserving order.
    seen: set[int] = set()
    ordered: list[int] = []
    for number in numbers:
        if number not in seen and number > 0:
            seen.add(number)
            ordered.append(number)
    return ordered


def _parentheticals(
    text: str,
    labels: dict[str, int],
    mask: _Mask,
    existing: list[Citation],
) -> list[Citation]:
    cites: list[Citation] = []
    numeric_hits = 0
    candidates: list[tuple[int, int, str, list[Key]]] = []
    for start, end, body in _iter_parens(text):
        if mask.covers(start, end):
            continue
        if any(start < cite.end and end > cite.start for cite in existing):
            continue
        body = _dehyphen(body)
        cleaned = squeeze_spaces(body.replace("\n", " "))
        cleaned = _PREFIX.sub("", cleaned).strip(" ,;")
        if not cleaned or _FIG.match(cleaned):
            continue
        if re.fullmatch(r"[\d\s,;/\-–—]+", cleaned):
            numbers = _expand_numbers(cleaned)
            if not numbers or any(n >= 1500 for n in numbers):
                continue
            if _standalone_paren(text, start, end):
                continue
            if labels and all(str(n) in labels for n in numbers):
                numeric_hits += 1
                candidates.append((start, end, "numeric_paren", [Key(kind="numeric", raw=cleaned, numbers=numbers)]))
            continue
        # MLA: (Smith 23) or (Smith and Jones 23-25), no year.
        mla = _mla_keys(cleaned)
        if mla and not _YEAR.search(cleaned):
            cites.append(_cite(text, start, end, "mla_author_page", 0.84, mla))
            continue
        if _YEAR.search(cleaned) and re.search(r"[A-Za-z]", cleaned):
            keys = _author_year_keys(cleaned)
            if keys:
                cites.append(_cite(text, start, end, "author_year", 0.93, keys))
    # Parenthetical numbers are a real style (ACS, some Science layouts) but
    # they are also equation numbers. Require several hits before keeping them.
    if numeric_hits >= 3:
        for start, end, style, keys in candidates:
            cites.append(_cite(text, start, end, style, 0.9, keys))
    return cites


def _standalone_paren(text: str, start: int, end: int) -> bool:
    """Equation numbers are usually the only thing on their line."""
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end < 0:
        line_end = len(text)
    return text[line_start:line_end].strip() == text[start:end].strip()


def _iter_parens(text: str):
    stack: list[int] = []
    for index, char in enumerate(text):
        if char in "()" and stack and index - stack[0] > 400:
            # An opener that never closed ("1) item", a lost line) must not
            # swallow every later parenthesis in the document.
            stack = [s for s in stack if index - s <= 400]
        if char == "(":
            stack.append(index)
        elif char == ")" and stack:
            start = stack.pop()
            if len(stack) == 0 and 1 < index - start <= 400:
                yield start, index + 1, text[start + 1 : index]


def _narratives(text: str, mask: _Mask, existing: list[Citation]) -> list[Citation]:
    cites: list[Citation] = []
    for match in _NARRATIVE.finditer(text):
        if mask.covers(match.start(), match.end()):
            continue
        if any(match.start() < cite.end and match.end() > cite.start for cite in existing):
            continue
        authors_raw = match.group("authors")
        first = authors_raw.split()[0].strip(",").casefold()
        if first in _STOP_AUTHORS:
            continue
        inside = squeeze_spaces(match.group("inside"))
        # The name must be a word, not an acronym ("SCI (Fang et al., 2019)"),
        # and the parenthesis must open with the year, not other authors.
        if not re.search(r"[a-zà-ÿ]", authors_raw.split()[-1] if authors_raw.split() else ""):
            acronym = bool(re.fullmatch(r"[A-Z][A-Z&]{1,9}", authors_raw.strip()))
            # A bare acronym is a corporate author only as "WHO (2018)"; it is
            # kept only if linking finds that organisation in the list.
            year_only = re.fullmatch(r"(?:1[5-9]|20)\d{2}[a-z]?", squeeze_spaces(match.group("inside")).strip())
            if not re.search(r"(?i)et\s+al", authors_raw) and not (acronym and year_only):
                continue
        if not re.match(rf"(?i)^(?:(?:see|e\.g\.|cf\.|i\.e\.)\s*,?\s*)?(?:{YEAR_OR_STATUS})", inside):
            continue
        # Narrative form is "Name (2020)" or "Name (2020, p. 12)", not
        # "Name (Smith, 2020)" which is someone else's parenthetical.
        if re.match(r"^[A-Z][a-z]+,", inside) and _YEAR.search(inside):
            continue
        if not _YEAR.search(inside):
            continue
        keys = _author_year_keys(authors_raw + ", " + inside)
        if not keys:
            keys = _author_year_keys(inside)
            for key in keys:
                key.authors = _split_authors(authors_raw)
                key.et_al = key.et_al or bool(re.search(r"(?i)et\s+al", authors_raw))
        if not keys:
            continue
        cites.append(_cite(text, match.start(), match.end(), "narrative", 0.9, keys))
    return cites


_BARE_YEAR = re.compile(
    rf"""(?x)
    {_NB}
    (?P<authors>
        {_P}{_N}
        (?:
            \s+et\s+al\.?
          | (?:\s+(?:and|&)\s+{_P}{_N}){{1,3}}
        )
    )
    ,?\s+
    (?P<years>
        (?:1[5-9]|20)\d{{2}}[a-z]?
        (?:\s*,\s*(?:(?:1[5-9]|20)\d{{2}}[a-z]?|[a-z]\b))*
    )
    (?!\w)
    """
)


def _bare_author_years(text: str, mask: _Mask, existing: list[Citation]) -> list[Citation]:
    """Author-year mentions with no parentheses: ``Merritt et al. 2015``."""
    cites: list[Citation] = []
    for match in _BARE_YEAR.finditer(text):
        if mask.covers(match.start(), match.end()):
            continue
        if any(match.start() < cite.end and match.end() > cite.start for cite in existing):
            continue
        first = match.group("authors").split()[0].casefold()
        if first in _STOP_AUTHORS:
            continue
        keys = _author_year_keys(match.group("authors") + " " + match.group("years"))
        if not keys:
            continue
        cites.append(_cite(text, match.start(), match.end(), "narrative", 0.86, keys))
    return cites


def _mla_keys(body: str) -> list[Key]:
    match = re.fullmatch(
        r"([A-Z][A-Za-z'’\-]+(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’\-]+)?)"
        r"\s+(\d{1,4}(?:\s*[-–—]\s*\d{1,4})?)",
        body.strip(),
    )
    if not match:
        return []
    page = match.group(2)
    if re.fullmatch(r"(?:19|20)\d{2}", page):
        return []
    return [Key(kind="mla", raw=body, authors=_split_authors(match.group(1)), pages=page)]


def _superscripts_enabled(labels: dict[str, int], note_labels: dict[str, int], found: list[Citation]) -> bool:
    """Superscripts are citations only in numeric or note styles.

    Bracket-heavy papers (PLOS) and author-year papers (Frontiers) use
    superscripts for affiliations and table notes.
    """
    numeric = {key for key in labels if key.isdigit()}
    notes = {key for key in note_labels if key.isdigit()}
    brackets = sum(1 for cite in found if cite.style == "numeric_bracket")
    authorish = sum(1 for cite in found if cite.style in {"author_year", "narrative", "mla_author_page"})
    if len(notes) >= 3 and brackets < 8:
        return True
    if len(numeric) < 3:
        return False
    if brackets >= 5:
        return False
    if authorish >= 8 and brackets < 3:
        return False
    return True


def _superscripts_sequential(text: str, spans: list[tuple[int, int]], labels: dict[str, int]) -> bool:
    """Layout superscripts that count 1, 2, 3, ... through the numbered list.

    Endnote papers (Taylor & Francis humanities) can also contain enough
    parenthetical years to look author-year, but superscripts running in
    order through the labels are the citation system.
    """
    numeric = {int(key) for key in labels if key.isdigit()}
    if len(numeric) < 8 or not spans:
        return False
    chain = 0
    for start, end in sorted(spans):
        raw = text[start:end].strip()
        # One span can hold a whole group ("1–3", "5,6") when the extractor
        # keeps superscript runs together.
        if not re.fullmatch(r"\d{1,3}(?:\s*[,\u2013\u2014-]\s*\d{1,3})*", raw):
            continue
        for number in (int(n) for n in re.findall(r"\d+", raw)):
            if 0 < number - chain <= 3:
                chain = number
    return chain >= 8 and chain >= 0.5 * max(numeric)


def _superscripts(
    text: str,
    spans: list[tuple[int, int]],
    labels: dict[str, int],
    note_labels: dict[str, int],
    mask: _Mask,
    existing: list[Citation],
    notes: list[Reference],
) -> list[Citation]:
    if not spans:
        return []
    merged = _merge_super_spans(text, spans)
    use_notes = bool(notes) and (not labels or len(notes) > max(4, len(labels)))
    target_labels = note_labels if use_notes else labels
    style = "footnote" if use_notes else "superscript"
    cites: list[Citation] = []
    for start, end in merged:
        if mask.covers(start, end):
            continue
        if any(start < cite.end and end > cite.start for cite in existing):
            continue
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        raw = squeeze_spaces(text[start:end])
        if not re.search(r"\d", raw):
            continue
        if _byline_or_short(text, start, end):
            continue
        if not re.fullmatch(r"[\d\s,;/\-–—]+", raw):
            continue
        numbers = _expand_numbers(raw)
        if not numbers or any(n >= 400 for n in numbers):
            continue
        if target_labels and not any(str(n) in target_labels for n in numbers):
            continue
        # Isotope mass numbers ("[18F]-MK6240", "131I", "99mTc") sit raised
        # directly before an element symbol.
        if re.match(r"m?[A-Z][a-z]?(?![a-z])", text[end:end + 3]):
            continue
        # Author-affiliation marks on a title page are single digits that also
        # happen to be reference numbers. Skip a superscript that sits on a
        # short line of names (many commas, few verbs).
        if _affiliation_context(text, start, end):
            continue
        kind = "footnote" if style == "footnote" else "numeric"
        cites.append(_cite(
            text, start, end, style, 0.9,
            [Key(kind=kind, raw=raw, numbers=numbers)],
        ))
    return cites


def _byline_or_short(text: str, start: int, end: int) -> bool:
    """Skip affiliation marks and superscripts sitting in a tiny table cell."""
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end < 0:
        line_end = len(text)
    line = text[line_start:line_end].strip()
    mark = text[start:end].strip()
    if len(line) <= 12 and line != mark:
        return True
    outside = (text[line_start:start] + text[end:line_end]).strip()
    words = re.findall(r"[A-Za-z'’\-]+", outside)
    prose = [word for word in words if word[:1].islower() and len(word) >= 4]
    # Author bylines are short name lists. A prose sentence with several
    # lowercase words is not one, even if it contains commas.
    if len(prose) >= 2:
        return False
    if outside.count(",") >= 2 and re.search(r"[A-Z][a-z]+", outside):
        return True
    return False


def _affiliation_context(text: str, start: int, end: int) -> bool:
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end < 0:
        line_end = len(text)
    line = text[line_start:line_end]
    if len(line) > 220:
        return False
    commas = line.count(",")
    return commas >= 3 and not re.search(r"\b(the|of|and|in|that|with)\b", line, re.I)


def _merge_super_spans(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    ordered = sorted((a, b) for a, b in spans if b > a)
    if not ordered:
        return []
    merged = [list(ordered[0])]
    for start, end in ordered[1:]:
        prev_s, prev_e = merged[-1]
        gap = text[prev_e:start]
        if start <= prev_e or re.fullmatch(r"[\s,;/\-–—]*", gap or ""):
            merged[-1][1] = max(prev_e, end)
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged]


def _note_line_markers(text: str, note_labels: dict[str, int], mask: _Mask, existing: list[Citation]) -> list[Citation]:
    """Footnote calls that JATS flattens onto their own line: ``\\n12 The next sentence``."""
    cites: list[Citation] = []
    for match in re.finditer(r"(?m)^(\d{1,3})(?=\s)", text):
        number = match.group(1)
        if number not in note_labels and str(int(number)) not in note_labels:
            continue
        if mask.covers(match.start(1), match.end(1)):
            continue
        if any(match.start(1) < cite.end and match.end(1) > cite.start for cite in existing):
            continue
        cites.append(_cite(
            text, match.start(1), match.end(1), "footnote", 0.9,
            [Key(kind="footnote", raw=number, numbers=[int(number)])],
        ))
    return cites


def _unicode_superscripts(
    text: str,
    labels: dict[str, int],
    mask: _Mask,
    existing: list[Citation],
) -> list[Citation]:
    cites: list[Citation] = []
    pattern = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:[\s,;/\-–—][⁰¹²³⁴⁵⁶⁷⁸⁹]+)*")
    trans = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
    for match in pattern.finditer(text):
        if mask.covers(match.start(), match.end()):
            continue
        if any(match.start() < cite.end and match.end() > cite.start for cite in existing):
            continue
        raw = match.group(0).translate(trans)
        numbers = _expand_numbers(raw)
        if not numbers:
            continue
        if labels and not any(str(n) in labels for n in numbers):
            continue
        cites.append(_cite(
            text, match.start(), match.end(), "superscript", 0.88,
            [Key(kind="numeric", raw=raw, numbers=numbers)],
        ))
    return cites


def _inline_superscript_guess(
    text: str,
    labels: dict[str, int],
    mask: _Mask,
    existing: list[Citation],
    real_supers: list[tuple[int, int]],
    note_labels: dict[str, int] | None = None,
) -> list[Citation]:
    """Catch superscripts that PDF text extraction flattened onto the baseline.

    Used when the file has numbered references and almost no bracket citations,
    which is the Nature/Cell pattern after pdftotext. Real superscript spans,
    when the extractor provides them, already cover this and we stay quiet.
    """
    note_labels = note_labels or {}
    use_notes = False
    if real_supers:
        return []
    if not labels or (len(note_labels) > max(4, len(labels))):
        if len(note_labels) < 5:
            return []
        labels = note_labels
        use_notes = True
    bracket_hits = sum(1 for cite in existing if cite.style == "numeric_bracket")
    if bracket_hits >= 5:
        return []
    numeric_labels = {int(key) for key in labels if key.isdigit()}
    if len(numeric_labels) < 5:
        return []
    cites: list[Citation] = []
    # Glued to a word ("cells1-3") or to closing punctuation ("growth.24 The",
    # "thinking,”55 and"), which is how JATS and pdftotext flatten superscripts.
    pattern = re.compile(r"(?<=[A-Za-zà-ÿ\)\]\.,;:”’\"])(\d{1,3}(?:\s*[,–—\-]\s*\d{1,3}){0,12})(?![\dA-Za-z])")
    for match in pattern.finditer(text):
        before = text[match.start() - 1 : match.start()]
        if before in ".,;:”’\")" and not re.search(r"[A-Za-zà-ÿ\)”’\"]$", text[max(0, match.start() - 3) : match.start() - 1]):
            continue  # "0.5", "2019.4", ", 3" and other numeric contexts
        if before in ".,;:" and not re.match(r"(?:\s|$|[,;.:)\]])", text[match.end() : match.end() + 1]):
            continue
        if before == "," and text[match.end() : match.end() + 1] == ",":
            continue
        if mask.covers(match.start(), match.end()):
            continue
        if any(match.start() < cite.end and match.end() > cite.start for cite in existing):
            continue
        prev = text[match.start() - 2 : match.start()]
        if re.fullmatch(r"\d\.", prev):
            continue  # version or decimal: "2.1"
        if re.match(r"\.\d", text[match.end() : match.end() + 2]):
            continue
        # "S1", "HER2" and "Eq. 1" are not citations. Glued superscripts follow
        # a lowercase letter ("cells1", "cells1–3").
        if text[match.start() - 1 : match.start()].isupper():
            continue
        if "/" in text[max(0, match.start() - 4) : match.start()]:
            continue
        prefix = text[max(0, match.start() - 8) : match.start()]
        if re.search(r"(?i)(?:fig(?:ure)?|tab(?:le)?|eq(?:n|uation)?|sec(?:tion)?|video|appendix)s?$", prefix):
            continue
        numbers = _expand_numbers(match.group(1))
        if not numbers or any(n not in numeric_labels for n in numbers):
            continue
        # A single digit glued to a word is a superscript ("cells1") only when
        # the following character is not another letter ("H2O") and the
        # document is not using bracket citations.
        if len(numbers) == 1 and text[match.start() - 1 : match.start()].isalpha():
            nxt = text[match.end() : match.end() + 1]
            if nxt.isalpha():
                continue
        cites.append(_cite(
            text, match.start(), match.end(), "footnote" if use_notes else "superscript", 0.8,
            [Key(kind="footnote" if use_notes else "numeric", raw=match.group(1), numbers=numbers)],
        ))
    if len(cites) < 3:
        return []
    return cites


def _ibid(text: str, mask: _Mask, existing: list[Citation], note_mode: bool = True) -> list[Citation]:
    cites: list[Citation] = []
    ends = sorted(cite.end for cite in existing if cite.style not in {"note"})
    for match in _IBID.finditer(text):
        if mask.covers(match.start(), match.end()):
            continue
        if any(match.start() < cite.end and match.end() > cite.start for cite in existing):
            continue
        if not note_mode:
            # Outside note documents "ibid." also repeats a locality or a
            # collector in specimen lists. Keep "(ibid., 23)" right after a
            # real citation.
            before = text[max(0, match.start() - 2):match.start()]
            near = any(0 <= match.start() - end <= 400 for end in ends)
            close = any(0 <= match.start() - end <= 120 for end in ends)
            sentence = bool(re.search(r"[.!?]\s+$", text[max(0, match.start() - 4):match.start()])) and match.group(0)[:1].isupper()
            if not (("(" in before and near) or (sentence and close)):
                continue
        who = match.group("who")
        kind = match.group("kind")
        key = Key(
            kind="ibid",
            raw=match.group(0),
            authors=[who] if who else [],
            pages=squeeze_spaces(match.group("tail") or "") or None,
        )
        style = "note"
        if who:
            key.authors = [who]
        cites.append(_cite(text, match.start(), match.end(), style, 0.86, [key]))
        _ = kind
    return cites


def _dehyphen(body: str) -> str:
    """Join a word broken across lines: "So\u00ad\ntome" -> "Sotome"."""
    body = re.sub(r"(\w)\u00ad\s*\n?\s*(?=\w)", r"\1", body)
    return re.sub(r"(\w)[-\u2010]\s*\n\s*(?=[a-zà-ÿ])", r"\1", body)


def _author_year_keys(body: str) -> list[Key]:
    body = _dehyphen(body)
    text = _PREFIX.sub("", squeeze_spaces(body)).strip(" ,;()")
    if not text:
        return []
    keys: list[Key] = []
    inherited: list[str] = []
    inherited_etal = False
    for segment in re.split(r"\s*;\s*", text):
        segment = segment.strip(" ,")
        if not segment:
            continue
        parsed = _parse_author_year_segment(segment, inherited, inherited_etal)
        if not parsed:
            continue
        keys.extend(parsed)
        if parsed[0].authors:
            inherited = parsed[0].authors
            inherited_etal = parsed[0].et_al
    return keys


def _parse_author_year_segment(segment: str, inherited: list[str], inherited_etal: bool) -> list[Key]:
    # Pull locator off the end.
    pages = None
    loc = re.search(r"(?i)(?:,|\s)\s*((?:p{1,2}\.|pages?|chap(?:ter)?\.?)\s*\d[\d\s\-–—]*)$", segment)
    if loc:
        pages = squeeze_spaces(loc.group(1))
        segment = segment[: loc.start()].strip(" ,")
    years = list(_YEAR.finditer(segment))
    if not years:
        return []
    # "(Boston: Harvard University Press, 2020)" is a publication place, not a citation.
    if ":" in segment[: years[0].start()]:
        return []
    author_blob = segment[: years[0].start()].strip(" ,")
    authors = _split_authors(author_blob) if author_blob else list(inherited)
    et_al = bool(re.search(r"(?i)et\s+al", author_blob)) or (not author_blob and inherited_etal)
    if not authors:
        return []
    year_tokens = _expand_year_tokens(segment[years[0].start():])
    if not year_tokens:
        return []
    return [
        Key(kind="author_year", raw=segment, authors=authors, year=year, et_al=et_al, pages=pages)
        for year in year_tokens
    ]


def _expand_year_tokens(text: str) -> list[str]:
    """Expand '2020a, b' and '1999, 2001' into concrete year strings."""
    tokens = re.findall(rf"(?i){YEAR_OR_STATUS}|[a-z](?!\w)", text)
    years: list[str] = []
    last_full = ""
    for token in tokens:
        token = squeeze_spaces(token).casefold()
        if re.fullmatch(r"[a-z]", token) and last_full[:4].isdigit():
            years.append(last_full[:4] + token)
            continue
        normalized = token.replace(" ", "")
        if normalized in {"nd", "n.d", "n.d."}:
            years.append("n.d.")
            last_full = "n.d."
            continue
        if normalized in {"inpress"} or token == "in press":
            years.append("in press")
            last_full = "in press"
            continue
        if token in {"forthcoming", "unpublished", "submitted"}:
            years.append(token)
            last_full = token
            continue
        match = re.fullmatch(r"((?:1[5-9]|20)\d{2})([a-z]?)", token, re.I)
        if match:
            year = match.group(1) + (match.group(2) or "").lower()
            years.append(year)
            last_full = year
    # Unique, stable.
    seen: set[str] = set()
    ordered: list[str] = []
    for year in years:
        if year not in seen:
            seen.add(year)
            ordered.append(year)
    return ordered


_PARTICLE_WORDS = {"van", "von", "de", "del", "della", "di", "da", "dos", "das", "du", "le", "la", "der", "den", "ter", "ten"}
_INITIAL_WORD = re.compile(rf"^(?:[{_UP}]\.?(?:[-\u2010][{_UP}]\.?)?|[{_UP}]{{1,2}}\.)$")


def _looks_corporate(text: str) -> bool:
    if "," in text or re.search(r"(?i)\bet\s+al", text):
        return False
    words = text.split()
    if len(words) < 2:
        return False
    if re.search(r"\b(?:of|for|the|on|in|und|für)\b", text) and re.match(rf"^[{_UP}]", text):
        return True
    caps = [w for w in words if re.match(rf"^[{_UP}]", w)]
    return len(words) >= 3 and len(caps) == len(words) and not re.search(r"\b(?:and|&)\b", text)


def _split_authors(blob: str) -> list[str]:
    text = re.sub(r"(?i)\bet\s+al\.?['’]?s?(?!\w)", "", blob)
    text = re.sub(r"['’]s?(?=\s|$)", "", text)
    text = squeeze_spaces(text).strip(" ,.;:")
    if not text:
        return []
    if _looks_corporate(text):
        return [text]
    text = text.replace("&", " and ")
    parts = re.split(r",|\band\b", text)
    authors: list[str] = []
    for part in parts:
        words = squeeze_spaces(part).strip(" .'’").split()
        while words and _INITIAL_WORD.match(words[-1]) and len(words) > 1:
            words.pop()
        run: list[str] = []
        for word in reversed(words):
            if re.match(rf"^[{_UP}]", word) or (word in _PARTICLE_WORDS and run):
                run.insert(0, word.strip(".,"))
            else:
                break
        while run and run[0] in _PARTICLE_WORDS and len(run) == 1:
            run.pop(0)
        if run and len(run) <= 4:
            # Keep at most one leading capitalized word before the surname
            # (compound surnames); the linker also matches the last word.
            authors.append(" ".join(run[-3:]))
    return authors


def _drop_enumerations(text: str, cites: list[Citation]) -> list[Citation]:
    """Drop [1] ... [2] list markers that are not bibliographic citations."""
    enum_spans: set[tuple[int, int]] = set()
    numbered = [c for c in cites if c.style == "numeric_bracket" and len(c.keys) == 1 and len(c.keys[0].numbers) == 1]
    by_num: dict[int, list[Citation]] = {}
    for cite in numbered:
        by_num.setdefault(cite.keys[0].numbers[0], []).append(cite)
    for number, group in by_num.items():
        nxt = by_num.get(number + 1, [])
        for cite in group:
            after = text[cite.end : cite.end + 3]
            if not re.match(r"\s+[a-z]", after):
                continue
            for other in nxt:
                if 40 < other.start - cite.end < 900:
                    between = text[cite.end : other.start]
                    if re.search(r"[a-z]", between) and len(squeeze_spaces(between)) > 40:
                        enum_spans.add((cite.start, cite.end))
                        enum_spans.add((other.start, other.end))
    if not enum_spans:
        return cites
    return [cite for cite in cites if (cite.start, cite.end) not in enum_spans]


def _resolve_overlaps(cites: list[Citation]) -> list[Citation]:
    priority = {
        "numeric_bracket": 6,
        "alphanumeric": 6,
        "author_year": 5,
        "mla_author_page": 5,
        "narrative": 4,
        "numeric_paren": 3,
        "superscript": 3,
        "footnote": 3,
        "note": 2,
    }
    ordered = sorted(cites, key=lambda c: (-(c.end - c.start), -priority.get(c.style, 0), c.start))
    kept: list[Citation] = []
    for cite in ordered:
        if any(_iou(cite, other) > 0.4 for other in kept):
            continue
        kept.append(cite)
    kept.sort(key=lambda c: c.start)
    return kept


def _iou(left: Citation, right: Citation) -> float:
    inter = min(left.end, right.end) - max(left.start, right.start)
    if inter <= 0:
        return 0.0
    union = max(left.end, right.end) - min(left.start, right.start)
    return inter / union if union else 0.0


def _cite(text: str, start: int, end: int, style: str, confidence: float, keys: list[Key]) -> Citation:
    return Citation(
        start=start,
        end=end,
        text=text[start:end],
        style=style,
        confidence=confidence,
        source="rules",
        keys=keys,
    )
