# Model card: CiteLink int8 tagger

| | |
| --- | --- |
| Model name | `citelink-int8` |
| Version | 1.1.0 |
| Architecture | 4-layer BERT token classifier (BIO tags for citations and references) |
| Backbone | `google/bert_uncased_L-4_H-256_A-4` |
| Parameters | 11,106,053 |
| Runtime artefact | `models/citelink-int8/model.onnx` (dynamic int8), 11,308,858 bytes |
| Tokenizer | bundled WordPiece `vocab.txt` (the ONNX graph plus vocab and `config.json` total 11.0 MB) |
| Licence of this fine-tune | AGPL-3.0-or-later OR a [commercial licence](COMMERCIAL-LICENSE.md) |
| Licence of the base weights | Apache-2.0 (Google BERT); see [NOTICE](NOTICE) |

This is a specialist tagger, not a general-purpose large language model. It
cannot chat, answer questions or generate prose. It only proposes citation
and reference spans, which a rule-based linker then resolves.

## Intended use

- Find the reference list and in-text citations in a scholarly document
  (PDF, Word, ODT, RTF, HTML, Markdown, plain text or JSON).
- Link each citation to the bibliography or note entries it cites.
- Run fully offline on a CPU, including inside a desktop reference manager.

Out of scope: general language understanding, summarisation, writing,
or any use that treats the tagger as a chatbot.

## Training data

The shipped weights are a fine-tune of the Apache-2.0 BERT Mini /
`bert_uncased_L-4_H-256_A-4` checkpoint. Fine-tuning used token-level BIO
labels built from PubMed Central Open Access JATS (`<xref ref-type="bibr">`
and footnote calls linked to `<ref>` or `<fn>` ids) plus synthetic
documents for styles that are rare in the held-out journals (alphabetic
labels, MLA, parenthetical numbers, notes).

**This repository distributes only the fine-tuned weights and the
tokenizer vocabulary. It does not distribute the article texts.** The PMC
OA articles are under mixed Creative Commons and related licences. You
can rebuild the training set from the PMC Open Access subset with
`scripts/download_pmc.py` and `scripts/build_gold.py`. If you
redistribute those texts, cite NIH NLM NCBI PMC Article Datasets and
respect each article's licence.

Journals were held out whole:

- **Test (234 articles, never used for tuning):** Nature Communications,
  eLife, Ecology and Evolution, Science Advances, Medical History,
  PhytoKeys, European Journal for Philosophy of Science.
- **Validation (218 articles):** Scientific Reports, Frontiers in
  Psychology, Frontiers in Neuroscience, Journal of Advanced Nursing,
  BMC Biology, PeerJ.
- **Train:** the remaining journals (240 articles) plus 240 synthetic
  documents (synthetic rows are not scored).

Two backbones were fine-tuned on the same split. Selection used
token-span F1 on the validation journals. The 4-layer model was kept
(validation token-span F1 0.428 after retraining). A 2-layer
`bert_uncased_L-2_H-128_A-2` run scored 0.153 and is not shipped.

## How it is used at runtime

The linker is hybrid:

1. Rule-based bibliography and citation detectors of high precision.
2. The int8 tagger proposes extra spans. A model span is kept only when
   its confidence is at least 0.8, it does not overlap a rule span, and
   it links to a parsed reference. A rule bibliography of at least three
   entries is not replaced by model spans.

Inference loads `model.onnx` with onnxruntime. It does not import
PyTorch, does not download weights, and does not call the network.

## Evaluation (summary)

Held-out test split, 234 articles, gold v1, this release:

| System | Citation F1 | Reference F1 | End-to-end link F1 | Link accuracy on a matched span |
| --- | ---: | ---: | ---: | ---: |
| Rules | 0.829 | 0.991 | 0.752 | 0.908 |
| Hybrid (rules + tagger) | 0.827 | 0.991 | 0.746 | 0.903 |

On clean JATS text the rules alone are slightly more precise; the tagger
adds recall and helps on PDFs.

Fourteen open-access journal PDFs, scored against each article's JATS
links (group F1 / link F1):

| System | Group F1 | Link F1 | Seconds / PDF (approx.) |
| --- | ---: | ---: | ---: |
| CiteLink PDFium hybrid (default) | 0.866 | **0.920** | 0.98 |
| CiteLink PDFium rules | 0.867 | 0.915 | 0.36 |
| CiteLink pypdf hybrid (fallback) | 0.820 | 0.885 | 1.38 |
| GROBID 0.8.2 | 0.760 | 0.837 | 2.5 (JVM ~4 GB) |

Full tables, style breakdowns and per-PDF numbers are in the
[README](README.md). Raw aggregate JSON lives under `eval/`. Article
PDFs, JATS and GROBID TEI are not shipped.

## Limitations

- Not a general LLM.
- Narrative citations are the weakest author-year form (link recall about
  0.63). `ibid.` / `op. cit.` link recall is about 0.48.
- PDF quality depends on the engine. PDFium uses glyph sizes for
  superscripts; the pypdf fallback guesses them from the text and scores
  lower on some two-column and superscript PDFs.
- GROBID remains slightly better on some numeric/superscript PDFs (for
  example Cell Reports).
- Reference parsing to CSL fields is heuristic.
- Token-span F1 used to pick the backbone (0.43) is an exact
  token-boundary score, much harsher than the character-span metrics
  above. The tagger is a recall aid; linking is rule-based.

## Environmental and compute notes

Fine-tuning was done on CPU. The shipped runtime on an 8-vCPU Linux host
uses about 130 MB RSS with the model loaded, and about 1–2 seconds per
journal PDF. There is no GPU requirement.

## Contact

Phase Innovation Tecnologies Pvt Ltd. Commercial licensing:
`licensing@<your-domain>` (**TODO:** replace with your real licensing
contact before announcing the repository).
