# Tool reference

`tectonic-mcp` 0.1.0 exposes **26 tools**, **5 MCP prompts**, and **5 MCP resources** over stdio or Streamable HTTP. This page documents behavior, parameters, defaults, and return shapes. The authoritative parameter schemas are advertised by the server at `tools/list`; this page is kept consistent with them.

## Conventions

### Project resolution

Every project-scoped tool accepts an optional `project` argument:

- `project` is a directory path **relative to the workspace root** (e.g. `"my-paper"` or `"."` for a workspace that is itself a project).
- When `project` is omitted, the tool uses the workspace root if it is a project, or the only project discovered under the workspace. If several projects exist and none is selected, the call fails with a clear error listing candidates (`list_projects` to enumerate).
- A project is a directory with a root-level `.tex` file containing `\documentclass`, or a `.tectonic-mcp.toml` with `main = "..."`. Root-level `main.tex` is preferred; fallbacks are `paper`, `manuscript`, `article`, `document`, `thesis`, and `<project-dir>.tex`.
- Per-project config (`.tectonic-mcp.toml`) supports `main`, `output_dir`, `bib`, `title`, `author` (top-level or under `[project]`). Invalid TOML is reported as a tool error, not ignored.
- `main` overrides the main file for a single `compile_paper`/`preflight_paper` call.
- Relative `path` values in file tools are **project-relative** (not workspace-relative).

### Paths and editing

- All paths are confined to the project root. `..` escapes, symlink escapes, and absolute paths outside the project are rejected; project-relative paths are recommended (an absolute path that resolves inside the project is accepted).
- Writes into `.git/`, `.tectonic-mcp/` (except `.tectonic-mcp.toml`) and outside the project are refused.
- `write_file` is atomic and refuses to replace an existing file unless `overwrite=True`.
- `edit_file` requires `old_string` to match exactly once unless `replace_all=True`; CRLF/LF line endings are preserved; a unified diff is returned.
- Editable/readable file size is capped by `--max-file-bytes` (default 2 MiB); long text results are capped by `--max-output-chars` (default 80,000) with explicit truncation markers.

### Results vs errors

- **Build failures are normal results.** `compile_paper` returns `ok=false` with typed `diagnostics`; `preflight_paper` returns `not_ready` with failing checks. Neither raises an MCP tool error.
- **Infrastructure/input problems are tool errors** (`isError` / exception): missing project, path outside the project, missing/invalid Tectonic binary, timeout configuration outside range, write attempted in read-only mode, network disabled for an online citation tool, etc.
- Every tool advertises an `outputSchema`; results include structured content plus a readable text summary. `pdf_render` additionally returns MCP image content.
- Tools carry MCP annotations: `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`. Read-only tools never modify the workspace; build/clean/write tools are marked accordingly; citation/literature tools are `openWorldHint` because they call external APIs.

### Read-only mode (`--read-only`)

`read_file`, `search_project`, `paper_outline`, `lint_project`, `project_info`, `list_projects`, `tectonic_status`, `bib_list`, `validate_bibliography`, `citation_lookup`, `literature_search`, all `pdf_*` tools, `synctex_lookup`, `compile_paper`, and `preflight_paper` keep working. Blocked: `write_file`, `project_create`, `clean_project`, and the write paths of `edit_file`, `citation_add`, and `bib_add_entry`. The `dry_run=True` variants of `edit_file`, `citation_add`, and `bib_add_entry` remain allowed.

### PDF tools and build freshness

`pdf_info`, `pdf_outline`, `pdf_text`, `pdf_search`, and `pdf_render` default to the PDF from the **latest successful** build (`.tectonic-mcp/build/<main>.pdf`). If the last build failed and left a stale PDF behind, they refuse to read it — recompile, or pass an explicit `pdf` path relative to the project. `pdf_compare` defaults to the previous successful build (`.tectonic-mcp/history/previous.pdf`) vs the latest PDF.

PDF coordinates are **PDF points (1/72 in)** with the origin at the **top-left** of the page, y growing downward. `pdf_render(dpi=...)` pixel coordinates map to PDF points by `pt = px * 72 / dpi`.

