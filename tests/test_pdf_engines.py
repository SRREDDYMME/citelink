# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""PDF engines: PDFium by default, pypdf as fallback, no AGPL code anywhere."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "samples" / "demo.pdf"
EXPECTED = {
    "1,2": ["ref-1", "ref-2"],
    "3-5": ["ref-3", "ref-4", "ref-5"],
    "[6, 8]": ["ref-6", "ref-8"],
    "Ng et al. (2019)": ["ref-10"],
    "[Ada99]": ["ref-11"],
}


def _links(result):
    return {" ".join(c["text"].split()): [l["reference_id"] for l in c["links"]] for c in result["citations"]}


class PdfEngineTests(unittest.TestCase):
    def test_default_engine_is_pdfium(self):
        from citelink import link_document

        result = link_document(str(DEMO), model=False)
        self.assertEqual(result["document"]["engine"], "pdfium")
        links = _links(result)
        for text, ids in EXPECTED.items():
            self.assertEqual(links.get(text), ids, text)
        # "1,2" and "3-5" only link when PDFium's glyph sizes mark them raised.
        self.assertEqual(sum(c["style"] == "superscript" for c in result["citations"]), 2)

    def test_pypdf_fallback(self):
        from citelink import link_document

        result = link_document(str(DEMO), engine="pypdf", model=False)
        self.assertEqual(result["document"]["engine"], "pypdf")
        links = _links(result)
        self.assertEqual(links.get("[6, 8]"), ["ref-6", "ref-8"])
        self.assertEqual(links.get("[Ada99]"), ["ref-11"])

    def test_rotated_and_hanging_label_helpers(self):
        from citelink.ingest import _segments_to_blocks

        # "1." set apart from its entry by a tab stays on the entry's line.
        segs = [(50.0, 100.0, 9.0, "1.", 58.0), (75.0, 100.0, 9.0, "Biswas, A. Title. J. 1, 2 (2020).", 260.0)]
        blocks = _segments_to_blocks(segs, 600.0)
        self.assertEqual(len(blocks), 1)
        text = "".join(s["text"] for s in blocks[0]["lines"][0]["spans"])
        self.assertTrue(text.startswith("1.") and "Biswas" in text)

    def test_no_agpl_pdf_library(self):
        offenders = []
        for path in list((ROOT / "citelink").rglob("*.py")) + list((ROOT / "integrations").rglob("*.py")) + list((ROOT / "scripts").rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if re.search(r"^\s*(import|from)\s+(fitz|pymupdf)\b", source, re.M):
                offenders.append(str(path))
        for req in ROOT.glob("requirements*.txt"):
            if re.search(r"(?im)^\s*#?\s*(pymupdf|fitz)\b", req.read_text()):
                offenders.append(str(req))
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
