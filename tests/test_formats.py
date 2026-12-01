# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Word / ODT / RTF / HTML / Markdown / JSON inputs, schema v1 output, HTTP server."""

import json
import threading
import unittest
import urllib.request
import zipfile
from pathlib import Path
import tempfile

from citelink import link_document
from citelink.ingest import load_path
from citelink.office import parse_html, parse_rtf, parse_field_instruction

ROOT = Path(__file__).resolve().parents[1]
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
REFS = ("<w:p><w:r><w:t>References</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>1. Smith J, Doe A. Cell biology of fish. Nature. 2020;1:2-3.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>2. Lee K. Bees and flowers. Science. 2019;5:10-20.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>3. Wu X. Fish and bees together. Cell. 2018;7:1-9.</w:t></w:r></w:p>")


def make_docx(path: Path, body: str, footnotes: str = "") -> None:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {W}><w:body>{body}</w:body></w:document>')
        if footnotes:
            z.writestr("word/footnotes.xml", f'<?xml version="1.0"?><w:footnotes {W}>'
                       '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
                       f'{footnotes}</w:footnotes>')


def sup(text: str) -> str:
    return f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>{text}</w:t></w:r>'


class FormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_docx_superscripts_link(self):
        body = ("<w:p><w:r><w:t>Fish grow fast</w:t></w:r>" + sup("1,2") +
                "<w:r><w:t xml:space=\"preserve\"> and bees too</w:t></w:r>" + sup("3") + "<w:r><w:t>.</w:t></w:r></w:p>" + REFS)
        path = self.tmp / "a.docx"
        make_docx(path, body)
        result = link_document(path, model=False)
        self.assertEqual(result["document"]["format"], "docx")
        cites = [c for c in result["citations"] if c["style"] == "superscript"]
        self.assertEqual([c["text"] for c in cites], ["1,2", "3"])
        self.assertEqual(cites[0]["reference_ids"], ["ref-1", "ref-2"])
        self.assertEqual(result["references"][0]["csl"]["container-title"], "Nature")

    def test_docx_real_footnotes(self):
        body = ('<w:p><w:r><w:t>A claim.</w:t></w:r><w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="1"/></w:r>'
                '<w:r><w:t xml:space="preserve"> Another one here.</w:t></w:r><w:r><w:footnoteReference w:id="2"/></w:r>'
                '<w:r><w:t xml:space="preserve"> And a third claim follows.</w:t></w:r><w:r><w:footnoteReference w:id="3"/></w:r></w:p>')
        notes = ('<w:footnote w:id="1"><w:p><w:r><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve"> John Smith, Fish (London: Penguin, 2001), 12.</w:t></w:r></w:p></w:footnote>'
                 '<w:footnote w:id="2"><w:p><w:r><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve"> Ibid., 14.</w:t></w:r></w:p></w:footnote>'
                 '<w:footnote w:id="3"><w:p><w:r><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve"> Mary Jones, Bees (Oxford: OUP, 1999), 3.</w:t></w:r></w:p></w:footnote>')
        path = self.tmp / "notes.docx"
        make_docx(path, body, notes)
        doc = load_path(path)
        self.assertEqual(len(doc.footnotes), 3)
        self.assertEqual([doc.text[a:b] for a, b in doc.superscript], ["1", "2", "3"])
        result = link_document(path, model=False)
        kinds = {r["kind"] for r in result["references"]}
        self.assertEqual(kinds, {"note"})
        foot = [c for c in result["citations"] if c["style"] == "footnote"]
        self.assertEqual(len(foot), 3)

    def test_docx_zotero_field(self):
        item = {"id": "z1", "type": "article-journal", "author": [{"family": "Lee", "given": "K."}],
                "issued": {"date-parts": [[2019]]}, "title": "Bees and flowers", "container-title": "Science"}
        instr = "ADDIN ZOTERO_ITEM CSL_CITATION " + json.dumps({"citationItems": [{"id": 1, "itemData": item}]})
        body = ('<w:p><w:r><w:t xml:space="preserve">Bees matter </w:t></w:r><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                f'<w:r><w:instrText xml:space="preserve">{instr[:40]}</w:instrText></w:r><w:r><w:instrText xml:space="preserve">{instr[40:]}</w:instrText></w:r>'
                '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>(Lee 2019)</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'
                '<w:r><w:t>.</w:t></w:r></w:p>')
        path = self.tmp / "z.docx"
        make_docx(path.with_suffix(".docx"), body)
        result = link_document(path, model=False)
        cite = result["citations"][0]
        self.assertEqual(cite["text"], "(Lee 2019)")
        self.assertEqual(cite["detector"], "field:zotero")
        ref = next(r for r in result["references"] if r["id"] == cite["reference_ids"][0])
        self.assertEqual(ref["source"], "field_code")
        self.assertEqual(ref["csl"]["title"], "Bees and flowers")

    def test_field_parsers(self):
        endnote = ('ADDIN EN.CITE <EndNote><Cite><Author>Smith</Author><Year>2020</Year><RecNum>7</RecNum>'
                   '<record><titles><title>Fish</title><secondary-title>Nature</secondary-title></titles></record></Cite></EndNote>')
        parsed = parse_field_instruction(endnote)
        self.assertEqual(parsed["manager"], "endnote")
        self.assertEqual(parsed["items"][0]["title"], "Fish")
        mendeley = 'ADDIN CSL_CITATION {"citationItems":[{"id":"m","itemData":{"title":"X","author":[{"family":"Roe"}]}}],"properties":{"noteIndex":0},"schema":"x","mendeley":{"formattedCitation":"(Roe)"}}'
        self.assertEqual(parse_field_instruction(mendeley)["manager"], "mendeley")
        self.assertIsNone(parse_field_instruction("PAGE \\* MERGEFORMAT"))

    def test_rtf_superscript_and_footnote(self):
        rtf = (r"{\rtf1\ansi{\fonttbl{\f0 Times;}}\f0 Fish grow fast{\super 1}.\par "
               r"A note here{\super\chftn}{\*\footnote\pard\plain{\super\chftn} Smith, Fish, 2001, 12.}.\par "
               r"References\par 1. Smith J. Cell biology of fish. Nature. 2020;1:2-3.\par}")
        doc = parse_rtf(rtf)
        self.assertIn("Fish grow fast1.", doc.text)
        self.assertEqual(doc.text[doc.superscript[0][0]:doc.superscript[0][1]], "1")
        self.assertEqual(len(doc.footnotes), 1)
        self.assertIn("Smith, Fish, 2001", doc.text[doc.footnotes[0][0]:doc.footnotes[0][1]])

    def test_html_sup_and_notes(self):
        html = ('<html><head><style>.s1{vertical-align:super}</style></head><body><p>Fish<sup>1</sup> and bees<span class="s1">2</span>.</p>'
                '<div id="sdfootnote1"><p><a class="sdfootnotesym" href="#x">1</a>Smith, Fish, 2001.</p></div></body></html>')
        doc = parse_html(html)
        self.assertEqual([doc.text[a:b] for a, b in doc.superscript], ["1", "2"])
        self.assertEqual(doc.text[doc.footnotes[0][0]:doc.footnotes[0][1]].split("\t")[0], "1")

    def test_markdown_pandoc_notes(self):
        path = self.tmp / "a.md"
        path.write_text("Fish grow fast.[^a] Bees^2^ too.\n\n[^a]: Smith, Fish, 2001, 12.\n")
        doc = load_path(path)
        self.assertEqual(len(doc.footnotes), 1)
        self.assertEqual([doc.text[a:b] for a, b in doc.superscript], ["1", "2"])

    def test_json_input_with_supplied_references(self):
        payload = {
            "sections": [{"title": "Intro", "text": "Bees [2] and fish [1, 3] and Lee (2019) agree."}],
            "references": [
                "Smith J, Doe A. Cell biology of fish. Nature. 2020;1:2-3.",
                {"id": "lee2019", "type": "article-journal", "author": [{"family": "Lee", "given": "K."}],
                 "issued": {"date-parts": [[2019]]}, "title": "Bees and flowers", "container-title": "Science"},
                {"id": "wu", "text": "Wu X. Fish and bees together. Cell. 2018;7:1-9."},
            ],
        }
        result = link_document(payload, model=False)
        self.assertTrue(result["document"]["references_supplied"])
        by_text = {c["text"]: c for c in result["citations"]}
        self.assertEqual(by_text["[2]"]["reference_ids"], ["lee2019"])
        self.assertEqual(by_text["[1, 3]"]["reference_ids"], ["ref-1", "wu"])
        self.assertEqual(by_text["Lee (2019)"]["reference_ids"], ["lee2019"])
        self.assertEqual(by_text["[2]"]["span"]["section"], 0)
        self.assertEqual(result["references"][1]["csl"]["title"], "Bees and flowers")

    def test_plain_text_and_schema(self):
        import jsonschema

        text = ("Fish grow fast (Smith and Doe, 2020).\n\nReferences\nSmith, J., & Doe, A. (2020). Cell biology of fish. Nature, 1, 2-3.\n"
                "Wu, X. (2018). Fish and bees together. Cell, 7, 1-9.\n")
        result = link_document(text, model=False, include_text=True)
        schema = json.loads((ROOT / "citelink" / "schemas" / "citelink-result-v1.schema.json").read_text())
        jsonschema.validate(result, schema)
        self.assertEqual(result["schema"], "citelink.result")
        self.assertEqual(result["citations"][0]["reference_ids"], ["ref-1"])
        start, end = result["citations"][0]["span"]["start"], result["citations"][0]["span"]["end"]
        self.assertEqual(result["document"]["text"][start:end], "(Smith and Doe, 2020)")

    def test_http_server(self):
        from citelink.server import make_server

        server = make_server("127.0.0.1", 0, model=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            health = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/health").read())
            self.assertEqual(health["status"], "ok")
            body = json.dumps({"text": "Bees [1].", "references": ["Lee K. Bees. Science. 2019;5:1-2.", "Wu X. Fish. Cell. 2018;7:1-9."]}).encode()
            req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/link", data=body, headers={"Content-Type": "application/json"})
            out = json.loads(urllib.request.urlopen(req).read())
            self.assertEqual(out["citations"][0]["reference_ids"], ["ref-1"])
            path = self.tmp / "s.docx"
            make_docx(path, "<w:p><w:r><w:t>Fish grow</w:t></w:r>" + sup("1") + "<w:r><w:t xml:space=\"preserve\"> and bees fly</w:t></w:r>" + sup("2,3") + "<w:r><w:t>.</w:t></w:r></w:p>" + REFS)
            req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/link-file?filename=s.docx", data=path.read_bytes())
            out = json.loads(urllib.request.urlopen(req).read())
            self.assertEqual(out["document"]["format"], "docx")
            self.assertEqual(out["citations"][0]["reference_ids"], ["ref-1"])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
