# CiteLink

CiteLink finds the reference list and the in-text citations in a scholarly
document and links each citation to the entries it cites.

It is a **specialist** pipeline, not a general-purpose LLM: a rule-based
parser and linker plus a 4-layer BERT tagger exported to int8 ONNX
(11.1 million parameters, 11.3 MB). Inference does not download weights,
does not import PyTorch, and does not call the network. It runs fully
offline on a CPU.

Supported inputs: PDF, Word (`.docx` `.docm` `.dotx` `.dotm` `.doc`),
`.odt`, `.rtf`, HTML, Markdown, plain text and JSON. For Google Docs,
download as Microsoft Word (`.docx`) first.

**Licence.** CiteLink is dual-licensed under the [GNU Affero General
Public License v3.0 or later](LICENSE) and a
[commercial licence](COMMERCIAL-LICENSE.md) from Phase Innovation
Tecnologies Pvt Ltd. Runtime *dependencies* are permissively licensed
(MIT, BSD, Apache-2.0); there is no AGPL third-party code. See
[LICENSES.md](LICENSES.md) and [NOTICE](NOTICE).

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m citelink paper.pdf -o cites.json --html cites.html
python -m citelink manuscript.docx -o cites.json --threads 1
python -m citelink serve --port 8766
```

```python
from citelink import link_document
result = link_document("manuscript.docx")  # path, text, JSON, or bytes
# result follows schema citelink.result v1
```

The output lists references (with CSL-JSON fields), citations (spans,
style, linked reference ids, confidence) and document metadata.
[INTEGRATION.md](INTEGRATION.md) documents the schema, JSON input
(including your own reference list), the HTTP API and the RefMateX
bridge. Try the bundled synthetic sample: [samples/demo.pdf](samples/demo.pdf).

This project is not affiliated with the similarly named PDF-link tool at
[michael-psenka/citelink](https://github.com/michael-psenka/citelink).

## Install

Python 3.10 or later is recommended.

```bash
git clone https://github.com/SRREDDYMME/citelink.git
cd citelink
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

Dependencies: `onnxruntime`, `numpy`, `pypdfium2` (default PDF engine)
and `pypdf` (pure-Python fallback). For tests:

```bash
pip install -r requirements-test.txt
python -m pytest -q tests
```

Legacy `.doc` conversion, if you need it, uses LibreOffice (`soffice`)
when it is installed; it is not bundled.

## Command-line interface

```bash
python -m citelink input -o out.json --html out.html
# also: python link_citations.py input -o out.json
```

Useful flags:

| Flag | Meaning |
| --- | --- |
| `-o` / `--output` | Write `citelink.result` JSON |
| `--html` | Write a simple HTML preview of the links |
| `--engine {auto,pdfium,pypdf,pdftotext}` | PDF engine (`auto` tries PDFium, then pypdf; `pdftotext` is only used when named) |
| `--model` | Model directory, or disable the tagger |
| `--threads` | ONNX intra-op threads (`1` keeps a background job light) |
| `--include-text` | Put the extracted text in `document.text` |

## Python API

```python
from citelink import link_document

result = link_document("paper.docx")
result = link_document("Smith (2020) showed ...\n\nReferences\n...")
result = link_document({"text": "Bees [1].", "references": ["Lee K. Bees. 2019."]})
result = link_document(open("paper.pdf", "rb").read(), format="pdf")
result = link_document(path, references=["Lee K. Bees. 2019.", {...csl...}])
```

`link_document` accepts a path, raw text, a JSON-like dict, or bytes.
Pass `model=False` for rules only, `include_text=True` to keep the
extracted text, and `engine="pypdf"` to force the fallback PDF engine.
See [INTEGRATION.md](INTEGRATION.md) for the full option list and schema.

## Local server

```bash
python -m citelink serve --port 8766
```

- `GET /v1/health`
- `GET /v1/schema`
- `POST /v1/link` with a JSON body (`text` or `sections`, optional `references`)
- `POST /v1/link-file?filename=paper.docx` with the raw file bytes

The server binds to localhost by default and does not call the network
for model weights.

## Model

The shipped tagger is in `models/citelink-int8/`. Details, training-data
provenance, intended use and limits are in [MODEL_CARD.md](MODEL_CARD.md).

