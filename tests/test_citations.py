# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

import unittest

from citelink.citations import detect_citations
from citelink.linking import link_citations
from citelink.references import parse_bibliography
from citelink.schema import Reference


def _refs(n=20):
    refs = []
    for i in range(1, n + 1):
        refs.append(Reference(start=0, end=0, text=f"{i}. Smith J. Title. Journal. 2020.", label=str(i), year="2020", authors=["Smith"], index=i - 1))
    return refs


class CitationTests(unittest.TestCase):
    def test_numeric_brackets_and_ranges(self):
        text = "Work [1] and more [1-3] plus [1, 4, 7] and [see 1–3, 5]."
        cites = detect_citations(text, _refs())
        got = [(c.text, c.keys[0].numbers) for c in cites]
        self.assertIn(("[1]", [1]), got)
        self.assertIn(("[1-3]", [1, 2, 3]), got)
        self.assertIn(("[1, 4, 7]", [1, 4, 7]), got)
        self.assertIn(("[see 1–3, 5]", [1, 2, 3, 5]), got)

    def test_figure_callout_is_not_a_citation(self):
        text = "Shown in [Figure 1] and [Table 2] and [Eq. 3] but see [4]."
        cites = detect_citations(text, _refs())
        texts = [c.text for c in cites]
        self.assertEqual(texts, ["[4]"])

    def test_enumeration_is_not_a_citation(self):
        text = (
            "for the following reasons: [1] in our sample, the distributions were different "
            "for males and females, as shown in Table 2, and [2] healthy ranges differed. "
            "Later work [46] agrees."
        )
        cites = detect_citations(text, _refs(60))
        texts = [c.text for c in cites]
        self.assertIn("[46]", texts)
        self.assertNotIn("[1]", texts)
        self.assertNotIn("[2]", texts)

    def test_author_year_group(self):
        refs = [
            Reference(start=0, end=0, text="Allen, C. (2024). Title.", label=None, year="2024", authors=["Allen"], index=0),
            Reference(start=0, end=0, text="Braga, T. (2023). Title.", label=None, year="2023", authors=["Braga"], index=1),
        ]
        text = "Violence is common (Allen et al., 2024; Braga et al., 2023) in this cohort."
        cites = detect_citations(text, refs)
        self.assertEqual(len(cites), 1)
        self.assertEqual(cites[0].style, "author_year")
        self.assertEqual(len(cites[0].keys), 2)
        self.assertTrue(cites[0].keys[0].et_al)
        link_citations(cites, refs)
        self.assertEqual(sorted(link["reference_index"] for link in cites[0].links), [0, 1])

    def test_bare_author_year_without_parentheses(self):
        refs = [
            Reference(start=0, end=0, text="Merritt, E. (2015).", year="2015", authors=["Merritt"], index=0),
            Reference(start=0, end=0, text="Holmes, S. (2022a).", year="2022a", authors=["Holmes"], index=1),
            Reference(start=0, end=0, text="Holmes, S. (2022b).", year="2022b", authors=["Holmes"], index=2),
        ]
        text = "Merritt et al. 2015 showed it. Later Holmes et al. 2022a, 2022b agreed. S1 is not a cite, nor is HER2 or m/s2."
        cites = detect_citations(text, refs)
        texts = [c.text for c in cites]
        self.assertIn("Merritt et al. 2015", texts)
        self.assertTrue(any(c.text.startswith("Holmes et al. 2022") for c in cites))
        self.assertFalse(any(c.text in {"1", "2", "S1"} for c in cites))

    def test_narrative_and_suffix(self):
        refs = [
            Reference(start=0, end=0, text="Silver, E. (1999).", year="1999", authors=["Silver"], index=0),
            Reference(start=0, end=0, text="Benning, S. (2005a).", year="2005a", authors=["Benning"], index=1),
            Reference(start=0, end=0, text="Benning, S. (2005b).", year="2005b", authors=["Benning"], index=2),
        ]
        text = "As Silver et al. (1999, p. 244) noted. See also (Benning, 2005a, b)."
        cites = detect_citations(text, refs)
        styles = {c.text: c.style for c in cites}
        self.assertIn("Silver et al. (1999, p. 244)", styles)
        self.assertEqual(styles["Silver et al. (1999, p. 244)"], "narrative")
        link_citations(cites, refs)
        benning = next(c for c in cites if "2005" in c.text)
        self.assertEqual(sorted(link["reference_index"] for link in benning.links), [1, 2])

    def test_alphanumeric_and_ibid(self):
        refs = [
            Reference(start=0, end=0, text="[Ada99] K. Ada. A short alphabetic target. 1899.", label="Ada99", year="1899", authors=["Ada"], index=0),
            Reference(start=0, end=0, text="[BL04a] J. C. Blake and A. D. Lang. Higher model algebra. 2004.", label="BL04a", year="2004a", authors=["Blake", "Lang"], index=1),
        ]
        text = "Cited as [Ada99]. Next [BL04a]. Ibid. repeats the second."
        cites = detect_citations(text, refs)
        link_citations(cites, refs)
        by_text = {c.text: c for c in cites}
        self.assertEqual(by_text["[Ada99]"].links[0]["reference_index"], 0)
        self.assertEqual(by_text["[BL04a]"].links[0]["reference_index"], 1)
        self.assertEqual(by_text["Ibid."].links[0]["reference_index"], 1)

    def test_mla_and_status_years(self):
        refs = [
            Reference(start=0, end=0, text="Smith, John. Title. 2020.", year="2020", authors=["Smith"], index=0),
            Reference(start=0, end=0, text="Lee, C. Forthcoming.", year="forthcoming", authors=["Lee"], index=1),
        ]
        text = "Quoted (Smith 23) and (Lee, forthcoming) and (Smith, n.d.)."
        # n.d. has no ref; forthcoming should link. MLA Smith 23 should link to Smith.
        cites = detect_citations(text, refs)
        link_citations(cites, refs)
        linked = {c.text: [link["reference_index"] for link in c.links] for c in cites}
        self.assertIn("(Lee, forthcoming)", linked)
        self.assertEqual(linked["(Lee, forthcoming)"], [1])

    def test_superscript_flags_and_not_versions(self):
        text = "cumulus cells6,8,11 and version v2.1.2 stays put."
        # Flags say the citation digits are superscripts. Offsets: "cells" ends at ...
        start = text.index("6,8,11")
        cites = detect_citations(text, _refs(), superscript=[(start, start + len("6,8,11"))])
        self.assertTrue(any(c.text == "6,8,11" for c in cites))
        self.assertFalse(any("2.1.2" in c.text for c in cites))

    def test_equation_line_is_not_parenthetical_citation(self):
        text = "The model is\n(7)\nwhere H is free energy, unlike the real cite (1) in prose and (2) again and (3) here."
        cites = detect_citations(text, _refs())
        texts = [c.text for c in cites]
        self.assertNotIn("(7)", texts)
        self.assertIn("(1)", texts)


