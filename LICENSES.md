# Licences

CiteLink (the source, documentation, and the fine-tuned ONNX weights in
`models/citelink-int8/`) is copyright (C) 2026 Phase Innovation Technologies
Pvt Ltd, and is dual-licensed:

- [GNU Affero General Public License v3.0 or later](LICENSE), or
- a [commercial licence](COMMERCIAL-LICENSE.md) from Phase Innovation
  Technologies Pvt Ltd.

The BERT *base* weights that the tagger was fine-tuned from remain under
Apache-2.0; see [NOTICE](NOTICE) and [licenses/Apache-2.0.txt](licenses/Apache-2.0.txt).
Only those weights (and the tokenizer vocabulary) are distributed, not the
PubMed Central Open Access article texts used for fine-tuning.

The rest of this file is a third-party dependency audit.

CiteLink's PDF path uses only permissively licensed *libraries*. PyMuPDF (AGPL-3.0) is not used, imported, recommended or listed anywhere; `tests/test_pdf_engines.py::test_no_agpl_pdf_library` keeps it that way.

Audited on 2026-12-01 (Asia/Calcutta) from a clean virtual environment built with `pip install -r requirements.txt` on Linux x86-64, Python 3.13. Licences were read from each wheel's metadata and from the licence files bundled in the wheel.

## Runtime (what ships with CiteLink or RefMateX)

| Package | Version tested | Why | Licence | Bundled native code and its licences |
| --- | --- | --- | --- | --- |
| numpy | 2.1.3 | arrays for the ONNX tagger | BSD-3-Clause | OpenBLAS (BSD-3-Clause), LAPACK (BSD-3-Clause), libgfortran (GPL-3.0 **with the GCC Runtime Library Exception**), libquadmath (LGPL-2.1-or-later, shared library) |
| onnxruntime | 1.32.0 | runs `model.onnx` | MIT | ThirdPartyNotices.txt: mostly MIT / BSD / Apache-2.0; Eigen is MPL-2.0 (file-level copyleft, unmodified) |
| flatbuffers | 25.12.19 | onnxruntime dependency | Apache-2.0 | none |
| protobuf | 7.36.2 | onnxruntime dependency | BSD-3-Clause | none |
| packaging | 26.4 | onnxruntime dependency | Apache-2.0 OR BSD-2-Clause | none |
| pypdfium2 | 5.15.2 (4.30 also tested) | default PDF engine | Apache-2.0 OR BSD-3-Clause (bindings); docs CC-BY-4.0 | `libpdfium.so`: PDFium (BSD-3-Clause) with FreeType (FreeType Licence, chosen over GPL-2.0), ICU (Unicode-3.0), HarfBuzz (Old MIT), libjpeg-turbo (IJG + BSD-3-Clause), libpng (libpng-2.0), libtiff (libtiff), OpenJPEG (BSD-2-Clause), lcms2 (MIT), zlib (Zlib), AGG 2.3 (BSD-style), abseil / highway (Apache-2.0), simdutf / fast_float (MIT), dragonbox (Apache-2.0 WITH LLVM-exception OR BSL-1.0), llvm-libc (Apache-2.0 WITH LLVM-exception), brotli (MIT), libyuv (BSD-3-Clause), pdfium-binaries build scripts (MIT) |
| pypdf | 7.2.0 (any >= 4.0) | pure-Python fallback PDF engine | BSD-3-Clause | none |
| CiteLink model (`models/citelink-int8`) | 1.1.0 | BIO tagger, 11.1 M parameters | Apache-2.0 base weights (`google/bert_uncased_L-4_H-256_A-4`, Google BERT release) | fine-tuned on PubMed Central Open Access articles (mixed Creative Commons licences); the articles themselves are not shipped |

Nothing in the runtime is GPL, AGPL or LGPL except the two GCC runtime libraries inside the numpy wheel. libgfortran's GCC Runtime Library Exception lets it be shipped with software under any licence. libquadmath is LGPL-2.1, loaded as a separate shared library that a user can replace, which the LGPL allows inside a closed-source or Apache-2.0 product. They come with every numpy wheel on PyPI, so every Python product that uses numpy already ships them.

## Optional external programs (not bundled, called only if present)

| Program | Used for | Licence | When it runs |
| --- | --- | --- | --- |
| LibreOffice `soffice` | `.doc`, `.wps`, `.pages` and other legacy word-processor files; building `samples/demo.pdf` | MPL-2.0 | only for those inputs, as a separate process |
| antiword | text-only fallback for `.doc` when LibreOffice is missing | GPL-2.0 | only for `.doc` with no LibreOffice, as a separate process |
| poppler `pdftotext` | `--engine pdftotext` | GPL-2.0 / GPL-3.0 | only when that engine is asked for by name; `auto` never calls it |

CiteLink calls these through `subprocess` and never links or ships them. A product that bundles none of them still reads PDF, DOCX, ODT, RTF, HTML, Markdown, text and JSON.

## Training and evaluation only (not shipped)

`requirements-train.txt` and `requirements-test.txt`, CPU build of torch:

| Package | Licence |
| --- | --- |
| torch 2.15.0+cpu | BSD-3-Clause (with Apache-2.0, MIT, BSL-1.0, Zlib, ISC parts) |
| transformers 5.24.1, tokenizers 0.23.3, huggingface_hub 2.5.0, safetensors 0.8.0, hf-xet 1.8.0 | Apache-2.0 |
| onnx 1.23.2, ml_dtypes 0.7.0 | Apache-2.0 |
| regex 2026.11.30 | Apache-2.0 AND CNRI-Python |
| tqdm 4.70.1 | MPL-2.0 AND MIT |
| sympy 1.14.0, mpmath 1.3.0, networkx 3.7, fsspec, Jinja2, MarkupSafe, click, idna, httpx2 / httpcore2, Pygments | BSD |
| pytest 9.2.0, jsonschema 4.26.0, pydantic, PyYAML, filelock, rich, typer, attrs, anyio, h11, and other small helpers | MIT (shellingham: ISC; typing_extensions: PSF-2.0) |

GROBID 0.8.2 (Apache-2.0) was run only to compare against, from a separate checkout; it is not a dependency.