| File | Bytes |
| --- | ---: |
| `model.onnx` (dynamic int8) | 11,308,858 |
| `vocab.txt` | 231,508 |
| `tokenizer.json` + `tokenizer_config.json` (reference copies; not read at runtime) | 711,774 |
| `config.json` | 298 |
| **Runtime total** (`model.onnx` + `vocab.txt` + `config.json`) | **11,540,664 (11.0 MB)** |

The base checkpoint is `google/bert_uncased_L-4_H-256_A-4` (Apache-2.0,
Copyright 2018 The Google AI Language Team Authors). The fine-tune used
PubMed Central Open Access JATS labels. **Only the weights and tokenizer
vocabulary are distributed; article text is not.** See [NOTICE](NOTICE).

## How the linker works

1. PDFs are read in reading order (one- and two-column layout, glyph-level
   superscripts, footnote blocks, running headers removed). The default
   engine is PDFium through pypdfium2. `--engine pypdf` is the
   pure-Python fallback. Word, ODT and RTF keep real superscript runs,
   footnotes and reference-manager field codes (Zotero, Mendeley, EndNote,
   Word `CITATION`, Mendeley Cite content controls).
2. A section parser splits the bibliography and, when the paper uses
   notes, the footnote or endnote block. Wrapped lines, soft hyphens and
   DOIs broken across lines are rejoined.
3. High-precision patterns mark bracket numbers, parenthetical numbers,
   author-date groups, narrative citations, MLA author-page, superscripts,
   footnote calls, `ibid.` / `op. cit.`, and alphabetic labels.
4. The int8 tagger may add spans (confidence ≥ 0.8, no overlap with a
   rule span, must link to a parsed reference).
5. Numeric and footnote calls resolve to labels; author-date calls resolve
   to surname plus year. Each link carries a confidence.

## Held-out benchmark

Training and evaluation used 706 PMC Open Access JATS articles. Journals
were held out whole. Spans are scored on the JATS plain text with
intersection-over-union of at least 0.5. A link is correct when the set of
gold reference ids equals the predicted set.

- **Test:** Nature Communications, eLife, Ecology and Evolution, Science
  Advances, Medical History, PhytoKeys, European Journal for Philosophy
  of Science (234 articles). Never used for tuning.
- **Validation:** Scientific Reports, Frontiers in Psychology, Frontiers
  in Neuroscience, Journal of Advanced Nursing, BMC Biology, PeerJ.
- **Train:** the other journals, plus synthetic documents for rare styles.

Test split, 234 articles:

| System | Gold | Citation P / R / F1 | Reference F1 | Linking P / R / F1 | Link accuracy on matched span |
| --- | --- | --- | ---: | --- | ---: |
| Rules, earlier snapshot | v0 | 0.724 / 0.568 / 0.637 | 0.837 | 0.601 / 0.472 / 0.529 | 0.831 |
| Hybrid, earlier snapshot | v0 | 0.718 / 0.631 / 0.672 | 0.829 | 0.574 / 0.505 / 0.537 | 0.800 |
| Rules, earlier snapshot | v1 | 0.731 / 0.579 / 0.646 | 0.837 | 0.603 / 0.478 / 0.534 | 0.826 |
| **Rules, this release** | v0 | 0.765 / 0.871 / **0.814** | 0.991 | 0.693 / 0.789 / **0.738** | 0.907 |
| **Hybrid, this release** | v0 | 0.747 / 0.890 / 0.812 | 0.991 | 0.673 / 0.802 / 0.732 | 0.901 |
| **Rules, this release** | v1 | 0.775 / 0.891 / **0.829** | 0.991 | 0.703 / 0.809 / **0.752** | 0.908 |
| **Hybrid, this release** | v1 | 0.757 / 0.911 / 0.827 | 0.991 | 0.683 / 0.822 / 0.746 | 0.903 |

On clean text the rules alone are slightly more precise; the tagger adds
recall and helps on PDFs. Aggregate JSON: `eval/final/test_{rules,hybrid}_{v0,v1}.json`.

Recall by gold style on the test split (gold v0; earlier hybrid → this hybrid):

