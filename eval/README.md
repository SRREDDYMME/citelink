# Aggregate evaluation metrics

The JSON and Markdown files in this tree are **numbers only**: precision,
recall, F1, timing, and identifiers (PMCID, journal, style). They do not
contain article text.

GROBID TEI and per-article dumps are not included. To rebuild the PDF
comparison, fetch the OA PDFs with `scripts/fetch_pdfs.py` and run
`scripts/pdf_benchmark.py` or `scripts/grobid_benchmark.py`.
