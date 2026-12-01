# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Find bibliography entries and footnote notes in plain text."""

from __future__ import annotations

import re

from citelink.schema import Reference
from citelink.textutil import DOI_RE, URL_RE, YEAR_RE, normalize_year, squeeze_spaces

_HEADER = re.compile(
    r"(?im)^[ \t]{0,30}(?:\d+(?:\.\d+)*[.)]?\s+)?"
    r"(?:references|bibliography|works\s+cited|literature\s+cited|"
    r"references\s+and\s+notes|notes\s+and\s+references)\s*$"
)
_END = re.compile(
    r"(?im)^[ \t]{0,30}(?:\d+(?:\.\d+)*[.)]?\s+)?"
    r"(?:acknowledg(?:e)?ments?|funding|author\s+contributions?|"
    r"competing\s+interests|conflicts?\s+of\s+interest|declaration\s+of\s+interests|"
    r"data\s+availability|code\s+availability|supplementary(?:\s+information)?|"
    r"supporting\s+information|appendix|publisher['’]s\s+note|open\s+access|"
    r"ethics(?:\s+statement)?|consent|credit\s+authorship|generative\s+ai\s+statement)\b"
)
_NUM_START = re.compile(
    r"^\s*(?:\[(\d{1,3})\]\.?|(\d{1,3})\.\s*$|(\d{1,3})\.\s+\S|(\d{1,3})\)\s+\S|\((\d{1,3})\)\s+\S)"
)
_ALNUM_START = re.compile(r"^\s*\[([A-Z][A-Za-z]{1,10}\+?\d{2}(?:\d{2})?[a-z]?)\]\s+\S")
# Includes Latin accented capitals so "Alpízar" and "Sjöström" count.
_UP = "A-ZÀ-ÖØ-ÞĀ-ž"
_NAME = rf"[{_UP}][\w'’.\-\u2010\u2011]*"
_PART = r"(?:van|von|de|del|della|di|da|dos|das|du|le|la|der|den|ten|ter|bin|el)"
_AUTHOR_START = re.compile(
    rf"""(?x)
    ^(?:(?:{_PART}\s+){{1,2}})?
    (?:
        {_NAME}(?:\s+(?:{_PART}\s+)?{_NAME})*\s*,\s*(?:[{_UP}]|et\s+al)
      | {_NAME}(?:\s+{_NAME}){{0,3}}\s+[{_UP}](?:\.|,)
      | {_NAME}(?:\s+{_NAME}){{0,3}}\s+[{_UP}]{{1,3}}(?:\s|,|\.|$)
      | {_NAME}\s+[A-Z]\s+\(
      | (?:[A-Z]\.\s+){{1,3}}{_NAME}
      | \[[A-Z][A-Za-z]{{1,8}}\+?\d{{2}}
      | \[[{_UP}][^\]\n]{{0,140}}?(?:1[5-9]|20)\d{{2}}[a-z]?\]
    )
    """
)
# The round-1 pattern, kept for numbered lists where a looser match would
# split one entry at a wrapped line such as "Biol J 12, 2019".
_AUTHOR_START_STRICT = re.compile(
    r"""(?x)
    ^(?:
        [A-ZÀ-ÖØ-Þ][\w'’.\-]*(?:\s+[A-ZÀ-ÖØ-Þ][\w'’.\-]*)*\s*,\s*(?:[A-ZÀ-ÖØ-Þ]|et\s+al)
      | [A-ZÀ-ÖØ-Þ][\w'’.\-]*\s+[A-Z](?:\.|,)
      | [A-ZÀ-ÖØ-Þ][\w'’.\-]*\s+[A-Z]\s+\(
      | (?:[A-Z]\.\s+){1,3}[A-ZÀ-ÖØ-Þ][\w'’.\-]*
      | \[[A-Z][A-Za-z]{1,8}\+?\d{2}
    )
    """
)
# Corporate or single-word author directly followed by the year:
# "World Health Organization . 2024." / "UNDP (2023)." / "SAS. 2013."
_CORP_START = re.compile(
    rf"^[{_UP}][\w&'’\-\u2010]*(?:\s+[\w&'’\-\u2010\[\]()]+){{0,12}}?\s*[.,]?\s*\(?(?:(?:1[5-9]|20)\d{{2}}[a-z]?|n\.\s?d\.)\)?\s*[.,:]"
)
_INITIALS = re.compile(r"^(?:[A-Z]\.?\s*)+$")
_IEEE = re.compile(r"^(?:[A-Z]\.\s*){1,3}([A-Z][A-Za-z'’\-]+)$")
_SURNAME = re.compile(
    r"^((?:(?:van|von|de|del|della|di|da|dos|du|le|la|der|den|ter|ten|st)\s+)?"
    r"[A-Z][A-Za-z'’\-]+)"
)