| Style | Gold citations | Detection recall | Link recall |
| --- | ---: | --- | --- |
| Author-year | 6,326 | 0.442 → 0.936 | 0.290 → 0.895 |
| Narrative | 1,235 | 0.515 → 0.711 | 0.381 → 0.629 |
| Superscript | 4,226 | 0.773 → 0.793 | 0.669 → 0.695 |
| Numeric parenthetical `(1)` | 1,872 | 0.886 → 0.972 | 0.778 → 0.849 |
| Footnote calls | 3,423 | 0.661 → 0.934 | 0.612 → 0.846 |
| `ibid.` / `op. cit.` | 476 | 0.985 → 0.981 | 0.376 → 0.477 |
| Numeric brackets | 3 | 0.333 → 1.000 | 0.000 → 1.000 |

Numeric brackets are rare in the held-out journals; bracket linking is
also measured on validation journals (link recall 0.847) and on the PLOS
One and BMC Biology PDFs below.

## Benchmarks versus GROBID (14 PDFs)

Fourteen open-access PDFs were scored against each article's JATS links.
Link F1 scores each work mention separately; group F1 requires the whole
citation group to match. Cells are group F1 / link F1. The article files
themselves are not in this repository; IDs are listed so you can fetch
them from PMC OA and reproduce the numbers.

| PDF | Journal | Style | GROBID 0.8.2 | **CiteLink PDFium hybrid** | CiteLink pypdf hybrid |
|---|---|---|---|---|---|
| PMC13805912 | PLOS One | numeric brackets | 0.842 / 0.932 | 0.890 / 0.947 | 0.890 / 0.947 |
| PMC11167005 | Scientific Reports | superscript | 0.876 / 0.913 | 0.878 / 0.913 | 0.783 / 0.879 |
| PMC13814907 | Nature Communications | superscript | 0.898 / 0.904 | 0.882 / 0.908 | 0.596 / 0.669 |
| PMC13815798 | Cell Reports | superscript | 0.758 / 0.866 | 0.726 / 0.828 | 0.580 / 0.731 |
| PMC13813403 | BMC Biology | numeric brackets | 0.971 / 0.989 | 0.971 / 0.989 | 0.971 / 0.989 |
| PMC13814126 | Science Advances | parenthetical numeric | 0.819 / 0.811 | 0.783 / 0.791 | 0.726 / 0.757 |
| PMC13813048 | Frontiers in Psychology | author-year | 0.830 / 0.926 | 0.861 / 0.926 | 0.858 / 0.925 |
| PMC13814386 | eLife | author-year | 0.792 / 0.925 | 0.972 / 0.981 | 0.972 / 0.981 |
| PMC13815915 | Ecology and Evolution | narrative | 0.961 / 1.000 | 0.849 / 0.935 | 0.861 / 0.935 |
| PMC13752613 | Journal of Advanced Nursing | APA narrative | 0.842 / 0.920 | 0.970 / 1.000 | 0.918 / 0.966 |
| PMC13816097 | PeerJ | author-year | 0.902 / 0.865 | 0.854 / 0.969 | 0.864 / 0.969 |
| PMC13809971 | PhytoKeys | author-year | 0.453 / 0.677 | 0.824 / 0.907 | 0.832 / 0.915 |
| PMC13815058 | European Journal for Philosophy of Science | narrative / ibid | 0.533 / 0.718 | 0.745 / 0.861 | 0.755 / 0.853 |
| PMC13735515 | Medical History | Chicago notes | 0.166 / 0.276 | 0.920 / 0.927 | 0.876 / 0.876 |
| **Mean** | | | 0.760 / 0.837 | **0.866 / 0.920** | 0.820 / 0.885 |
| Seconds per PDF | | | 2.5 | 0.98 | 1.38 |

- CiteLink (PDFium hybrid) is ahead overall: link F1 0.920 vs 0.837, group
  F1 0.866 vs 0.760. CiteLink is better on 7 PDFs and GROBID on 3; the
  other 4 are within 0.005.
- On the six numeric and superscript PDFs the two are close (0.896 vs
  0.903). GROBID is still better on Cell Reports (0.866 vs 0.828).
- On the eight author-year, narrative and note PDFs CiteLink is ahead
  (0.938 vs 0.788). GROBID does not link footnote-style notes well
  (Medical History 0.276).
