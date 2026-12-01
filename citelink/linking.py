# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Link parsed citation keys to reference entries."""

from __future__ import annotations

import re

from citelink.schema import Citation, Key, Reference
from citelink.textutil import fold, surname_forms, year_matches

_LINK_TEXT_LIMIT = 500


def link_citations(citations: list[Citation], references: list[Reference]) -> list[Citation]:
    """Fill ``citation.links`` in reading order. Ibid resolves to the previous hit."""
    by_label: dict[str, list[Reference]] = {}
    for ref in references:
        if not ref.label:
            continue
        by_label.setdefault(ref.label.strip(), []).append(ref)
        if ref.label.strip().isdigit():
            by_label.setdefault(str(int(ref.label)), []).append(ref)

    previous: list[dict] | None = None
    previous_authors: list[tuple[list[str], list[dict]]] = []
    for citation in citations:
        links: list[dict] = []
        for key in citation.keys:
            if key.kind == "ibid":
                container = _note_containing(citation.start, references)
                if container is not None:
                    target = _resolve_note_ibid(container, references)
                    if target is not container or not re.match(r"(?i)ibid", re.sub(r"^\d{1,3}", "", target.text).strip()):
                        links.append(_pack(target, "ibid", 0.88))
                    continue
                chosen = _resolve_ibid(key, previous, previous_authors)
                links.extend(chosen)
                continue
            links.extend(_link_key(key, references, by_label))
        citation.links = _dedupe(links)
        if citation.links:
            previous = citation.links
            authors = []
            for key in citation.keys:
                authors.extend(key.authors)
            if authors:
                previous_authors.append((authors, citation.links))
        # A citation with no links keeps its detection confidence so the
        # caller can decide whether to drop it.
        if citation.links:
            link_conf = sum(item["confidence"] for item in citation.links) / len(citation.links)
            citation.confidence = round(min(citation.confidence, 0.99) * 0.5 + link_conf * 0.5, 4)
    return citations


def drop_unlinked(citations: list[Citation]) -> list[Citation]:
    """Remove detections that could not be attached to a reference.

    Ibid/op. cit. and explicit bracket citations are kept even if unlinked,
    because the span itself is high precision. Author-year and superscript
    guesses are not: an unresolved one is usually a false positive.
    """
    kept: list[Citation] = []
    for citation in citations:
        if citation.links:
            kept.append(citation)
            continue
        if citation.style in {"note", "numeric_bracket", "alphanumeric"} and citation.confidence >= 0.8:
            kept.append(citation)
            continue
        if citation.source == "model" and citation.confidence >= 0.92:
            kept.append(citation)
    return kept


def _link_key(key: Key, references: list[Reference], by_label: dict[str, list[Reference]]) -> list[dict]:
    if key.kind in {"numeric", "footnote"}:
        found = []
        for number in key.numbers:
            hits = by_label.get(str(number), [])
            for ref in hits:
                target = ref
                if key.kind == "footnote":
                    target = _resolve_note_ibid(ref, references)
                label_ok = bool(target.label) and str(number) == str(target.label).lstrip("0")
                found.append(_pack(target, f"{number}", 0.98 if label_ok else 0.9))
        return found
    if key.kind == "alphanumeric" and key.label:
        exact = by_label.get(key.label, [])
        if exact:
            return [_pack(ref, key.label, 0.98) for ref in exact]
        return _link_alnum_fuzzy(key, references)
    if key.kind in {"author_year", "mla"}:
        return _link_authors(key, references)
    return []


def _link_authors(key: Key, references: list[Reference]) -> list[dict]:
    if not key.authors:
        return []
    scored: list[tuple[float, Reference]] = []
    cite_forms = [surname_forms(author) for author in key.authors]
    for ref in references:
        if key.kind == "author_year" and key.year and ref.year and not _year_ok(key.year, ref.year, references, key):
            continue
        if key.kind == "author_year" and key.year and not ref.year:
            continue
        if _is_corporate(key.authors[0]):
            score = 3.0 if _corporate_match(key.authors[0], ref) else 0.0
        else:
            score = _author_score(cite_forms, ref.authors, key.et_al)
            if score > 0:
                score += _count_bonus(len(key.authors), key.et_al, len(ref.authors))
        if score <= 0:
            # The printed reference may not have yielded a clean surname.
            # Search the author part of the entry for the citation surname.
            if _surname_in_text(key.authors[0], _ref_head(ref)):
                score = 1.2
        if score <= 0:
            continue
        if key.kind == "mla":
            score += 0.2
        scored.append((score, ref))
    if not scored:
        return []
    scored.sort(key=lambda item: (-item[0], item[1].index))
    best, second = scored[0][0], scored[1][0] if len(scored) > 1 else 0.0
    margin = best - second
    # If the citation year has no suffix and several refs share the year,
    # _year_ok already restricted the pool. A thin margin means two plausible
    # works; keep the best and say so.
    confidence = 0.94 if margin >= 0.8 else (0.84 if margin >= 0.3 else 0.62)
    if key.kind == "mla":
        confidence = min(confidence, 0.86)
    chosen = [(best, scored[0][1])]
    ambiguous = margin < 0.3 and second > 0
    links = []
    for score, ref in chosen:
        link = _pack(ref, _key_label(key), confidence)
        if ambiguous:
            link["ambiguous"] = True
        links.append(link)
    return links


