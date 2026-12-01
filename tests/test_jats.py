# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

import unittest

from citelink.jats import parse_article

SAMPLE = """<?xml version="1.0"?>
<article>
  <front>
    <journal-meta><journal-title>Nature Communications</journal-title></journal-meta>
    <article-meta>
      <article-id pub-id-type="pmc">PMC999001</article-id>
      <title-group><article-title>A test paper</article-title></title-group>
    </article-meta>
  </front>
  <body>
    <p>Cells talk<sup><xref ref-type="bibr" rid="CR1">1</xref>,<xref ref-type="bibr" rid="CR2">2</xref></sup> often.</p>
    <p>See also [<xref ref-type="bibr" rid="CR3">3</xref>–<xref ref-type="bibr" rid="CR4">4</xref>] in the supplement.</p>
    <p>As noted (Kutzer and Armitage <xref ref-type="bibr" rid="CR5">2016</xref>).</p>
  </body>
  <back>
    <ref-list>
      <ref id="CR1"><label>1.</label><mixed-citation><string-name><surname>Ada</surname></string-name> <year>1999</year></mixed-citation></ref>
      <ref id="CR2"><label>2.</label><mixed-citation><string-name><surname>Bea</surname></string-name> <year>2000</year></mixed-citation></ref>
      <ref id="CR3"><label>3.</label><mixed-citation><string-name><surname>Cio</surname></string-name> <year>2001</year></mixed-citation></ref>
      <ref id="CR4"><label>4.</label><mixed-citation><string-name><surname>Doe</surname></string-name> <year>2002</year></mixed-citation></ref>
      <ref id="CR5"><label>5.</label><mixed-citation><string-name><surname>Kutzer</surname></string-name> <year>2016</year></mixed-citation></ref>
    </ref-list>
  </back>
</article>
"""


class JatsTests(unittest.TestCase):
    def test_spans_and_styles(self):
        doc = parse_article(SAMPLE)
        self.assertIsNotNone(doc)
        styles = {c["text"]: c["style"] for c in doc["citations"]}
        self.assertIn("1,2", styles)
        self.assertEqual(styles["1,2"], "superscript")
        bracket = next(c for c in doc["citations"] if "3" in c["text"] and c["style"] == "numeric_bracket")
        self.assertEqual(bracket["rids"], ["CR3", "CR4"])
        self.assertTrue(bracket["text"].startswith("["))
        narrative = next(c for c in doc["citations"] if "Kutzer" in c["text"])
        self.assertIn("2016", narrative["text"])
        self.assertEqual(narrative["rids"], ["CR5"])
        self.assertEqual(len(doc["references"]), 5)
        self.assertEqual(doc["split"], "test")  # Nature Communications is held out


if __name__ == "__main__":
    unittest.main()
