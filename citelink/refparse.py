# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Split one reference string into CSL-JSON fields, offline and rule based.

The parser covers the common journal patterns (APA/Harvard, Vancouver,
Nature/Science, IEEE, Chicago, MLA). Each field is optional; a field is
only filled when the pattern is clear, and ``confidence`` reports how many
of the core fields (author, year, title, container) were found.
"""

from __future__ import annotations

import re

from citelink.references import extract_authors, extract_year
from citelink.schema import Reference

_DOI = re.compile(r"(?i)(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[^\s\"<>]+)")
_URL = re.compile(r"https?://[^\s<>\"]+")
_YEAR = re.compile(r"\b((?:1[5-9]|20)\d{2})([a-z])?\b")
_VOL_ISSUE_PAGES = [
    # 13(2):119-132 | 13 (2), 119-132 | 13:119-132
    re.compile(r"\b(?P<volume>\d{1,4})\s*\((?P<issue>[\w\-–/ ]{1,12})\)\s*[:,]\s*(?P<page>[eE]?\d+[\w]*(?:\s*[-–—]\s*[eE]?\d+\w*)?)"),
    re.compile(r"\b(?P<volume>\d{1,4})\s*:\s*(?P<page>[eE]?\d+\w*(?:\s*[-–—]\s*\d+\w*)?)"),
    # Nature: Nature 123, 456-789 (2020) | vol. 5, no. 2, pp. 10-20
    re.compile(r"(?i)\bvol\.?\s*(?P<volume>\d+)(?:,?\s*no\.?\s*(?P<issue>\d+))?,?\s*pp?\.?\s*(?P<page>\d+(?:\s*[-–—]\s*\d+)?)"),
    re.compile(r"\b(?P<volume>\d{1,4}),\s*(?P<page>[eE]?\d+\w*(?:\s*[-–—]\s*\d+\w*)?)\s*\((?:1[5-9]|20)\d{2}\)"),
    re.compile(r"\b(?P<volume>\d{1,4}),\s*(?P<page>\d+\s*[-–—]\s*\d+)"),
    re.compile(r"[A-Za-z.],\s*(?P<volume>\d{1,4}),\s*(?P<page>[eE]?\d{1,7})\b"),
]
_IN_BOOK = re.compile(r"(?:^|[.,]\s+)(?:In|in):?\s+(?:[A-Z][^.]{0,80}\((?:[Ee]ds?|Hrsg)\.?\)|[A-Z])")
_PUBLISHER = re.compile(r"(?i)\b(press|publishers?|verlag|university|editions?|books|springer|wiley|elsevier|routledge|academic|oxford|cambridge)\b")
_THESIS = re.compile(r"(?i)\b(thesis|dissertation|phd)\b")
_WEB = re.compile(r"(?i)\b(accessed|retrieved|available (?:at|from|online))\b")


def parse_reference(ref: Reference) -> dict:
    """CSL-JSON for a detected reference (``id`` is set by the caller)."""
    text = re.sub(r"\s+", " ", ref.text).strip()
    body = re.sub(r"^\s*(?:\[\s*[\w+]{1,12}\s*\]|\d{1,4}[.)]|\(\d{1,4}\))\s+", "", text)
    csl: dict = {}
    authors = _people(body, ref.authors or extract_authors(body))
    if authors:
        csl["author"] = authors
    year = ref.year or extract_year(body)
    if year:
        match = re.match(r"((?:1[5-9]|20)\d{2})([a-z])?", year)
        if match:
            csl["issued"] = {"date-parts": [[int(match.group(1))]]}
            if match.group(2):
                csl["year-suffix"] = match.group(2)
        elif year.lower().startswith(("n.d", "nd")):
            csl["status"] = "n.d."
        elif "press" in year.lower() or "forthcoming" in year.lower():
            csl["status"] = year
    doi = ref.doi or (_DOI.search(body).group(1) if _DOI.search(body) else None)
    if doi:
        csl["DOI"] = doi.rstrip(".,;)")
    url = ref.url or (_URL.search(body).group(0) if _URL.search(body) else None)
    if url and not (doi and doi in url):
        csl["URL"] = url.rstrip(".,;)")
    title, container, rest = _title_container(body, year)
    science = _initials_first(body)
    if science:
        # "G. Griffith, M. A. Swartz, Title. Journal 7, 211 (2006)."
        people, title, container, rest = science
        csl["author"] = people
    if title:
        csl["title"] = title
    if container:
        csl["container-title"] = container
    for pattern in _VOL_ISSUE_PAGES:
        match = pattern.search(rest or body)
        if match:
            for key in ("volume", "issue", "page"):
                value = match.groupdict().get(key)
                if value:
                    csl[key] = re.sub(r"\s*[-–—]\s*", "-", value.strip())
            break
    csl["type"] = _guess_type(body, csl)
    core = sum(1 for key in ("author", "issued", "title", "container-title") if key in csl)
    return {"csl": csl, "confidence": round(core / 4, 2)}


_INITIALS_NAME = re.compile(
    r"^(?:and\s+|&\s+)?(?P<given>(?:[A-Z][a-z]?\.[\s\-]?){1,4})\s*(?P<family>(?:(?:van|von|der|den|de|del|da|di|du|le|la)\s+){0,3}[A-ZÀ-Ý][\w'’\-]+(?:[\s\-][A-ZÀ-Ý][\w'’\-]+)?)$"
)


def _initials_first(body: str):
    """Science/PNAS/ACS order: initials before surnames, names then title split by commas."""
    head = re.sub(r"\s+", " ", body[:600])
    parts = [part.strip() for part in head.split(",")]
    people: list[dict] = []
    used = 0
    for part in parts:
        if re.fullmatch(r"(?:and\s+)?et al\.?", part):
            used += 1
            break
        match = _INITIALS_NAME.match(part)
        if not match:
            break
        people.append({"family": match.group("family"), "given": match.group("given").strip()})
        used += 1
    if len(people) < 1 or used >= len(parts):
        return None
    rest = ",".join(head.split(",")[used:]).strip()
    if not re.match(r"[A-Z0-9“\"]", rest) or _INITIALS_NAME.match(parts[used]):
        return None
    # The year comes last in this style; an early "(2006)." is APA, not this.
    if re.match(r"\(?(?:1[5-9]|20)\d{2}", rest):
        return None
    full_rest = body[len(",".join(body.split(",")[:used])) + 1:].strip() if used else body
    quoted = re.match(r"[“\"]([^”\"]{3,300})[”\"]\s*[.,]?\s*", full_rest)
    if quoted:
        title = quoted.group(1).strip(" ,.")
        after = full_rest[quoted.end():]
    else:
        match = re.match(r"(.{3,400}?[^A-Z\s.])[.?!]\s+(?=[A-Z\[(]|In\b)", full_rest)
        if not match:
            return None
        title = match.group(1).strip()
        after = full_rest[match.end():]
    return people, title, _container_from(after), after


def _people(region: str, surnames: list[str]) -> list[dict]:
    people: list[dict] = []
    head = region[:400]
    for surname in surnames:
        if not surname:
            continue
        escaped = re.escape(surname)
        given = None
        # "Smith, J. A." | "Smith JA" | "Smith, John"
        match = re.search(escaped + r",?\s+((?:[A-Z]{1,3}\b\.?|[A-Z]\.|[A-Z][a-z]{1,12}\b(?=,|\s+(?:and|&)\b|\s+[A-Z]\.))(?:[\s\-]?(?:[A-Z]\.|[A-Z]{1,2}\b))*)", head)
        if match and match.group(1).strip(" ,"):
            given = match.group(1).strip(" ,")
        else:
            # "J. A. Smith" | "John Smith"
            match = re.search(r"((?:[A-Z][a-z]*\.?\s*[\-]?){1,3})\s+" + escaped + r"\b", head)
            if match:
                given = match.group(1).strip()
        if re.search(r"(?i)\b(?:organi[sz]ation|association|society|institute|council|agency|group|consortium|committee|department|ministry)\b", surname) or surname.isupper() and len(surname) > 3:
            people.append({"literal": surname})
            continue
        person = {"family": surname}
        if given and re.fullmatch(r"[A-Z]{2,3}\.", given):
            given = given[:-1]  # "Ng BH." : the full stop ends the author list
        if given and given.lower() not in {"and", "et", "al"}:
            person["given"] = given
        people.append(person)
    if re.search(r"(?i)\bet\.?\s+al\b", head[:300]) and people:
        people[-1]["_et_al_follows"] = True
    return [{k: v for k, v in p.items() if not k.startswith("_")} for p in people]


def _title_container(body: str, year: str | None) -> tuple[str | None, str | None, str]:
    """Title is the sentence after the author/year block; container follows."""
    rest = body
    cut = None
    if year:
        found = re.search(r"\(?" + re.escape(year) + r"\)?[a-z]?\s*[.,:]?\s*", body)
        before = body[: found.start()] if found else ""
        title_like = re.findall(r"(?<!\bal)(?<!\bet)[a-z]{3,}[.?!]\s", before)
        if found and found.start() < max(40, len(body) * 0.6) and not title_like:
            # Year early (APA, Harvard): title starts after it unless the year
            # is at the very end (Vancouver puts it after the journal).
            cut = found.end()
    if cut is None:
        # Vancouver/IEEE: authors end at the first ". " that follows initials
        # or at the closing quote of a title.
        quoted = re.search(r"[“\"]([^”\"]{5,300})[”\"]", body)
        if quoted:
            title = quoted.group(1).strip(" ,.")
            after = body[quoted.end():].strip(" ,.")
            return title, _container_from(after), after
        match = re.search(r"(?:et al\.|\b[A-Z]{1,3}\.)\s+(?=[A-Z0-9“\"][\w\-]*\s+[a-z“\"]|[“\"])", body[:500]) or re.search(
            r"(?:[A-Z]{1,3}|et al)\.?\s*[.:]\s+(?=[A-Z0-9“\"])", body[:500])
        cut = match.end() if match else 0
    rest = body[cut:].strip()
    quoted = re.match(r"[“\"]([^”\"]{3,300})[”\"]\s*[.,]?\s*", rest)
    if quoted:
        title = quoted.group(1).strip(" ,.")
        after = rest[quoted.end():]
        return title, _container_from(after), after
    match = re.match(r"(.{3,400}?[^A-Z\s.][.?!])\s+(?=[A-Z\[(]|In\b)", rest)
    if not match:
        return (rest[:300].strip(" .") or None), None, rest
    title = match.group(1).rstrip(".").strip()
    after = rest[match.end():]
    return title, _container_from(after), after


def _container_from(after: str) -> str | None:
    after = after.strip()
    after = re.sub(r"(?i)^in:?\s+", "", after)
    # Abbreviated journal names keep their full stops: "Front. Psychol. 10".
    abbreviated = re.match(r"((?:[A-Z][\w&\-]*\.?\s+){0,7}?[A-Z][\w&\-]*\.?)\s*,?\s*(?=\d|vol\b|Vol\b)", after.lstrip(" ,"))
    if abbreviated and len(abbreviated.group(1)) <= 120:
        value = abbreviated.group(1).strip(" ,;:")
        if value.count(".") == 1 and value.endswith(".") and " " not in value:
            value = value[:-1]  # "Nature." is a full name, "Front. Psychol." is not
        if not value.lower().startswith(("http", "doi")):
            return value
    match = re.match(r"([^.\d(]{2,160}?)(?:[.,]?\s*(?=\d)|\.\s|,\s*vol|\s*\(|$)", after)
    if not match:
        return None
    container = match.group(1).strip(" ,.;:")
    if not container or _DOI.match(container) or container.lower().startswith(("http", "doi")):
        return None
    return container


def _guess_type(body: str, csl: dict) -> str:
    if _THESIS.search(body):
        return "thesis"
    if _IN_BOOK.search(body) or re.search(r"\(eds?\.?\)", body, re.I):
        return "chapter"
    if csl.get("container-title") and (csl.get("volume") or csl.get("page")):
        return "article-journal"
    if _WEB.search(body) and csl.get("URL"):
        return "webpage"
    if _PUBLISHER.search(body) and not csl.get("volume"):
        return "book"
    return "article"