class ReferenceTests(unittest.TestCase):
    def test_nature_numbered_wraps(self):
        text = """
References
7.
Rowe, L. et al. Differential activity associated
with configuration in a fully grown model ves\u00ad
icle system. Synth. Biol. 60, 580–587 (1999).
8.
Patel, R. J. Control of a model chamber and
function in a test setting. https://doi.org/10.5555/syn.0.
1220829 (2001).
10. Ortega, J. M. & Kim, A. S. The overlooked unit of the
model system. https://doi.org/10.5555/SYN-10-0094 (2010).
Acknowledgements
We thank colleagues.
"""
        refs, _section = parse_bibliography(text)
        labels = [ref.label for ref in refs]
        self.assertEqual(labels, ["7", "8", "10"])
        self.assertEqual(refs[0].year, "1999")
        self.assertEqual(refs[0].authors[0], "Rowe")
        self.assertIn("vesicle", refs[0].text)
        self.assertIn("10.5555/syn.0.1220829", refs[1].text.replace(" ", ""))
        self.assertEqual(refs[1].year, "2001")
        self.assertEqual(refs[2].year, "2010")
        self.assertTrue(refs[2].doi.startswith("10.5555/SYN-10-0094") or "10.5555/SYN-10-0094" in (refs[2].doi or ""))

    def test_author_year_wraps(self):
        text = """
References
Rivera, C. H., Maurer, J. M., Gullapalli, A. R., Edwards, B. G., et al. (2024). The utility of expert-rated
and self-report assessments. Synth. Methods 22, 231–250. doi: 10.5555/15412040241256574
Okada, D., Johnson, A. K. (2025). Contextual motivators. J. Models. 34, 923–939.
"""
        refs, _section = parse_bibliography(text)
        self.assertEqual(len(refs), 2)
        self.assertEqual(refs[0].authors[0], "Rivera")
        self.assertEqual(refs[0].year, "2024")
        self.assertIn("10.5555/15412040241256574", refs[0].doi or "")
        self.assertEqual(refs[1].year, "2025")
        self.assertEqual(refs[1].authors[0], "Okada")

    def test_alphanumeric_entries(self):
        text = """
References
[Ada99] K. Ada. A short alphabetic target. 1899.
[BL04a] J. C. Blake and A. D. Lang. Higher model algebra. 2004.
"""
        refs, _ = parse_bibliography(text)
        self.assertEqual([r.label for r in refs], ["Ada99", "BL04a"])
        self.assertEqual(refs[0].authors[0], "Ada")
        self.assertIn("Blake", refs[1].authors)


if __name__ == "__main__":
    unittest.main()