def parse_bibliography(text: str) -> tuple[list[Reference], tuple[int, int] | None]:
    """Return bibliography entries and the character span of the section."""
    span = _find_section_span(text)
    if span is None:
        return [], None
    start, end = span
    start = _trim_to_first_entry(text, start, end)
    section = text[start:end]
    entries = _split_entries(section, base=start)
    # Two-column layouts (Frontiers) can place end-matter statements in the
    # middle of the list; the remaining entries follow the statements.
    for _ in range(4):
        more = _continuation_span(text, end)
        if more is None or not entries:
            break
        entries += _split_entries(text[more[0]:more[1]], base=more[0])
        end = more[1]
    for index, ref in enumerate(entries):
        ref.index = index
    return entries, (start, end)


def _find_section_span(text: str) -> tuple[int, int] | None:
    for match in _HEADER.finditer(text):
        start = match.end()
        tail = text[start:]
        end_match = _END.search(tail)
        end = start + end_match.start() if end_match else len(text)
        if _section_looks_real(text[start:end]):
            return start, end
    return _trailing_section(text)


def _ref_line(line: str) -> bool:
    stripped = _norm_dashes(line.strip())
    return bool(stripped) and bool(_AUTHOR_START.match(stripped) or _NUM_START.match(stripped)) and bool(YEAR_RE.search(stripped[:140]))


def _continuation_span(text: str, end: int) -> tuple[int, int] | None:
    """Entries that resume after end-matter placed inside the list."""
    if end >= len(text):
        return None
    window = text[end:end + 6000]
    offsets: list[int] = []
    offset = 0
    for line in window.split("\n"):
        if _ref_line(line):
            offsets.append(end + offset)
        offset += len(line) + 1
    for index in range(len(offsets)):
        run = [o for o in offsets[index:] if o - offsets[index] < 1500]
        if len(run) >= 4:
            start = offsets[index]
            # The resumed list must not run into a new section of its own.
            tail = text[start:]
            stop = _END.search(tail)
            header = _HEADER.search(tail)
            cut = min(m.start() for m in (stop, header) if m) if (stop or header) else len(tail)
            return start, start + cut
    return None


def _trim_to_first_entry(text: str, start: int, end: int) -> int:
    offset = start
    for line in text[start:end].split("\n"):
        stripped = _norm_dashes(line.strip())
        if stripped and (_AUTHOR_START.match(stripped) or _NUM_START.match(stripped)) and YEAR_RE.search(stripped[:140]):
            return offset
        first = _NUM_START.match(stripped)
        # "1. Author, A. A long title that wraps" has its year on a later line.
        if first and next(int(g) for g in first.groups() if g) == 1 and len(stripped) > 30:
            return offset
        offset += len(line) + 1
        if offset >= end:
            break
    return start


def _section_looks_real(section: str) -> bool:
    lines = [line.strip() for line in section.splitlines() if line.strip()][:12]
    return sum(1 for line in lines if _AUTHOR_START.match(_norm_dashes(line)) or _NUM_START.match(line)) >= 2