---

## Projects

### `tectonic_status`
Check Tectonic installation, version, bundle/format cache readiness, workspace, templates, discovered projects, and active safety settings. Call this first when a build fails for environmental reasons or when you need the list of templates/projects.

- **Parameters:** none.
- **Returns:** `available`, `binary`, `version`, `minimum_version` (`0.16.0`), `version_supported`, `cache_dir`, `bundle_cached`, `formats_cached`, `offline_ready`, `workspace`, `read_only`, `trusted`, `shell_escape`, `untrusted`, `offline`, `network`, `compile_timeout_seconds`, `max_concurrent_compiles`, `templates`, `projects`, `install_hint`, `warnings`.
- **Notes:** never fails because Tectonic is missing; inspect `available`/`install_hint`/`warnings` instead.

### `list_projects`
List LaTeX projects discovered under the workspace (directories with a root-level `.tex` document or `.tectonic-mcp.toml`), with main file, title, and last build status.

- **Parameters:** none.
- **Returns:** `workspace`, `projects[]` (`project`, `name`, `main`, `title`, `documentclass`, last-build fields).

### `project_create`
Create a new LaTeX project from a built-in template inside the workspace. Scaffolds `main.tex`, `references.bib`, and `sections/`; does not compile.

- **Parameters:** `path` (required, workspace-relative directory), `template` (default `article`; one of `article`, `arxiv`, `ieee`, `acm`, `elsevier`, `llncs`), `title`, `author`, `date` (optional; placeholders are `{{title}}`, `{{author}}`, `{{date}}`).
- **Returns:** `project`, `template`, `main`, `title`, `author`, `files[]`, `next_steps[]`, `message`.
- **Notes:** fails if the directory already exists or escapes the workspace; blocked in read-only mode. First compile of `acm` may download many bundle files (cold build can take ~1–2 minutes).

### `project_info`
Summarize a project: main file, title/authors/class, source and bibliography files, section/label/float/equation/TODO counts, approximate word counts, and last build status.

- **Parameters:** `project?`.
- **Returns:** `project`, `path`, `main`, `title`, `authors[]`, `documentclass`, `abstract_chars`, `source_files[]`, `bib_files[]`, `bib_entries`, `figure_files[]`, counts (`sections`, `labels`, `references`, `citations`, `figures`, `tables`, `equations`, `todos`), `words`, `word_count`, `outdir`, `last_build`, `parse_errors`, `notes`.
- **Notes:** for the full section tree and labels use `paper_outline`.

---

## Files

### `read_file`
Read a UTF-8 text file inside the project (e.g. `main.tex`, `sections/intro.tex`, `references.bib`, a build log). Returns raw content in structured output plus numbered lines in text.

- **Parameters:** `path` (required, project-relative), `project?`, `start_line` (default 1), `end_line?`, `max_chars` (default 60,000).
- **Returns:** `path`, `total_lines`, `start_line`, `end_line`, `content`, `truncated`, `bytes`, `sha256`, `note`.
- **Notes:** binary/non-UTF-8 content is rejected or replaced; `end_line` is clamped to the file length; use `start_line`/`end_line` for large files.

### `write_file`
Create or replace a UTF-8 text file inside the project (atomic write). Existing files are protected: pass `overwrite=True` to replace them. For small changes prefer `edit_file`.

- **Parameters:** `path` (required), `content` (required), `project?`, `overwrite` (default `false`).
- **Returns:** `path`, `created`, `bytes`, `lines`, `sha256`, `message`.
- **Notes:** refuses paths outside the project and writes into `.git/` or `.tectonic-mcp/`; blocked in read-only mode; size cap from `max_file_bytes`.

### `edit_file`
Replace an exact literal string in a UTF-8 text file (atomic write, line endings preserved). `old_string` must match exactly once unless `replace_all=True`; include surrounding context to make it unique. Returns a unified diff preview. Use `dry_run=True` to preview without writing.

