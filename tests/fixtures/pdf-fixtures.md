# PDF test fixtures

These fixtures are committed so that `tests/test_pdf.py` runs fully offline
without Tectonic or network access. They were compiled with the vendored
Tectonic 0.17.0 from the accompanying sources:

| Source | Output | Pages | Bookmarks | Unresolved markers |
| --- | --- | --- | --- | --- |
| [`pdf-sample.tex`](pdf-sample.tex) | `pdf-sample.pdf` | 3 | 10 | 1× `??`, 1× `[?]` on page 1 |
| [`pdf-sample-v2.tex`](pdf-sample-v2.tex) | `pdf-sample-v2.pdf` | 4 | 12 | none |

## What the samples contain

`pdf-sample.tex` is a small US-Letter `article` (11pt, 1in margins) with
`amsmath`, `amssymb`, `booktabs`, and `hyperref` (`hidelinks`). `\hypersetup`
sets PDF `/Title`, `/Author`, and `/Subject` explicitly (Tectonic's hyperref
does not copy `\title`/`\author` into the info dictionary automatically). It has
a title block, abstract, an "Introduction" with a subsection, "Related Work",
"Method" with two subsections (an equation and a `booktabs` table), "Results",
"Discussion", "Conclusion", "Appendix A: Reproducibility Notes", and a two-entry
bibliography. It deliberately contains:

* `Section~\ref{sec:missing}` → extracted as `Section ??` (unresolved reference);
* `\cite{missing}` → extracted as `[?]` (unresolved citation).

Fonts are embedded by Tectonic: Type0 Latin Modern text fonts and Type1
`CMR10`/`CMMI10`/`CMSY10`/`CMSY8`/`CMMI8`/`MSBM10` math fonts (14 distinct
subset-stripped names). Every page is US Letter (612 × 792 pt).

`pdf-sample-v2.tex` is a revised draft of the same paper, used for comparison
and "clean" health tests. Relative to v1 it:

* resolves both markers (`\ref{sec:method}`, adds a `missing` bibliography
  entry for Lamport's LaTeX book);
* adds a sentence in "Results" ("Repeating the run with three random seeds …");
* adds a new section "Additional Experiments" with a table and an
  "Ablation Details" subsection with a second table, pushing the appendix and
  bibliography onto page 4.

## Regenerating

From the repository root (PowerShell; adjust the cache path if your checkout
lives elsewhere). Tectonic writes `pdf-sample.pdf` / `pdf-sample-v2.pdf` next
to the sources; intermediates are not kept by default.

```powershell
$env:TECTONIC_CACHE_DIR = (Join-Path (Get-Location) ".cache\tectonic")
.tools\tectonic\tectonic.exe -X compile --outdir tests\fixtures tests\fixtures\pdf-sample.tex
.tools\tectonic\tectonic.exe -X compile --outdir tests\fixtures tests\fixtures\pdf-sample-v2.tex
```

The first compile may populate the bundle cache; tests never invoke Tectonic.
`--keep-logs` is handy when editing the sources. Creation dates and byte
hashes change on every recompile — the tests derive SHA-256 and sizes from the
committed files at run time rather than asserting hard-coded values.

## What the tests depend on

If you edit the `.tex` sources and recompile, re-run
`.venv\Scripts\python.exe -m pytest tests/test_pdf.py -q` and update
`tests/test_pdf.py` where it asserts fixture-specific structure:

* page counts: 3 (sample) / 4 (v2);
* outline counts: 10 / 12, with the exact v1 `(level, title, page)` list and
  specific v2 additions (`Additional Experiments` level 1 page 2, `Ablation
  Details` level 2 page 3);
* marker locations: `??` and `[?]` each once on page 1 of v1, none in v2;
* text phrases and their pages (e.g. `1 Introduction`, `3.1 Background`,
  `accuracy of 91.4%`, `91.4%`/`92.7%`, `TEXbook`);
* 14 embedded fonts, none missing, with `CMR10` on pages 1–2 and
  `LMRoman10-Regular-Identity-H` on pages 1–3;
* comparison: v1 → v2 has `pages_added == [4]`, `changed_pages == [1, 2, 3]`,
  similarity ≈ 0.79, and a unified diff containing `Additional Experiments`
  and `Repeating the run with three random seeds`.

Page flow (and therefore outline pages and changed-page numbers) can shift if
the content or font bundle changes; update the expectations together with the
fixtures.