def _trailing_section(text: str) -> tuple[int, int] | None:
    """Bibliography with no heading, common after a running header is removed."""
    origin = int(len(text) * 0.45)
    hits: list[int] = []
    offset = 0
    for line in text.split("\n"):
        stripped = _norm_dashes(line.strip())
        if offset >= origin and stripped and (_AUTHOR_START.match(stripped) or _NUM_START.match(stripped)):
            if YEAR_RE.search(stripped[:160]):
                hits.append(offset)
        offset += len(line) + 1
    if len(hits) < 5:
        return None
    start = hits[0]
    for index, hit in enumerate(hits):
        nearby = sum(1 for other in hits[index:] if other - hit < 4000)
        if nearby >= 4:
            start = hit
            break
    return start, len(text)


_ALNUM_ENTRY = re.compile(
    r"\[([A-Z][A-Za-z]{1,8}\+?\d{2}(?:\d{2})?[a-z]?)\]\s+([A-Z][^[\n]{8,220})"
)


def parse_alnum_clusters(text: str) -> list[Reference]:
    """Find alphabetic bibliography blocks such as ``[Ada99] K. Ada...``.

    These sometimes appear outside the main References heading, inside an
    example listing. A cluster is kept only when several labels sit close
    together, so a lone in-text ``[Ada99]`` is not turned into a reference.
    """
    matches = list(_ALNUM_ENTRY.finditer(text))
    if len(matches) < 3:
        return []
    clusters: list[list[re.Match]] = []
    current: list[re.Match] = [matches[0]]
    for match in matches[1:]:
        if match.start() - current[-1].end() < 700:
            current.append(match)
        else:
            if len(current) >= 3:
                clusters.append(current)
            current = [match]
    if len(current) >= 3:
        clusters.append(current)
    refs: list[Reference] = []
    seen: set[str] = set()
    for cluster in clusters:
        for index, match in enumerate(cluster):
            label = match.group(1)
            if label in seen:
                continue
            seen.add(label)
            end = cluster[index + 1].start() if index + 1 < len(cluster) else min(len(text), match.end() + 280)
            # Stop the entry at a blank line if one arrives first.
            blank = text.find("\n\n", match.end(), end)
            if blank != -1:
                end = blank
            raw = text[match.start():end]
            raw = re.sub(r"(?m)^[ \t]*##[ \t]*", "", raw)
            refs.append(_make_reference(raw, match.start(), end, label=label, kind="bibliography"))
    return refs


_NOTES_HEADER = re.compile(r"(?im)^[ \t]{0,30}(?:endnotes|notes)\s*$")


def parse_notes_section(text: str) -> tuple[list[Reference], tuple[int, int] | None]:
    """Parse a plain-text Notes section produced from JATS or a PDF."""
    match = _NOTES_HEADER.search(text)
    if not match:
        return [], None
    start = match.end()
    tail = text[start:]
    end_match = _HEADER.search(tail) or _END.search(tail)
    end = start + end_match.start() if end_match else len(text)
    notes: list[Reference] = []
    current: list[str] = []
    current_start = start
    offset = start

    def flush(at: int) -> None:
        nonlocal current
        if not current:
            return
        chunk = _norm_dashes(squeeze_spaces(" ".join(current)))
        label_match = re.match(r"^(\d{1,3})(?:[.)]\s+|\s+)", chunk)
        if label_match and (len(chunk) > 8 or re.search(r"(?i)\b(?:ibid|id\.|op\.\s*cit|loc\.\s*cit)", chunk)):
            label = label_match.group(1)
            notes.append(_make_reference(chunk, current_start, at, label=label, kind="note"))
        current = []

    for line in text[start:end].split("\n"):
        stripped = line.strip()
        new_note = bool(re.match(r"^\d{1,3}(?:[.)]\s+|\s+\S)", stripped))
        if new_note and current:
            flush(offset)
            current_start = offset
        if stripped:
            current.append(stripped)
        offset += len(line) + 1
    flush(end)
    deduped: list[Reference] = []
    seen: set[str] = set()
    for note in notes:
        if note.label in seen:
            continue
        seen.add(note.label or "")
        deduped.append(note)
    if len(deduped) < 2:
        return [], None
    return deduped, (match.start(), end)