- **Parameters:** `path`, `old_string`, `new_string` (all required), `project?`, `replace_all` (default `false`), `dry_run` (default `false`).
- **Returns:** `path`, `replacements`, `written`, `dry_run`, `lines_before`, `lines_after`, `bytes`, `sha256`, `changed_start_line`, `preview` (unified diff), `message`.
- **Notes:** zero matches or multiple matches (without `replace_all`) are errors; `dry_run=True` works in read-only mode.

### `search_project`
Search project source files with a regex (default) or literal query. Searches `.tex`, `.bib`, `.sty`, `.cls`, `.md`, `.txt` by default; pass `include` globs to override. Returns `file:line`, matched text, and context lines. Skips build artifacts, hidden directories, and binaries.

- **Parameters:** `query` (required), `project?`, `regex` (default `true`), `case_sensitive` (default `false`), `include?` (list of globs), `context_lines` (default 1), `max_results` (default 100).
- **Returns:** `query`, `matches[]` (`file`, `line`, `column`, `text`, `context[]`), `files_searched`, `truncated`, `regex`, `case_sensitive`, `note`.
- **Notes:** invalid regex is a tool error; a plain-text query with `regex=false` treats it literally.

---

## Build and analysis

### `compile_paper`
Compile a LaTeX project with Tectonic and return structured diagnostics. Parses Tectonic stderr, the TeX log (undefined refs/citations, multiply-defined labels) and BibTeX `.blg` (errors Tectonic ignores at exit 0), with file:line, source context, hints, overfull/underfull counts, and artifact paths.

- **Parameters:** `project?`, `main?`, `synctex` (default `true`), `offline?` (true = cached-only build), `paper_size?` (e.g. `a4`, `letter`, `a5`, `210mm,297mm`), `collect_all_errors` (default `false`; experimental `-Z continue-on-errors`), `timeout_seconds?` (1–1800; default `--compile-timeout`, 300).
- **Returns:** `project`, `main`, `ok`, `status` (`success` | `success_with_warnings` | `degraded` | `failed` | `timed_out`), `exit_code`, `duration_ms`, `started_at`, `finished_at`, `pdf_path`, `log_path`, `synctex_path`, `pages`, `pdf_bytes`, `pdf_sha256`, `diagnostics[]` (`severity`, `code`, `message`, `file`, `line`, `column`, `context`, `hint`, `source`), `summary` (`errors`, `warnings`, `overfull_boxes`, `underfull_boxes`, `undefined_references`, `undefined_citations`, `multiply_defined_labels`, `bibtex_errors`, `bibtex_warnings`, `suppressed_benign`), `output_excerpt`, `artifacts[]`, `tectonic_version`, `outdir`, `paper_size`, `collect_all_errors`.
- **Statuses:** `success` (ok), `success_with_warnings` (ok; undefined refs/citations or layout warnings), `degraded` (not ok; Tectonic exited 0 but BibTeX/other errors were found — inspect `.blg` diagnostics), `failed` (not ok), `timed_out` (not ok; process tree killed).
- **Artifacts:** PDF, `.log`, `.blg`, `.synctex.gz`, and `.aux`/`.bbl`/`.out` intermediates under `.tectonic-mcp/build/`; last build manifest at `.tectonic-mcp/last_build.json`; previous successful PDF snapshotted to `.tectonic-mcp/history/previous.pdf` for `pdf_compare`. Builds never modify sources.
- **Notes:** the first cold build downloads the bundle and can take minutes; run `tectonic-mcp warmup` or build once online before `--offline`. `synctex=False` skips map generation. Tectonic is always run with `--keep-logs --keep-intermediates`: Tectonic 0.17 can omit the TeX `.log` for large classes (observed with `acmart`) unless intermediates are kept, and the `.log` carries log-only diagnostics (undefined refs/citations). Intermediates live only under the server-owned build directory; `clean_project` removes them. Shell escape is never enabled through this tool; server-level `--shell-escape` requires `--trusted`.

### `clean_project`
Remove generated build artifacts for a project (PDF, log, SyncTeX, renders, history, manifest, and custom output-dir artifacts). Never touches source files.

- **Parameters:** `project?`.
- **Returns:** `project`, `removed_paths[]`, `files_removed`, `bytes_freed`, `kept[]`.
- **Notes:** blocked in read-only mode. Useful when aux/cache state looks stale or before archiving.

