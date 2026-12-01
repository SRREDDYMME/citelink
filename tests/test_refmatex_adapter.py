# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""integrations/refmatex_adapter.py against a stand-in of RefMateX's refs table."""
import base64
import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "integrations")]

import refmatex_adapter as bridge  # noqa: E402
from citelink import link_document  # noqa: E402

# Columns copied from RefMateX core/database.py (refs table).
REFS_SQL = """CREATE TABLE refs (id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT DEFAULT 'article',
 title TEXT DEFAULT '', authors TEXT DEFAULT '', year TEXT DEFAULT '', journal TEXT DEFAULT '',
 volume TEXT DEFAULT '', issue TEXT DEFAULT '', pages TEXT DEFAULT '', publisher TEXT DEFAULT '',
 place TEXT DEFAULT '', doi TEXT DEFAULT '', url TEXT DEFAULT '', isbn TEXT DEFAULT '', issn TEXT DEFAULT '',
 abstract TEXT DEFAULT '', keywords TEXT DEFAULT '', notes TEXT DEFAULT '', tags TEXT DEFAULT '',
 library TEXT DEFAULT 'My Library', rating INTEGER DEFAULT 0, read_status TEXT DEFAULT 'unread',
 added_date TEXT DEFAULT '', file_path TEXT DEFAULT '', extra_json TEXT DEFAULT '{}')"""


class FakeDb:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(REFS_SQL)
        self.n = 0

    def insert(self, data):
        data = dict(data)
        extra = json.loads(data.get("extra_json") or "{}")
        self.n += 1
        extra["rid"] = f"RM-{self.n:08X}"
        data["extra_json"] = json.dumps(extra)
        cols = ", ".join(data)
        self.conn.execute(f"INSERT INTO refs ({cols}) VALUES ({', '.join('?' * len(data))})", list(data.values()))
        return self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    def get_by_id(self, i):
        return self.conn.execute("SELECT * FROM refs WHERE id=?", (i,)).fetchone()


TEXT = (
    "Fish grow fast (Smith & Doe, 2020; van der Berg et al., 2019a). The WHO (2018) agrees.\n\n"
    "References\n"
    "Smith, J., & Doe, A. (2020). Cell biology of fish. Nature, 1, 2-3. https://doi.org/10.1000/fish.1\n"
    "van der Berg, K., Li, X., & Wu, Y. (2019a). Fish again and again. Cell, 4(2), 5-6.\n"
    "World Health Organization. (2018). Global report on fish. Geneva: WHO Press.\n"
)