def parse_footnotes(text: str, spans: list[tuple[int, int]]) -> list[Reference]:
    """Turn extracted footnote blocks into note-style references."""
    notes: list[Reference] = []
    pieces: list[tuple[int, int]] = []
    for start, end in spans:
        # One layout block can hold several notes, each on a line that opens
        # with its number and a tab or wide space ("3\u2002 See ...").
        cuts = [start] + [
            start + m.start(1)
            for m in re.finditer(r"\n(\d{1,3})[\t\u2002\u2003\u2009]", text[start:end])
        ] + [end]
        pieces.extend((a, b) for a, b in zip(cuts, cuts[1:]) if b > a)
    for start, end in pieces:
        chunk = text[start:end].strip()
        short_ibid = bool(re.match(r"^\d{1,3}\s*(?:ibid|id\.)", chunk, re.I))
        if len(chunk) < 8 and not short_ibid:
            continue
        if re.search(r"(?i)(\u00a9|creative commons|all rights reserved|open access article)", chunk) and not re.match(r"\d{1,3}[A-Z]", chunk):
            continue
        label_match = re.match(r"^[\[\(]?(\d{1,3})(?:[\]\).]\s+|[\t\u2002\u2003\u2009]\s*(?=\S)|(?=[A-Za-z“\"]))", chunk)
        if not label_match:
            continue
        label = label_match.group(1)
        ref = _make_reference(chunk, start, end, label=label, kind="note")
        notes.append(ref)
    # Notes can be seen twice when a run is split; keep the first of each label.
    deduped: list[Reference] = []
    seen: set[str] = set()
    for ref in notes:
        if ref.label in seen:
            continue
        seen.add(ref.label or "")
        deduped.append(ref)
    deduped.sort(key=lambda ref: int(ref.label) if ref.label and ref.label.isdigit() else 10**6)
    return deduped


def _split_entries(section: str, base: int) -> list[Reference]:
    # Preserve line offsets relative to `section`.
    lines: list[tuple[int, str]] = []
    offset = 0
    for raw in section.split("\n"):
        lines.append((offset, raw))
        offset += len(raw) + 1

    nonempty = [(off, line) for off, line in lines if line.strip()]
    if not nonempty:
        return []

    numbered = []
    for off, line in nonempty:
        match = _NUM_START.match(line)
        if match:
            number = next(int(g) for g in match.groups() if g)
            numbered.append((off, number, line))

    use_numbers = _numbers_look_real(numbered)
    groups: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []

    def flush() -> None:
        nonlocal current
        if any(line.strip() for _, line in current):
            groups.append(current)
        current = []

    if use_numbers:
        seen: list[int] = []
        for off, line in nonempty:
            match = _NUM_START.match(line)
            number = next((int(g) for g in match.groups() if g), None) if match else None
            norm = _norm_dashes(line.strip())
            # An unnumbered author line only starts an entry when the previous
            # line looked finished; "Ewert W,\nPomella S, Rota R, ... (2020)"
            # is one wrapped author list.
            prev_done = not current or bool(re.search(r"[.)\]]\s*$|\d\s*$", current[-1][1]))
            author_break = bool(_AUTHOR_START_STRICT.match(norm) and YEAR_RE.search(norm[:120])) and number is None and prev_done
            alnum_break = bool(_ALNUM_START.match(norm))
            start_new = False
            if number is not None and _number_continues(seen, number):
                start_new = True
                seen.append(number)
            elif author_break or alnum_break:
                start_new = True
            if start_new and current:
                flush()
            current.append((off, line))
        flush()
    else:
        buffer_text = ""
        for position, (off, line) in enumerate(nonempty):
            stripped = _norm_dashes(line.strip())
            ahead = " ".join(_norm_dashes(item.strip()) for _, item in nonempty[position:position + 3])
            alnum = _ALNUM_START.match(stripped)
            authorish = (bool(_AUTHOR_START.match(stripped)) and not re.match(r"^[a-z]", stripped) and not stripped[:1].islower()) or bool(
                re.match(rf"^{_PART}\s", stripped) and _AUTHOR_START.match(stripped)
            ) or bool(_CORP_START.match(stripped))
            year_already = bool(YEAR_RE.search(buffer_text))
            start_new = False
            if alnum and current:
                start_new = True
            elif authorish and year_already and not _continuation(stripped) and not _wrapped_author_list(current, stripped) and (
                YEAR_RE.search(ahead[:400]) or re.search(r"(?i)\bn\.\s?d\.|\b(?:in press|forthcoming)\b", ahead[:400])
            ):
                start_new = True
            elif not current:
                start_new = False
            if start_new:
                flush()
                buffer_text = ""
            current.append((off, line))
            buffer_text += " " + stripped
        flush()

    refs: list[Reference] = []
    for group in groups:
        abs_start = base + group[0][0]
        last_off, last_line = group[-1]
        abs_end = base + last_off + len(last_line)
        joined = _join_lines([line for _, line in group])
        if len(squeeze_spaces(joined)) < 12:
            continue
        label = _leading_label(group[0][1]) or _leading_label(joined)
        refs.append(_make_reference(joined, abs_start, abs_end, label=label, kind="bibliography"))
    return refs


