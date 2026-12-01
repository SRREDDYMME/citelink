# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Synthetic documents for citation styles that are scarce in PMC OA XML.

These rows are training-only. They are never part of the reported test score.
"""

from __future__ import annotations

import random


def synthetic_documents(n: int = 240, seed: int = 17) -> list[dict]:
    rng = random.Random(seed)
    docs = []
    for index in range(n):
        kind = rng.choice(["alnum", "mla", "paren", "notes", "apa", "suffix", "super"])
        builder = {
            "alnum": _alnum,
            "mla": _mla,
            "paren": _paren,
            "notes": _notes,
            "apa": _apa,
            "suffix": _suffix,
            "super": _super,
        }[kind]
        docs.append(builder(rng, index))
    return docs


def _doc(index: int, journal: str, text: str, citations: list[dict], references: list[dict]) -> dict:
    return {
        "id": f"SYN{index:04d}",
        "pmcid": "",
        "journal": journal,
        "title": "Synthetic example",
        "split": "train",
        "text": text,
        "citations": citations,
        "references": references,
        "synthetic": True,
    }


def _cite(text: str, start: int, rids: list[str], style: str) -> dict:
    return {"start": start, "end": start + len(text), "text": text, "rids": rids, "style": style}


def _ref(text: str, start: int, rid: str, label: str, year: str, authors: list[str]) -> dict:
    return {
        "rid": rid,
        "start": start,
        "end": start + len(text),
        "text": text,
        "label": label,
        "year": year,
        "authors": authors,
        "doi": None,
    }


def _alnum(rng: random.Random, index: int) -> dict:
    pairs = [("Ada99", "Ada", "1899"), ("BL04a", "Blake", "2004a"), ("Ren+13", "Renn", "2013"), ("Lom92", "Lomas", "1992")]
    rng.shuffle(pairs)
    body = "Alphabetic labels appear inline. See [Ada99] and also [BL04a; Ren+13].\n\nReferences\n"
    # rebuild body from the shuffled pairs so spans match the actual string
    first, second, third, fourth = pairs
    sentence = f"Alphabetic labels appear inline. See [{first[0]}] and also [{second[0]}; {third[0]}].\n\nReferences\n"
    citations = [
        _cite(f"[{first[0]}]", sentence.index(f"[{first[0]}]"), [first[0]], "alphanumeric"),
        _cite(f"[{second[0]}; {third[0]}]", sentence.index(f"[{second[0]}; {third[0]}]"), [second[0], third[0]], "alphanumeric"),
    ]
    # the second cite span above missed the opening bracket. Fix by searching the whole bracket.
    bracket = f"[{second[0]}; {third[0]}]"
    citations[1] = _cite(bracket, sentence.index(bracket), [second[0], third[0]], "alphanumeric")
    references = []
    text = sentence
    for label, author, year in pairs:
        line = f"[{label}] {author[0]}. {author}. A title. {year}.\n"
        references.append(_ref(line.strip("\n"), len(text), label, label, year, [author]))
        text += line
    return _doc(index, "Synthetic Alphabetic", text, citations, references)


def _mla(rng: random.Random, index: int) -> dict:
    text = "The poem turns on that image (Smith 23) and again (Smith and Jones 45-47).\n\nWorks Cited\n"
    citations = [
        _cite("(Smith 23)", text.index("(Smith 23)"), ["s"], "mla_author_page"),
        _cite("(Smith and Jones 45-47)", text.index("(Smith and Jones 45-47)"), ["sj"], "mla_author_page"),
    ]
    lines = [
        ("s", "Smith, John. \"Title.\" Journal, vol. 12, no. 3, 2020, pp. 23-30."),
        ("sj", "Smith, John, and Ada Jones. \"Other.\" Journal, vol. 2, 2019, pp. 45-47."),
    ]
    references = []
    cursor = text
    built = text
    for rid, line in lines:
        references.append(_ref(line, len(built), rid, None, "2020" if rid == "s" else "2019", ["Smith"]))
        built += line + "\n"
    return _doc(index, "Synthetic MLA", built, citations, references)


def _paren(rng: random.Random, index: int) -> dict:
    text = "Yields improved (1) and again (2-4) relative to the control (6).\n\nReferences\n"
    citations = [
        _cite("(1)", text.index("(1)"), ["1"], "numeric_paren"),
        _cite("(2-4)", text.index("(2-4)"), ["2", "3", "4"], "numeric_paren"),
        _cite("(6)", text.index("(6)"), ["6"], "numeric_paren"),
    ]
    built = text
    references = []
    for number, year in [(1, "2018"), (2, "2019"), (3, "2019"), (4, "2020"), (5, "2020"), (6, "2021")]:
        line = f"({number}) Author {number}. Title {number}. Journal. {year}."
        references.append(_ref(line, len(built), str(number), str(number), year, [f"Author{number}"]))
        built += line + "\n"
    return _doc(index, "Synthetic Parenthetical", built, citations, references)


def _notes(rng: random.Random, index: int) -> dict:
    text = (
        "The reactor arrived in 1957.2 Later accounts disagree.3\n\n"
        "Notes\n"
        "2 Douglas Ross, Radioactive Therapy, New England Journal of Medicine 364 (2011): 542-550.\n"
        "3 Ibid., 544.\n"
    )
    citations = [
        _cite("2", text.index("1957.2") + len("1957."), ["n2"], "footnote"),
        _cite("3", text.index("disagree.3") + len("disagree."), ["n2"], "footnote"),
        _cite("Ibid.", text.index("Ibid."), ["n2"], "note"),
    ]
    references = [
        _ref(text[text.index("2 Douglas") : text.index("3 Ibid.")].strip(), text.index("2 Douglas"), "n2", "2", "2011", ["Ross"]),
        _ref("3 Ibid., 544.", text.index("3 Ibid."), "n3", "3", "2011", ["Ross"]),
    ]
    return _doc(index, "Synthetic Notes", text, citations, references)


def _apa(rng: random.Random, index: int) -> dict:
    text = "Prior work (see Smith & Lee, 2020, p. 12; Jones et al., n.d.) and Ada (2020b) disagree.\n\nReferences\n"
    citations = [
        _cite("(see Smith & Lee, 2020, p. 12; Jones et al., n.d.)", text.index("(see"), ["a", "b"], "author_year"),
        _cite("Ada (2020b)", text.index("Ada (2020b)"), ["c"], "narrative"),
    ]
    lines = [
        ("a", "Smith, J., & Lee, A. (2020). Title. Journal, 1(2), 12-20.", "2020", ["Smith", "Lee"]),
        ("b", "Jones, P. (n.d.). Untitled manuscript.", "n.d.", ["Jones"]),
        ("c", "Ada, K. (2020b). Another title. Journal, 3, 1-9.", "2020b", ["Ada"]),
    ]
    built = text
    references = []
    for rid, line, year, authors in lines:
        references.append(_ref(line, len(built), rid, None, year, authors))
        built += line + "\n"
    return _doc(index, "Synthetic APA", built, citations, references)


def _suffix(rng: random.Random, index: int) -> dict:
    text = "Two papers (Ng, 2019a, b) settle it. See also (Ng, in press).\n\nReferences\n"
    citations = [
        _cite("(Ng, 2019a, b)", text.index("(Ng, 2019a, b)"), ["a", "b"], "author_year"),
        _cite("(Ng, in press)", text.index("(Ng, in press)"), ["c"], "author_year"),
    ]
    lines = [
        ("a", "Ng, B. (2019a). First. Journal, 1, 1-5.", "2019a", ["Ng"]),
        ("b", "Ng, B. (2019b). Second. Journal, 1, 6-9.", "2019b", ["Ng"]),
        ("c", "Ng, B. (in press). Third. Journal.", "in press", ["Ng"]),
    ]
    built = text
    references = []
    for rid, line, year, authors in lines:
        references.append(_ref(line, len(built), rid, None, year, authors))
        built += line + "\n"
    return _doc(index, "Synthetic Suffixes", built, citations, references)


def _super(rng: random.Random, index: int) -> dict:
    text = "Lumen growth is conserved1,2 and later diverges3-5.\n\nReferences\n"
    citations = [
        _cite("1,2", text.index("1,2"), ["1", "2"], "superscript"),
        _cite("3-5", text.index("3-5"), ["3", "4", "5"], "superscript"),
    ]
    built = text
    references = []
    for number in range(1, 6):
        line = f"{number}. Author {number}. Title {number}. Nature. 2020."
        references.append(_ref(line, len(built), str(number), str(number), "2020", [f"Author{number}"]))
        built += line + "\n"
    return _doc(index, "Synthetic Superscript", built, citations, references)
