# Contributing to CiteLink

Please read this before you open a pull request.

## Contributor Licence Agreement

CiteLink is dual-licensed (AGPL-3.0-or-later or a commercial licence).
Every contribution must be covered by the [Contributor Licence
Agreement](CLA.md) so that dual licensing remains possible.

In your first pull request, include:

> I have read and agree to the CiteLink Contributor Licence Agreement
> (CLA.md).

## Development setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-test.txt
python -m pytest -q tests
```

Runtime inference does not need PyTorch. Training and full journal
evaluation do: see `requirements-train.txt` and the "Train and evaluate"
section of the [README](README.md).

## What not to commit

This public repository must not contain third-party article content.
Do **not** add:

- PubMed Central (or other) article XML/PDF/HTML, or excerpts of them
- gold dumps such as `data/gold.jsonl` or per-article evaluation traces
- GROBID TEI or other reconstructed article text
- Word/ODT/RTF fixtures built from journal articles
- logs that quote article body or reference lists
- secrets, tokens, or absolute machine paths

Aggregate metrics (counts, precision, recall, F1, timing) are welcome.
Rebuild training and evaluation data from the PMC Open Access subset
with `scripts/download_pmc.py` and `scripts/build_gold.py`. Cite NIH NLM
NCBI PMC Article Datasets if you redistribute that text yourself.

Tests must use synthetic fixtures only.

## Pull requests

- Keep changes focused and add or update tests for behaviour you change.
- Do not import or depend on PyMuPDF / `fitz`.
- Add the SPDX header used in existing source files to any new `.py` file:

  ```
  # SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
  # Copyright (C) 2026 Phase Innovation Tecnologies Pvt Ltd
  ```

Questions about licensing: `licensing@<your-domain>` (**TODO:** replace
with your real licensing contact before announcing the repository).