def _wrapped_author_list(current: list[tuple[int, str]], stripped: str) -> bool:
    """A line that carries on an author list cut at the previous line end."""
    if not current:
        return False
    prev = current[-1][1].rstrip()
    if YEAR_RE.search(prev):
        return False
    names = len(re.findall(rf"[{_UP}][\w'’\-\u2010]+\s+[A-Z]{{1,3}}(?:-[A-Z])?,", prev + ","))
    if names < 3:
        return False
    # The previous line is a bare run of "Surname AB," names: the list goes on,
    # including "...Jones\nEBG, Yapa N" where the initials were cut off.
    return prev.endswith(",") or bool(re.match(r"^[A-Z]{1,3},\s", stripped))


def _numbers_look_real(numbered: list[tuple[int, int, str]]) -> bool:
    if len(numbered) < 3:
        return False
    numbers = [n for _, n, _ in numbered]
    # A run 1, 2, 3, ... that carries most of the numbered lines is a real
    # numbered list even when stray numbers (table rows, catalogue numbers)
    # appear after it.
    chain = 0
    for number in numbers:
        if (chain == 0 and number <= 3) or (chain and 0 < number - chain <= 3):
            chain = number
    if chain >= 10 and chain >= 0.5 * len(numbers):
        return True
    if max(numbers) > 500:
        return False
    increases = sum(1 for a, b in zip(numbers, numbers[1:]) if b >= a)
    return increases >= max(2, int(0.6 * (len(numbers) - 1)))


def _number_continues(seen: list[int], number: int) -> bool:
    if not seen:
        return True
    prev = seen[-1]
    if number == prev:
        return False
    # Allow a restart only at the beginning; otherwise require forward motion
    # with a small gap (missed entries) and reject jumps that are page ranges.
    if number > prev and number - prev <= 5:
        return True
    if number > prev and not seen:
        return True
    return False


def _norm_dashes(line: str) -> str:
    return (
        line.replace("\u2010", "-")
        .replace("\u2011", "-")
        .replace("\u2012", "-")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
    )


_PLACE = r"[A-Z][\w.’'\-]+(?:\s+[A-Z][\w.’'\-]+){0,2},\s*(?:[A-Z]{2,3}|UK|USA)\s*:"
_PUBLISHER_LINE = re.compile(
    rf"^(?:{_PLACE}|[^.\n]{{1,60}}\.\s+{_PLACE}|[A-Z]\.\s+\d)"
)


def _continuation(line: str) -> bool:
    stripped = line.strip()
    return bool(re.match(
        r"(?i)^(et\s+al|and\b|&|doi\b|https?:|www\.|pp?\b\.?|vol(?:ume)?\b|ibid)",
        stripped,
    )) or bool(_PUBLISHER_LINE.match(stripped))