def _is_corporate(name: str) -> bool:
    return len(name.split()) >= 3 or bool(re.fullmatch(r"[A-Z][A-Z&]{1,9}", name))


def _ref_head(ref: Reference) -> str:
    """The part of an entry before its year: where authors are printed."""
    text = re.sub(r"^\s*(?:\[[^\]]{1,160}\]\s*\)?|\(\d{1,3}\)|\d{1,3}[.)])\s*", "", ref.text)
    match = re.search(r"(?<!\d)(?:1[5-9]|20)\d{2}[a-z]?(?!\d)|n\.\s?d\.", text)
    if match and match.start() > 0:
        return text[: match.start()][:240]
    return text[:160]


def _corporate_match(name: str, ref: Reference) -> bool:
    wanted = fold(name).replace("the ", "").strip()
    head = fold(_ref_head(ref))
    if not wanted:
        return False
    if re.fullmatch(r"[a-z&]{2,10}", wanted):
        # Acronym: as the first word of the entry, or an alias in brackets.
        if re.match(rf"^\W*{re.escape(wanted)}(?![a-z])", head) or re.search(rf"[\[(]{re.escape(wanted)}[\])]", head):
            return True
        # Initials of the organisation's name: "WHO" = World Health Organization.
        name = re.split(r"[.(\[:]", head, maxsplit=1)[0]
        words = [w for w in re.findall(r"[a-z]+", name) if w not in {"of", "the", "for", "and", "on", "in", "de", "des", "la", "du", "und", "fur"}]
        return len(words) >= 2 and "".join(w[0] for w in words) == wanted.replace("&", "")
    head = head.replace("the ", "")
    if head.startswith(wanted[: max(12, int(len(wanted) * 0.8))]):
        return True
    return wanted in head[:200]


def _count_bonus(n_cited: int, et_al: bool, n_ref: int) -> float:
    """Prefer the entry whose author count fits the citation form."""
    if n_ref <= 0:
        return 0.0
    if et_al:
        return 0.3 if n_ref >= 3 else (-0.2 if n_ref == 1 else 0.0)
    if n_cited == 1:
        return 0.3 if n_ref == 1 else (-0.1 if n_ref == 2 else -0.2)
    if n_cited == 2:
        return 0.3 if n_ref == 2 else 0.0
    return 0.0


def _year_ok(citation_year: str, ref_year: str, references: list[Reference], key: Key) -> bool:
    if year_matches(citation_year, ref_year):
        # "2020" should not match "2020a" when an unsuffixed 2020 also exists
        # for this author. year_matches already rejects suffix mismatches
        # except identical suffixes. "2020" vs "2020a" is False. Good.
        return True
    return False


def _author_score(cite_forms: list[set[str]], ref_authors: list[str], et_al: bool) -> float:
    if not cite_forms or not ref_authors:
        return 0.0
    ref_forms = [_with_parts(author) for author in ref_authors]
    first_hit = bool(cite_forms[0] & ref_forms[0]) or any(cite_forms[0] & forms for forms in ref_forms[:1])
    # First author should match the reference's first author. Allow a match
    # against the first two printed authors for "Jones (2020)" when the
    # reference is "Smith and Jones".
    first_ok = bool(cite_forms[0] & ref_forms[0])
    if not first_ok and len(cite_forms) == 1 and not et_al:
        first_ok = any(cite_forms[0] & forms for forms in ref_forms[:3])
        if first_ok:
            return 1.0
    if not first_ok:
        return 0.0
    score = 2.0
    if et_al:
        return score
    if len(cite_forms) >= 2:
        # Second cited surname should appear among the reference authors.
        if any(cite_forms[1] & forms for forms in ref_forms):
            score += 1.5
        else:
            score -= 0.5
    if len(cite_forms) >= 3:
        overlap = sum(1 for forms in cite_forms if any(forms & ref for ref in ref_forms))
        score += 0.4 * overlap
    return score


