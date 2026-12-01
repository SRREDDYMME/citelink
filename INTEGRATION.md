# Integrating CiteLink

CiteLink finds the in-text citations and the reference list in a document
and links each citation to the entries it cites. It runs offline on a CPU:
rules plus an 11 M-parameter int8 ONNX tagger (11.3 MB). It needs
`onnxruntime` and `numpy`, plus `pypdfium2` (or `pypdf`) for PDFs. It does
not use torch or transformers. CiteLink itself is dual-licensed
(AGPL-3.0-or-later OR a commercial licence; see [LICENSE](LICENSE) and
[COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md)). Every runtime *dependency*
has a permissive licence ([LICENSES.md](LICENSES.md)); CiteLink does not
ship or import PyMuPDF or other AGPL third-party code.

1. [Python API](#python-api)
2. [Inputs](#inputs)
3. [Output: `citelink.result` schema v1](#output-citelinkresult-schema-v1)
4. [CLI](#cli)
5. [Local HTTP server](#local-http-server)
6. [RefMateX](#refmatex)

## Python API

```python
from citelink import link_document

result = link_document("paper.docx")                        # path: pdf docx docm dotx dotm doc odt rtf html md txt json
result = link_document("Smith (2020) showed ... References\n...")  # plain text
result = link_document({"text": "...", "references": [...]})        # JSON input, see below
result = link_document(open("paper.pdf", "rb").read(), format="pdf") # bytes
result = link_document(path, references=["Lee K. Bees. 2019 ...", {...csl...}])  # link to your own list
```

Keyword options:

| option | default | meaning |
|---|---|---|
| `format` | sniffed | force the input type (`pdf`, `docx`, `doc`, `odt`, `rtf`, `html`, `md`, `txt`, `json`) |
| `references` | `None` | a reference list (strings or CSL-JSON). Reference detection is skipped and citations are linked to this list. |
| `model` | `"auto"` | `"auto"` uses the bundled model if it is present. `False` runs rules only. A path selects a model directory. |
| `include_text` | `False` | put the extracted text in `document.text`. Spans index into this text. |
| `engine` | `"auto"` | PDF engine: `pdfium` (pypdfium2), `pypdf`, or `pdftotext` (external poppler program, only when named). `auto` tries `pdfium`, then `pypdf`. |
| `threads` | onnxruntime default | ONNX intra-op threads. Use `1` for a background job that should stay light. |

The ONNX session is created once per process and is safe to share between threads.

## Inputs

| Input | What is read |
|---|---|
| PDF | Text in reading order (one- and two-column bands). Superscript spans, footnotes, running headers removed. PDFium (pypdfium2) gives every glyph's box, baseline and size, so superscripts, the column gutter, rotated (landscape) tables and hanging reference numbers are handled from the layout. pypdf works as a fallback, but it merges superscript runs, so CiteLink recovers them from the text. |
| `.docx` `.docm` `.dotx` `.dotm` | Body, `vertAlign=superscript` runs and superscript character styles, real footnotes and endnotes, and field codes: Zotero `ADDIN ZOTERO_ITEM CSL_CITATION`, Mendeley legacy fields, EndNote `ADDIN EN.CITE` and Word `CITATION`, plus the Word sources part. Content controls (`w:sdt`): Mendeley Cite v3 (`MENDELEY_CITATION_v3_…`, base64 CSL-JSON) and RefMateX/RefMaster `RefMateX_Cite`, which are returned in `document.content_controls`. |
| `.odt` | Superscript styles, `text:note`, Zotero reference marks |
| `.rtf` | `\super` runs, `\footnote` groups, `\fldinst` field codes |
| `.doc` `.wpd` `.wps` … | Converted with LibreOffice headless (`soffice`, offline), with `antiword` as the fallback for `.doc`. LibreOffice keeps the visible citation text but drops Zotero field codes when it saves `.doc` as `.docx`. |
| `.html` | `<sup>` and CSS `vertical-align: super`, plus footnote blocks |
| `.md` | pandoc `^1^`, `<sup>`, and `[^1]` notes |
| Google Docs | Use File → Download → Microsoft Word (.docx). Superscripts, footnotes and Zotero fields come through. |
| JSON | See below |

JSON input:

```json
{"text": "Bees [1] and fish [2]."}
{"sections": [{"title": "Intro", "text": "..."}, {"title": "Methods", "text": "..."}]}
{"text": "...", "references": ["Lee K. Bees. Science. 2019;5:1-2.", {"type": "article-journal", "title": "Fish", "author": [{"family": "Wu", "given": "X."}], "issued": {"date-parts": [[2018]]}, "id": "zotero:ABCD"}]}
```

- `references` may hold strings or CSL-JSON items. When it is present,
  CiteLink skips reference detection and links to these entries.
- Each reference's `id` becomes its id in the output.
- `label` (for example `"12"`) sets the number. Without labels, numbers
  follow list order.
- With `sections`, every span also gets `section`, `section_start` and
  `section_end`.

## Output: `citelink.result` schema v1

The JSON Schema is `citelink/schemas/citelink-result-v1.schema.json`. The
server serves it at `GET /v1/schema`.

Within major version 1, fields are only ever added: none is renamed or
removed. Version 1.1.0 added `document.content_controls`. Spans are Python
string offsets (Unicode code points) into the extracted text, so check
`document.sha256` against your own copy of the text, or ask for
`include_text`.

```jsonc
{
  "schema": "citelink.result", "schema_version": "1.1.0",
  "generator": {"name": "citelink", "version": "1.1.0", "model": {"parameters": 11170309, "quantization": "int8", ...} | null},
  "document": {"source": "paper.docx", "format": "docx", "engine": "docx", "pages": 1, "characters": 50210,
               "sha256": "…", "sections": [], "references_supplied": false,
               "content_controls": [{"start": 812, "end": 823, "tag": "RefMateX_Cite", "title": "12,15", "text": "(Lee, 2019)"}]},
  "references": [{
     "id": "ref-1", "index": 0, "label": "1" | null,
     "kind": "bibliography" | "note" | "supplied" | "field",
     "source": "detected" | "supplied" | "field_code",
     "text": "Smith, J., & Doe, A. (2020). Cell biology of fish. Nature, 1, 2-3. https://doi.org/10.1000/fish.1",
     "span": {"start": 48, "end": 145} | null,
     "csl": {"id": "ref-1", "type": "article-journal", "author": [{"family": "Smith", "given": "J."}, ...],
             "issued": {"date-parts": [[2020]]}, "title": "Cell biology of fish", "container-title": "Nature",
             "volume": "1", "issue": "…", "page": "2-3", "DOI": "10.1000/fish.1", "URL": "…", "citation-label": "1"},
     "parse_confidence": 1.0,            // share of author/year/title/container found (1.0 for field codes and supplied CSL)
     "cited_count": 1}],
  "citations": [{
     "id": "cit-1", "text": "(Smith & Doe, 2020)", "span": {"start": 15, "end": 34},
     "style": "author_year" | "narrative" | "numeric_bracket" | "numeric_paren" | "superscript" | "footnote" | "note" | "ibid" | "alphanumeric" | "field" | …,
     "confidence": 0.935, "detector": "rules" | "model" | "field_code",
     "reference_ids": ["ref-1"],
     "links": [{"reference_id": "ref-1", "confidence": 0.94, "via": "Smith & Doe 2020"}]}],
  "summary": {"references": 2, "citations": 1, "linked_citations": 1, "uncited_references": ["ref-2"], "styles": {"author_year": 1}},
  "warnings": []
}
```

New citation styles may appear in a minor version, so treat `style` as an
open string. A group such as `[3-5]` or `(Smith, 2020; Lee, 2019)` is one
citation with several `reference_ids`.

## CLI

```bash
python -m citelink paper.pdf -o paper.json            # schema v1 JSON
python -m citelink paper.docx --html paper.html       # annotated HTML report as well
python -m citelink - --format docx < paper.docx       # stdin
python -m citelink draft.txt --references refs.json   # link to your own list
python -m citelink paper.pdf --engine pypdf --no-model --threads 1   # pure-Python fallback
python link_citations.py ...                          # same CLI (compatibility name)
```

## Local HTTP server

The server uses only the standard library. It binds to 127.0.0.1 and has no
authentication.

```bash
python -m citelink serve --port 8766     # 8765 is RefMateX's own server
curl localhost:8766/v1/health
curl -X POST localhost:8766/v1/link -H 'Content-Type: application/json' -d '{"text":"Bees [1].","references":["Lee K. Bees. 2019."]}'
curl -X POST 'localhost:8766/v1/link-file?filename=paper.docx&include_text=1' --data-binary @paper.docx
```

`model=0` runs rules only, and `include_text=1` adds the extracted text.
Errors return `{"error": "..."}` with status 400, 413, 422 or 500.

---

## RefMateX

All of this was read from `SRREDDYMME/RefMaster_v3` (read-only) and tested
against copies of its own `core/database.py`, `core/document_parser.py`,
`core/citation_integrity.py` and `core/reference_engine.py`. The RefMateX
repository was not changed. The proposed edits are in
`integrations/refmatex_hooks.patch`.

### What RefMateX looks like

| Part | Role | Relevance |
|---|---|---|
| `refmatex.py` | Tk entry point. Starts `plugins/word/word_server.run()` in a daemon thread, then `ui.main_window.RefMateXApp`. | CiteLink runs in-process in that server thread, so it needs no extra process or port. |
| `core/database.py` | SQLite `refs` table: `id, type, title, authors, year, journal, volume, issue, pages, publisher, place, doi, url, isbn, issn, abstract, keywords, notes, tags, library, rating, read_status, added_date, file_path, extra_json`. It also has `ref_library_members` (many-to-many), `libraries` (projects with `word_doc_path` and `citation_style`), `trash`, and FTS5 `refs_fts`. `insert()` runs `_validate_ref` (a blank year becomes `"0000"`; the `https://doi.org/` prefix is stripped) and then `Citation.ensure_rid()`. | CiteLink records map 1:1 onto these columns. |
| `core/citation.py` | `RIDManager`: RID `RM-XXXXXXXX` in `extra_json.rid`, mirrored as tags (`RefMateX:RID:`, Zotero and Mendeley forms). `Citation`, `CitationFormatter`, and citeproc rendering. | RIDs are kept, and CiteLink's own data goes under `extra_json.citelink`. |
| `core/metadata_extractor.py` | `to_csl_json(ref)`: `authors` is split on `;` into "Family, Given" pairs, and types map back to CSL (`article` → `article-journal`, `conference` → `paper-conference`). | The adapter writes the inverse of this mapping. |
| `core/reference_engine.py` | `DocumentScan.from_payload({"orderedIds", "clusters", "fields"})`. | `to_scan_payload()` produces this shape. |
| `core/document_parser.py` | `scan_docx_file()` reads content controls and Zotero instrText. `DocumentSyncEngine.analyze()` maps fields to refs, checks formatting, and finds **unmapped body citations with two regexes**: `\(Name( et al.)?, 2020\)` and `[n]`. `import_unmapped()` creates **placeholder** refs titled "Imported citation (Smith, 2020)". | Hook 1 |
| `core/citation_integrity.py` | `analyze_document(db, doc_path= | scan_payload=)`: finds RIDs and `REFMATEX:n` ids in the docx XML; reports missing and stale ones. | Hook 2 |
| `plugins/word/word_server.py` | `http.server` on `localhost:8765`. Endpoints include `api/document/sync` (the taskpane sends `scan` and the Office.js `body.text`), `api/document/import_unmapped`, `api/citation/integrity`, `api/document/scan_docx` and `api/citation_engine/*`. | Hook 3 |
| `ui/taskpane.js` | "Sync Document" posts `body_text`, shows `unmapped_count` as "N new reference(s) found", and passes `report.unmapped_references` to `import_unmapped`. | No JS change is needed: it already displays the fields CiteLink fills. |
| `core/pdf_metadata.py` | Uses pypdf to pull a PDF's own title, DOI and authors, then resolves them online. | Hook 4 (optional): import a PDF's reference list. |
| `requirements.txt` | Includes `pypdf>=4.0.0`, `lxml`, `citeproc-py`, `requests` and `beautifulsoup4`, and has no numpy. | CiteLink adds `numpy`, `onnxruntime` and `pypdfium2`. |
| `RefMateX.spec` | PyInstaller one-folder build. Source folders are shipped as `datas` (`core`, `ui`, `plugins`, …). | CiteLink ships the same way: `('citelink', 'citelink')`. |

**Bug found in RefMateX v3 (independent of CiteLink).**
`document_parser._match_ref_by_author_year()` runs
`SELECT id, authors, year FROM refs WHERE trash = 0 OR trash IS NULL`, but
`refs` has no `trash` column. Deleted references live in the separate
`trash` table. Any **Sync Document** on a body that contains "(Name, 2020)"
therefore fails with `sqlite3.OperationalError: no such column: trash`. This
was reproduced with RefMateX's own `Database` and `analyze_document_sync`.
The same function also runs on every author-year field and in
`import_unmapped`. The patch drops the `WHERE`.

### Field mapping (CiteLink → `refs` row)

`integrations/refmatex_adapter.py` → `to_refmatex_record(reference, library=...)`

| refs column | from CiteLink | notes |
|---|---|---|
| `type` | `csl.type` | `article-journal`/`article` → `article`, `paper-conference` → `conference`, `chapter`, `book`, `thesis`, `report`, `dataset`, `webpage`, `manuscript` → `preprint` |
| `title` | `csl.title` | Falls back to the raw entry text (250 characters) because RefMateX requires a title. |
| `authors` | `csl.author` (or `editor`) | `"Family, Given; Family, Given"` with particles kept (`van der Berg, K.`); corporate authors as `literal` |
| `year` | `csl.issued` | Four digits. Omitted when unknown, so `_validate_ref` does not store `"0000"`. |
| `journal` | `csl.container-title` | Abbreviated journal names keep their full stops (`Nat. Rev. Mol. Cell Biol.`). |
| `volume`, `issue`, `pages` | `csl.volume`, `issue`, `page` | Page ranges use `-`. |
| `publisher`, `place` | `csl.publisher`, `publisher-place` | |
| `doi` | `csl.DOI` | No `https://doi.org/` or `doi:` prefix. |
| `url`, `isbn`, `issn` | `csl.URL`, `ISBN`, `ISSN` | |
| `library` | argument | `insert()` also adds the `ref_library_members` row. |
| `extra_json` | `{"citelink": {reference_id, label, raw, parse_confidence, source, document, adapter}}` | `insert()` adds `rid` next to it. |

Library matching (`match_library(result, db, library=None)`) works in this
order:

1. DOI, case-insensitive and with any prefix removed.
2. Fuzzy title, with a SequenceMatcher ratio of at least 0.88 and agreeing
   years.
3. First-author surname plus year, when exactly one row fits.

It returns `{citelink_ref_id: {"id": refs.id, "rid": "RM-…", "method", "score"}}`.

### Hook points

Vendor CiteLink into the RefMateX tree (this copies files and does not commit):

```bash
python integrations/vendor_into_refmatex.py /path/to/RefMaster_v3
#  -> citelink/  (package + citelink/models/citelink-int8, 12.5 MB in total)
#  -> core/citelink_bridge.py  (= integrations/refmatex_adapter.py)
git -C /path/to/RefMaster_v3 apply /path/to/citelink/integrations/refmatex_hooks.patch
```

Each hook does `from core import citelink_bridge` inside `try/except
ImportError`. A build without CiteLink keeps today's behaviour.

**Hook 1: `core/document_parser.py` (Sync Document and Import unmapped).**

- `DocumentSyncEngine.analyze(..., doc_path=None)` replaces the two regexes
  with `_citelink_unmapped(db, body_text, doc_path)`. It calls
  `citelink_bridge.analyze(source, db)` and returns one `UnmappedReference`
  per cited work that is not in the library. With a saved
  `.docx/.docm/.odt/.rtf/.doc` path, the file itself is analysed, so
  superscripts, footnotes and Zotero/Mendeley fields count. Without one, the
  Office.js `body_text` is analysed. Flattened superscripts such as
  "cells1,2" are recovered.
- `UnmappedReference` gains `title` and `reference`, where `reference` is
  the full refs record.
- `import_unmapped()` inserts `item["reference"]` when it is present, so it
  stores the real title, authors, journal and DOI instead of a placeholder.
  The old author-year dedupe stays, and `record_citation_snapshot()` still
  runs.
- `analyze_document_sync()` passes `doc_path` through.

**Hook 2: `core/citation_integrity.py`.**

- `CitationIntegrityReport.content_checks` is filled by
  `citelink_bridge.integrity_report(doc_path, db)` whenever a `doc_path` is
  given.
- `summary_lines()` appends:
  - "N in-text citation(s) detected by CiteLink"
  - "N reference-list entries"
  - "N citation(s) with no matching reference-list entry"
  - "N reference(s) never cited in the text"
  - "N already in the library, M not yet"
- This also works for manuscripts that were never written with RefMateX,
  where the RID scan finds 0 fields.

**Hook 3: `plugins/word/word_server.py`.**

- At the top of `do_POST`, the `api/citelink/*` routes go to
  `citelink_bridge.handle_post(path, body, db)`:
  - `POST /api/citelink/analyze` with `{"doc_path" | "text" | "document", "library"?, "include_text"?}` returns the report above, including the `scan` payload, `scan_linked`, `unmapped_references`, `uncited_references`, `missing_in_bibliography` and the full `citelink` result.
  - `POST /api/citelink/import` with `{"doc_path" | "text" | "result", "library"?, "reference_ids"?, "only_cited"?}` inserts the detected bibliography entries. It skips entries already in the library (by DOI, title, or author and year) and calls `record_citation_snapshot` for each new row.
  - `POST /api/citelink/body` with `{"body_text", "covered"?}` returns `UnmappedReference`-shaped items.
  - `POST /api/citelink/health` reports the version and whether the model is present.
- `api/citation/integrity` adds `content_checks` to its JSON.
- `run()` calls `citelink_bridge.warm_up()`, which loads the model in a
  background thread (about 0.2 s, roughly 60 MB of RAM).

**Hook 4 (optional, not in the patch): import a paper's reference list.**

`citelink_bridge.extract_bibliography(pdf_or_docx, library="Paper1")`
returns refs records. It fits next to `core/pdf_metadata.extract_pdf_metadata`
as "Add this PDF's references to the library", and works the same way from
`ui/main_window.py`. Records can go through `metadata.crossref_doi` for
online enrichment as usual. CiteLink itself never goes online.

**Scan payloads.**

`to_scan_payload(result, matches)` produces the `{"fields", "orderedIds",
"clusters"}` shape. In it, `fields[i].title` holds the comma-separated
library ids, as the taskpane's content controls do. `DocumentScan.from_payload`,
`citation_integrity.scan_from_payload` and `DocumentSyncEngine.analyze`
therefore accept it unchanged.

Use `scan_linked` (only citations whose works are in the library) for
`DocumentSyncEngine.analyze` until the `trash` bug is fixed. Fields without a
library id go into the buggy author-year lookup.

### Packaging (PyInstaller, no torch)

- `requirements.txt`: add `numpy>=1.24`, `onnxruntime>=1.17` and
  `pypdfium2>=4.30` (tested with 4.30.0 and 5.15.2). pypdf is already there
  and stays the fallback engine.
- `RefMateX.spec`, as in the patch:

  ```python
  added_datas += [('citelink', 'citelink')]          # package + models/citelink-int8
  hiddenimports += ['core.citelink_bridge', 'citelink', 'citelink.api', ..., 'onnxruntime', 'numpy',
                    'pypdfium2', 'pypdfium2_raw']
  from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs
  added_datas += collect_data_files('pypdfium2') + collect_data_files('pypdfium2_raw')   # version.json
  a = Analysis(..., binaries=collect_dynamic_libs('onnxruntime') + collect_dynamic_libs('pypdfium2_raw'), ...)
  ```

  `integrations/refmatex_spec_snippet.py` has the full list.
- Model lookup, in order:
  1. `$CITELINK_MODEL`
  2. `citelink/models/citelink-int8` inside the package
  3. `sys._MEIPASS/citelink/models/...`
  4. `<exe dir>/_internal/citelink/models/...`
  5. `models/citelink-int8` in a source checkout
- Verified with a PyInstaller 6 one-folder build of a probe that imports
  `core.citelink_bridge`, with `torch` and `transformers` excluded. The
  frozen exe found the bundled model and linked a sample PDF through the
  PDFium engine and a `.docx`.
- Size added to the folder (Linux): CiteLink with the model is 13 MB,
  pypdfium2 with `libpdfium.so` 8 MB, onnxruntime 35 MB, and numpy 40 MB
  including its OpenBLAS. On Windows, onnxruntime is about 15 MB.
- **Licence.** CiteLink is dual-licensed (AGPL-3.0-or-later OR commercial).
  Shipping it inside a closed-source or permissively licensed paid product
  such as RefMateX requires a commercial licence from Phase Innovation
  Technologies Pvt Ltd; the AGPL would otherwise require the combined work
  to be offered under the AGPL. The *runtime dependencies* are permissive:
  pypdfium2 (Apache-2.0 / BSD-3), PDFium (BSD-3), onnxruntime (MIT),
  numpy (BSD-3). The full audit, including the libraries bundled inside
  each wheel, is in [LICENSES.md](LICENSES.md).
  On the 14-PDF benchmark, the PDFium engine scores link F1 0.920 with the
  model (pypdf: 0.885). DOCX input does not use a PDF engine.

### Tests

- `tests/test_refmatex_adapter.py` checks, against RefMateX's exact `refs`
  DDL:
  - the column mapping
  - matching by DOI and by title
  - the scan-payload format
  - import deduplication
  - `handle_post` routes
  - Mendeley v3 and `RefMateX_Cite` content controls
- `scripts/refmatex_smoke.py` runs the adapter with RefMateX's **real**
  modules: `Database`, `DocumentScan`, `citation_integrity.analyze_document`,
  `DocumentSyncEngine.analyze` and `MetadataExtractor.to_csl_json`. Set
  `REFMATEX_ROOT=/path/to/RefMaster_v3`.
- With the patch applied to a copy of RefMateX, on a test superscript-numeric `.docx`:
  - Sync from the Office.js body text found 36 citations and 52 works not in
    the library. RefMateX's current regexes find none of these: superscripts,
    plus the `trash` error on author-year text.
  - `import_unmapped` created 50 refs with full title, authors, journal, DOI
    and RIDs, and skipped 2 duplicates.
  - A second sync reported 2 left.
  - The integrity summary listed the CiteLink lines.