def _leading_label(line: str) -> str | None:
    match = re.match(
        r"^\s*(?:\[([A-Za-z][A-Za-z+]{1,12}\d{2}(?:\d{2})?[a-z]?|\d{1,3})\]|"
        r"(\d{1,3})\.|\((\d{1,3})\))",
        line.strip(),
    )
    if not match:
        return None
    return next(g for g in match.groups() if g)


def _join_lines(lines: list[str]) -> str:
    out = ""
    for line in lines:
        raw = line.strip()
        shy = raw.endswith("\u00ad")
        raw = raw.replace("\u00ad", "")
        if not raw:
            continue
        if not out:
            out = raw
            pending_shy = shy
            continue
        if pending_shy:
            out += raw
        elif _url_hangs(out) and re.match(r"^[A-Za-z0-9._;()/:#%\-]+", raw):
            token, _, rest = raw.partition(" ")
            out += token
            if rest:
                out += " " + rest
        elif out.endswith("-") and raw[:1].islower():
            out = out[:-1] + raw
        else:
            out += " " + raw
        pending_shy = shy
    return squeeze_spaces(out)


def _url_hangs(text: str) -> bool:
    token = text.split()[-1] if text.split() else ""
    return token.startswith("http://") or token.startswith("https://") or "doi.org/" in token


def _make_reference(text: str, start: int, end: int, label: str | None, kind: str) -> Reference:
    cleaned = _norm_dashes(squeeze_spaces(text))
    doi_match = DOI_RE.search(cleaned)
    url_match = URL_RE.search(cleaned)
    doi = doi_match.group(1).rstrip(".;") if doi_match else None
    url = url_match.group(1).rstrip(".;") if url_match else None
    if doi and url and doi in url:
        url = url
    authors = extract_authors(cleaned)
    year = extract_year(cleaned)
    if label and label.isdigit() is False and year is None:
        # [Ada99] carries the year in the label.
        year = _year_from_alnum(label) or year
    return Reference(
        start=start,
        end=end,
        text=cleaned,
        label=label,
        year=year,
        authors=authors,
        doi=doi,
        url=url,
        kind=kind,
    )


def extract_year(text: str) -> str | None:
    scrubbed = DOI_RE.sub(" ", text)
    scrubbed = URL_RE.sub(" ", scrubbed)
    head = re.sub(r"^\s*(?:\[[^\]]{1,160}\]\s*\)?|\(\d{1,3}\)|\d{1,3}[.)])\s*", "", scrubbed)
    # Author-date styles print the year right after the author list, and the
    # author list has no digits: "Smith, J. , and K. Lee . 2018." / "(2018)".
    early = re.match(
        r"^([^\d]{2,320}?)(?<![\w/.\-])\(?((?:1[5-9]|20)\d{2}[a-z]?)\)?(?=\s*[.,;:)]|\s+[“\"‘A-Z])",
        head,
    )
    if early:
        return normalize_year(early.group(2))
    paren = re.findall(r"\(((?:1[5-9]|20)\d{2}[a-z]?)\)", scrubbed, flags=re.I)
    if paren:
        # APA puts the year early; Nature puts it last. A single parenthetical
        # year is unambiguous. With several, the last one is the publication
        # year more often than a title year.
        return normalize_year(paren[-1])
    years = YEAR_RE.findall(scrubbed)
    if not years:
        status = re.search(r"(?<![A-Za-z])(n\.\s?d\.?|in\s+press|forthcoming|unpublished)(?![A-Za-z])", scrubbed, re.I)
        return normalize_year(status.group(1)) if status else None
    return normalize_year(years[-1])