class AdapterTests(unittest.TestCase):
    def test_record_mapping_matches_refmatex_columns(self):
        result = link_document(TEXT, model=False)
        rec = bridge.to_refmatex_record(result["references"][0], library="Paper1")
        self.assertEqual(rec["authors"], "Smith, J.; Doe, A.")
        self.assertEqual(rec["year"], "2020")
        self.assertEqual(rec["doi"], "10.1000/fish.1")
        self.assertEqual(rec["type"], "article")
        self.assertEqual(rec["journal"], "Nature")
        self.assertTrue(set(rec) <= set(bridge.REFMATEX_FIELDS))
        self.assertEqual(json.loads(rec["extra_json"])["citelink"]["reference_id"], "ref-1")
        particle = bridge.to_refmatex_record(result["references"][1])
        self.assertTrue(particle["authors"].startswith("van der Berg, K."))
        self.assertEqual(particle["issue"], "2")

    def test_analyze_matches_library_and_builds_scan(self):
        db = FakeDb()
        db.insert({"title": "Cell biology of fish", "authors": "Smith, John; Doe, Ann", "year": "2020", "doi": "https://doi.org/10.1000/FISH.1"})
        db.insert({"title": "Fish Again and Again", "authors": "van der Berg, K.", "year": "2019"})
        report = bridge.analyze(TEXT, db, model=False)
        self.assertEqual(report["library_matches"]["ref-1"]["method"], "doi")
        self.assertEqual(report["library_matches"]["ref-2"]["method"], "title")
        self.assertEqual(report["library_matches"]["ref-1"]["rid"], "RM-00000001")
        field = report["scan"]["fields"][0]
        self.assertEqual(field["title"], "1,2")  # taskpane format: comma-separated library ids
        self.assertEqual(report["scan"]["clusters"][0], ["1", "2"])
        self.assertEqual([u["citelink_reference_id"] for u in report["unmapped_references"]], ["ref-3"])
        self.assertEqual(report["unmapped_references"][0]["reference"]["authors"], "World Health Organization")
        self.assertTrue(all(f["primaryId"] for f in report["scan_linked"]["fields"]))

    def test_import_dedupes(self):
        db = FakeDb()
        result = link_document(TEXT, model=False)
        first = bridge.import_references(db, result, library="Paper1")
        self.assertEqual(first["count"], 3)
        again = bridge.import_references(db, result, library="Paper1")
        self.assertEqual(again["count"], 0)
        self.assertEqual(len(again["skipped"]), 3)

    def test_body_citations_shape(self):
        items = bridge.body_citations(TEXT, model=False)
        keys = {"text", "author_hint", "year_hint", "start", "end", "kind"}
        self.assertTrue(items and all(keys <= set(i) for i in items))
        self.assertIn(("Smith & Doe", "2020"), {(i["author_hint"], i["year_hint"]) for i in items})

    def test_handle_post_routes(self):
        db = FakeDb()
        self.assertIsNone(bridge.handle_post("/api/refs", {}, db))
        out = bridge.handle_post("/api/citelink/analyze", {"text": TEXT}, db)
        self.assertTrue(out["ok"])
        self.assertEqual(out["citation_count"], 2)
        imp = bridge.handle_post("api/citelink/import", {"result": out["citelink"], "library": "Paper1"}, db)
        self.assertEqual(imp["count"], 3)
        self.assertFalse(bridge.handle_post("/api/citelink/analyze", {}, db)["ok"])

    def test_docx_content_controls(self):
        mendeley = {"citationItems": [{"id": "m1", "itemData": {"id": "m1", "type": "article-journal", "title": "Cell biology of fish",
                    "author": [{"family": "Smith", "given": "J."}], "issued": {"date-parts": [[2020]]}, "DOI": "10.1000/fish.1"}}]}
        tag = "MENDELEY_CITATION_v3_" + base64.b64encode(json.dumps(mendeley).encode()).decode()
        W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

        def sdt(tag, alias, text):
            return (f'<w:sdt><w:sdtPr><w:alias w:val="{alias}"/><w:tag w:val="{tag}"/></w:sdtPr>'
                    f'<w:sdtContent><w:r><w:t>{text}</w:t></w:r></w:sdtContent></w:sdt>')

        body = (f'<w:document {W}><w:body><w:p><w:r><w:t xml:space="preserve">Fish grow </w:t></w:r>'
                + sdt(tag, "", "(Smith, 2020)") + '<w:r><w:t xml:space="preserve"> and swim </w:t></w:r>'
                + sdt("RefMateX_Cite", "12,15", "(Lee, 2019)") + '<w:r><w:t>.</w:t></w:r></w:p></w:body></w:document>')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cc.docx"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
                z.writestr("word/document.xml", body)
            out = link_document(path, model=False, include_text=True)
        controls = out["document"]["content_controls"]
        self.assertEqual([c["tag"][:17] for c in controls], ["MENDELEY_CITATION", "RefMateX_Cite"])
        self.assertEqual(controls[1]["title"], "12,15")
        self.assertEqual(out["document"]["text"][controls[1]["start"]:controls[1]["end"]], "(Lee, 2019)")
        mend = [c for c in out["citations"] if c["text"] == "(Smith, 2020)"]
        self.assertTrue(mend and mend[0]["reference_ids"])
        ref = next(r for r in out["references"] if r["id"] == mend[0]["reference_ids"][0])
        self.assertEqual(ref["csl"]["DOI"], "10.1000/fish.1")

    def test_pyinstaller_hints(self):
        self.assertIn("onnxruntime", bridge.HIDDENIMPORTS)
        self.assertNotIn("torch", " ".join(bridge.HIDDENIMPORTS))
        self.assertIn("pypdfium2", bridge.HIDDENIMPORTS)
        self.assertNotIn("fitz", bridge.HIDDENIMPORTS)
        self.assertNotIn("pymupdf", bridge.HIDDENIMPORTS)


if __name__ == "__main__":
    unittest.main()
