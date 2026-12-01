# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Small text helpers shared by the parser and the linker."""

from __future__ import annotations

import re
import unicodedata

PARTICLES = {
    "van", "von", "de", "del", "della", "di", "da", "dos", "du", "le", "la",
    "den", "der", "ten", "ter", "bin", "al", "st", "st.",
}

YEAR_TOKEN = r"(?:1[5-9]\d{2}|20\d{2})[a-z]?"
YEAR_OR_STATUS = (
    rf"(?:{YEAR_TOKEN}|n\.?\s*d\.?|in\s+press|forthcoming|unpublished|submitted)"
)
YEAR_RE = re.compile(rf"\b({YEAR_TOKEN})\b", re.I)
STATUS_RE = re.compile(r"\b(n\.?\s*d\.?|in\s+press|forthcoming|unpublished|submitted)\b", re.I)
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Z0-9]+)", re.I)
URL_RE = re.compile(r"\b(https?://[^\s<>\]\)]+)", re.I)

# Unicode superscripts that survive some extractors.
_SUP_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
SUP_CHARS = set("⁰¹²³⁴⁵⁶⁷⁸⁹")


def fold(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("’", "'").replace("‘", "'").replace("`", "'")
    text = (
        text.replace("–", "-")
        .replace("—", "-")
        .replace("−", "-")
        .replace("\u2010", "-")
        .replace("\u2011", "-")
        .replace("\u2012", "-")
    )
    return text.casefold().strip()


def squeeze_spaces(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def surname_forms(name: str) -> set[str]:
    folded = fold(name).strip(" .")
    if not folded:
        return set()
    forms = {folded, folded.replace("-", ""), folded.replace("-", " ")}
    parts = [p for p in re.split(r"[\s\-]+", folded) if p]
    if parts:
        forms.add(parts[-1])
        core = [p for p in parts if p not in PARTICLES and p != "st"]
        if core:
            forms.add(core[-1])
            forms.add(" ".join(core))
    return {item for item in forms if len(item) >= 2}


def normalize_year(value: str | None) -> str | None:
    if not value:
        return None
    text = squeeze_spaces(value).casefold().rstrip(".")
    text = text.replace(" ", "")
    if text in {"nd", "n.d"}:
        return "n.d."
    if text in {"inpress", "forthcoming", "unpublished", "submitted"}:
        return text if text != "inpress" else "in press"
    match = re.fullmatch(r"(1[5-9]\d{2}|20\d{2})([a-z]?)", text, re.I)
    if match:
        return match.group(1) + match.group(2).lower()
    return None


def year_matches(citation_year: str | None, ref_year: str | None) -> bool:
    left = normalize_year(citation_year)
    right = normalize_year(ref_year)
    if not left or not right:
        return False
    if left == right:
        return True
    # "2020" matches a unique unsuffixed year, not 2020a, unless the citation
    # itself has no suffix and the reference has none.
    if left[:4].isdigit() and right[:4].isdigit() and left[:4] == right[:4]:
        ls, rs = left[4:], right[4:]
        if not ls and not rs:
            return True
        if ls and ls == rs:
            return True
    return False


def strip_soft_hyphens(value: str) -> str:
    return value.replace("\u00ad", "")


def translate_superscripts(value: str) -> str:
    return value.translate(_SUP_DIGITS)