_AUTHOR_PREFIX = re.compile(
    r"""(?x)
    ^(?:
        (?:[A-Z]\.\s+)*[A-Z][A-Za-z'’\-]+(?:\s+[A-Z]\.?){0,3}
      | (?:(?:van|von|de|del|di|da|le|la|der|den)\s+)?[A-Z][A-Za-z'’\-]+(?:\s+[A-Z]\.?){0,3}
    )
    (?:
        \s*(?:,|&|and)\s+
        (?:
            (?:[A-Z]\.\s+){1,3}[A-Z][A-Za-z'’\-]+
          | [A-Z][A-Za-z'’\-]+(?:\s+[A-Z]\.?){0,3}
          | (?:[A-Z]\.?\s*){1,3}
        )
    ){0,8}
    (?:\s*,?\s*et\s+al\.?)?
    """
)


_TOK = re.compile(r"\[[^\]]{1,40}\]|\([A-Z]{2,10}\)|[^\s,;&]+|[,;&]")
_INIT_TOKEN = re.compile(rf"^(?:[{_UP}]\.?(?:[-\u2010][{_UP}]\.?)?)+$")
_NAME_TOKEN = re.compile(rf"^[{_UP}](?:[^\W\d_]|['’\-\u2010\u2011])*\.?$")
_PARTICLES = {"van", "von", "de", "del", "della", "di", "da", "dos", "das", "du", "le", "la", "der", "den", "ten", "ter", "bin", "el", "y"}
_NOT_NAMES = {"the", "a", "an", "of", "for", "in", "on", "journal", "proceedings", "available", "retrieved", "accessed"}
_REGION_END = re.compile(
    r"\(?(?<![\w])(?:1[5-9]\d{2}|20\d{2})[a-z]?(?![\w])\)?|(?<![A-Za-z])n\.\s?d\.|[“\"‘]"
)


def extract_authors(text: str) -> list[str]:
    """Surnames of the listed authors, in order.

    Handles "Smith, J., & Jones, K.", Vancouver "Smith J, Jones KL",
    Frontiers "Smith J. K. Jones L.", IEEE "J. Smith, K. Jones", Chicago
    "Smith, John, and Mary Jones", particles ("van Daalen"), hyphenated and
    accented names, and corporate authors ("World Health Organization").
    """
    head = text[:400]
    head = re.sub(r"^\s*(?:\[[^\]]{1,160}\]\s*\)?|\(\d{1,3}\)|\d{1,3}[.)])\s*", "", head)
    head = re.sub(r"^[\s.)]+", "", head)
    if not head:
        return []
    end = _REGION_END.search(head)
    region = head[: end.start()] if end and end.start() > 0 else head[:220]
    corporate = _corporate_author(region)
    if corporate:
        return corporate
    return _walk_authors(region)


def _corporate_author(region: str) -> list[str] | None:
    text = squeeze_spaces(region).strip(" .,;:")
    if not text or not re.match(rf"^[{_UP}]", text):
        return None
    first_sentence = re.split(r"(?<=[a-z]{3})\.\s", text)[0]
    if re.match(rf"^[{_UP}][^\s,]+,\s+[{_UP}][a-z]+(?:\s+[{_UP}][a-z]+)?(?:,|\s+and\b|\.|$)", first_sentence):
        return None  # Chicago "Smith, John, and Mary Jones."
    words = text.split()
    if len(words) > 14:
        text = re.split(r"\.\s", text)[0]
        words = text.split()
        if len(words) > 14:
            return None
    # Any initial means a personal author list.
    for word in words:
        bare = word.strip(".,;:()[]")
        if re.fullmatch(rf"[{_UP}]\.?(?:[-\u2010][{_UP}]\.?)?", bare):
            return None
    if len(words) >= 2 and re.fullmatch(rf"[{_UP}]{{1,3}}", words[1].strip(".,")) and not re.fullmatch(rf"[{_UP}]+", words[0]):
        return None  # Vancouver "Kim JH"
    if "," in text and not re.search(r"(?i)\b(of|for|and|the|on|&|in|und|de|des|du)\b", text):
        return None
    aliases = re.findall(r"[\[(]([A-Z][A-Za-z]{1,10})[\])]", text)
    name = squeeze_spaces(re.sub(r"\s*[\[(][^\])]{1,20}[\])]", "", text)).strip(" .,;:")
    if not name:
        return None
    if len(name.split()) == 1 and not re.fullmatch(rf"[{_UP}0-9&\-]+", name):
        # A lone capitalized word without initials: keep it as a surname.
        return [name]
    return [name] + aliases


