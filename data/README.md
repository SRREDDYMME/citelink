# Evaluation data that is (and is not) in this repository

This directory ships only aggregate summaries:

- `gold_summary.json` / `gold_v1_summary.json` — document counts, split
  sizes, style counts and journal counts. No article text.

It does **not** ship PubMed Central XML, PDFs, `gold.jsonl`, or Office
fixtures built from journal articles. Those files are produced locally:

```bash
python scripts/download_pmc.py   # NCBI E-utilities, ~3 requests/s, data/raw/
python scripts/build_gold.py     # writes data/gold.jsonl
python scripts/fetch_pdfs.py     # optional, PMC OA PDFs into data/pdfs/
```

Articles come from the PMC Open Access subset. If you redistribute that
text, cite NIH NLM NCBI PMC Article Datasets and respect each article's
licence. Please do not send those files back in pull requests; see
[CONTRIBUTING.md](../CONTRIBUTING.md).