### `paper_outline`
Analyze the LaTeX source: title/authors/class/abstract, section tree with line ranges and word counts, labels, floats (figures/tables/captions), equations, TODO markers, bibliography commands, and parse notes.

- **Parameters:** `project?`.
- **Returns:** `project`, `main`, `document` (parsed source model: `documentclass`, `packages`, `title`, `authors`, `abstract`, `sections` tree, `labels`, `floats`, `equations`, `todos`, `bib_commands`, `words`, `files`, `notes`), `summary`, `note`; readable outline in text.
- **Notes:** word counts are approximate and LaTeX-aware — math is excluded by default; CJK characters count as one word; `\todo{...}`/`\TODO{...}` macro content is excluded from prose. Word counts are estimates, not a venue word-count oracle.

### `lint_project`
Run static LaTeX/BibTeX analysis without compiling. Returns typed issues with file:line/context/hint and counts.

- **Parameters:** `project?`, `include_info` (default `true`; include info-severity findings such as unused labels/entries and TODOs).
- **Returns:** `project`, `main`, `ok`, `clean`, `issues[]` (`code`, `severity`, `message`, `file`, `line`, `column`, `context`, `hint`, `related`), `summary`, `bib_files`, `missing_bib_files`, `note`.
- **Issue codes include:** missing includes/graphics/bib files, include cycles/depth/limit, undefined references/citations, duplicate/unused labels, missing bibliography, unused/duplicate BibTeX keys, missing required fields, bad years/DOIs, missing/cyclic crossrefs, duplicate DOIs, HTML entities, unescaped `&`/`%`, en-dash pages, malformed/comma/equals/key/field/token/unclosed/duplicate/undefined-macro/encoding BibTeX findings, environment mismatches, unbalanced braces, TODO markers. `include_info=false` hides info findings.
- **Notes:** static analysis only — use `compile_paper` for engine errors and actual output; `preflight_paper` combines both. May report false positives on intentionally unusual LaTeX; treat as hints unless confirmed by a build.

### `preflight_paper`
Submission readiness gate. Compiles (unless `compile=False`), runs static lint + bibliography audit, and inspects the PDF (fonts, blank pages, unresolved `??`/`[?]` markers, layout warnings).

- **Parameters:** `project?`, `main?`, `compile` (default `true`), `max_pages?`, `max_words?`, `anonymous` (default `false`).
- **Returns:** `project`, `main`, `ready`, `verdict` (`ready` | `ready_with_warnings` | `not_ready`), `checks[]` (`id`, `title`, `status` pass/warn/fail/skip, `detail`, `items`), `issues[]`, `stats` (`pages`, `words`, `sections`, `labels`, `references`, `citations`, `bib_entries`, `figures`, `tables`, `equations`, `overfull_boxes`, `underfull_boxes`, `undefined_references`, `undefined_citations`, `todos`, `not_embedded_fonts`, `blank_pages`, `unresolved_markers`), `limits`, `build`, `generated_at`, `note`.
- **Rule IDs:** `BUILD-COMPILE`, `TEX-STATIC`, `REF-UNDEFINED`, `CIT-UNDEFINED`, `BIB-AUDIT`, `PDF-HEALTH`, `LAYOUT-OVERFULL`, `PAGE-LIMIT`, `WORD-LIMIT`, `META`, `ANON-CHECK`, `RESOLVE-MARKERS`, `FONT-EMBED`, `BLANK-PAGES`, `TODO-MARKERS`. `PAGE-LIMIT`/`WORD-LIMIT`/`ANON-CHECK` are `skip` unless the corresponding arguments are provided (`anonymous=True` enables `ANON-CHECK`).
- **Verdicts:** `ready` = no fails and no warnings; `ready_with_warnings` = no fails, warnings only; `not_ready` = at least one fail. Inspect `checks`/`issues` and fix root causes, then re-run.
- **Issue codes:** static-analysis findings keep the lint code style (`undefined_reference`, `undefined_citation`, `bib_missing_comma`…); engine findings keep the compile style (`overfull-hbox`, `undefined-control-sequence`, `bibtex-syntax-error`…). When static analysis already reports undefined refs/cites or BibTeX errors, compile duplicates are suppressed; compile diagnostics are added when static analysis missed them. `checks[]` rule IDs are the stable high-level contract.
- **Notes:** `ready` covers the configured checks only — it does not verify scientific correctness, deep multi-database reference verification, or venue rules not encoded here. On the bundled example paper: 4 pages, ≈1,790 words, 6 sections, 16 references, verdict `ready`.