def _walk_authors(region: str) -> list[str]:
    tokens = _TOK.findall(region)
    authors: list[str] = []
    run: list[str] = []
    prev = "start"
    stop_after_run = False
    run_after_dot = False

    def close() -> None:
        nonlocal run
        if run:
            while run and run[-1].casefold() in _PARTICLES:
                run.pop()
            if run:
                name = " ".join(run).strip(" .")
                if name.casefold() not in _NOT_NAMES and len(name) >= 2:
                    authors.append(name)
        run = []

    for index, token in enumerate(tokens):
        low = token.casefold().strip(".")
        nxt = tokens[index + 1] if index + 1 < len(tokens) else ""
        if token.startswith("[") or (token.startswith("(") and token.endswith(")")):
            continue
        if low == "et" and nxt.casefold().startswith("al"):
            break
        if token in {",", ";", "&"} or low in {"and", "und"}:
            close()
            prev = "sep"
            if stop_after_run:
                break
            continue
        if token == ".":
            close()
            if prev == "name":
                break
            continue
        if low in _PARTICLES and token[:1].islower():
            if prev in {"init", "sep", "start"}:
                close()
            run.append(token)
            prev = "particle"
            continue
        is_caps = bool(re.fullmatch(rf"[{_UP}]{{1,3}}", token.strip(".")))
        if _INIT_TOKEN.match(token) and not (prev == "start" and is_caps and len(token.strip(".")) >= 2):
            if prev == "start" and not authors and not run:
                prev = "init"
                continue
            if prev in {"name", "particle"} or prev == "init":
                close()
                # Vancouver "Roe B. Cells of the ..." : initials with a full
                # stop, then a capitalised word not followed by initials, end
                # the author list (the next word starts the title).
                after = tokens[index + 2] if index + 2 < len(tokens) else ""
                if (prev == "name" and token.endswith(".") and _NAME_TOKEN.match(nxt or "-") and not _INIT_TOKEN.match(nxt)
                        and not _INIT_TOKEN.match(after) and after not in {",", ";", "&"}):
                    break
                prev = "init"
                continue
            prev = "init"
            continue
        if _NAME_TOKEN.match(token) or (prev == "start" and re.fullmatch(rf"[{_UP}][{_UP}0-9&\-]+", token)):
            word = token.rstrip(".")
            if word.casefold() in _NOT_NAMES:
                break
            if prev == "init" and run:
                close()
            if prev == "sep" and stop_after_run:
                break
            if not run:
                run_after_dot = index > 0 and tokens[index - 1].endswith(".")
            run.append(word)
            # "John." ends the author block in Chicago/MLA; "Jr." does not.
            if token.endswith(".") and len(word) > 2 and word.casefold() not in {"jr", "sr"}:
                close()
                stop_after_run = True
                prev = "name"
                if nxt and nxt not in {",", ";", "&"} and nxt.casefold() not in {"and"}:
                    break
                continue
            prev = "name"
            continue
        # Anything else (lowercase word, digits, punctuation) ends the list.
        # A capitalized word right after "K." and before a lowercase word is
        # the start of the title, not another author.
        if run and run_after_dot and re.match(r"^[a-z]", token):
            run = []
        break
    close()
    out: list[str] = []
    for name in authors:
        if name not in out or len(out) < 2:
            out.append(name)
        if len(out) >= 10:
            break
    return out


def _year_from_alnum(label: str) -> str | None:
    match = re.search(r"(\d{2})(\d{2})?([a-z])?$", label)
    if not match:
        return None
    if match.group(2):
        year = match.group(1) + match.group(2)
    else:
        two = int(match.group(1))
        year = str(2000 + two if two < 40 else 1900 + two)
    suffix = match.group(3) or ""
    return year + suffix
