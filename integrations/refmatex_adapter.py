# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""CiteLink -> RefMateX bridge.

Drop-in module for RefMateX (SRREDDYMME/RefMaster_v3). Copy it to
``core/citelink_bridge.py`` (or import it from here) and vendor the
``citelink/`` package next to ``core/``. It needs only the standard library
plus CiteLink; RefMateX objects are duck-typed, so nothing here imports
RefMateX and the module can be unit-tested without it.

What it maps
------------
* CiteLink reference  -> a ``refs`` row (core/database.py ``REF_COLS``):
  type, title, authors ("Family, Given; Family, Given" as CrossRef import
  and ``MetadataExtractor.parse_authors`` expect), year (4 digits),
  journal, volume, issue, pages, publisher, place, doi (no https://doi.org/),
  url, isbn, issn, notes, library, extra_json (``{"citelink": {...}}``; the
  RID is added by ``Database.insert`` via ``Citation.ensure_rid``).
* CiteLink citations -> a Word scan payload (``orderedIds`` / ``clusters`` /
  ``fields``) that ``DocumentScan.from_payload``, ``citation_integrity.
  scan_from_payload`` and ``DocumentSyncEngine.analyze`` accept unchanged,
  and ``UnmappedReference``-shaped dicts (text, author_hint, year_hint,
  start, end, kind) for ``DocumentSyncEngine.import_unmapped``.

Entry points
------------
analyze(source, db=None, library=None)   one call for document sync / integrity
body_citations(body_text, covered=())     replacement for _find_author_year_in_text
                                          + _find_numeric_in_text in document_parser
to_refmatex_record(reference)            CiteLink reference -> refs row dict
match_library(result, db, library=None)  CiteLink ref id -> existing refs.id (DOI, title, author+year)
import_references(db, result, ...)       insert detected bibliography entries (dedupes)
handle_post(path, body, db)              routes for plugins/word/word_server.py do_POST
pyinstaller_datas() / HIDDENIMPORTS      what RefMateX.spec needs
"""

from __future__ import annotations

import json
import re
import threading
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable, Optional

ADAPTER_VERSION = "1.0.0"
CITELINK_FIELD_TAG = "CiteLink_Detected"

# CSL type (CiteLink) -> RefMateX refs.type. RefMateX uses CrossRef-style short
# names (core/metadata.py tmap) and MetadataExtractor.normalize_type maps them
# back to CSL, so these round-trip.
CSL_TO_REFMATEX_TYPE = {
    "article-journal": "article",
    "article": "article",
    "article-magazine": "article",
    "article-newspaper": "article",
    "review": "article",
    "book": "book",
    "chapter": "chapter",
    "paper-conference": "conference",
    "thesis": "thesis",
    "report": "report",
    "dataset": "dataset",
    "webpage": "webpage",
    "software": "software",
    "patent": "patent",
    "manuscript": "preprint",
    "post": "webpage",
}

# Fields RefMateX stores (core/database.py REF_COLS) that this bridge writes.
REFMATEX_FIELDS = (
    "type", "title", "authors", "year", "journal", "volume", "issue", "pages",
    "publisher", "place", "doi", "url", "isbn", "issn", "notes", "library", "extra_json",
)

_RID = re.compile(r"\bRM-[A-F0-9]{8}\b", re.I)
_LOCK = threading.Lock()


# ----------------------------------------------------------------- running CiteLink

def link(source, *, model: Any = "auto", engine: str = "auto", include_text: bool = False, **kwargs) -> dict:
    """``citelink.link_document``; the shared ONNX session is created once, under a lock."""
    from citelink import link_document

    if model == "auto" and not _WARM.get("done"):
        with _LOCK:
            if not _WARM.get("done"):
                from citelink.api import _get_model

                _get_model("auto", None)
                _WARM["done"] = True
    return link_document(source, model=model, engine=engine, include_text=include_text, **kwargs)


_WARM: dict = {}


def warm_up(background: bool = True) -> Optional[threading.Thread]:
    """Load the ONNX model once (about 0.2 s) so the first Word request is fast."""

    def run():
        try:
            link("Warm up (Smith, 2020).", model="auto")
        except Exception:
            pass

    if not background:
        run()
        return None
    thread = threading.Thread(target=run, name="citelink-warmup", daemon=True)
    thread.start()
    return thread


# ----------------------------------------------------------------- reference mapping

def authors_to_refmatex(csl_authors: Iterable[dict]) -> str:
    """CSL names -> RefMateX ``authors`` text ("Family, Given; Family, Given")."""
    parts = []
    for name in csl_authors or []:
        if not isinstance(name, dict):
            text = str(name).strip()
            if text:
                parts.append(text)
            continue
        literal = (name.get("literal") or "").strip()
        family = " ".join(x for x in (name.get("non-dropping-particle"), name.get("family")) if x).strip()
        given = (name.get("given") or "").strip()
        if literal and not family:
            parts.append(literal)
        elif family and given:
            parts.append(f"{family}, {given}")
        elif family:
            parts.append(family)
    return "; ".join(parts)


def _csl_year(csl: dict) -> str:
    issued = csl.get("issued") or {}
    parts = issued.get("date-parts") if isinstance(issued, dict) else None
    if parts and parts[0]:
        value = str(parts[0][0])
        if re.fullmatch(r"\d{4}", value):
            return value
    raw = str((issued or {}).get("raw") or "") if isinstance(issued, dict) else str(issued or "")
    match = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", raw)
    return match.group(1) if match else ""


def _clean_doi(doi: str) -> str:
    doi = (doi or "").strip()
    doi = re.sub(r"(?i)^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", doi)
    return doi.rstrip(".,;")


def to_refmatex_record(reference: dict, *, library: Optional[str] = None, source_doc: str = "") -> dict:
    """Map one ``citelink.result`` reference to a RefMateX ``refs`` row (without id).

    Only fields CiteLink knows are set; ``year`` is omitted when unknown because
    ``Database._validate_ref`` turns a blank year into "0000". Pass the result to
    ``Database.insert`` (which adds the RID) or show it in an import preview.
    """
    csl = reference.get("csl") or {}
    record: dict = {
        "type": CSL_TO_REFMATEX_TYPE.get(str(csl.get("type") or "").lower(), "article"),
        "title": _text(csl.get("title")) or _fallback_title(reference),
        "authors": authors_to_refmatex(csl.get("author") or csl.get("editor") or []),
        "journal": _text(csl.get("container-title")),
        "volume": _text(csl.get("volume")),
        "issue": _text(csl.get("issue")),
        "pages": _text(csl.get("page")),
        "publisher": _text(csl.get("publisher")),
        "place": _text(csl.get("publisher-place")),
        "doi": _clean_doi(_text(csl.get("DOI"))),
        "url": _text(csl.get("URL")),
        "isbn": _text(csl.get("ISBN")),
        "issn": _text(csl.get("ISSN")),
    }
    year = _csl_year(csl)
    if year:
        record["year"] = year
    if library:
        record["library"] = library
    record["extra_json"] = json.dumps({
        "citelink": {
            "reference_id": reference.get("id"),
            "label": reference.get("label"),
            "raw": reference.get("text", ""),
            "parse_confidence": reference.get("parse_confidence"),
            "source": reference.get("source"),
            "document": source_doc,
            "adapter": ADAPTER_VERSION,
        }
    }, ensure_ascii=False)
    return {k: v for k, v in record.items() if v not in (None, "") or k in ("title", "authors")}


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        value = value[0] if value else ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _fallback_title(reference: dict) -> str:
    raw = re.sub(r"\s+", " ", reference.get("text") or "").strip()
    return raw[:250] or "Untitled reference"


# ----------------------------------------------------------------- library matching

def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _surnames(authors: str) -> list[str]:
    out = []
    for chunk in re.split(r"\s*;\s*", authors or ""):
        chunk = chunk.strip()
        if not chunk:
            continue
        family = chunk.split(",", 1)[0] if "," in chunk else chunk.split()[-1]
        family = _norm(family)
        if family:
            out.append(family)
    return out


def _library_rows(db, library: Optional[str] = None) -> list[dict]:
    sql = "SELECT id, title, authors, year, doi, tags, extra_json FROM refs"
    params: list = []
    if library and library not in ("All References", "All Libraries"):
        try:
            rows = db.conn.execute(
                sql + " r WHERE EXISTS (SELECT 1 FROM ref_library_members m WHERE m.ref_id = r.id AND m.library_name = ?)",
                [library],
            ).fetchall()
            return [dict(row) for row in rows]
        except Exception:
            sql += " WHERE library = ?"
            params = [library]
    return [dict(row) for row in db.conn.execute(sql, params).fetchall()]


def _rid_of(row: dict) -> str:
    try:
        extra = json.loads(row.get("extra_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        extra = {}
    rid = str(extra.get("rid") or "")
    if _RID.fullmatch(rid):
        return rid.upper()
    match = _RID.search(row.get("tags") or "")
    return match.group(0).upper() if match else ""


def match_library(result: dict, db, *, library: Optional[str] = None, title_threshold: float = 0.88) -> dict:
    """Find each CiteLink reference in the RefMateX library.

    Returns ``{citelink_ref_id: {"id": refs.id, "rid": "RM-...", "method": ..., "score": ...}}``.
    Order: DOI, then fuzzy title (with year agreement), then first-author
    surname + year when exactly one library row fits.
    """
    rows = _library_rows(db, library)
    by_doi: dict[str, dict] = {}
    for row in rows:
        doi = _clean_doi(row.get("doi") or "").lower()
        if doi:
            by_doi.setdefault(doi, row)
    titled = [(row, _norm(row.get("title") or "")) for row in rows]
    matches: dict = {}
    for ref in result.get("references") or []:
        record = to_refmatex_record(ref)
        hit, method, score = None, "", 0.0
        doi = (record.get("doi") or "").lower()
        if doi and doi in by_doi:
            hit, method, score = by_doi[doi], "doi", 1.0
        title = _norm(record.get("title") if (ref.get("csl") or {}).get("title") else "")
        year = record.get("year", "")
        if hit is None and len(title) >= 12:
            best = (0.0, None)
            for row, row_title in titled:
                if not row_title or abs(len(row_title) - len(title)) > 0.4 * max(len(title), len(row_title)):
                    continue
                if year and row.get("year") and str(row["year"])[:4] not in (year, "0000"):
                    continue
                ratio = SequenceMatcher(None, title, row_title).ratio()
                if ratio > best[0]:
                    best = (ratio, row)
            if best[1] is not None and best[0] >= title_threshold:
                hit, method, score = best[1], "title", round(best[0], 3)
        if hit is None and year:
            first = _surnames(record.get("authors", ""))[:1]
            if first:
                fits = [row for row in rows if str(row.get("year") or "")[:4] == year and first[0] in _surnames(row.get("authors") or "")[:1]]
                if len(fits) == 1:
                    hit, method, score = fits[0], "author_year", 0.7
        if hit is not None:
            matches[ref["id"]] = {"id": int(hit["id"]), "rid": _rid_of(hit), "method": method, "score": score}
    return matches


# ----------------------------------------------------------------- Word scan payloads

def _author_year_hints(ref: Optional[dict], citation: dict) -> tuple[str, str]:
    if ref:
        csl = ref.get("csl") or {}
        names = csl.get("author") or csl.get("editor") or []
        surname = ""
        if names:
            first = names[0]
            surname = first.get("family") or first.get("literal") or "" if isinstance(first, dict) else str(first)
            if len(names) > 2:
                surname += " et al."
            elif len(names) == 2 and isinstance(names[1], dict):
                surname += " & " + (names[1].get("family") or names[1].get("literal") or "")
        return surname.strip(), _csl_year(csl)
    match = re.search(r"([A-Z][\w'’\-]+(?:\s+et\s+al\.?)?)[,\s]+\(?((?:1[5-9]|20)\d\d[a-z]?)", citation.get("text", ""))
    return (match.group(1), match.group(2)) if match else ("", "")


def _kind(style: str) -> str:
    return "author_year" if style in {"author_year", "narrative", "ibid"} else "numeric"


def to_scan_payload(result: dict, matches: Optional[dict] = None, *, include_unmatched: bool = True) -> dict:
    """CiteLink citations as a RefMateX Word scan payload.

    ``fields[i].title`` holds comma-separated library ids, exactly like the
    taskpane's content controls, so ``_fields_from_payload`` and
    ``citation_integrity.scan_from_payload`` read it as-is. Citations whose
    references are not in the library keep an empty ``primaryId`` and carry
    ``citelink.reference_ids`` so the caller can offer an import.
    """
    matches = matches or {}
    fields, ordered, clusters = [], [], []
    for cite in result.get("citations") or []:
        lib_ids = [str(matches[r]["id"]) for r in cite.get("reference_ids") or [] if r in matches]
        if not lib_ids and not include_unmatched:
            continue
        span = cite.get("span") or {}
        fields.append({
            "index": len(fields),
            "tag": CITELINK_FIELD_TAG,
            "title": ",".join(lib_ids),
            "refIds": lib_ids,
            "primaryId": lib_ids[0] if lib_ids else "",
            "text": cite.get("text", ""),
            "visibleText": cite.get("text", ""),
            "start": int(span.get("start", -1)),
            "end": int(span.get("end", -1)),
            "source": "citelink",
            "citelink": {
                "id": cite.get("id"),
                "style": cite.get("style"),
                "confidence": cite.get("confidence"),
                "reference_ids": cite.get("reference_ids") or [],
                "rids": [matches[r]["rid"] for r in cite.get("reference_ids") or [] if r in matches and matches[r].get("rid")],
            },
        })
        ordered.append(lib_ids[0] if lib_ids else "")
        clusters.append(lib_ids)
    payload = {"fields": fields, "orderedIds": ordered, "clusters": clusters, "source": "citelink", "citation_count": len(fields)}
    text = (result.get("document") or {}).get("text")
    if text is not None:
        payload["body_text"] = text
    return payload


def _overlaps(start: int, end: int, covered: Iterable[tuple[int, int]]) -> bool:
    return any(start < e and end > s for s, e in covered)


def body_citations(body_text: str, covered: Iterable[tuple[int, int]] = (), *, model: Any = "auto",
                   unique_works: bool = False, source=None) -> list[dict]:
    """``UnmappedReference``-shaped dicts for every citation CiteLink finds in plain body text.

    Drop-in for ``_find_author_year_in_text(text, covered) + _find_numeric_in_text(text, covered)``
    in ``DocumentSyncEngine.analyze``. Covers every style CiteLink knows
    (numeric ranges, superscripts are lost in plain text but [n]/(n) remain,
    author-year groups split per work, narrative "Smith et al. (2020)",
    particles, corporate authors, ibid.), not just "(Name, 2020)" and "[n]".
    Each item also carries ``reference`` (the matching bibliography entry as a
    RefMateX record) when the body text contains a reference list.

    ``unique_works=True`` keeps one item per cited work (what "N new
    reference(s) found" and ``import_unmapped`` want). ``source`` (e.g. the
    saved .docx path) is analysed instead of ``body_text`` when given: the file
    keeps superscripts, footnotes and field codes that Office.js body.text loses.
    Offsets then refer to CiteLink's text of that file.
    """
    covered = list(covered or [])
    result = link(source if source is not None else body_text, model=model)
    seen: set = set()
    refs = {r["id"]: r for r in result.get("references") or []}
    out = []
    for cite in result.get("citations") or []:
        span = cite.get("span") or {}
        start, end = int(span.get("start", -1)), int(span.get("end", -1))
        if covered and _overlaps(start, end, covered):
            continue
        linked = [refs[r] for r in cite.get("reference_ids") or [] if r in refs]
        targets = linked or [None]
        for ref in targets:
            if unique_works and ref is not None:
                if ref["id"] in seen:
                    continue
                seen.add(ref["id"])
            author, year = _author_year_hints(ref, cite)
            item = {
                "text": cite.get("text", ""),
                "author_hint": author,
                "year_hint": year,
                "start": start,
                "end": end,
                "kind": _kind(cite.get("style", "")),
                "style": cite.get("style"),
                "confidence": cite.get("confidence"),
                "citelink_reference_id": ref["id"] if ref else None,
            }
            if ref:
                record = to_refmatex_record(ref)
                item["title"] = record.get("title", "")
                item["reference"] = record
            out.append(item)
    return out


# ----------------------------------------------------------------- one-call analysis

def analyze(source, db=None, *, library: Optional[str] = None, model: Any = "auto", engine: str = "auto",
            include_text: bool = False) -> dict:
    """Run CiteLink on a document and line it up with the RefMateX library.

    ``source`` is anything ``citelink.link_document`` takes: a .docx/.docm/.doc/
    .odt/.rtf/.pdf/.html/.md/.txt path, plain text, or JSON. ``db`` is a
    ``core.database.Database`` (optional; without it nothing is matched).

    Returns a dict shaped like ``DocumentSyncReport.to_dict()`` plus CiteLink
    detail: ``scan`` (Word scan payload), ``unmapped_references`` (cites whose
    works are not in the library, each with a ready-to-insert ``reference``
    record), ``uncited_references``, ``missing_in_bibliography`` (cites that
    point at no reference-list entry) and ``citelink`` (the full schema-v1
    result).
    """
    result = link(source, model=model, engine=engine, include_text=include_text)
    matches = match_library(result, db, library=library) if db is not None else {}
    refs = {r["id"]: r for r in result.get("references") or []}
    source_doc = str(source) if isinstance(source, (str, Path)) and len(str(source)) < 1024 and "\n" not in str(source) else ""
    unmapped, seen = [], set()
    missing = []
    for cite in result.get("citations") or []:
        rids = cite.get("reference_ids") or []
        span = cite.get("span") or {}
        if not rids:
            missing.append({"text": cite.get("text"), "start": span.get("start"), "end": span.get("end"), "style": cite.get("style")})
            continue
        for rid in rids:
            if rid in matches or rid not in refs:
                continue
            author, year = _author_year_hints(refs[rid], cite)
            record = to_refmatex_record(refs[rid], library=library, source_doc=source_doc)
            unmapped.append({
                "text": cite.get("text", ""),
                "author_hint": author,
                "year_hint": year,
                "start": span.get("start", -1),
                "end": span.get("end", -1),
                "kind": _kind(cite.get("style", "")),
                "title": record.get("title", ""),
                "citelink_reference_id": rid,
                "first_occurrence": rid not in seen,
                "reference": record,
            })
            seen.add(rid)
    summary = result.get("summary") or {}
    return {
        "ok": True,
        "error": "",
        "engine": "citelink",
        "total_fields": len(result.get("citations") or []),
        "total_body_citations": len(result.get("citations") or []),
        "citation_count": len(result.get("citations") or []),
        "reference_count": len(refs),
        "linked_citations": summary.get("linked_citations", 0),
        "library_matches": matches,
        "matched_reference_count": len(matches),
        "unmapped_references": unmapped,
        "unmapped_count": len({u["citelink_reference_id"] for u in unmapped}),
        "uncited_references": summary.get("uncited_references", []),
        "missing_in_bibliography": missing,
        "scan": to_scan_payload(result, matches),
        # Only citations whose works are in the library. Pass this one to
        # DocumentSyncEngine.analyze: fields without a library id fall into
        # _match_ref_by_author_year, which queries a "trash" column that the
        # refs table does not have (sqlite3.OperationalError in RefMateX v3).
        "scan_linked": to_scan_payload(result, matches, include_unmatched=False),
        "citelink": result,
    }


def integrity_report(source, db=None, *, library: Optional[str] = None, model: Any = "auto") -> dict:
    """Content checks to add to ``citation_integrity.analyze_document``.

    RefMateX's integrity check only sees RefMateX/RefMaster RIDs and numeric
    ids, so a manuscript written without RefMateX reports "0 citation fields".
    This adds what CiteLink sees in the text itself.
    """
    report = analyze(source, db, library=library, model=model)
    lines = [
        f"{report['citation_count']} in-text citation(s) detected by CiteLink",
        f"{report['reference_count']} reference-list entr(y/ies)",
    ]
    if report["missing_in_bibliography"]:
        lines.append(f"{len(report['missing_in_bibliography'])} citation(s) with no matching reference-list entry")
    if report["uncited_references"]:
        lines.append(f"{len(report['uncited_references'])} reference(s) never cited in the text")
    if db is not None:
        lines.append(f"{report['matched_reference_count']} reference(s) already in the library, {report['unmapped_count']} not yet")
    return {
        "ok": True,
        "citelink_citations": report["citation_count"],
        "citelink_references": report["reference_count"],
        "missing_in_bibliography": report["missing_in_bibliography"],
        "uncited_references": report["uncited_references"],
        "not_in_library": sorted({u["citelink_reference_id"] for u in report["unmapped_references"]}),
        "library_matches": report["library_matches"],
        "summary": lines,
    }


def import_references(db, result: dict, *, library: str = "My Library", reference_ids: Optional[Iterable[str]] = None,
                      only_cited: bool = False, on_insert=None) -> dict:
    """Insert detected bibliography entries into RefMateX, skipping ones already in the library.

    ``on_insert(ref_id)`` is called after each insert; pass
    ``lambda i: record_citation_snapshot(db, i)`` from core.citation_integrity so
    later integrity checks can flag stale citations.
    """
    wanted = set(reference_ids) if reference_ids is not None else None
    existing = match_library(result, db, library=None)
    source_doc = str((result.get("document") or {}).get("source") or "")
    imported, skipped, errors = [], [], []
    for ref in result.get("references") or []:
        if wanted is not None and ref["id"] not in wanted:
            continue
        if only_cited and not ref.get("cited_count"):
            continue
        if ref["id"] in existing:
            skipped.append({"citelink_reference_id": ref["id"], "existing_id": existing[ref["id"]]["id"], "reason": existing[ref["id"]]["method"]})
            continue
        record = to_refmatex_record(ref, library=library, source_doc=source_doc)
        try:
            new_id = db.insert(record)
            if on_insert:
                on_insert(new_id)
            row = db.get_by_id(new_id)
            imported.append({"id": new_id, "rid": _rid_of(dict(row)) if row else "", "title": record.get("title"), "citelink_reference_id": ref["id"]})
        except Exception as exc:  # one bad entry must not stop the batch
            errors.append({"citelink_reference_id": ref["id"], "error": str(exc)})
    return {"ok": True, "imported": imported, "skipped": skipped, "errors": errors, "count": len(imported)}


def extract_bibliography(source, *, library: Optional[str] = None, model: Any = "auto", engine: str = "auto") -> list[dict]:
    """A paper's reference list as RefMateX records (for "import references from this PDF/DOCX")."""
    result = link(source, model=model, engine=engine)
    doc = str(source) if isinstance(source, (str, Path)) and "\n" not in str(source) else ""
    return [to_refmatex_record(ref, library=library, source_doc=doc) for ref in result.get("references") or []]


# ----------------------------------------------------------------- word_server routes

def handle_post(path: str, body: dict, db) -> Optional[dict]:
    """Routes for ``plugins/word/word_server.py`` ``Handler.do_POST``.

    Returns a JSON-able dict, or None when ``path`` is not a CiteLink route.

      POST /api/citelink/analyze   {"doc_path"| "text" | "document", "library"?, "include_text"?}
      POST /api/citelink/import    {"doc_path"| "text" | "result", "library"?, "reference_ids"?, "only_cited"?}
      POST /api/citelink/body      {"body_text", "covered"?: [[s,e],...]}
      POST /api/citelink/health    {}
    """
    path = path.strip("/")
    if not path.startswith("api/citelink/"):
        return None
    route = path[len("api/citelink/"):]
    try:
        if route == "health":
            import citelink
            from citelink.tagger import default_model_dir

            model_dir = default_model_dir()
            return {"ok": True, "version": citelink.__version__, "schema_version": citelink.SCHEMA_VERSION,
                    "adapter": ADAPTER_VERSION, "model": str(model_dir), "model_present": (model_dir / "model.onnx").exists()}
        source = _source_from_body(body)
        if route == "analyze":
            if source is None:
                return {"ok": False, "error": "doc_path, text or document required"}
            return analyze(source, db, library=body.get("library"), include_text=bool(body.get("include_text")))
        if route == "import":
            result = body.get("result")
            if not result:
                if source is None:
                    return {"ok": False, "error": "doc_path, text, document or result required"}
                result = link(source)
            on_insert = None
            try:
                from core.citation_integrity import record_citation_snapshot  # RefMateX

                on_insert = lambda new_id: record_citation_snapshot(db, new_id)  # noqa: E731
            except Exception:
                pass
            return import_references(db, result, library=body.get("library") or "My Library",
                                     reference_ids=body.get("reference_ids"), only_cited=bool(body.get("only_cited")),
                                     on_insert=on_insert)
        if route == "body":
            covered = [tuple(x) for x in body.get("covered") or []]
            items = body_citations(body.get("body_text") or "", covered)
            return {"ok": True, "items": items, "count": len(items)}
        return {"ok": False, "error": f"unknown CiteLink route {route}"}
    except FileNotFoundError as exc:
        return {"ok": False, "error": f"File not found: {exc}"}
    except Exception as exc:
        return {"ok": False, "error": f"CiteLink: {exc}"}


def _source_from_body(body: dict):
    if body.get("doc_path") or body.get("path"):
        return Path(body.get("doc_path") or body.get("path"))
    if body.get("document") is not None:
        return body["document"]
    if body.get("text"):
        return body["text"] if not body.get("references") else {"text": body["text"], "references": body["references"]}
    return None


# ----------------------------------------------------------------- packaging

HIDDENIMPORTS = [
    "citelink", "citelink.api", "citelink.pipeline", "citelink.ingest", "citelink.office",
    "citelink.jsoninput", "citelink.refparse", "citelink.export", "citelink.tagger",
    "citelink.wordpiece", "citelink.citations", "citelink.references", "citelink.linking",
    "onnxruntime", "numpy", "pypdfium2", "pypdfium2_raw", "pypdf",
]


def pyinstaller_datas(citelink_root: str = "citelink") -> list[tuple[str, str]]:
    """``datas`` entries for RefMateX.spec: the package (with schema) and the int8 model."""
    return [
        (citelink_root, "citelink"),
    ]