def _with_parts(name: str) -> set[str]:
    forms = surname_forms(name)
    # "Alvarez Artero" should also answer to "Alvarez"; corporate names do not split.
    words = fold(name).split()
    if 2 <= len(words) <= 3:
        forms |= {w for w in words if len(w) >= 3}
    return forms


def _surname_in_text(author: str, text: str) -> bool:
    forms = sorted(surname_forms(author), key=len, reverse=True)
    folded = fold(text)
    for form in forms:
        if len(form) < 3:
            continue
        if re.search(rf"(?<![a-z]){re.escape(form)}(?![a-z])", folded):
            return True
    return False


def _link_alnum_fuzzy(key: Key, references: list[Reference]) -> list[dict]:
    if not key.label or not key.year:
        return []
    letters = re.sub(r"\d+[a-z]?$", "", key.label)
    plus = "+" in letters
    letters = letters.replace("+", "")
    scored: list[tuple[float, Reference]] = []
    for ref in references:
        if not ref.year or not year_matches(key.year, ref.year):
            continue
        score = 0.0
        first = ref.authors[0] if ref.authors else ""
        first_fold = fold(first).replace("-", "")
        if first_fold.startswith(fold(letters)) and len(letters) >= 3:
            score += 3.0
        initials = "".join(fold(author)[:1] for author in ref.authors[:4]).upper()
        if initials.startswith(letters.upper()) and len(letters) <= 4:
            score += 2.5
        if plus and len(ref.authors) >= 3:
            score += 0.5
        if score > 0 and _surname_in_text(first or letters, ref.text):
            score += 0.5
        if score >= 2.5:
            scored.append((score, ref))
    if not scored:
        # Last chance: the label letters are a prefix of some surname and the
        # year matches, even if author parsing failed.
        for ref in references:
            if ref.year and year_matches(key.year, ref.year) and letters and _surname_in_text(letters, ref.text):
                # _surname_in_text requires a known author form; letters may be
                # a prefix. Do a direct prefix search.
                if re.search(rf"(?<![a-z]){re.escape(fold(letters))}", fold(ref.text)):
                    scored.append((2.5, ref))
    if not scored:
        return []
    scored.sort(key=lambda item: (-item[0], item[1].index))
    return [_pack(scored[0][1], key.label, 0.86 if scored[0][0] >= 3 else 0.74)]


def _resolve_ibid(
    key: Key,
    previous: list[dict] | None,
    history: list[tuple[list[str], list[dict]]],
) -> list[dict]:
    if key.authors and history:
        wanted = surname_forms(key.authors[0])
        for authors, links in reversed(history):
            forms = set()
            for author in authors:
                forms |= surname_forms(author)
            if wanted & forms:
                return [_clone(link, 0.84) for link in links]
    if previous:
        return [_clone(link, 0.86) for link in previous]
    return []


def _pack(ref: Reference, key_label: str, confidence: float) -> dict:
    return {
        "reference_index": ref.index,
        "reference_text": ref.text[:_LINK_TEXT_LIMIT],
        "confidence": round(confidence, 4),
        "key": key_label,
    }


def _clone(link: dict, confidence: float) -> dict:
    copied = dict(link)
    copied["confidence"] = round(confidence, 4)
    return copied


def _key_label(key: Key) -> str:
    if key.authors and key.year:
        who = key.authors[0]
        if key.et_al:
            who += " et al."
        elif len(key.authors) > 1:
            who += " & " + key.authors[1]
        return f"{who} {key.year}"
    if key.authors and key.pages:
        return f"{key.authors[0]} {key.pages}"
    return key.raw


def _note_containing(offset: int, references: list[Reference]) -> Reference | None:
    for ref in references:
        if ref.kind == "note" and ref.start <= offset < ref.end:
            return ref
    return None


def _resolve_note_ibid(ref: Reference, references: list[Reference]) -> Reference:
    head = re.sub(r"^\d{1,3}", "", ref.text).strip(" .")
    if not re.match(r"(?i)ibid", head):
        return ref
    for prev in reversed(references[: ref.index]):
        prev_head = re.sub(r"^\d{1,3}", "", prev.text).strip(" .")
        if not re.match(r"(?i)ibid", prev_head):
            return prev
    return ref


def _dedupe(links: list[dict]) -> list[dict]:
    seen: set[int] = set()
    ordered: list[dict] = []
    for link in links:
        index = link["reference_index"]
        if index in seen:
            continue
        seen.add(index)
        ordered.append(link)
    return ordered
