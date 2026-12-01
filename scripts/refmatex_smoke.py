#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""End-to-end check of integrations/refmatex_adapter.py against real RefMateX code.

    REFMATEX_ROOT=/path/to/RefMaster_v3 python scripts/refmatex_smoke.py manuscript.docx

Uses RefMateX's own Database (temp HOME, so the user's ~/.refmatex is untouched),
DocumentScan, citation_integrity and DocumentSyncEngine. Read-only with
respect to the RefMateX checkout. Journal-derived Office fixtures are not
shipped in this repository.
"""
import json, os, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not os.environ.get("REFMATEX_ROOT"):
    raise SystemExit("Set REFMATEX_ROOT to a local RefMaster / RefMateX checkout")
rmx = Path(os.environ["REFMATEX_ROOT"])
home = tempfile.mkdtemp(prefix="rmx_home_")
os.environ["HOME"] = home
sys.path[:0] = [str(rmx), str(ROOT), str(ROOT / "integrations")]

from core.database import Database                      # noqa: E402  (RefMateX)
from core.reference_engine import DocumentScan          # noqa: E402
from core.citation_integrity import analyze_document    # noqa: E402
from core.document_parser import DocumentSyncEngine     # noqa: E402
from core.metadata_extractor import MetadataExtractor   # noqa: E402
import refmatex_adapter as bridge                       # noqa: E402

if len(sys.argv) < 2:
    raise SystemExit("usage: REFMATEX_ROOT=/path/to/RefMaster_v3 python scripts/refmatex_smoke.py <document>")
doc = sys.argv[1]
db = Database(Path(home) / "library.db")

t0 = time.time()
first = bridge.link(doc)
print(f"citelink: {first['summary']['citations']} citations, {first['summary']['references']} references, {time.time()-t0:.2f}s")

# Seed the library with three of the paper's works, the way a user would have them.
seeded = []
for ref in first["references"][:6:2]:
    rec = bridge.to_refmatex_record(ref, library="My Library")
    rec.pop("extra_json")
    seeded.append(db.insert(rec))
# and one with a DOI only, title differently cased
with_doi = next((r for r in first["references"] if (r["csl"] or {}).get("DOI")), None)
if with_doi:
    rec = bridge.to_refmatex_record(with_doi); rec["title"] = rec["title"].upper(); rec.pop("extra_json")
    seeded.append(db.insert(rec))
print("seeded library ids:", seeded)

report = bridge.analyze(doc, db)
print("matched:", report["matched_reference_count"], {k: v["method"] for k, v in list(report["library_matches"].items())[:6]})
print("unmapped works:", report["unmapped_count"], "missing_in_bibliography:", len(report["missing_in_bibliography"]))
assert report["matched_reference_count"] >= 3, "library matching failed"

# RefMateX's own consumers accept the scan payload unchanged.
scan = DocumentScan.from_payload(report["scan"])
print("DocumentScan:", len(scan.ordered_ids), "ordered ids,", sum(1 for c in scan.clusters if c), "linked clusters")
integ = analyze_document(db, scan_payload=report["scan"])
print("citation_integrity:", integ.ok, integ.summary_lines())
assert integ.ok and not integ.missing_ref_ids


class Styles:  # minimal StyleManager stand-in
    def normalize_id(self, s): return s
    def is_numeric_style(self, s): return False


try:
    DocumentSyncEngine(db, Styles()).analyze(report["scan"], "apa")
    print("DocumentSyncEngine.analyze(full scan): ok")
except Exception as exc:
    print("DocumentSyncEngine.analyze(full scan) raises inside RefMateX:", repr(exc))
sync = DocumentSyncEngine(db, Styles()).analyze(report["scan_linked"], "apa")
print("DocumentSyncEngine.analyze:", sync.ok, sync.error, "fields", sync.total_fields, "missing", len(sync.missing_ref_ids))
assert sync.ok

imp = bridge.import_references(db, report["citelink"], library="Paper1", only_cited=True)
print("import:", imp["count"], "imported,", len(imp["skipped"]), "skipped,", len(imp["errors"]), "errors")
assert not imp["errors"]
rows = [dict(r) for r in db.get_all()]
print("library rows:", len(rows), "with RID:", sum(1 for r in rows if json.loads(r["extra_json"] or "{}").get("rid")))
bad = [r for r in rows if not MetadataExtractor.to_csl_json(r).get("title")]
assert not bad
sample = next(r for r in rows if r["id"] == imp["imported"][0]["id"]) if imp["imported"] else rows[0]
print("sample row:", {k: sample[k] for k in ("type", "title", "authors", "year", "journal", "volume", "pages", "doi")})
again = bridge.import_references(db, report["citelink"], library="Paper1", only_cited=True)
print("re-import:", again["count"], "imported,", len(again["skipped"]), "skipped (dedupe)")
assert again["count"] == 0

body = bridge.body_citations("Fish grow (Smith & Doe, 2020; van der Berg et al., 2019a) and [3-5].")
print("body_citations:", [(b["text"], b["author_hint"], b["year_hint"], b["kind"]) for b in body])
print("handle_post health:", bridge.handle_post("/api/citelink/health", {}, db))
print("OK")