- Cost: GROBID ran at about 2.5 s per PDF after warm-up, with a JVM
  resident size of about 4 GB. CiteLink hybrid takes about 1 s per PDF,
  with a peak RSS of about 130 MB.

Per-PDF history, including an earlier PyMuPDF engine that was removed
for licence reasons, is in `eval/r3/pdf14_table.md` and
`eval/grobid/table.md`. GROBID 0.8.2 was run offline, from a separate
checkout, with default CRF models; it is not a dependency.

## Word and other formats

Office formats were measured on synthetic rebuilds of test articles
(real superscript runs and footnotes in `.docx`, then LibreOffice
conversions). Those fixtures are not shipped. Rules-only link F1 was
0.898 on `.docx` / `.doc` / `.odt` / `.rtf` / `.html`, and 0.990–0.998
when Zotero field codes were present. LibreOffice drops Zotero field
codes when it saves `.doc`, and link F1 on those two files fell to 0.63.

## Runtime

Measured on an 8-vCPU Linux host with the shipped model and PDFium.
Each figure is a fresh process (PDF parse, model load about 0.15 s,
linking):

| Kind of document | 1 thread | Default threads | Rules only | Peak RSS (model / rules) |
| --- | ---: | ---: | ---: | ---: |
| 23-page two-column PDF | 2.80 s | 1.76 s | 0.63 s | 129 MB / 40 MB |
| 22-page PDF | 2.15 s | 1.53 s | 0.48 s | 127 MB / 31 MB |
| 20-page notes-style PDF | 1.95 s | 1.33 s | 0.41 s | 126 MB / 30 MB |

A `.docx` takes 0.05–0.1 s with rules. A PyInstaller one-folder build
on Linux adds about 13 MB for CiteLink and the model, 8 MB for
pypdfium2, 35 MB for onnxruntime and 40 MB for numpy.

## Train and evaluate again

```bash
pip install -r requirements-train.txt
python scripts/download_pmc.py          # PMC OA JATS via NCBI E-utilities
python scripts/build_gold.py            # writes data/gold.jsonl (not shipped)
python train.py
python evaluate.py --split test --system hybrid --output eval/test_hybrid.json
```

`download_pmc.py` respects the NCBI guideline of about three requests
per second and saves raw XML under `data/raw/`. If you redistribute that
text, cite NIH NLM NCBI PMC Article Datasets and respect each article's
licence. Do not commit it here.

## Limitations

- PDF accuracy depends on the engine. PDFium reads glyph sizes, so
  superscripts are exact. pypdf merges superscript runs, so CiteLink
  guesses them from the text. The pypdf fallback averages 0.885 link F1
  on the 14 PDFs, against 0.920 for PDFium.
- GROBID is still better on some numeric and superscript PDFs (Cell
  Reports 0.866 vs 0.828).
- Narrative citations remain the weakest author-year form (link recall
  0.63). `ibid.` / `op. cit.` link recall is 0.48.
- Pages with equations or figures spanning the gutter can still
  interleave a few lines. Mixed or three-column pages fall back to a
  simpler order.
- Reference parsing to CSL fields is heuristic (`parse_confidence`
  tells how many of author/year/title/container were found).
- The token-span F1 used to pick the backbone (0.43) is an exact
  token-boundary score, much harsher than the character-span metrics
  above. The tagger is a recall aid; linking is rule-based.

## Licensing

CiteLink (source, documentation and the fine-tuned weights) is copyright
(C) 2026 Phase Innovation Tecnologies Pvt Ltd.

- **Open source:** [AGPL-3.0-or-later](LICENSE). If you distribute a
  modified version, or run a modified version as a network service, you
  must offer the complete corresponding source under the AGPL.
- **Commercial:** if you cannot comply with the AGPL (for example you
  want to ship CiteLink inside a closed-source product), you need a
  [commercial licence](COMMERCIAL-LICENSE.md).

Enquire at `licensing@<your-domain>`. **TODO:** replace that placeholder
with a real contact address before announcing the repository.

The BERT base checkpoint remains Apache-2.0; attribution is in
[NOTICE](NOTICE). Contributions require the [CLA](CLA.md). See
[CONTRIBUTING.md](CONTRIBUTING.md).

SPDX licence identifier on source files:

`AGPL-3.0-or-later OR LicenseRef-Commercial`