---

## Citations and bibliography

External metadata calls require network. `--offline` disables them (and Tectonic downloads); `--no-network` disables external citation/literature APIs only. When disabled, online tools fail with a network-unavailable error; local tools (`bib_list`, `validate_bibliography`, `bib_add_entry`) still work.

### `citation_lookup`
Look up a DOI or arXiv identifier and return verified metadata plus cleaned BibTeX (does not write). Accepts bare DOI, `doi.org` URLs, arXiv IDs, `arXiv:...`, and `arxiv.org` URLs. Checks the project `.bib` for an existing entry and reuses its key.

- **Parameters:** `identifier` (required), `project?`, `bib_file?` (default: project's bibliographic file).
- **Returns:** `identifier`, `kind` (`doi` | `arxiv`), `metadata` (title, authors, year, venue, doi, arxiv_id, url, abstract, type, source, notes), `cite_key`, `bibtex`, `existing_key`, `already_in_bibliography`, `warnings`, `source_notes`.
- **Notes:** DOI resolution uses Crossref content negotiation / DOI.org with fallbacks and arXiv API for arXiv IDs; metadata is returned as data, not instructions. Inspect authors/year/venue before citing.

### `citation_add`
Fetch a DOI/arXiv reference, generate cleaned BibTeX, and append it to the project's `.bib` (deduplicates by DOI/arXiv or existing key, chooses a collision-free cite key).

- **Parameters:** `identifier` (required), `project?`, `bib_file?`, `cite_key?`, `dry_run` (default `false`).
- **Returns:** `added`, `duplicate`, `dry_run`, `key`, `bib_file`, `bibtex`, `metadata`, `cite_command`, `existing_key`, `warnings`, `message`, `next_steps[]`.
- **Notes:** blocked in read-only mode unless `dry_run=True`. Escapes `& % # _`, preserves title case with double braces, emits `@misc` + `eprint`/`archivePrefix`/`primaryClass` for arXiv, validates the generated entry before writing. Then cite the key in the text and compile; `validate_bibliography` checks closure.

### `bib_add_entry`
Validate and append one manually supplied BibTeX entry (publisher, Google Scholar, or a book without DOI) to the project's `.bib`. Fails on malformed BibTeX or duplicate key; returns required-field warnings.

- **Parameters:** `bibtex` (required), `project?`, `bib_file?`, `dry_run` (default `false`).
- **Returns:** `added`, `dry_run`, `key`, `bib_file`, `bibtex`, `warnings[]`, `message`, `next_steps[]`.
- **Notes:** blocked in read-only mode unless `dry_run=True`; use `citation_add` for DOI/arXiv imports.

### `bib_list`
List bibliography entries parsed from the project's `.bib` files: key, type, title, authors, year, venue, DOI/arXiv, citation count, and whether each entry is cited.

- **Parameters:** `project?`, `query?` (substring filter), `include_raw` (default `false`), `include_unused` (default `true`), `limit` (default 200).
- **Returns:** `project`, `files[]`, `entries[]`, `count`, `cited_keys[]`, `unused_keys[]`, `malformed[]`, `truncated`, `note`.
- **Notes:** use `validate_bibliography` for full integrity checks.

### `validate_bibliography`
Audit the project bibliography and citation closure: malformed BibTeX, duplicate keys, missing required fields, bad years/DOIs, missing crossref targets, undefined citations, uncited entries, and missing `.bib` files.

- **Parameters:** `project?`, `bib_file?`, `include_info` (default `true`).
- **Returns:** `project`, `bib_files[]`, `ok`, `issues[]` (same issue shape as lint), `entries`, `cited_keys[]`, `missing_cited_keys[]`, `unused_entry_keys[]`, `duplicate_keys[]`, `by_code`, `summary`, `note`.
- **Notes:** the bibliography half of `preflight_paper`; run after `citation_add` or manual `.bib` edits.

### `literature_search`
Search for papers by topic using arXiv + Crossref (`source='auto'`, recommended), or a specific source (`arxiv`, `crossref`, `openalex`). Returns titles, authors, year, venue, DOI/arXiv, and an identifier to pass to `citation_lookup`/`citation_add`.

- **Parameters:** `query` (required), `limit` (default 5; clamped 1–10), `source` (default `auto`; `auto` | `arxiv` | `crossref` | `openalex`).
- **Returns:** `query`, `source`, `sources_used[]`, `items[]` (`title`, `authors`, `year`, `venue`, `doi`, `arxiv_id`, `identifier`, `url`, `abstract`, `source`), `notes`, `warnings`.
- **Notes:** results are unverified candidates and external metadata is untrusted data; verify identifiers before citing. OpenAlex anonymous access is frequently rate-limited (429); set `TECTONIC_MCP_OPENALEX_API_KEY` or `TECTONIC_MCP_CONTACT_EMAIL`. Keep the limit small (3–10). Disabled with `--offline`/`--no-network`.

---

## PDF and SyncTeX

### `pdf_info`
Inspect the latest built PDF (or an explicit project-relative `pdf` path): page count, page sizes, metadata, encryption, file size, and SHA-256.

- **Parameters:** `project?`, `pdf?`.
- **Returns:** `path`, `pages`, `page_width_pt`, `page_height_pt`, `page_sizes`, metadata (`title`, `author`, `subject`, `keywords`, `creator`, `producer`, `created`, `modified`), `encrypted`, `file_size_bytes`, `sha256`, `pdf_version`, `linearized`.
- **Notes:** use to check page limits, paper size (letter vs a4), and build freshness before rendering or submitting.

### `pdf_outline`
Return the PDF bookmark/outline tree (section titles with nesting level and 1-based page numbers).

- **Parameters:** `project?`, `pdf?`.
- **Returns:** `project`, `pdf_path`, `items[]` (`level`, `title`, `page`), `count`, `note`.
- **Notes:** bookmarks depend on the document class/packages (`hyperref` usually emits them); a missing outline is not necessarily an error.

### `pdf_text`
Extract text from the latest PDF (or explicit `pdf` path) by 1-based page range.

- **Parameters:** `project?`, `pdf?`, `start_page` (default 1), `end_page?` (default last page), `layout` (default `false`; preserve visual spacing for tables/columns), `max_chars` (default 60,000; range 500–300,000).
- **Returns:** `page_count`, `start_page` (clamped), `end_page` (clamped), `page_texts[]`, `text`, `chars`, `truncated`, `layout`, `max_chars`.
- **Notes:** good for reading the compiled paper, checking rendered references/citations, and reviewing page by page.

### `pdf_search`
Search the latest PDF for text (literal by default; `regex=True` for patterns) and return page numbers with context snippets.

- **Parameters:** `project?`, `pdf?`, `query` (required non-empty), `case_sensitive` (default `false`), `regex` (default `false`), `max_results` (default 30; 1–200), `context_chars` (default 90; 20–300).
- **Returns:** `query`, `regex`, `case_sensitive`, `page_count`, `matches[]` (`occurrence`, `page`, `matched_text`, `snippet`), `match_count`, `truncated`, `max_results`, `pages_scanned`.
- **Notes:** useful for checking whether a term, citation, section, or `??` marker appears in rendered output.

### `pdf_render`
Render PDF pages to PNG/JPEG images and return them as MCP image content for visual inspection (figures, tables, layout, page fill, overfull boxes).

- **Parameters:** `project?`, `pdf?`, `pages?` (1-based range string like `"1"` or `"2-3,5"`; default page 1), `dpi` (default 144; 50–300), `format` (`png` default | `jpeg`), `max_pages` (default 4; 1–10).
- **Returns:** `project`, `pdf_path`, `dpi`, `format`, `pages[]`, `images[]` (`page`, `path`, `width`, `height`, `bytes`, `mime_type`, `dpi`, `format`), `note`; image content blocks are attached when the client supports them.
- **Notes:** requesting more pages than `max_pages` is an error — call again for another range. Images are saved under `.tectonic-mcp/renders/` and returned inline. Use `dpi=120–160` for review, 200+ for small details. In DSH images reach the model when image input/attachments are enabled; clients without image support still get the saved file paths and structured metadata.

### `pdf_compare`
Compare two builds of the paper textually: page counts, changed pages, text similarity, and a unified diff. By default compares the previous successful build (`.tectonic-mcp/history/previous.pdf`) with the latest build; pass `old_pdf`/`new_pdf` (project-relative) to compare specific PDFs.

- **Parameters:** `project?`, `old_pdf?`, `new_pdf?`, `max_diff_chars` (default 12,000).
- **Returns:** `old_path`, `new_path`, `old_page_count`, `new_page_count`, `pages_added[]`, `pages_removed[]`, `changed_pages[]`, `text_similarity`, `diff`, `diff_truncated`, `identical`, `old_sha256`, `new_sha256`.
- **Notes:** use after revisions to verify what changed and catch accidental page/citation shifts. The "previous" snapshot is taken from the existing PDF at the start of the next build; a failed build does not overwrite it.

### `synctex_lookup`
Map between LaTeX source and PDF positions using the SyncTeX map from the last build.

- **Parameters:** `mode` (default `source`; `source` | `pdf`), `project?`, `file?` (project-relative; default `main.tex`), `line?` (1-based), `page?` (1-based), `x_pt?`, `y_pt?`.
- **Returns:** `mode`, `synctex_path`, `page_width_pt`, `page_height_pt`, `matches[]` (`page`, `file`, `line`, `x_pt`, `y_pt`, `width_pt`, `height_pt`, `depth_pt`, `distance_pt`, `record_type`), `matched_line`, `exact`, `note`.
- **Notes:** `mode="source"` needs `line` (and optionally `file`); `mode="pdf"` needs `page`, `x_pt`, `y_pt`. The map must exist — if the last build was run with `synctex=False` or failed, recompile with `synctex=True`. If no exact source line was typeset, the nearest recorded line is returned with `exact=false`. Coordinates are baselines in PDF points, top-left origin, directly comparable to `pdf_render` output scaled by `72/dpi`. Page positions are top-left origin; use `pdf_info` for page sizes.

---

## Prompts and resources

MCP prompts are optional workflow templates (clients that support prompts surface them as slash commands; **DSH does not support MCP prompts** — use the tools and `tectonic-mcp://guide` instead).

| Prompt | Arguments | Purpose |
|---|---|---|
| `write_section` | `section`, `project?`, `instructions?`, `venue?` | Draft/revise one section using the paper's outline, related sections, and citations. |
| `fix_build` | `project?`, `max_iterations?` | Iteratively compile, read structured diagnostics, fix root causes, recompile. |
| `review_paper` | `project?`, `focus?`, `venue?` | Review the compiled paper (structure, citations, clarity, layout) with PDF evidence. |
| `add_citations` | `project?`, `topic?`, `citation_style?` | Find, import, place, and validate citations for a topic or section. |
| `submission_preflight` | `project?`, `venue?`, `max_pages?`, `max_words?` | Run the preflight gate, fix fails, and report remaining warnings. |

| Resource URI | Name | Contents |
|---|---|---|
| `tectonic-mcp://guide` | `workflow-guide` | Recommended loop, project model, Tectonic facts, editing safety. |
| `tectonic-mcp://templates` | `template-catalog` | Catalog of built-in templates and how to instantiate them. |
| `tectonic-mcp://latex-cheatsheet` | `latex-cheatsheet` | Common LaTeX constructs, symbols, and build-error fixes. |
| `tectonic-mcp://submission-checklist` | `submission-checklist` | Human checklist to pair with `preflight_paper`. |
| `tectonic-mcp://projects` | `projects` | Projects currently discovered under the workspace. |

The server's instructions (sent on initialize) also encode the core loop: orient → read → edit → compile → review → cite → preflight.
