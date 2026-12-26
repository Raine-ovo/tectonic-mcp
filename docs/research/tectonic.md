# Tectonic 0.17.0 — Engine Research for `tectonic-mcp`

> Research task: task-1 (research-tectonic). Hands-on investigation of the bundled Tectonic 0.17.0 binary to define the invocation, diagnostics parser, cache/deploy policy, and template limitations for a Tectonic-oriented LaTeX MCP server.
>
> **Test environment (all observations below unless marked "docs")**
> - Windows 11, PowerShell; workspace `D:\deepseek\mcp`.
> - Binary: `.tools\tectonic\tectonic.exe` (51,538,432 bytes), `tectonic --version` → `Tectonic 0.17.0` (stdout).
> - Cache: `$env:TECTONIC_CACHE_DIR='D:\deepseek\mcp\.cache\tectonic'` — warm default bundle v33 cache.
> - Date of experiments: 2026-12-26. Network to `relay.fullyjustified.net` worked but was **slow/flaky** (frequent TLS/connect timeouts; 18 MB cold fetch took 218 s).
> - All raw artifacts under `.scratch/research-tectonic/` (`cases/<name>/{stdout.txt,stderr.txt,meta.json}`, `matrix-results.json`, `cache-results.json`, `conc-warm.json`, `conc-cold.json`, `tectonic-strings.txt`). Harness scripts: `harness.py`, `run_cases.py`, `run_errors.py`, `run_security.py`, `run_extra.py`, `run_cache.py`, `run_matrix.py`.
>
> "Observed" = produced by the experiments above. "Docs" = published Tectonic documentation/changelog (URLs in §16).

---

## 1. TL;DR — what the server must know

1. **Invoke the classic (V1) CLI or `tectonic -X compile`; both are equivalent for a single file.** Do not use `-X build` (Tectonic.toml project mode, fixed `build/` output, project-pinned bundle). Use:
   ```
   tectonic <root.tex> -o <outdir> --keep-logs -k --synctex --untrusted --color never -C
   ```
   (add `-C` only when the cache is prewarmed; see §4; `--synctex` optional; `-k` required for `.aux`/`.bbl`).
2. **Exit codes are only three values:** `0` success (even with LaTeX warnings, overfull boxes, BibTeX warnings *and* BibTeX errors, and even some shell-escape failures), `1` compile/runtime/IO error, `2` CLI usage error. **Exit 0 does not mean the output is correct**: undefined refs/cites are not surfaced on stdout/stderr at all, and malformed `.bib` exits 0 with a broken bibliography.
3. **To diagnose properly the server must parse the `.log` and `.blg` files**, not just stdout/stderr. `--keep-logs` writes `<outdir>/<base>.log` and `<outdir>/<base>.blg`; `-k` writes `.aux`, `.bbl`, `.out`, `.run.xml`, `-blx.bib`. LaTeX warnings (`LaTeX Warning: Reference ... undefined`, `Citation ... undefined`, `Label ... multiply defined`, `There were undefined references`, `Label(s) may have changed`) are **log-only**; Tectonic's own stderr warnings only cover TeX-engine-emitted warnings such as overfull/underfull.
4. **Tectonic's stderr is a structured diagnostic stream** (`error:`, `warning:`, `caused by:`) with `file:line` enrichment (line only — **no column**), plus a raw engine transcript block on errors. Examples in §5.4. It is noisy on real templates (acmart alone emitted 478 stderr lines / 294 `Requested font` warnings); filter known-benign warnings (§5.7).
5. **BibTeX is built into the binary and works out of the box** (natbib, IEEEtran, acmart, elsarticle, revtex4-2, llncs, plain/plainnat/plainnat bst, biblatex `backend=bibtex`). **Biber is not bundled**: `biblatex` with `backend=biber` fails with `note: Running external tool biber ...` + stderr `error: program not found` (exit 1). No `biber`/`tectonic-biber`/`synctex` executable on PATH. Tectonic 0.17 supports an **external** `biber`/`tectonic-biber` if installed; bundle contains no executable.
6. **Default bundle v33 is a 2.88 GB lazy "indexed tar"**; Tectonic downloads only the files it needs via range requests into `bundles/data/<hash>/` (`note: downloading <file>`). Warm article cache ≈ **42.8 MB**; a cache warmed with all tested classes/packages was **57.5 MB**. Cold hello compile took **217.7 s** (264 downloads, 13.2 MB + 5.1 MB index) on the flaky network; warm compile took **1.3–1.5 s**. **Prewarm the cache** and run offline (`-C`) or at least expect long first runs.
7. **`--only-cached` does not guarantee zero network on a cold cache**: with no index, it still tries `https://relay.fullyjustified.net/default_bundle_v33.tar.index.gz` and fails after ~13 s. With the index present but a needed file absent, `-C` fails fast as a normal "file not found" LaTeX error.
8. **SyncTeX works** (`--synctex` → `<outdir>/<base>.synctex.gz`, gzip'd ASCII v1, absolute `Input:` paths, standard node records, coordinates in sp with top-left origin — see §7). Pure-Python forward lookup is easy; inverse lookup needs a box-tree walk. **Never combine `--synctex` with `-Z deterministic-mode`** (it rewrites input paths to `texput`, breaking the map).
9. **Templates:** out of the box: `article`, `IEEEtran`, `acmart`, `elsarticle`, `revtex4-2`, `llncs`, plus `amsmath`, `booktabs`, `graphicx`, `tikz`/`pgf`, `algorithm2e`, `natbib`, `biblatex`, `hyperref`, `xcolor`, `subcaption`, `microtype`, `fontspec`, `siunitx`. **Not in bundle:** `aaai.sty`/`aaai24.sty` (only `aaai-named.bst`), `neurips.sty`/`neurips_2024.sty`/`neurips.cls`. Local project `.sty`/`.cls` files **do** work, so vendor NeurIPS/AAAI style files next to `main.tex`.
10. **Security:** `--untrusted` (or `TECTONIC_UNTRUSTED_MODE=1`) disables shell escape and `-Z search-path`, but **does not restrict filesystem reads** (absolute and `../` `\input` still work, with a warning). Run Tectonic in a per-request temp workdir, under OS-level isolation (container/non-root), and never enable `-Z shell-escape` by default; shell escape is off by default and `\input{|"..."}` is unimplemented.
11. **Reproducibility:** default PDFs differ byte-for-byte between runs (trailer `/ID` + font unique tags). Set `SOURCE_DATE_EPOCH` for byte-identical output; `-Z deterministic-mode` also works but breaks SyncTeX and changes layout/output. Default page size is **letter**; override with `-Z paper-size=a4` (or `210mm,297mm`, `a5`).
12. **Fonts:** use **file names** (`\setmainfont{lmroman10-regular.otf}`) for bundle fonts on this Windows setup; fontspec family-name lookup (`\setmainfont{Latin Modern Roman}`) fails (`Package fontspec Error: The font "Latin Modern Roman" cannot be found.`), and font lookup scans `C:/WINDOWS/fonts` producing `warning: accessing absolute path ...` lines. A harmless `Fontconfig error: Cannot load default config file: No such file: (null)` is printed to stderr on every Windows run.

---

## 2. CLI surface: classic (V1) vs `-X` (V2)

`tectonic --help` (observed):

```
Process a (La)TeX document

Usage: tectonic.exe [OPTIONS] <INPUT>

Arguments:
  <INPUT>  The file to process, or "-" to process the standard input stream

Options:
  -X                                Use experimental V2 interface (see `tectonic -X --help`)
  -c, --chatter <CHATTER_LEVEL>     How much chatter to print when running [default: default]
      --color <CLI_COLOR>           Enable/disable colorful log output [default: auto] [possible values: always, auto, never]
  -f, --format <path>               The name of the "format" file used to initialize the TeX engine [default: latex]
  -b, --bundle <BUNDLE>             Use this URL or path to find resource files instead of the default
  -C, --only-cached                 Use only resource files cached locally
      --outfmt <format>             The kind of output to generate [default: pdf]
      --makefile-rules <dest_path>  Write Makefile-format rules expressing the dependencies of this run to <dest_path>
      --pass <PASS>                 Which engines to run [default: default]
  -r, --reruns <count>              Rerun the TeX engine exactly this many times after the first
  -k, --keep-intermediates          Keep the intermediate files generated during processing
      --keep-logs                   Keep the log files generated during processing
      --synctex                     Generate SyncTeX data
      --hide <hide_path>            Tell the engine that no file at <hide_path> exists, if it tries to read it
  -p, --print                       Print the engine's chatter during processing
  -o, --outdir <outdir>             The directory in which to place output files [default: the directory containing <input>]
      --untrusted                   Input is untrusted -- disable all known-insecure features
  -Z <option>                       Unstable options. Pass -Zhelp to show a list
  -h, --help                        Print help
  -V, --version                     Print version
```

### 2.1 `-X` interface (observed `tectonic -X --help`)

```
Usage: tectonic -X [OPTIONS] <COMMAND>

Commands:
  build    Build a document
  bundle   Commands relating to this document's TeX file bundle
  compile  Run a standalone (La)TeX compilation
  dump     Run a partial compilation and output an intermediate file
  new      Create a new document project
  init     Initializes a new document in the current directory
  show     Display various useful pieces of information
  watch    Watch input files and execute commands on change
```

- `-X compile <INPUT>` has the same options as classic **plus** the `note: "version 2" Tectonic command-line interface activated` line on stdout (observed). Options identical: `-o`, `--keep-logs`, `-k`, `--synctex`, `--untrusted`, `-C`, `--outfmt`, `--pass`, `-r`, `-p`, `-b`, `-f`, `--hide`, `--makefile-rules`, `-Z`.
- `-X build` takes no `<INPUT>` and **no `-o`**; it reads `Tectonic.toml` in the cwd (or parent workspace) and writes to `build/<output-name>/`. Observed in `.scratch/research-tectonic/proj-new`:
  ```
  $ tectonic -X new .
  note: "version 2" Tectonic command-line interface activated
  note: creating new document in directory `.`
  ```
  Generated `Tectonic.toml`:
  ```toml
  [doc]
  name = "proj-new"
  bundle = "https://data1b.fullyjustified.net/tlextras-2022.0r0.tar"

  [[output]]
  name = "default"
  type = "pdf"
  inputs = [
      "_preamble.tex",
      "index.tex",
      "_postamble.tex",
  ]
  ```
  and `src/{_preamble.tex,index.tex,_postamble.tex}`. `tectonic -X build` wrote `build/default/default.pdf` and reran because `"default.aux" changed`. (The `tlextras-2022.0r0.tar` URL currently returns HTTP 200 with the **same** `content-length: 2881562112` and same ETag as `default_bundle_v33.tar`; do not rely on this.)
- `-X show user-cache-dir` prints `<cache-root>\bundles`, e.g. with env set: `D:\deepseek\mcp\.cache\tectonic\bundles`; without env: `C:\Users\ASUS\AppData\Local\TectonicProject\Tectonic\cache\bundles`. So the default cache **root** on Windows is `%LOCALAPPDATA%\TectonicProject\Tectonic\cache`.
- `-X bundle search/cat/create` was **not usable in this binary**: observed `error: no internal or external subcommand 'bundle' is available (install 'tectonic-bundle'?)` (exit 1). Not needed for the server; bundle contents were inspected by parsing the cached index file instead (§4.2).
- `-X dump`, `-X watch` were not evaluated; not recommended for server use.
- `-X new`/`init`/`watch` are project scaffolding/tooling; skip.

**Recommendation:** use classic V1 or `-X compile`; treat `-X` only as an alternate spelling. Build the invocation from explicit args (avoid `-X build` and `Tectonic.toml`).

### 2.2 Accepted values of enum-ish flags (observed)

| Flag | Accepted (observed) | Rejected (exit 2) |
|---|---|---|
| `-c/--chatter` | `default`, `minimal` | `normal`, `verbose`, `full`, `none`, `quiet` → `error: invalid value '...' for '--chatter <CHATTER_LEVEL>': unsupported or unknown chatter level` |
| `--outfmt` | `pdf`, `xdv`, `aux`, `html`, `fmt` | `log`, `synctex`, `bbl`, `spx` → `error: invalid value '...' for '--outfmt <format>': unsupported or unknown format` |
| `--pass` | `default`, `tex`, `bibtex_first` | `bibtex`, `biber`, `latex`, `none` → `error: invalid value '...' for '--pass <PASS>': unsupported or unknown pass setting` |
| `--color` | `always`, `auto`, `never` | — |

Notes:
- `--outfmt fmt` is accepted but is a format-generation mode, not document output: it tried to compile `main.tex` as a format source and failed (`main.tex:1: Undefined control sequence`). Do not use.
- `--outfmt html` ran `spx2html`, wrote the `.otf` fonts into the outdir and no HTML file was observed (`note: Skipped writing 1 intermediate files`); stderr had `warning: non-empty content left at the end without an explicit 'emit' in HTML output`. Experimental; do not use for papers.
- `--outfmt xdv` writes only `.xdv`; `--outfmt aux` writes only `.aux`; both still ran TeX twice.
- `-c minimal` → **stdout empty** (0 bytes) but stderr still carries warnings/errors and the fontconfig line†. `-c default` prints `note:` progress lines. No `full` chatter exists in 0.17.
- `--color always` quirk: the `note: ` / `warning: ` / `error: ` labels are dropped from stdout `note:` lines (e.g. `Running TeX ...`, `Writing ...`), while stderr keeps `error:`/`warning:`. With `--color never` or `auto` (non-TTY capture) the prefixes are present. **Always pass `--color never`** to keep a stable grammar.
- The Tectonic book lists `--outfmt` possible values as `pdf, html, xdv, aux, fmt` and `--pass` as `default, tex, bibtex_first` ([V1 CLI reference](https://tectonic-typesetting.github.io/book/latest/ref/v1cli.html)); observed values match.

† On Windows every invocation emitted on stderr: `Fontconfig error: Cannot load default config file: No such file: (null)`. Harmless; filter it.

### 2.3 Unstable `-Z` options (observed `tectonic -Zhelp`)

```
    -Z help                     List all unstable options
    -Z continue-on-errors       Keep compiling even when severe errors occur
    -Z min-crossrefs=<num>      Equivalent to bibtex's -min-crossrefs flag - "include after <num>
                                    crossrefs" [default: 2]
    -Z paper-size=<spec>        Change the initial paper size [default: letter]
    -Z search-path=<path>       Also look in <path> for files (unless --untrusted has been specified),
                                    like TEXINPUTS. Can be specified multiple times.
    -Z shell-escape             Enable \write18 (unless --untrusted has been specified)
    -Z shell-escape-cwd=<path>  Working directory to use for \write18. Use $(pwd) for same behaviour as
                                    most other engines (e.g. for relative paths in \inputminted).
                                    Implies -Z shell-escape
    -Z deterministic-mode       Force a deterministic build environment. Note that setting
                                    `SOURCE_DATE_EPOCH` is usually sufficient for reproducible builds,
                                    and this option makes some extra functionality trade-offs.
                                    Specifically, deterministic mode breaks SyncTeX's auxiliary files
                                    as they include and rely on absolute file paths
```

Observed specifics:
- `-Z paper-size=...`: valid `letter`, `a4`, `a5`, and explicit dimensions `210mm,297mm`. Bogus value fails inside `xdvipdfmx`: `error: the xdvipdfmx engine had an unrecoverable error` / `caused by: Unrecognized paper format: bogus` (exit 1). PDF page sizes (decoded `/MediaBox`): letter `0 0 612 792`, a4 `0 0 595.28 841.89`, a5 `0 0 419.53 595.28`, `210mm,297mm` → `0 0 595.28 841.89`.
- `-Z continue-on-errors`: errors still print on stderr, but exit becomes **0**, a PDF is produced, and stderr ends with `warning: errors were issued by the TeX engine, but were ignored; use --print and/or --keep-logs for details.` Errors are duplicated per pass (e.g. 2× `error: main.tex:3: Undefined control sequence`). Do **not** use for the server's default path; it masks errors.
- `-Z search-path=<dir>`: works (loaded `extra/from-search-path.tex`); with `--untrusted` ignored: stderr `warning: Extra search path(s) ignored due to security`, then missing-file error.
- `-Z shell-escape`, `-Z shell-escape-cwd=<abs path>`, `-Z deterministic-mode`: see §7 and §9.
- `-Z min-crossrefs`: untested.

### 2.4 Exit codes (observed)

| Code | Meaning | Examples |
|---|---|---|
| `0` | Tectonic completed; PDF (or requested output) written; may still contain LaTeX warnings, undefined refs/cites, overfull boxes, BibTeX warnings **and errors**, shell-escape command failures | `cli-basic-*`, `warn-*`, `cite-*`, `sec-shell-enabled` (had `error: failed to execute the shell-escape command ...` yet exit 0) |
| `1` | Compile/runtime/IO failure: TeX/BibTeX/xdvipdfmx unrecoverable error, missing input, missing class/package, format/index unavailable, biber not found, missing outdir, bad `-Z paper-size`, invalid root | `err-*`, `fatal-*`, `matrix-neurips-*`, `matrix-aaai-*`, `matrix-pkg-biblatex-biber`, `cache-offline-empty`, `err-outdir-missing-real` |
| `2` | CLI parsing error (clap): unknown flag, missing `<INPUT>`, bad enum value | `err-bad-flag`, `err-no-args`, `legacy-web-bundle`, invalid `-c`/`--outfmt`/`--pass` values |

No other codes were observed. Tectonic has **no built-in timeout**; the server must enforce wall-clock limits and kill the process tree. Network retries (3 attempts per fetch) can make a cold compile run for minutes; see §4.4.

### 2.5 stdout / stderr contract and `-p`

- `note:` progress lines go to **stdout** by default (`Running TeX ...`, `Running BibTeX on main.aux ...`, `Running xdvipdfmx ...`, `Writing \`out\main.pdf\` (10.6455078125 KiB)`, `downloading <file>`, `Skipped writing N intermediate files (use --keep-intermediates to keep them)`, etc.).
- `error:` and `warning:` lines go to **stderr**. `caused by:` continuation lines go to stderr.
- Raw engine transcript:
  - Default (no `-p`): on **error**, Tectonic repeats the engine transcript on **stderr** between 79-character `=` lines:
    ```
    error: main.tex:3: Undefined control sequence
    error: something bad happened inside XeTeX; its output follows:

    ===============================================================================
    (main.tex
    ...
    Transcript written on main.log.
    ===============================================================================
    error: the XeTeX engine had an unrecoverable error
    caused by: halted on potentially-recoverable error as specified
    ```
  - With `-p/--print`: the raw transcript is emitted on **stdout** as it runs, interleaved with `note:` lines; on error stderr then says `error: something bad happened inside XeTeX, but no output was logged` instead of the `=` block (observed in `err-undefined-cs-print`, `err-missing-input-print`). Warnings like overfull are then printed twice (raw + `warning:` line).
  - `-p` is useful for debugging, not as the primary source of truth (interleaving, no clean framing). Use `--keep-logs` and parse the log.
- `--color never` is required for stable prefixes. Also note stderr from native code (Fontconfig, cmd.exe for shell escape, localized OS error strings) is interleaved with Tectonic's own diagnostics; decode as UTF-8 with replacement (observed OS error text rendered as mojibake under PowerShell's GBK console, the bytes are UTF-8).

### 2.6 Reruns and passes (observed)

- Default (`--pass default`, no `-r`): Tectonic runs TeX, then **auto-reruns** while aux/out/run.xml changes or BibTeX ran. A hello article ran **2 passes** (`note: Rerunning TeX because "main.aux" changed ...`), a BibTeX doc ran TeX → BibTeX → TeX → TeX, elsarticle produced 3 TeX passes (3 identical overfull warnings on stderr). `-Z continue-on-errors` examples also reran.
- `-r N`: forces **exactly N** additional reruns; observed:
  - `-r 0`: 1 TeX pass (`Running TeX ...` then `Running xdvipdfmx ...`); no auto-rerun; log still contains `LaTeX Warning: Label(s) may have changed. Rerun to get cross-references right.`
  - `-r 1`: `Rerunning TeX because I was told to ...` once (2 passes total).
  - `-r 3`: 3 forced reruns (4 passes total), each with `Rerunning TeX because I was told to ...`.
- `--pass tex`: runs only the TeX engine (no xdvipdfmx); output was `out-pass-tex\main.xdv` (0.75 s) — useful only for diagnostics/speed tests.
- `--pass bibtex_first`: runs BibTeX first, then (apparently) stops; on a document with no `.aux` it failed with the BibTeX fatal-error block (§5.4) — not useful for the server.
- **Recommendation:** leave `--pass`/`-r` unset so Tectonic converges refs/bibliography automatically. Do not add forced reruns (at best redundant; at worst extra time). For an optional fast syntax-only mode, `--pass tex` or `-r 0` can be used, but diagnostics must be interpreted accordingly (`undefined references`/`Label(s) may have changed` in that mode do not mean failure).

### 2.7 stdin

- `tectonic - -o out --keep-logs -k --synctex` works; stdout begins `note: reading from standard input; outputs will appear under the base name "texput"`, and writes `texput.pdf`, `texput.log`, `texput.aux`, `texput.synctex.gz` (observed).
- **Recommendation:** do not use stdin for the server; write the document to a real file in the request workdir so `file:line` diagnostics, relative `\input`, SyncTeX, and root-name-based outputs are meaningful. (stdin is only safe for self-contained snippets.)

### 2.8 `--outdir` must already exist

```
$ tectonic main.tex -o no-such-dir-xyz
# exit 1
stderr: error: output directory "no-such-dir-xyz" does not exist
```
`err-outdir-missing-real`. Create the outdir before spawning.

### 2.9 Recommended stable invocations

```powershell
# Normal compile for the MCP server (prewarmed cache, offline, untrusted)
tectonic.exe "<root.tex>" -o "<outdir>" --keep-logs -k --synctex --untrusted --color never -C
# Optional: stable timestamps / reproducible PDFs
$env:SOURCE_DATE_EPOCH = "<unix seconds>"
# Fast syntax check only (no PDF, no auto-rerun)
tectonic.exe "<root.tex>" -o "<outdir>" --pass tex --keep-logs --untrusted --color never -C
# Cold / online first run (prewarm): drop -C; keep the rest
tectonic.exe "<root.tex>" -o "<outdir>" --keep-logs -k --synctex --untrusted --color never
```

- `-C` when cache is prewarmed; omit only for prewarm/online builds. `-C` on an index-less cache still touches the network and fails after retries (§4.3).
- Keep `-k` (needed for `.aux`/`.bbl`/`.out`; useful for resolved-citation checks and template debugging) and `--keep-logs` (needed for `.log`/`.blg`).
- Keep `--synctex` if the server exposes forward/inverse lookup; otherwise drop it to save ~0.5–1 KB.
- Do not pass `-p`, `--color always`, `-Z continue-on-errors`, `-Z deterministic-mode`, `-Z shell-escape` (default).
- Use the **classic** CLI (or `-X compile`); if using `-X`, tolerate/ignore the leading `note: "version 2" ...` line.
- The input path should be absolute or relative to a cwd set to the project root; `<outdir>` must exist.

---

## 3. Tectonic.toml / project mode (for completeness)

`-X new`/`init` scaffold a project; `-X build` builds all `[[output]]` targets to `build/<name>/`. Observed keys in generated file: `[doc] name`, `bundle`; `[[output]] name`, `type`, `inputs` (list of files/inline docs). Changelog 0.16.0 adds `inputs` forms, `synctex` key, `extra_paths`, `[metadata]` (0.15). `build` output is **fixed** under `build/`; there is no `-o`. `tectonic -X new` pinned a `tlextras-2022.0r0.tar` bundle; relying on Tectonic.toml would make bundle selection implicit. **For the server, avoid project mode**; if a user project already has a `Tectonic.toml`, prefer explicit `tectonic -X compile src/index.tex -o ...` or ask which output target/inputs to concatenate (the server can read the TOML itself and concatenate `inputs`, or simply compile the target root file).

Reference: [Tectonic book — Tectonic.toml](https://tectonic-typesetting.github.io/book/latest/ref/tectonic-toml.html), [V2 CLI](https://tectonic-typesetting.github.io/book/latest/ref/v2cli.html).

---

## 4. Cache & bundle behavior

### 4.1 Locations and layout

- Default cache root (Windows, observed via `-X show user-cache-dir`): `C:\Users\ASUS\AppData\Local\TectonicProject\Tectonic\cache`; bundles under `<root>\bundles`, formats under `<root>\formats`.
- `TECTONIC_CACHE_DIR` overrides the **root** (observed: `TECTONIC_CACHE_DIR=D:\deepseek\mcp\.cache\tectonic` → bundles at `D:\deepseek\mcp\.cache\tectonic\bundles`). The server should always set `TECTONIC_CACHE_DIR` explicitly.
- Linux/macOS default was not tested on this host; Tectonic uses platform cache dirs (`Unable to find standard directories for platform` string in binary). Always set `TECTONIC_CACHE_DIR` in Docker/Linux.
- Layout:
  ```
  <cache>/bundles/hashes/<url-encoded-bundle-url>           # text: bundle content hash (65 bytes)
  <cache>/bundles/hashes/<url-encoded-bundle-url>.lock      # unix timestamp, e.g. 1798273566
  <cache>/bundles/data/<hash>/                              # extracted on-demand bundle files
  <cache>/bundles/data/<hash>.index                         # text index (5,143,485 bytes)
  <cache>/bundles/data/<url-encoded-url>.prefetch           # list of files to prefetch
  <cache>/formats/<hash>-latex-33.fmt                       # generated format (24,451,466 bytes)
  ```
- `bundles/hashes/https,58,,47,,47,relay.fullyjustified.net,47,default_bundle_v33.tar` contained `6ffe055852f8faf66c0acbe1a7fb27f87b869a90bad1204f3bf4d9683f597c7c`; the `.lock` contained `1798273566`.
- Index format (plain text): header `SVNREV 512 6`, `GITHASH 1536 41`, then lines `<filename> <offset> <length>` for every file. **134,978 files**, total uncompressed tar **2,777.2 MB** (max offset 2,881,560,640).
- Default bundle URL: `https://relay.fullyjustified.net/default_bundle_v33.tar` (from binary strings + observed `.prefetch`/`.lock` names; [Tectonic docs how-to](https://github.com/tectonic-typesetting/tectonic/blob/release/docs/src/howto/build-tectonic/bundle-default-config.md) confirms `_v33` is the bundle format version). `HEAD` (Node fetch): `HTTP 200`, `content-length: 2881562112`, ETag `"d05e3fe386482141bf5a66dec029ef49-275"`, last-modified 2026-08-26.
- Index fetched from `https://relay.fullyjustified.net/default_bundle_v33.tar.index.gz` when missing (observed in `cache-offline-empty` error). 0.17 changed bundle caching to re-check remote **once per week** (#1363) and prefetches index entries **concurrently** (#1379).
- `TECTONIC_PREFETCH_CONCURRENCY` env var exists in the binary (controls prefetch parallelism; default not measured).

### 4.2 Bundle contents (from index; verified with compiles in §10)

- Counts: `article.cls`, `IEEEtran.cls`, `acmart.cls`, `elsarticle.cls`, `revtex4-2.cls`, `llncs.cls`, `tikz.sty`/`pgf.sty`, `biblatex.sty`, `natbib.sty`, `algorithm2e.sty`, `booktabs.sty`, `subcaption.sty`, `microtype.sty`, `xcolor.sty`, `hyperref.sty`, `amsmath.sty`, `graphicx.sty`, `fontspec.sty`, `siunitx.sty` are **present**.
- BibTeX styles: `IEEEtran.bst`, `ACM-Reference-Format.bst`, `elsarticle-num.bst`, `apsrev4-2.bst`, `splncs04.bst`, `plain.bst`, `plainnat.bst`, `aaai-named.bst`, `biblatex.bst`, etc. present.
- **Absent:** any `biber*` executable, `synctex*`, `tectonic-bundle`; `aaai.sty`, `aaai24.sty`, `aaai24.cls`; `neurips*.sty`, `neurips.cls`, `neurips_2024*`. No filenames contain `/` (flat namespace).

### 4.3 Cold / warm / offline matrix (observed)

| Scenario | Command | Result | Time | Notes |
|---|---|---|---|---|
| Cold first run (empty cache, online) | `main.tex -o out` | **exit 0** | **217.68 s** | 264 downloads; cache after: 13.23 MB bundle data + 5.14 MB index + 24.45 MB format = **42.83 MB**, 269 files |
| Warm second run | same | exit 0 | **1.44 s** | 0 downloads |
| Warm offline | `-C` | exit 0 | **1.42 s** | stdout `note: using only cached resource files` |
| Warm offline (existing warm cache) | `-C` | exit 0 | **1.37 s** | no network |
| Offline, empty cache | `-C` | **exit 1** | 13.32 s | still tries `...tar.index.gz`; error below |
| Offline, partial cache (index + files, `article.cls`/`lmroman10-regular.otf` removed) | `-C` | **exit 1** | 0.33 s | no network attempted; fails as LaTeX missing file |

Cold-start stdout (trimmed; shows format generation + per-file downloads):
```
note: generating format "latex"
note: downloading xelatex.ini
note: downloading latex.ltx
...
note: Running TeX ...
note: downloading article.cls
note: downloading size10.clo
note: downloading lmroman10-regular.otf
...
note: Rerunning TeX because "main.aux" changed ...
note: Running xdvipdfmx ...
note: Writing `out-c-conccold0\main.pdf` (10.6455078125 KiB)
note: Skipped writing 1 intermediate files (use --keep-intermediates to keep them)
```

Offline-empty error (full):
```
stdout: note: using only cached resource files
stderr:
error: could not open format file latex
caused by: while getting index reader
caused by: error sending request for url (https://relay.fullyjustified.net/default_bundle_v33.tar.index.gz)
caused by: client error (Connect)
caused by: tls handshake eof
```
Offline-partial error:
```
error: main.tex:2: ! LaTeX Error: File `article.cls' not found.
error: something bad happened inside XeTeX; its output follows:
===============================================================================
(main.tex
LaTeX2e <2021-11-15> patch level 1
...
! ! LaTeX Error: File `article.cls' not found..
...
===============================================================================
error: the XeTeX engine had an unrecoverable error
caused by: halted on potentially-recoverable error as specified
```
(Note the reported line `main.tex:2` for a missing class declared on line 1 in this fixture — missing-class line attribution is imprecise; don't over-trust it.)

### 4.4 Network behavior, retries, and cold-start timing

- Per-file downloads are lazy range fetches from the 2.88 GB tar; stdout logs each as `note: downloading <name>`.
- Failures retry 3 times; stderr:
  ```
  warning: failure fetching "IEEEtran.cls" from network (1/3)
  caused by: error sending request for url (https://relay.fullyjustified.net/default_bundle_v33.tar)
  caused by: operation timed out
  ```
  or `caused by: client error (Connect)` / `caused by: tls handshake eof` (seen for `fontspec.sty`). The run can still succeed after retries (both examples did, after ~25–38 s).
- Cold hello: 217.7 s for 264 files (13.2 MB) — this environment's network is the bottleneck, not Tectonic. A 4-file template added 37 s of retries (`matrix-IEEEtran`). **Never rely on a cold compile at request time**; prewarm during build/install and run with `-C`.

### 4.5 Concurrency / locks (observed)

- **Warm cache, 4 parallel compiles** (same cache, different outdirs): all exit 0; wall **1.58 s** (`conc-warm.json`). No corruption.
- **Cold cache, 2 parallel compiles** (same fresh cache): both exit 0, wall **215.32 s** (`conc-cold.json`); both ran `note: generating format "latex"` and both downloaded overlapping file sets concurrently (duplicate work), and both produced correct PDFs. The `.lock` file exists in `bundles/hashes/` but does **not** serialize whole compiles or format generation; format generation races are tolerated in this test (both wrote/used the format), but duplicated downloads are slow.
- **Policy:** prewarm the cache once (single process) and run compiles in parallel against the warm cache; optionally serialize only the first warm-up/build, or use a per-process copy of the cache for cold runs. Avoid `-C` with an index-less read-only cache.
- Separate `outdir`s per compile are mandatory (all experiments used distinct outdirs).

### 4.6 What to mount in Docker / deployment cache policy

- Mount a persistent cache directory at e.g. `/var/cache/tectonic` and set `TECTONIC_CACHE_DIR=/var/cache/tectonic`; mount the project read-only at `/work/project`; give each request a writable workdir + outdir.
- **Prewarm at image build time** by compiling sample documents for the templates you promise (at minimum article; ideally IEEEtran, acmart, elsarticle, revtex4-2, llncs, natbib/bibtex, tikz, biblatex-bibtex). Measured cache sizes:
  - article hello: **42.8 MB** total.
  - article + IEEEtran + acmart + elsarticle + revtex4-2 + llncs + all tested packages (tikz, siunitx, algorithm2e, microtype, subcaption, fontspec, biblatex-bibtex, natbib) + local tests: **57.5 MB** total (541 bundle files, 27.9 MB data + 5.1 MB index + 24.5 MB format).
  So a ~60–80 MB image layer buys offline support for all tested templates. Cache grows only when new packages/fonts are referenced.
- Keep the cache **writable** at runtime (locks/timestamps and any uncached file); with `-C` and everything present it is not expected to write, but this was not tested read-only.
- **Runtime offline mode:** `-C`; on a cache miss the compile fails with a normal LaTeX missing-file error (partial cache) or an index error (no index at all) — surface that as "cache miss / template needs more files; prewarm with network".
- **Runtime online fallback (optional):** if `-C` fails due to a missing resource and policy allows network, retry once without `-C` with a long timeout (≥300 s), then never again per request. Record `note: downloading ...` lines so the server can log what was fetched for future prewarming.
- **`-b` / custom bundle:** not tested with a local path; 0.16 changelog says tar/zip bundles still work; `-b` accepts URL or path. A fully downloaded 2.88 GB bundle is not an attractive image layer; the prewarmed incremental cache is the right model. Optionally pin the bundle URL explicitly with `-b https://relay.fullyjustified.net/default_bundle_v33.tar` to avoid future default-bundle changes (v34 etc.) breaking a prewarmed cache — note the cache is keyed by URL+hash, so changing the default bundle would trigger a new cold fetch.
- **Version pinning of the binary and cache together:** the format cache is keyed by `<bundle-hash>-latex-33.fmt`; bundle format version `v33` is tied to Tectonic ≥0.16. Pin both the binary (0.17.0) and the prewarmed cache in the same image.

---

## 5. Outputs and diagnostics

### 5.1 Artifact matrix (observed; `article` hello, and BibTeX doc)

| Flags | Files in outdir | Notes |
|---|---|---|
| none | `main.pdf` | stdout: `note: Skipped writing 1 intermediate files (use --keep-intermediates to keep them)`; `.log`/`.aux` not kept |
| `--keep-logs` | `main.pdf`, `main.log` (+ `main.blg` for BibTeX docs) | `.aux`/`.bbl` still skipped (`Skipped writing 1/2 intermediate files`) |
| `-k` | `main.pdf`, `main.aux` (+ `main.bbl` for BibTeX) | `.log`/`.blg` not kept |
| `--keep-logs -k` | `main.pdf`, `main.log`, `main.aux`, `main.bbl`, `main.blg`; classes add `main.out`; biblatex-bibtex adds `main.run.xml`, `main-blx.bib` | Full diagnostics set — recommended |
| `--keep-logs -k --synctex` | above + `main.synctex.gz` | SyncTeX map |
| `--synctex` only | `main.pdf`, `main.synctex.gz` | `.log` still optional |
| `--outfmt xdv` | `main.xdv` | no PDF |
| `--outfmt aux` | `main.aux` | no PDF |
| `--outfmt html` | `lmroman*.otf` in outdir; no html observed | experimental; not for papers |
| `--outfmt fmt` | — | format-generation mode; failed on a normal doc |
| stdin `-` | `texput.pdf`, `texput.log`, `texput.aux`, `texput.synctex.gz` | base name `texput` |

- Default output dir = directory containing input; `-o` must exist.
- Log path = `<outdir>/<base>.log`; BibTeX log = `<outdir>/<base>.blg`; BBL = `<outdir>/<base>.bbl`; SyncTeX = `<outdir>/<base>.synctex.gz`; aux = `<outdir>/<base>.aux`.
- `.log` is written **even when compilation fails** (with `--keep-logs`) — e.g. `err-undefined-cs-default` produced `out\main.log` (2.09 KiB) before the error.
- `note: Not writing \`main.spl\`: it would be empty.` (elsarticle) and `Note: Not writing \`mainNotes.bib\`: it would be empty.` (revtex) show that some template-requested files are suppressed when empty.
- `--outfmt aux`/`xdv` still run TeX twice (auto-rerun) and print `Skipped writing 1 intermediate files` unless `-k`.

### 5.2 stdout `note:` lines (observed vocabulary)

```
note: "version 2" Tectonic command-line interface activated
note: using only cached resource files
note: reading from standard input; outputs will appear under the base name "texput"
note: generating format "latex"
note: downloading <filename>
note: Running TeX ...
note: Rerunning TeX because "main.aux" changed ...
note: Rerunning TeX because bibtex was run ...
note: Rerunning TeX because "main.run.xml" changed ...
note: Rerunning TeX because "main.out" changed ...
note: Rerunning TeX because I was told to ...
note: Running BibTeX on main.aux ...
note: Running external tool biber ...
note: Running xdvipdfmx ...
note: Running spx2html ...
note: running shell command: `<cmd>`
note: Writing `out\main.pdf` (10.6455078125 KiB)
note: Skipped writing N intermediate files (use --keep-intermediates to keep them)
note: Not writing `main.spl`: it would be empty.
note: warnings were issued by BibTeX; use --print and/or --keep-logs for details.
note: creating new document in directory `.`
```
- Sizes in `Writing` are in KiB with float formatting; paths use the platform separator (`out\main.pdf` on Windows).
- `--chatter minimal` suppresses all of these (stdout empty); errors/warnings still appear on stderr.
- With `--color always`, the `note: ` prefixes disappear — another reason to use `--color never`.

### 5.3 Diagnostic grammar (stderr, default `--color never`)

Top-level lines start with one of:
- `error: <message>` or `error: <file>:<line>: <message>` (no column ever observed)
- `warning: <message>` or `warning: <file>:<line>: <message>`
- `caused by: <message>` (continuation of the preceding error/warning)
- `note: ...`? (notes go to stdout; occasional note-like line in stderr not observed)
- raw native output (Fontconfig, cmd.exe, OS errors) interleaved
- the `====` transcript block (only after `error: something bad happened inside XeTeX; its output follows:` or BibTeX/xdvipdfmx variants)

Continuation lines **without** a prefix belong to the preceding diagnostic. Example (`err-bad-env-default`):
```
error: main.tex:5: LaTeX Error: \begin{itemize} on input line 3 ended by \end{document}.

See the LaTeX manual or LaTeX Companion for explanation.
Type  H <return>  for immediate help
error: something bad happened inside XeTeX; its output follows:
...
```
The LaTeX explanation lines are not prefixed; a parser must attach unprefixed stderr lines to the open diagnostic until the next `^(error|warning|caused by):` or blank/block boundary. Same for multi-line warning messages:
```
warning: algorithm2e.sty:284: 
Invalid UTF-8 byte or sequence at line 284 replaced by U+FFFD.
```
```
warning: main.tex:6: 
Requested font "MinLibReg-ot1" at 7.3pt
warning: main.tex:6:  -> MinLibReg-ot1
```
So `warning: <file>:<line>:` may be followed by the actual message on the next line.

**File:line enrichment:** Tectonic parses the engine log and emits `error: <file>:<line>: <message>` / `warning: <file>:<line>: <message>` for messages it can attribute. There is **no column** in any observed diagnostic (searched all captures). Not every error is enriched: unmatched-brace produced `error: !File ended while scanning use of \textbf ` with no `file:line`, and top-level/setup errors (`could not open format`, `program not found`, `output directory ... does not exist`, clap errors) have no location.

When `-p` is used, error enrichment still appears, but the raw transcript is printed on stdout and stderr says `error: something bad happened inside XeTeX, but no output was logged` instead of the `=` block.

### 5.4 Exact observed snippets by category

All from `cases/<name>/{stdout,stderr,out/main.log}` unless noted. `[...]` marks omitted lines.

#### (a) Undefined control sequence — exit 1 (`err-undefined-cs-default`)

stdout:
```
note: Running TeX ...
note: Writing `out\main.log` (2.087890625 KiB)
```
stderr:
```
Fontconfig error: Cannot load default config file: No such file: (null)
error: main.tex:3: Undefined control sequence
error: something bad happened inside XeTeX; its output follows:

===============================================================================
(main.tex
LaTeX2e <2021-11-15> patch level 1
L3 programming layer <2022-02-24> (article.cls
Document Class: article 2021/10/04 v1.4n Standard LaTeX document class
(size10.clo)) (l3backend-xetex.def)
No file main.aux.
(ts1cmr.fd)
! Undefined control sequence.
l.3 Before \undefinedmacro
                          {foo} after.
No pages of output.
Transcript written on main.log.
===============================================================================
error: the XeTeX engine had an unrecoverable error
caused by: halted on potentially-recoverable error as specified
```
With `-p` (`err-undefined-cs-print`): raw `! Undefined control sequence.` block appears on stdout, stderr:
```
error: main.tex:3: Undefined control sequence
error: something bad happened inside XeTeX, but no output was logged
error: the XeTeX engine had an unrecoverable error
caused by: halted on potentially-recoverable error as specified
```

#### (b) Missing `$` — exit 1 (`err-missing-dollar-default`)

```
error: main.tex:3: Missing $ inserted
error: something bad happened inside XeTeX; its output follows:
...
! Missing $ inserted.
<inserted text> 
                $
l.3 The value x^
                2 is wrong.
...
```

#### (c) Unmatched brace — exit 1, **no file:line** (`err-unmatched-brace-default`)

```
error: !File ended while scanning use of \textbf 
error: something bad happened inside XeTeX; its output follows:
...
Runaway argument?
{world\end {document} 
! File ended while scanning use of \textbf .
<inserted text> 
                \par 
<*> 
    
No pages of output.
```

#### (d) Unmatched environment — exit 1 (`err-bad-env-default`)

```
error: main.tex:5: LaTeX Error: \begin{itemize} on input line 3 ended by \end{document}.

See the LaTeX manual or LaTeX Companion for explanation.
Type  H <return>  for immediate help
error: something bad happened inside XeTeX; its output follows:
...
! LaTeX Error: \begin{itemize} on input line 3 ended by \end{document}.
...
l.5 \end{document}
```

#### (e) Missing file (`\input`) — exit 1 (`err-missing-input-default`)

```
error: main.tex:3: ! LaTeX Error: File `does-not-exist.tex' not found.
```
Raw block contains `! ! LaTeX Error: File ... not found..` and `l.3 \input{does-not-exist}`.
Missing package (`err-missing-package`): `error: main.tex:3: ! LaTeX Error: File \`notarealpackage.sty' not found.`
Missing class (offline-partial): `error: main.tex:2: ! LaTeX Error: File \`article.cls' not found.`
Missing NeurIPS/AAAI style: `error: main.tex:3: ! LaTeX Error: File \`neurips_2024.sty' not found.` / `aaai24.sty`.

#### (f) Missing graphic — exit 1 (`err-missing-graphic-default`)

```
error: main.tex:4: Unable to load picture or PDF file 'missing-figure.png'
```
Log also has `LaTeX Warning: File \`missing-figure.png' not found on input line 4.` and raw `! Unable to load picture or PDF file 'missing-figure.png'.`

#### (g) `\errmessage` / fatal error — exit 1 (`fatal-errmessage-default`)

```
error: main.tex:3: This is a deliberate fatal error
error: something bad happened inside XeTeX; its output follows:
...
! This is a deliberate fatal error.
l.3 \errmessage{This is a deliberate fatal error}
...
error: the XeTeX engine had an unrecoverable error
caused by: halted on potentially-recoverable error as specified
```

#### (h) Redefining a command — exit 1 (`warn-redefined-default`)

```
error: main.tex:3: LaTeX Error: Command \foo already defined.
               Or name \end... illegal, see p.192 of the manual.

See the LaTeX manual or LaTeX Companion for explanation.
Type  H <return>  for immediate help
```

#### (i) Missing root file — exit 1 (`err-missing-input-file`)

stdout: `note: Running TeX ...`
stderr:
```
error: primary input not available (?!)
error: something bad happened inside XeTeX, but no output was logged
error: the XeTeX engine had an unrecoverable error
caused by: failed to open input file "nope.tex"
```

#### (j) Overfull / underfull boxes — exit 0, warnings duplicated per pass (`warn-overfull-default`, `warn-underfull-default`)

```
warning: main.tex:3: Overfull \hbox (210.57451pt too wide) detected at line 3
warning: main.tex:3: Overfull \hbox (210.57451pt too wide) detected at line 3
warning: warnings were issued by the TeX engine; use --print and/or --keep-logs for details.
```
```
warning: main.tex:3: Underfull \hbox (badness 10000) detected at line 3
warning: main.tex:3: Underfull \hbox (badness 10000) detected at line 3
warning: warnings were issued by the TeX engine; use --print and/or --keep-logs for details.
```
The log contains the same `Overfull \hbox ...` lines. `matrix-elsarticle` had 3 copies (3 TeX passes). **Deduplicate** warnings for the agent-facing list while keeping a count/passes field.

#### (k) Undefined reference / citation / multiply-defined label — **log-only, exit 0**

`warn-undefined-ref` (default stdout shows only notes; stderr only Fontconfig; exit 0):
```
LaTeX Warning: Reference `sec:missing' on page 1 undefined on input line 3.

LaTeX Warning: There were undefined references.
```
`warn-multiply-defined` log:
```
LaTeX Warning: Label `sec:dup' multiply defined.
LaTeX Warning: There were multiply-defined labels.
```
`warn-undefined-cite` log:
```
LaTeX Warning: Citation `knuth1984' on page 1 undefined on input line 3.

(main.bbl

LaTeX Warning: Empty `thebibliography' environment on input line 3.

) [1

] (main.aux)

LaTeX Warning: There were undefined references.
```
**These do not appear on stdout or stderr at all** (unless `-p` prints the raw transcript). The server **must** parse the final `.log` for them.

#### (l) BibTeX warning (missing entry) — exit 0

stdout:
```
note: Running TeX ...
note: Running BibTeX on main.aux ...
note: downloading plain.bst
note: warnings were issued by BibTeX; use --print and/or --keep-logs for details.
note: Rerunning TeX because bibtex was run ...
note: Running xdvipdfmx ...
note: Writing `out\main.blg` (263 B)
note: Writing `out\main.log` (2.2373046875 KiB)
note: Writing `out\main.bbl` (49 B)
note: Writing `out\main.aux` (85 B)
note: Writing `out\main.pdf` (6.060546875 KiB)
```
stderr: only Fontconfig error.
`main.blg`:
```
This is BibTeX, Version 0.99d
Capacity: max_strings=35307, hash_size=35307, hash_prime=30011
The top-level auxiliary file: main.aux
The style file: plain.bst
Database file #1: refs.bib
Warning--I didn't find a database entry for "knuth1984"
(There was 1 warning)
```
`main.bbl`: empty `thebibliography`.

#### (m) BibTeX error (malformed `.bib`) — **exit 0** (`warn-bad-bib-default`)

stdout: `note: Running BibTeX on main.aux ...`, `note: Rerunning TeX because bibtex was run ...`, ... PDF written.
stderr:
```
warning: errors were issued by BibTeX, but were ignored; use --print and/or --keep-logs for details.
```
`main.blg`:
```
This is BibTeX, Version 0.99d
Capacity: max_strings=35307, hash_size=35307, hash_prime=30011
The top-level auxiliary file: main.aux
The style file: plain.bst
Database file #1: refs.bib
Illegal end of database file---line 5 of file refs.bib
 : }
 :  
I'm skipping whatever remains of this entry
Warning--to sort, need author, editor, or key in knuth1984
Warning--empty author and editor in knuth1984
Warning--empty title in knuth1984
Warning--empty publisher in knuth1984
Warning--empty year in knuth1984
(There was 1 error message)
```
⇒ exit 0 with a broken bibliography. The server must parse `.blg` and treat `(There was/were N error message(s))`, `Illegal ...`, `I couldn't open ...`, `Warning--...` as degraded/error regardless of exit code.

#### (n) Missing `.bib` database — exit 0 (`warn-missing-bib-default`)

stderr: `warning: errors were issued by BibTeX, but were ignored; use --print and/or --keep-logs for details.`
`main.blg`:
```
I couldn't open database file missing-bib.bib
---line 4 of file main.aux
 : \bibdata{missing-bib
 :                     }
I'm skipping whatever remains of this command
I found no database files---while reading file main.aux
Warning--I didn't find a database entry for "knuth1984"
(There were 2 error messages)
```

#### (o) BibTeX fatal error (`--pass bibtex_first` with no aux) — exit 1

stdout: `note: Running BibTeX on main.aux ...`
stderr:
```
error: something bad happened inside BibTeX; its output follows:

===============================================================================
I couldn't open file name `main.aux`===============================================================================
error: the BibTeX engine had an unrecoverable error
caused by: unspecified fatal bibtex error
```
(Note the missing newline before the closing `===` line is Tectonic's output, not a transcription error.)

#### (p) Biber missing — exit 1 (`matrix-pkg-biblatex-biber`)

stdout:
```
note: Running TeX ...
note: Running external tool biber ...
note: Writing `out\main.log` (11.0537109375 KiB)
```
stderr:
```
Fontconfig error: Cannot load default config file: No such file: (null)
error: program not found
```

#### (q) xdvipdfmx fatal (`-Z paper-size=bogus`) — exit 1 (`paper-bogus`)

```
error: something bad happened inside xdvipdfmx; its output follows:

===============================================================================
(main.tex
...
Output written on main.xdv (1 page, 480 bytes).
Transcript written on main.log.
===============================================================================
error: the xdvipdfmx engine had an unrecoverable error
caused by: Unrecognized paper format: bogus
```

#### (r) Shell escape disabled — exit 0, warning per `\write18` (`sec-shell-default`)

```
warning: main.tex:3: runsystem(echo SHELL_ESCAPE_RAN> shell-flag.txt)...disabled.
warning: main.tex:4: runsystem(pwd > shell-cwd.txt)...disabled.
warning: main.tex:3: runsystem(echo SHELL_ESCAPE_RAN> shell-flag.txt)...disabled.
warning: main.tex:4: runsystem(pwd > shell-cwd.txt)...disabled.
```
(duplicated per pass; exit 0; log also records `runsystem(...)...disabled.`).

#### (s) Shell escape failure — **exit 0 despite `error:` lines** (`sec-shell-enabled`, `sec-shell-cwd-abs`)

```
'pwd' is not recognized as an internal or external command,
operable program or batch file.
warning: command exited with error code 1
error: failed to execute the shell-escape command "pwd > shell-cwd.txt": execution of the request failed
... (repeated per pass)
```
PDF was still produced and exit was 0. Parser implication: don't decide `ok` solely from `error:` presence; correlate with exit code and PDF existence. (For the server, shell escape stays off by default, so this is an edge case.)

#### (t) Piped `\input` not implemented — exit 1 (`sec-pipe-default`)

stdout raw transcript:
```
Warning: piped inputs from external commands are not implemented in Tectonic
! ! LaTeX Error: File `|echo PIPE_RAN.tex' not found..
```
stderr (first lines; OS error text is localized Chinese, UTF-8 bytes, shown mojibake in PowerShell):
```
warning: open of input |echo PIPE_RAN failed
caused by: 文件名、目录名或卷标语法不正确。 (os error 123)
warning: open of input |echo PIPE_RAN failed
caused by: 文件名、目录名或卷标语法不正确。 (os error 123)
warning: main.tex:3: piped inputs from external commands are not implemented in Tectonic
error: main.tex:3: ! LaTeX Error: File `|echo PIPE_RAN.tex' not found.
error: something bad happened inside XeTeX, but no output was logged
error: the XeTeX engine had an unrecoverable error
caused by: halted on potentially-recoverable error as specified
```
(`wtih` typo is in Tectonic's message; not our transcription.)

#### (u) Read of an absolute path — exit 0, warning (`sec-abs-path-default`/`-untrusted`, `fontspec`)

```
warning: accessing absolute path `D:/deepseek/mcp/.scratch/research-tectonic/cases/sec-outside/external.tex`; build may not be reproducible in other environments
```
and for font lookup:
```
warning: accessing absolute path `C:/WINDOWS/fonts\sylfaen.ttf`; build may not be reproducible in other environments
```
(then many more; `fontspec`/`\setmainfont` name lookup scans system fonts).

#### (v) Search path ignored under `--untrusted` (`sec-searchpath-untrusted`)

```
warning: Extra search path(s) ignored due to security
Fontconfig error: Cannot load default config file: No such file: (null)
error: main.tex:3: ! LaTeX Error: File `from-search-path.tex' not found.
...
```

#### (w) Network retry warning (`matrix-IEEEtran`, `fontspec-default`)

```
warning: failure fetching "IEEEtran.cls" from network (1/3)
caused by: error sending request for url (https://relay.fullyjustified.net/default_bundle_v33.tar)
caused by: operation timed out
```
or `caused by: client error (Connect)` / `caused by: tls handshake eof`. Retries can succeed; only treat as fatal if the run ends with exit 1 and the file remains missing (`! LaTeX Error: File ... not found.`).

#### (x) CLI errors — exit 2

```
error: unexpected argument '--web-bundle' found

  tip: a similar argument exists: '--bundle'

Usage: tectonic.exe --outdir <outdir> --bundle <BUNDLE> <INPUT>

For more information, try '--help'.
```
```
error: the following required arguments were not provided:
  <INPUT>

Usage: tectonic.exe <INPUT>

For more information, try '--help'.
```
(`--web-bundle` existed in 0.15 docs/release notes; rejected in 0.17 — see §13.)

#### (y) `-X bundle` unavailable (exit 1)

```
stdout: note: "version 2" Tectonic command-line interface activated
stderr: error: no internal or external subcommand `bundle` is available (install `tectonic-bundle`?)
```
(From `cases/bundle-search-*`; a separate direct invocation also printed `note: not in a document workspace; using the built-in default bundle` before failing; treat `-X bundle` as external/optional.)

### 5.5 Log contents and parser notes

- `.log` is a standard XeTeX transcript: begins with `**` then `(main.tex`; includes box diagnostics, font info, `l.N` context, and warnings. Example tail (`warn-overfull`):
  ```
  Overfull \hbox (210.57451pt too wide) detected at line 3
  \TU/lmr/m/n/10 ThisIsAVeryLongUnbreakableWordThatWillOverflowTheBox
  []
  ```
- LaTeX warnings are wrapped at ~79 columns in the log; e.g. `LaTeX Warning: Reference \`sec:missing' on page 1 undefined on input line 3.` (single line in these tests), `LaTeX Warning: Citation ...`, `LaTeX Warning: Label ... multiply defined.`, `LaTeX Warning: There were undefined references.`, `LaTeX Warning: There were multiply-defined labels.`, `LaTeX Warning: Empty \`thebibliography' environment on input line 3.`, `LaTeX Warning: Label(s) may have changed. Rerun to get cross-references right.`
- For a robust server, parse log with targeted regexes (LaTeX Warning / Package ... Warning / LaTeX Font Warning / Overfull / Underfull / `! ...` errors) rather than a full TeX log grammar; treat `l.<n> <context>` after an error as optional context.
- `.blg` is short and structured (BibTeX transcript, "This is BibTeX, Version 0.99d" header, `Warning--...`, `(There was/were N ...)`); parse it fully.
- With `--keep-logs`, `.log` and `.blg` are always written (even on error). With `-k`, `.bbl`/`.aux` are written so the server can inspect resolved citations/keys (`\bibitem{...}` in `.bbl`, `\citation{...}`/`\bibdata{...}`/`\bibstyle{...}` in `.aux`).
- The `biblatex` (`backend=bibtex`) flow additionally produces `main.run.xml` and `main-blx.bib`; `.bbl` contains the formatted bibliography. For biber, `.bcf` is generated and would be kept with `-k`; Tectonic would run external biber if present.

### 5.6 `--print` vs `--keep-logs`

- `-p` interleaves raw TeX chatter with `note:` lines on stdout and suppresses the error transcript block on stderr (`...but no output was logged`). Not recommended as primary; it does give per-pass raw context if the server wants to show "what TeX was doing".
- `--keep-logs` is the clean source of truth. It writes the final-pass log (the last pass overwrites earlier passes; so duplicate per-pass warnings are NOT in the log, while stderr has them per pass). This means: **stderr warnings = per-pass; log = final pass only**. Use the log for final warning counts and stderr for Tectonic-level diagnostics.
- Note: with `-p`, warnings are printed once by `warning:` on stderr and once in raw transcript; dedupe.

### 5.7 Known-benign / noisy diagnostics to filter or downgrade

These were observed on successful (exit 0) builds, often in large numbers. The server should classify them as `info`/`noise` (or at least not as user-actionable warnings), while retaining a count/raw log:

| Pattern | Source | Meaning |
|---|---|---|
| `Fontconfig error: Cannot load default config file: No such file: (null)` | native fontconfig (Windows) | harmless on this host; appears on every run; exit 0 |
| `warning: accessing absolute path \`...\`; build may not be reproducible in other environments` | Tectonic | system font or absolute `\input` used; informational for reproducibility |
| `warning: <file>:<line>: Requested font "..." at <size>pt` and `warning: <file>:<line>:  -> <font>` | XeTeX font tracing surfaced by Tectonic (acmart/libertine, 294 in acmart test) | benign font-loading trace; massive noise on acmart/newtx/libertine; downgrade/ignore |
| `warning: <file>:<line>: Invalid UTF-8 byte or sequence at line N replaced by U+FFFD.` (often with a separate `warning: <file>:<line>:` line) | Tectonic UTF-8 validation of bundle files (algorithm2e.sty lines 284/299/550) | benign package-file encoding issue; downgrade |
| `warning: <file>:<line>: runsystem(...)...disabled.` | XeTeX shell escape disabled | expected when `\write18` is used; informational (unless document requires shell escape) |
| `warning: failure fetching "X" from network (N/3)` + `caused by: ...` | Tectonic download retry | transient; only fatal if run ultimately fails |
| `warning: Extra search path(s) ignored due to security` | Tectonic + `--untrusted` | expected; mention only if user passed search path |
| `warning: command exited with error code 1` / `error: failed to execute the shell-escape command "..."` | shell escape enabled | only when shell escape explicitly enabled |

Other observed warning classes worth surfacing: `Overfull \hbox`, `Underfull \hbox`, `LaTeX Warning: ...`, `Package ... Warning: ...` (e.g., `Package fontspec Error: ...` is an error), `warning: non-empty content left at the end ...` (HTML output only).

### 5.8 Suggested diagnostic classification for the server

| Diagnostic | Source | Severity | File/line |
|---|---|---|---|
| `error: <file>:<line>: ...` (parse `!` block or LaTeX Error) | stderr, log | error | parsed |
| `error: !File ended while scanning use of ...` | stderr | error | none available |
| `error: something bad happened inside XeTeX` / `BibTeX` / `xdvipdfmx` | stderr | error (terminal) | none |
| `caused by: ...` | stderr | attaches to preceding error; root cause | none |
| `warning: <file>:<line>: Overfull/Underfull ...` | stderr, log | warning (dedupe by message) | parsed |
| `LaTeX Warning: Reference/Citation ... undefined`, `There were undefined references`, `There were multiply-defined labels`, `Label ... multiply defined` | log only | warning/unresolved (dedupe; aggregate summary) | parse line: `on input line N`; label/citation key |
| `LaTeX Font Warning: ...` | log only | info/warning (optional) | optional |
| `Package <pkg> Warning: ...` | log only | warning (optional) | optional |
| `Warning--...`, `(There was/were N error message(s))`, `Illegal ...`, `I couldn't open ...` in `.blg` | `.blg` | BibTeX error/warning (degraded even if exit 0) | parse `line N of file X` |
| `Requested font`, `->`, `Invalid UTF-8`, `accessing absolute path`, `runsystem`, `failure fetching`, `Extra search path` | stderr | noise/info (count separately) | — |
| `Fontconfig error: ...` | stderr | noise | — |

Summary counters the workflow wants (`errors`, `warnings`, `undefined_refs`, `undefined_cites`, `multiply_defined`, `overfull`, `underfull`, `missing_files`, `bibtex_errors`, `bibtex_warnings`, `biber_missing`) can all be computed from stderr + `.log` + `.blg` + exit code + artifact existence.

---

## 6. Bibliography: BibTeX, natbib, biblatex, Biber

### 6.1 Built-in BibTeX (works out of the box)

- Tectonic has a pure-Rust BibTeX engine embedded (CHANGELOG 0.14/0.15); no external `bibtex` binary is needed. It runs automatically when `.aux` requests a bibliography: stdout `note: Running BibTeX on main.aux ...`, then `note: Rerunning TeX because bibtex was run ...`.
- Tested working:
  - `plain` + `\cite` (`warn-undefined-cite-bib`): `.bbl` correctly formatted, 1.41 s warm.
  - `natbib` + `\citep`/`\citet` + `plainnat.bst` (`matrix-pkg-natbib`): exit 0, 1.6 s; `main.bbl` produced.
  - `IEEEtran.bst` with `IEEEtran` class (`fix-IEEEtran`): exit 0, 11.35 s (cached class; downloads `mt-ptm.cfg`, `IEEEtran.bst`).
  - `acmart` + `ACM-Reference-Format.bst`: exit 0 (108.8 s first run / 107 downloads).
  - `elsarticle` + `elsarticle-num.bst`: exit 0 (8.3 s).
  - `revtex4-2` + `apsrev4-2.bst`: exit 0 (11.3 s).
  - `llncs` + `splncs04.bst`: exit 0 (11.1 s).
  - `biblatex` with `backend=bibtex` (`matrix-pkg-biblatex-bibtex`): exit 0 (25.5 s, 15 downloads); produces `main.bbl`, `main.blg`, `main.run.xml`, `main-blx.bib`; BibTeX style `biblatex.bst`.
- Multi-file: `\input{sections/part}` works; BibTeX runs from the root `.aux`; output base is the root input name. (research-workflows confirmed multi-section/multi-file natbib works; `.synctex` maps `sections/part.tex` as its own `Input` entry.)
- **BibTeX errors/warnings never change the exit code.** Always inspect `.blg` (requires `--keep-logs`) and `.bbl`/`.aux` (requires `-k`).
- Limitations:
  - `--pass bibtex_first` is not a full "run bibtex" mode: on a doc without `.aux` it aborts with BibTeX fatal error (`I couldn't open file name 'main.aux'`), and it does not run TeX afterwards. Don't use.
  - `-Z min-crossrefs=<num>` exists for crossref handling (untested).
  - Raw Crossref/DOI BibTeX with HTML entities (`&amp;`) or unescaped specials can break the final TeX pass (research-workflows observed `error: main.bbl:12: Misplaced alignment tab character &`, exit 1). The server should normalize generated BibTeX (unescape HTML, escape `& % $ # _ { }`, normalize months) before writing `.bib`.

### 6.2 Biber / biblatex

- **Not bundled.** Binary strings contain `TECTONIC_TEST_FAKE_BIBER`, `./tectonic-biber`, `tectonic-biber`, `using 'tectonic-biber', found at `, `Running external tool biber`; bundle index contains **no** `biber`/`tectonic-biber` files; `Get-Command biber`, `tectonic-biber` → not found.
- Observed `backend=biber` (`matrix-pkg-biblatex-biber`):
  ```
  stdout: note: Running TeX ...
          note: Running external tool biber ...
          note: Writing `out\main.log` (11.0537109375 KiB)
  stderr: Fontconfig error: Cannot load default config file: No such file: (null)
          error: program not found
  exit 1
  ```
  No PDF, no `.bcf` retained (since `-k`? out only had main.log? Matrix artifacts: `['main.log']`; stdout only wrote log; with `-k` `.bcf` might be written before failure? Observed only `main.log` in `out`).
- Support history (docs): Tectonic has invoked external `biber` since 0.7.0, detecting a `.bcf` file, running biber in a temp dir and slurping its outputs; it parses `.run.xml` for resource files (0.7.1). 0.16.0 prefers `tectonic-biber` over `biber` if installed. Biber remains external because it is a complex Perl program ([CHANGELOG 0.7.0/0.16.0](https://github.com/tectonic-typesetting/tectonic/blob/release/CHANGELOG.md)).
- **Server options:**
  1. **Default: do not promise Biber.** Detect `backend=biber` or `\addbibresource` + biblatex without `backend=bibtex`; either pass through and surface the exact `error: program not found` with a hint ("install biber/tectonic-biber or use backend=bibtex"), or rewrite `backend=biber`→`backend=bibtex` only with user opt-in (changes semantics; biblatex-bibtex supports basic numeric/authoryear styles; not all biber features).
  2. **If the deployment can install `biber`** (TeX Live `biber` is Perl; or `tectonic-biber` if a binary is available from the project), test it in the container — not available in this environment. Tectonic will find it on PATH; prefer `tectonic-biber` naming if both exist. Keep `-C` (biber is local; it may need its own Perl modules/data).
  3. Templates using BibTeX (IEEEtran, acmart, elsarticle, revtex4-2, llncs, plainnat) are all safe without biber. Most paper-writing workflows use these; biblatex is the only biber dependency.
- Note: Tectonic's `.bcf`/biber handling runs biber in a **temp directory**; absolute paths/inputs in `.run.xml` are mapped. Since we could not run a real biber, this path is **unverified end-to-end** here; treat as a known limitation.

### 6.3 Bibliography backend selection heuristics for the server

- `\bibliographystyle{...}` + `\bibliography{...}` + `\cite`/`\citep`/`\citet` → BibTeX; styles available: `plain`, `plainnat`, `IEEEtran`, `ACM-Reference-Format`, `elsarticle-num`, `apsrev4-2`, `splncs04`, `aaai-named`, `biblatex`, etc.
- `\usepackage[...]{biblatex}` + `\addbibresource{...}` + `\printbibliography`:
  - explicit `backend=bibtex` → works out of the box;
  - explicit `backend=biber` or default backend (biber) → requires external biber; cannot compile here.
- `\bibliography{name}` resolves `name.bib` in the project dir; missing `.bib` is a BibTeX error but **exit 0** (§5.4 n) — server must flag.
- `.blg` is the only place with details; `.bbl` has `\bibitem{key}` (resolved keys) and `.aux` has `\citation{key}` (requested keys) — server can diff for unresolved/used/unused keys. For biblatex-bibtex, `.bbl` has formatted entries; `.aux` has `\abx@aux@cite` etc. (research-workflows is covering key-diff semantics.)

---

## 7. SyncTeX

### 7.1 Output and format (observed)

- Enable with `--synctex` (or `\synctex=1` in the source — observed to produce `.synctex.gz` even without the flag; `sync-orig-var-noflag`). `--synctex` with `\synctex=0` still writes a **minimal/empty** `.synctex.gz` (Input table only, no content; `sync-off-flag`, 131 bytes gz). Check content before claiming a map exists.
- Output: `<outdir>/<base>.synctex.gz`, **gzip-compressed ASCII text**, SyncTeX v1 (`SyncTeX Version:1`). Verified by decompressing; e.g. hello 769 B gz → 2,282 B text, 110 lines. No binary format.
- Header/records observed:
  ```
  SyncTeX Version:1
  Input:1:D:\deepseek\mcp\.scratch\research-tectonic\cases\det-basic\main.tex
  Input:2:
  ...
  Input:11:
  Output:pdf
  Magnification:1000
  Unit:1
  X Offset:0
  Y Offset:0
  Content:
  !294
  {1
  [1,6:4736287,46220575:26673152,41484288,0
  (1,6:4736287,4736287:0,0,0
  )
  [1,6:8799519,46220575:22609920,40435712,0
  [1,6:8799519,6571295:22609920,786432,0
  (1,6:8799519,6571295:22609920,0,0
  h1,6:8799519,6571295:22609920,0,0
  )
  ]
  ...
  !1970
  }1
  Input:12:
  !19
  Postamble:
  Count:78
  !24
  Post scriptum:
  ```
- **Input table:** `Input:<id>:<absolute path>` for user files; **empty (`Input:2:`) for bundle files**; ids up to ~12 and beyond; trailing `Input:n:` may appear after `}`. Relative `\input` appears as its own absolute path, with the original relative spelling preserved after the project dir (`...\multi-main\sections/part.tex` — mixed separators, spaces preserved). In our multi-file test: `Input:1:...\main.tex`, `Input:7:...\sections/part.tex`; records for content in `part.tex` carry tag `7` (e.g. `(7,1:...`, `g7,2:...`).
- **Content records:** `[`/`]` page (sheet) open/close; `(`/`)` box open/close; leaf/node records `h` (hbox), `k` (kern), `g` (glue), `r` (rule), plus `$`, `x`, `v`, etc.; `{`/`}` and `!<n>` form/anchor records. Observed tags: `(1,8:...`, `h1,6:...`, `g1,6:...`, `k1,6:...`, `r1,5:9454879,8865055:655360,655360,0`. Coordinates after the colon: `x,y:width,height,depth` in scaled points. Tags reference the input ids; records with empty/unknown input ids (e.g. `g7,2` line 2, bundle font ids) must be ignored gracefully.
- **Coordinate system (verified with a `\rule` probe, `cases/sync-rule`):**
  - `Unit:1` → coordinates are TeX **sp** (1/65536 TeX pt); 1 TeX pt = 1/72.27 in; PDF points are 1/72 in.
  - `x` is measured from the **left edge** of the page; `y` is the **baseline measured from the top** of the page (y grows downward). Boxes span `[x, x+width]` horizontally and `[y-height, y+depth]` vertically (height above baseline = smaller y, depth below = larger y).
  - Evidence: `r1,5:9454879,8865055:655360,655360,0` for a 10pt rule at the start of the text block in `sync-rule`: `x=144.27pt`, `y=135.27pt` from top; PDF content stream (`q 1 0 0 1 72 720 cm ... 71.73101 -62.76463 Td`) puts the text baseline at `(143.73bp, 657.24bp)` from bottom-left = `144.27pt` from left, `135.27pt` from top — matches. The enclosing rule box `(1,5:8799519,8865055:22609920,655360,7208` has `x=134.27pt`, `y=135.27pt`, `w=10pt`, `h=10pt`, `d=0.11pt`; PDF rectangle spans x 134.27–144.27pt and y 125.27–135.38pt from top.
  - Conversion to PDF viewer coordinates: `x_bp = x_sp / 65536 * 72 / 72.27`; `y_bp_from_top = y_sp / 65536 * 72 / 72.27`; if the viewer reports bottom-origin y: `y_bp = page_height_bp - y_bp_from_top`. Page height in sp = `MediaBox_height_bp * 72.27/72 * 65536` (letter: 792bp → 52,099,154 sp; a4: 841.89bp → 55,381,006 sp; a5: 595.28bp → 39,158,566 sp). Always read the real page height from the PDF MediaBox (or `-Z paper-size`).
- `-Z deterministic-mode` **breaks SyncTeX**: observed `Input:1:texput` instead of the absolute path in `sync-deterministic` (the docs warn about this; the output shrank 555→500 B). Do not combine.
- `--synctex` works with BibTeX docs (`cite-synctex` wrote `main.synctex.gz` 640 B); with `--keep-logs -k` interaction normal.

### 7.2 No SyncTeX CLI

- No `synctex` executable in the bundle (`bundle index` search 0 hits) and none on PATH; the Tectonic binary has only the writer (`synctex_enabled`, `SyncTeX Version`, `.synctex`, `unknown node type %d in SyncTeX` strings). So there is no `synctex view`/`edit` CLI to shell out to; the server must parse `.synctex.gz` itself (or install a `synctex` binary separately).
- Verified `Get-Command synctex` → not found.

### 7.3 Feasibility of a pure-Python parser

**Forward lookup (source file+line → PDF page + position):** high feasibility, low risk.
- Parse `Input:` table → `id → normalized path` (map Windows backslashes/mixed slashes; make relative to the project root; ignore empty names; keep both absolute and relative forms).
- Stream `Content:` lines; for records with a numeric tag + line (`h`,`k`,`g`,`r`,`(`, etc.), collect `(input_id, line, page, x, y, width, height, depth)`; track current page via `[`/`]` (page number is the first field of `[` — e.g. `[1,8:...` = page 1) and box nesting via `(`/`)`.
- For a query `(file, line)`: select records with matching input id and `line == target` (or nearest line ≥ target / containing box), sort by y/x, return page and baseline. Approx. 80–150 lines of Python. The file is small (multi-file test 1.5 KB uncompressed; typical paper tens of KB), so parsing per request is cheap; cache by `.synctex.gz` mtime/sha.
- Note: SyncTeX record `line` is the TeX source line at the node; records for bundled fonts have empty input ids; records for nested material (e.g. math) may carry the line of the enclosing construct. Expect "nearest line" fallback.

**Inverse lookup (PDF page + x/y → source file+line):** feasible, more work (~200–350 lines), needs a box-tree walk.
- Build a tree from `[`/`]` (pages/sheets), `( `/`)` (boxes), and leaf records; each box has `(x, y, w, h, d)` and children; a point is inside a box if `x <= px <= x+w` and `y-height <= py <= y+depth` (in the same top-origin sp coordinate space). Descend to the deepest containing leaf/box; report its input id and line (and the box's line as fallback).
- Must handle the fact that some records (glue/kern, `g`/`k`) have zero height/depth and are not hit targets; prefer leaf records with non-zero area or the enclosing `(` box; some records have empty input ids → walk up to the nearest tagged ancestor.
- Also handle out-of-page/miss → nearest leaf by distance. Validate against a reference implementation (e.g. LaTeX `synctex` CLI or a viewer) if possible; we did not have one here. The coordinate mapping above is verified against the PDF content stream for one probe; test on multi-page and multi-file docs before exposing inverse lookup.
- **Recommendation:** ship forward lookup first (low risk, high value for "where is line N in the PDF?"); add inverse lookup only after verification; mark it experimental. Never use `-Z deterministic-mode` when SyncTeX is requested.

---

## 8. Security: shell escape, untrusted mode, and server policy

### 8.1 Observed behavior

- **Default:** shell escape is **off**. `\immediate\write18{...}` produces `warning: main.tex:3: runsystem(...)...disabled.` on stderr, exit 0, PDF built (`sec-shell-default`/`sec-shell-untrusted`). The log also records `runsystem(...)...disabled.`.
- **`-Z shell-escape`:** commands run via the platform shell (`cmd.exe` on Windows). stdout: `note: running shell command: \`echo ...\``. Example: `echo SHELL_ESCAPE_RAN> shell-flag.txt` succeeded. **But** the command runs in a temp working dir by default: relative outputs did **not** appear in the project dir (the `shell-flag.txt` found in `sec-shell/` came from the later `-Z shell-escape-cwd=<abs project dir>` run). A Windows-only `pwd` command failed (`'pwd' is not recognized...`), producing `warning: command exited with error code 1` and `error: failed to execute the shell-escape command ...` on stderr — **exit code remained 0** and PDF was produced.
- **`-Z shell-escape-cwd=<abs path>`:** sets the shell's cwd; with the absolute project dir, `shell-flag.txt` (18 bytes) and `shell-cwd.txt` landed in the project dir. The help/doc example `$(pwd)` is expanded by **your** shell before Tectonic sees it (in bash); passing literal `$(pwd)` created a directory named `$(pwd)` under the project. The server should pass an **absolute path** (e.g. the request workdir) if it ever enables shell escape. Implies `-Z shell-escape`.
- **`--untrusted`:** overrides `-Z shell-escape` → `runsystem(...)...disabled.`; ignores `-Z search-path` (`warning: Extra search path(s) ignored due to security`); `--untrusted` alone otherwise compiles normally. `TECTONIC_UNTRUSTED_MODE=1` env behaves like `--untrusted` (observed: with `-Z shell-escape` + env, `runsystem` disabled; docs confirm non-empty value ⇒ untrusted).
- **`--untrusted` does NOT restrict file reads:** `\input{../sec-outside/external.tex}` and `\input{<absolute path>}` both compiled identically with and without `--untrusted`, emitting only `warning: accessing absolute path ...; build may not be reproducible in other environments`. So untrusted mode is **not a filesystem sandbox**.
- **Piped input** `\input{|"cmd"}` is not implemented regardless of shell escape: warning `piped inputs from external commands are not implemented in Tectonic` + `open of input ... failed` + LaTeX missing-file error; exit 1. So `|`-pipes are not an exfiltration/execution vector.
- **`--hide <path>`** accepted (tested `--hide main.aux` on hello; ran fine). Useful for testing without stale aux, but not a security boundary.
- **`\write18` with `--untrusted`** remains disabled even with `-Z shell-escape` (verified).
- No network access from TeX itself except Tectonic's bundle downloads; `-C` prevents bundle network (except the index-missing case noted in §4.3). TeX can read local files and, if shell escape is enabled, run commands and reach the network via the shell. With shell escape off, the engine itself doesn't open sockets in our tests.
- `TECTONIC_TEST_FAKE_BIBER` / `TECTONIC_INTERNAL_TEST_ROOT` exist as test hooks; ignore.

### 8.2 Recommended server security policy

1. **Always pass `--untrusted`** (and set `TECTONIC_UNTRUSTED_MODE=1` in the child env as defense in depth) for user-supplied documents.
2. **Never enable `-Z shell-escape` / `-Z shell-escape-cwd`** for untrusted/user input. If a trusted "advanced" mode is ever offered, make it explicit, per-request opt-in, run in a disposable container with no network and a writable scratch dir, and set `shell-escape-cwd` to that scratch dir; surface `error: failed to execute the shell-escape command` while still treating exit 0 as "check stderr for error lines".
3. **Do not rely on `--untrusted` for filesystem isolation.** Run each compile:
   - in a fresh per-request temp workdir containing only the project files (copy or read-only bind mount);
   - as a non-root user in a container / restricted OS user;
   - with the project files read-only and only `outdir` (+ temp/cache) writable;
   - with `-C` and no network (or egress allowlisted to `relay.fullyjustified.net` only for prewarm);
   - with a filesystem view that doesn't expose the user's home/secrets (Tectonic respects absolute paths, so the OS must enforce this).
4. **Validate/limit inputs:** root file inside project dir, no symlink escape, output paths inside outdir; `--hide` not needed; do not pass `-Z search-path` for untrusted input; cap file sizes/count (TeX can loop/hang; e.g. `\loop`/`\input` recursion); enforce wall-clock timeout and kill the process tree; cap memory/disk.
5. **Resource limits:** warm compile peak working set measured **~189.5 MB** for hello (see §11); allow ≥512 MB–1 GB per compile for larger docs/fonts. Cold runs can take minutes (network); set request timeouts accordingly (e.g. 60–120 s warm; 300–600 s first/prewarm).
6. **Treat `--untrusted` + no shell escape + container as the security boundary**, and document that reading files outside the project is possible if the process can see them (hence the container/Jail).
7. `-Z continue-on-errors` should be off (default); it masks errors and produces broken PDFs. `-Z deterministic-mode` should only be used with an explicit reproducibility request and never with `--synctex`.

---

## 9. Determinism, `SOURCE_DATE_EPOCH`, `\today`

Observed (`det-basic`: `\documentclass{article}\usepackage{amsmath}\begin{document}Determinism test $a^2+b^2=c^2$.\end{document}`):

| Run | PDF SHA-256 prefix | Bytes | Notes |
|---|---|---|---|
| default run A | `d0e7897599aebec8` | 6128 | differs from B in 66 bytes: trailer `/ID[<...><...>]` + compressed stream (random font unique tag) |
| default run B | `79c4c3a302e4abc4` | 6128 | |
| `SOURCE_DATE_EPOCH=1700000000` A | `de50e61d067bc500` | 6128 | identical to B |
| `SOURCE_DATE_EPOCH=1700000000` B | `de50e61d067bc500` | 6128 | byte-identical |
| `-Z deterministic-mode` A | `33e3a5354b5477e3` | 6100 | identical to B; different size from default |
| `-Z deterministic-mode` B | `33e3a5354b5477e3` | 6100 | byte-identical |

- Default builds are **not byte-reproducible**: PDF trailer `/ID[<b21a8d2d...><b21a8d2d...>]` vs `/ID[<50c9b8b0...><50c9b8b0...>]`; compressed stream bytes also differ (font unique tags). No `/CreationDate` or `/ModDate` entries were found in these PDFs.
- Setting `SOURCE_DATE_EPOCH` makes the PDF byte-identical across runs; `-Z deterministic-mode` also does, and produces a different (slightly smaller) PDF. `\today` respects `SOURCE_DATE_EPOCH`: default `TODAY-IS: December 26, 2026` vs `TODAY-IS: November 15, 2023` with `SOURCE_DATE_EPOCH=1700000000`.
- `-Z deterministic-mode` + `--synctex` → `Input:1:texput` (broken map; §7.1). Docs explicitly warn about this ([compile reference](https://tectonic-typesetting.github.io/book/latest/v2cli/compile.html)).
- **Recommendation:** for normal builds, optionally set `SOURCE_DATE_EPOCH` (e.g. git commit time or a per-project fixed value) if reproducible artifacts are desired; never rely on default byte-equality. Do not use `-Z deterministic-mode` when `--synctex` is enabled. If exposing "reproducible build" mode, use `SOURCE_DATE_EPOCH` (and no SyncTeX, or accept a broken map in that mode).

---

## 10. Template / class / package availability

### 10.1 Method

Fixtures `cases/matrix-*`, compiled with `TECTONIC_CACHE_DIR=.scratch/research-tectonic/cache-matrix` (copy of the warm article cache) and `main.tex -o out --keep-logs -k`, sequentially. Timings include network downloads and retries (flaky network) and are **first-run** times in that cache; `matrix-results.json` records downloads/cache sizes/artifacts. The cache was 44.3 MB warm before the matrix and **57.46 MB** after all 18 cases.

### 10.2 Document classes

| Fixture | Result | Exit | First-run time | Downloads | Artifacts (`out/`) | Notes |
|---|---|---|---|---|---|---|
| `article` + plain BibTeX | ✅ compiles | 0 | 5.2 s | 2 | pdf, log, aux, bbl, blg | baseline |
| `IEEEtran` (journal, booktabs etc., `IEEEtran.bst`) | ✅ compiles | 0 | 11.35 s (class cached; 37.6 s first attempt incl. timeout retry) | 2 (cached rerun) | pdf, log, aux, bbl, blg, out | class loads; uses `ptm`/`mt-ptm.cfg`; `\toprule` needs `booktabs` (my first fixture omitted it → expected undefined-cs error) |
| `acmart` (`sigconf`, Libertine/newtx, `ACM-Reference-Format.bst`) | ✅ compiles | 0 | **108.8 s** | **107 files** (+9.3 MB) | pdf, log, aux, bbl, blg, out | heavy font/package downloads; stderr **478 lines / 294 `Requested font` + `->` font-trace warnings** + overfull; exit 0 |
| `elsarticle` (`preprint,12pt`, `elsarticle-num.bst`) | ✅ compiles | 0 | 8.3 s | 4 | pdf, log, aux, bbl, blg | 3 overfull warnings (3 TeX passes); `note: Not writing 'main.spl': it would be empty.` |
| `revtex4-2` (`aps,prl,reprint`, `apsrev4-2.bst`) | ✅ compiles | 0 | 11.3 s | 10 | pdf, log, aux, bbl, blg | `note: Not writing 'mainNotes.bib': it would be empty.` |
| `llncs` (`splncs04.bst`) | ✅ compiles | 0 | 11.1 s | 5 | pdf, log, aux, bbl, blg | clean |
| `neurips` (`.sty` or `.cls`) | ❌ missing | 1 | 0.8 s / 0.3 s | 0 | log only | `error: main.tex:3: ! LaTeX Error: File 'neurips_2024.sty' not found.` / class `neurips` not found; **not in bundle** |
| `aaai` (`.sty` or `.cls`) | ❌ missing | 1 | 0.9 s / 0.3 s | 0 | log only | `File 'aaai24.sty' not found.` / class `aaai24` not found; bundle only has `aaai-named.bst` (no `aaai.sty`/`aaai24.sty`) |

**Workaround for NeurIPS/AAAI:** Tectonic loads **local project files** first: `matrix-local-sty` (`\usepackage{mystyle}` with `mystyle.sty` in the project dir) and `matrix-local-cls` (`\documentclass{myarticle}` with `myarticle.cls`) both compiled (exit 0, ~1.2–1.3 s). So the server can vendor `neurips_2024.sty`/`aaai24.sty` (with the template's permitted license) into the request workdir, or let the user provide it. Note the official NeurIPS/AAAI style files may also require additional local files/fonts; test per template. The server should detect missing style/class and return a clear hint ("template file not in default bundle; place it in the project or use a supported template").

### 10.3 Packages on `article`

`matrix-pkg-core` loads `amsmath,amssymb,booktabs,graphicx,xcolor,hyperref,subcaption,microtype,siunitx,algorithm2e,natbib` and uses tables, figure (`fig.png`), equation, `\SI`, `\textcolor`, algorithm, `\citep` + `plainnat` BibTeX: **exit 0**, 20.4 s, 14 downloads, artifacts pdf/log/aux/bbl/blg/out. stderr warnings: 6× `algorithm2e.sty:{284,299,550}: Invalid UTF-8 byte or sequence ...` (benign bundle encoding) + final `warning: warnings were issued by the TeX engine...`. Note: `microtype` works with XeTeX; `siunitx` v3 works; `algorithm2e` works.

| Fixture | Result | Exit | First-run time | Downloads | Notes |
|---|---|---|---|---|---|
| `pkg-tikz` (`tikz` + `arrows.meta,positioning`) | ✅ | 0 | 51.1 s | 66 | ~40 pgf/tikz files; pdf 2.6 KB |
| `pkg-fontspec` — `\usepackage{fontspec}` only | ✅ | 0 | 25.2 s (incl. TLS retry), then ~1 s warm | 4 | works; default Latin Modern |
| `pkg-fontspec` — `\setmainfont{Latin Modern Roman}` | ❌ | 1 | 3.0 s | 0 | `error: main.tex:4: Package fontspec Error: The font "Latin Modern Roman" cannot be found.` + scans `C:/WINDOWS/fonts` with `accessing absolute path` warnings |
| `fontspec-file` — `\setmainfont{lmroman10-regular.otf}` | ✅ | 0 | 1.71 s | 0 | **recommended way** to select bundle fonts |
| `fontspec-texgyre` — `\setmainfont{texgyrepagella-regular.otf}` | ✅ | 0 | 10.4 s (1 download) | 1 | bundle has TeX Gyre fonts |
| `pkg-biblatex-bibtex` (`backend=bibtex,style=numeric`) | ✅ | 0 | 25.5 s | 15 | artifacts include `main.run.xml`, `main-blx.bib`; 3 TeX passes |
| `pkg-biblatex-biber` (`backend=biber`) | ❌ | 1 | 1.9 s | 0 | `note: Running external tool biber ...` + `error: program not found` |
| `pkg-natbib` (`\citep`/`\citet`, `plainnat`) | ✅ | 0 | 1.6 s | 0 | cached from earlier |
| `local-sty` / `local-cls` | ✅ | 0 | 1.2–1.3 s | 0 | local project files override/resolve |

Also present in index but not compile-tested: `IEEEtrantools.sty`, `fonts`, `newtx`, `fontawesome`, `xcolor`, `caption`, `fancyhdr`, `forest`? (only checked names relevant to task). `biber`/`synctex` absent.

### 10.4 Template recommendations for the server

- **Guaranteed out of the box:** `article`, `IEEEtran`, `elsarticle`, `revtex4-2`, `llncs`, `acmart` (after prewarming ~10 MB of fonts/packages; first run painful without prewarm).
- **Not out of the box:** `neurips`, `aaai` → either mark unsupported or vendor style files and pre-test; the server can ship a `templates/` directory with the style files copied into the workdir.
- **Prewarm list** for the Docker image: article + IEEEtran + acmart + elsarticle + revtex4-2 + llncs + natbib/bibtex + biblatex-bibtex + tikz + core packages. Measured total cache after all: **57.5 MB**.
- **acmart caveat:** first run is ~109 s / 107 files on flaky network; warm run should be ~2–4 s (not separately timed, but file count/size suggests normal). Its stderr has hundreds of benign `Requested font` warnings; the server must filter them or the agent will see a wall of noise. `acmart` also pulls `libertine`, `newtxmath`, `inconsolata`, `hyperxmp`, `microtype`, `xcolor`, `fontspec` etc.
- **IEEEtran caveat:** `\toprule` etc. require `booktabs`; `IEEEtran` emits `LaTeX Font Warning: Font shape 'TU/ptm/...' undefined` in the log (uses lmr fallback) — benign; `IEEEtran.bst` is fetched on first use.
- **Fonts:** on this Windows host, family-name font lookup fails even for Latin Modern; use file names for bundle fonts. If users write Chinese/CJK, no CJK font family was tested; they'd need `ctex`/`xeCJK` + system/bundle fonts; fontconfig warning suggests system font discovery is fragile on Windows. Flag as out-of-scope/unverified for the server's template promises.

---

## 11. Runtime behavior: performance, memory, page size, fonts

### 11.1 Timings (warm cache, flaky-network host; wall clock from harness)

- Hello article (`basic`): **1.2–1.5 s** warm, including 2 TeX passes + xdvipdfmx; `-c minimal` 1.30 s; `--pass tex` 0.75 s; `--outfmt xdv` 0.97 s; `--outfmt aux` 0.90 s.
- Small BibTeX doc: **1.3–1.6 s** warm (2 TeX passes + BibTeX + 1 rerun).
- `warn-undefined-ref` first run took **8.04 s** because it downloaded `lmroman10-bold.otf` (bold section heading) + network retries; warm rerun ~1.2 s.
- `-Z continue-on-errors` on invalid doc: 1.3 s (2 passes + PDF).
- Cold hello (fresh cache, online): **217.7 s**, 264 downloads, 13.2 MB data + 5.1 MB index; format generation 24.45 MB local.
- Matrix first runs: article 5.2 s; IEEEtran 11.35 s cached (37.6 s with timeout retry); acmart 108.8 s; elsarticle 8.3 s; revtex 11.3 s; llncs 11.1 s; core packages 20.4 s; tikz 51.1 s; biblatex-bibtex 25.5 s. (Mostly network-bound; warm reruns of article-class docs are ~1.5–3 s.)
- 4 parallel warm compiles: wall **1.58 s** (all 4 finished; CPU can run them nearly independently). 2 parallel cold: wall **215.3 s** (duplicate downloads/format generation).
- Peak working set for warm hello: **189.5 MB** (sampled every 20 ms via `Get-Process WorkingSet64`; cold process samples ~207 MB). Plan ≥512 MB, 1 GB safe.

### 11.2 Page size

- Default is **letter** (612×792 bp), not A4. `-Z paper-size=a4` → 595.28×841.89 bp; `a5` → 419.53×595.28; `210mm,297mm` → 595.28×841.89.
- Document classes/templates often set their own paper options (e.g. `IEEEtran` log: `-- Using 8.5in x 11in (letter) paper.`); `-Z paper-size` is the *initial* size and class options can override. For A4 papers, prefer the class option (`a4paper`) and/or `-Z paper-size=a4` and verify via PDF `/MediaBox`.
- Invalid spec fails in `xdvipdfmx` (exit 1) with `caused by: Unrecognized paper format: bogus`.

### 11.3 Fonts

- Bundle fonts include Latin Modern OTF (`lmroman10/12/17-*.otf`, etc.), TeX Gyre, Libertine/Biolinum, Inconsolata, STIX, math fonts, etc. `article` uses `lmroman*.otf` under XeTeX (log shows `TU/lmr/m/n`); Tectonic renders via xdvipdfmx.
- Fontconfig warning on Windows: `Fontconfig error: Cannot load default config file: No such file: (null)` on every run. Harmless; filter.
- `\setmainfont{<family name>}` may fail or scan system fonts (`C:/WINDOWS/fonts`, `warning: accessing absolute path ...`). `\setmainfont{<file.otf>}` works and resolves from the bundle (verified with `lmroman10-regular.otf`, `texgyrepagella-regular.otf`). `\usepackage{fontspec}` alone works (default Latin Modern).
- System fonts: on this Windows host, family lookup for a non-installed font failed; installed system fonts may be found but make builds host-dependent. For deterministic/portable server builds, constrain to bundle fonts referenced by file name.

### 11.4 Linux / Docker considerations

- Official 0.17.0 release assets (fetched from the GitHub releases page) include `tectonic-0.17.0-x86_64-unknown-linux-musl.tar.gz`, `tectonic-0.17.0-x86_64-unknown-linux-gnu.tar.gz`, `tectonic-0.17.0-x86_64.AppImage`, plus Windows `x86_64-pc-windows-msvc.zip`/`gnu.zip` and macOS builds. **Use the musl Linux build** for Docker (static libc, no glibc version coupling); the Windows binary is a single self-contained `.exe` (51.5 MB; no external TeX install).
- Tectonic bundles its engine/XeTeX/xdvipdfmx/fontconfig libraries; no TeX Live install is needed. It does need a writable cache directory and (for `-Z shell-escape`/OS fonts) a temp dir; default `TMPDIR`/`/tmp` is fine.
- Official Linux builds: 0.15.0 used OpenSSL 3.x on Linux (per changelog); 0.17.0 is self-contained. No claims about static linking of the gnu build; musl asset is the safe choice.
- Docker image template (suggested):
  ```dockerfile
  FROM debian:bookworm-slim   # or scratch/distroless with musl binary
  COPY tectonic /usr/local/bin/tectonic
  ENV TECTONIC_CACHE_DIR=/var/cache/tectonic
  # Prewarm at build time (network needed here):
  COPY prewarm/ /prewarm
  RUN mkdir -p /var/cache/tectonic && cd /prewarm && \
      tectonic article.tex -o /tmp/out --keep-logs -k --synctex --untrusted --color never && \
      tectonic IEEEtran.tex -o /tmp/out ...   # etc.
  # Runtime: mount cache (rw), project (ro), per-request workdir (rw); run as non-root
  ```
  Keep the prewarmed cache in the image or a shared volume; pin Tectonic version and bundle URL; run a non-root user; drop capabilities; no network at runtime if you can.
- Remote-server cache configuration: `TECTONIC_CACHE_DIR` to a persistent volume; prewarm once; per-request temp workdirs; `-C`; if a cache miss occurs report which files are missing (from the missing-file error / `note: downloading` lines) and optionally trigger an online prewarm job (serialized to avoid duplicate cold downloads). Cache is safe to share across concurrent warm compiles (§4.5).
- Windows-specific server: the `Fontconfig error` noise, cmd.exe shell escape (if ever enabled), mixed path separators in logs (`out\main.pdf`, `sections/part.tex` in SyncTeX), and CRLF on stderr from native tools. Normalize paths to forward slashes / project-relative for the agent.

---

## 12. Version compatibility (0.15 / 0.16 / 0.17)

Evidence: our 0.17.0 observations + [CHANGELOG](https://github.com/tectonic-typesetting/tectonic/blob/release/CHANGELOG.md) + [0.17.0 release](https://github.com/tectonic-typesetting/tectonic/releases/tag/tectonic%400.17.0) + [V1 CLI reference](https://tectonic-typesetting.github.io/book/latest/ref/v1cli.html).

| Aspect | 0.15.0 (2024-02-05) | 0.16.0 (2026-04-11) | 0.17.0 (2026-07-27) — tested |
|---|---|---|---|
| Bundle model | pre-rework bundles; `--web-bundle` usable (incl. `-X new/init`); `-X` external subcommands introduced (0.15) | **bundles entirely reworked**; new texlive-2024 bundle; existing tar/zip bundles still readable, not written; default bundle now v33-style | same bundle format; **remote re-check only once/week** (#1363); **concurrent prefetch** for first build (#1379) |
| Default bundle | earlier URL | default_bundle_v33 / tlextras (v33) | `https://relay.fullyjustified.net/default_bundle_v33.tar` (2.88 GB, index `...tar.index.gz`) |
| `--web-bundle` | documented/usable | (not in 0.17 help) | **rejected**: `error: unexpected argument '--web-bundle' found` (tip: `--bundle`) |
| Biber | external biber (since 0.7) | prefers `tectonic-biber` over `biber` (#1166) | same; neither bundled; missing → `error: program not found`, exit 1 |
| `Tectonic.toml` | `[metadata]` (0.15); `-X` external commands (0.15) | `inputs` key, `synctex` key, `extra_paths`, `[metadata]` | same |
| BibTeX | pure-Rust port completed (0.15) | minor fixes | fixes (empty @string panic, #1372) |
| CLI V1 flags | `--outfmt`, `--pass` (`default|tex|bibtex_first`), `-Z` set incl. `paper-size`, `search-path`, `shell-escape`, `shell-escape-cwd`, `deterministic-mode`, `continue-on-errors`, `min-crossrefs` | likely same surface as 0.17 | as documented in §2; `--web-bundle` removed; `--outfmt`/`--pass` values verified |
| Bundle re-check | n/a | n/a | weekly lock; cold cache still fetches index |
| Prefetch concurrency | n/a | n/a | concurrent (env `TECTONIC_PREFETCH_CONCURRENCY`); cold still 218 s here due to network |
| SyncTeX | `--synctex` | + Tectonic.toml `synctex` key | `--synctex`; deterministic-mode incompatibility documented |

**Recommendation:**
- **Tested/supported: Tectonic 0.17.0**; pin the binary (0.17.0) in the image. Minimum practical version: **0.16.0** (bundle rework + current cache/bundle layout; 0.17's weekly recheck and prefetch improvements are strong reasons to prefer 0.17). **Do not support 0.15.x** for a server with a prewarmed v33 cache: bundle/cache format and `--web-bundle` differ; cold downloads would use a different bundle.
- **Version detection:** run `tectonic --version` (stdout `Tectonic 0.17.0`), regex `^Tectonic (\d+)\.(\d+)\.(\d+)`; cache the result. If `< 0.16`: fail with a clear message ("Tectonic >= 0.16 required; 0.17.0 recommended"). If `0.16.x`: proceed (same V1 flags per changelog/help; not tested here); warn that `--web-bundle` may exist / bundle recheck behavior differs. If `0.17.x`: normal.
- **Graceful flag handling:** since `--web-bundle` was removed and enum values/`-X` commands evolve, probe capabilities at startup (e.g. parse `--help`/`-Zhelp` once, or attempt the chosen invocation and detect clap exit 2 with `error: unexpected argument`), rather than assuming a fixed flag set across versions. Never pass `--web-bundle`; use `-b` if a bundle override is required. Avoid `-Z` options that are not in `-Zhelp` of the detected binary.
- Bundle URL is version-coupled: pin `-b https://relay.fullyjustified.net/default_bundle_v33.tar` if you want the prewarmed cache to stay valid; otherwise a future default-bundle bump (v34) would cause a cold fetch of a new cache. The cache is keyed by URL+hash.
- If a user upgrades the binary without the cache, the first compile is cold (218 s here) — surface that state clearly.

---

## 13. Recommendations for `tectonic-mcp`

### 13.1 Invocation

- Primary:
  ```text
  tectonic <abs/root.tex> -o <outdir> --keep-logs -k --synctex --untrusted --color never -C
  ```
  with `cwd = request workdir` (project root), `TECTONIC_CACHE_DIR=<cache>`, `TECTONIC_UNTRUSTED_MODE=1`, `SOURCE_DATE_EPOCH=<optional>`; create `outdir` first; no `-p`, no `-Z shell-escape`, no `-Z deterministic-mode` with `--synctex`, no `-r`/`--pass` by default.
- Use the classic V1 CLI (or `-X compile`; add the `-X` note handler). Do not use `-X build`/`Tectonic.toml`.
- Timeout: enforce externally (e.g. 120 s warm default, 300 s optional online first run); kill process tree on timeout and return a `timeout` diagnostic. Expect cold/first runs to be slow due to per-file downloads and 3 retries.
- Prewarm command for build time: same invocation without `-C`, sequential, on a curated template set.
- Optional modes: "fast syntax check" (`--pass tex`, no PDF; adjust diagnostics), "online prewarm" (no `-C`), "shell escape" only as explicit opt-in in disposable sandbox (never for untrusted).

### 13.2 Result semantics

- `ok` should be: `exit == 0` **and** no fatal-level diagnostics **and** expected artifact exists (`<base>.pdf` for default outfmt) **and** no BibTeX errors in `.blg` **and** (for default mode) no unresolved undefined refs/cites in final log. Because exit 0 can coexist with broken bibliographies, shell-escape `error:` lines, and undefined refs, compute `ok` from the parsed evidence, with `exit_code` preserved separately. Suggested:
  - `ok = (exit == 0) && !fatal && pdf_exists && bibtex_error_count == 0 && shell_escape_failures == 0` (or mark degraded).
  - `status`: `"ok" | "degraded" | "failed"` — degraded = PDF built but BibTeX errors / unresolved refs / overfull-only / warnings; failed = no PDF or exit != 0.
- Distinguish `errors` vs `warnings` vs `unresolved` (undefined refs/cites are "expected on pass 1"; after auto-rerun, any remaining are unresolved; surface as warnings with keys).
- Deduplicate per-pass duplicates from stderr by `(level, file, line, message)` and track `passes`/`occurrences`; the `.log` is final-pass only, so use it for final counts.
- `passes`: count `note: Running TeX ...`/`Rerunning` lines on stdout if useful (observed counts: 2 basic, 2–3 with BibTeX, 3 elsarticle).
- `artifacts`: list actual files found in outdir (pdf, log, aux, bbl, blg, synctex.gz, out, run.xml, -blx.bib), not assumptions.

### 13.3 Parser rules (concrete)

1. Capture **stdout and stderr separately** (bytes → UTF-8 replace); never merge. Tectonic notes on stdout, errors/warnings on stderr; raw transcripts on stderr by default.
2. Strip ANSI if not using `--color never`; always pass `--color never`.
3. Parse stderr line-by-line:
   - `^(error|warning): (.+)$` → new diagnostic; if body matches `^(.+?):(\d+): (.*)$` with a plausible file (contains `.tex`/`.sty`/`.cls`/`.bib`/`.bbl`/`.log`/path), set `file`/`line`; **no column**; keep message.
   - `^caused by: (.*)$` → append to current diagnostic's `causes[]`; also use last `caused by` as `root_cause`.
   - Lines until the next prefixed line or `====` block: append as `detail`/`message` continuation (LaTeX explanations, multi-line fonts/UTF-8 messages).
   - `error: something bad happened inside (XeTeX|BibTeX|xdvipdfmx); its output follows:` → set `terminal=true`, `engine`, then skip lines until the closing 79-`=` line (capture raw block as `log_excerpt`/`raw_transcript`, truncate for agent); following `error: the <engine> engine had an unrecoverable error` + `caused by:` → root cause.
   - `error: something bad happened inside XeTeX, but no output was logged` → same terminal class when `-p` (no block).
   - `warning: (N) warnings were issued by the TeX engine; use --print and/or --keep-logs for details.` and `warning: errors were issued by the TeX engine, but were ignored; ...` → summary/status markers (the latter only with `-Z continue-on-errors`).
   - `note: warnings were issued by BibTeX...` / `note: errors were issued by BibTeX...` are on **stdout**; map to BibTeX status with `.blg`.
   - `warning: failure fetching "..." from network (N/3)` → transient `info`/`retry`; do not surface as a warning by default; record `network_retries`; if final run fails, keep.
   - `warning: accessing absolute path ...`, `Requested font`, `->`, `Invalid UTF-8`, `runsystem(...)...disabled.`, `Extra search path(s) ignored due to security`, `Fontconfig error:...` → noise classes (see §5.7); filter from agent-facing warnings, keep counts.
   - `error: failed to execute the shell-escape command ...` / `warning: command exited with error code N` → shell-escape diagnostics (only if enabled).
4. Parse `.log` (if present) for final-pass warnings/errors:
   - `LaTeX Warning: Reference \`([^']+)' on page (\d+) undefined on input line (\d+)\.`
   - `LaTeX Warning: Citation \`([^']+)' on page (\d+) undefined on input line (\d+)\.`
   - `LaTeX Warning: Label \`([^']+)' multiply defined\.`
   - `LaTeX Warning: There were undefined references\.` / `There were multiply-defined labels\.`
   - `LaTeX Warning: Label(s) may have changed\. Rerun to get cross-references right\.` (only with `-r 0`/forced)
   - `LaTeX Warning: Empty \`thebibliography' environment on input line (\d+)\.`
   - `Overfull \\hbox \(([\d.]+)pt too wide\) (?:detected at line (\d+)|in paragraph at lines (\d+)--(\d+))` (and `in alignment at lines`, `has occurred while \\output is active`)
   - `Underfull \\hbox \(badness (\d+)\) ...`
   - `LaTeX Font Warning: ...` → info or warning (configurable).
   - `Package (\S+) Warning: ...` / `Package (\S+) Error: ...` (multi-line, may wrap).
   - BibTeX-inserted `.bbl` errors appear as normal TeX errors with `file` = `<base>.bbl` (e.g. `error: main.bbl:12: Misplaced alignment tab character &`), useful hint.
5. Parse `.blg` (if present): count `Warning--...`, `(There was/were N error message(s))` (error), `Illegal ...`, `I couldn't open ...`, `I found no database files`, `I'm skipping whatever remains`, `---line N of file X`; add BibTeX diagnostics; set `bibtex_errors`/`bibtex_warnings`; **degraded** if errors even when exit 0. `Warning--I didn't find a database entry for "key"` → unresolved citation; cross-reference with `.aux`/`.bbl` if key lists are needed.
6. Parse `.aux`/`.bbl` (if present) for resolved/unresolved keys: `.aux` `\citation{...}` vs `.bbl` `\bibitem{...}`; biblatex-bibtex `.aux` uses `\abx@aux@cite`; `.run.xml`/`.bcf` exist for biblatex. (Coordinate with research-workflows.)
7. Parse stdout notes: `note: Writing \`([^`]+)\` \(([^)]+)\)` → `written_files`; `note: downloading (\S+)` → downloads; `note: Running TeX`/`Rerunning` → passes; `note: Running BibTeX on (\S+)` → bibtex ran; `note: Running external tool biber` → biber attempted; `note: Skipped writing (\d+) intermediate` → kept flags; `note: using only cached resource files` / `note: "version 2" ...` → ignore; `note: reading from standard input...`.
8. Don't parse the whole raw transcript in the normal path; only on terminal errors, and cap the excerpt (e.g. 4–8 KB, preserve first/last lines) for the agent. Keep full stderr/stdout/log as artifacts/paths.
9. Encoding: decode UTF-8 with `errors="replace"`; strip `\r`; localized OS errors can appear (Chinese on this host) inside `caused by:`; don't fail on them.
10. Path normalization: convert `\` to `/` for agent-facing `file` fields; make project-relative where possible; `.log`/stderr paths are relative to cwd (e.g. `main.tex`, `out/main.log`, `sections/part.tex`); SyncTeX paths are absolute.

### 13.4 Cache / deploy policy

- Prewarm at image build/install time with the curated template set (article, IEEEtran, acmart, elsarticle, revtex4-2, llncs, natbib/bibtex, biblatex-bibtex, tikz, core packages); measured ~57.5 MB total. Persist cache on a volume; set `TECTONIC_CACHE_DIR`.
- Runtime: `-C` by default; assume offline. If a compile fails with a missing file/class or format/index error and network is allowed, offer/perform an online prewarm job (serialized, long timeout), then retry once. Never let every request hit the network.
- Pin the binary version (0.17.0) and bundle URL (`-b https://relay.fullyjustified.net/default_bundle_v33.tar`) so the prewarmed cache stays valid; cache is keyed by URL+hash.
- Concurrency: warm cache is safe (4 parallel OK); cold cache should be warmed serially (2 parallel cold duplicated 264 downloads and format generation and still took 215 s). Use per-request workdirs/outdirs; one compile per workdir.
- Docker: musl static Linux binary; non-root; read-only project mount; writable cache volume and per-request scratch; no network at runtime; `TECTONIC_UNTRUSTED_MODE=1`; `--untrusted`; memory ≥512 MB–1 GB; CPU per compile; remove/clean temp workdirs; cap total request time.
- Windows local server: set env vars explicitly; expect Fontconfig stderr noise; use `--color never`; be careful with paths containing spaces/`$`/backslashes in shell escape (not enabled anyway); cmd.exe not bash for `\write18` (if ever enabled).
- Monitoring: record `downloads`, `network_retries`, cache hit/miss, first-run vs warm, `error`/`warning` counts; alert on cold runs >20 s.

### 13.5 Template choices

- Supported out of the box: `article`, `IEEEtran`, `elsarticle`, `revtex4-2`, `llncs`, `acmart` (prewarm acmart's ~10 MB of fonts/packages; filter its font-trace noise).
- Not in bundle: `neurips*`, `aaai*` → either declare unsupported in v1, or vendor the style files into the workdir (local `.sty`/`.cls` verified to work) and test with the official template bundles. Document that users can supply `neurips_2024.sty`/`aaai24.sty`; prewarm any additional packages they require.
- Bibliography: prefer natbib+BibTeX or biblatex `backend=bibtex`; treat `backend=biber` as unsupported unless the deployment installs `biber`/`tectonic-biber` and you validate it. Normalize generated BibTeX (HTML unescape, escape specials, month names) to avoid `.bbl`-induced TeX errors.
- Fonts in templates: avoid family-name `\setmainfont` for bundle fonts; file-name references work. `acmart`/`revtex` use bundle fonts by file internally and compile.
- Paper size: default letter; for A4 templates pass class option and/or `-Z paper-size=a4`; verify.

### 13.6 Limitations / open items

- **Biber end-to-end untested** (no biber available here); only the missing-biber failure path is verified.
- **Inverse SyncTeX** not prototyped/validated against a reference parser; forward lookup logic is straightforward (format inspected). Coordinate math verified with one rule probe; test multi-page/multi-file/a4.
- **`-b` with local tar/dir** and **read-only cache** were not tested; prewarm-online fallback and `TECTONIC_PREFETCH_CONCURRENCY` not tuned.
- **`--makefile-rules`, `--hide` semantics, `-X dump/watch`, `-Z min-crossrefs`** not investigated (not needed for server).
- **`--outfmt html`** not usable for papers; only observed it writes fonts and warns.
- **Chinese/CJK fonts** not tested; fontspec family lookup on Windows is fragile; bundle font list includes `lmroman`/TeX Gyre etc.; a CJK template would need vendored/system fonts and testing.
- **Tectonic 0.15/0.16 binaries not executed**; version differences are from changelog/docs + 0.17 behavior; 0.16 assumed same V1 surface (verify if supporting 0.16).
- Network timings are environment-specific (flaky relay); warm CPU times (1.2–1.5 s for hello) are the reliable runtime figures.
- Error `file:line` for missing class was off by one line in one fixture; don't treat Tectonic's location as exact for setup errors.

---

## 14. Evidence index

- CLI/help: `.scratch/research-tectonic/cases/cli-*`, `chatter-*`, `outfmt-*`, `pass-*`, `x-*`, `err-*`, `err-outdir-missing-real/`, `legacy-web-bundle/`.
- Diagnostics: `cases/err-*`, `fatal-*`, `warn-*`, `paper-bogus/`, `fix-IEEEtran/`, `matrix-*`; logs in `cases/<name>/out/main.log`, `main.blg`, `main.bbl`, `main.synctex.gz`.
- Security: `cases/sec-*`; SyncTeX: `cases/sync-*`, `cases/multi-main/out-sync/main.synctex.gz`, `cases/sync-rule/out/main.synctex.gz`.
- Determinism: `cases/det-*`, `sync-deterministic/`; hashes in §9.
- Cache/concurrency: `cache-results.json`, `conc-warm.json`, `conc-cold.json`, `cases/cache-*`, `cases/conc-*` output dirs, `cases/cache-cold-first/`.
- Matrix: `matrix-results.json`, `cases/matrix-*`; cache copy `.scratch/research-tectonic/cache-matrix` (57.46 MB).
- Binary strings (URLs, flags, messages): `.scratch/research-tectonic/tectonic-strings.txt` (extracted via `extract_strings.py`).
- Harness/scripts: `harness.py`, `run_cases.py`, `run_errors.py`, `run_security.py`, `run_extra.py`, `run_cache.py`, `run_matrix.py`, `make_fixtures.py`, `make_matrix.py`, `make_security.py`, `make_extra.py`, `extract_strings.py`, `assets.mjs`.
- Related teammate research (workflows/BibTeX/PDF QA): `docs/research/workflows.md`, `.scratch/research-workflows/`.

## 15. External references

- Tectonic CHANGELOG (0.17.0, 0.16.0, 0.15.0, 0.7.0 biber, etc.): https://github.com/tectonic-typesetting/tectonic/blob/release/CHANGELOG.md — raw: https://raw.githubusercontent.com/tectonic-typesetting/tectonic/release/CHANGELOG.md
- Tectonic 0.17.0 release (2026-07-27; assets incl. Windows/Linux musl): https://github.com/tectonic-typesetting/tectonic/releases/tag/tectonic%400.17.0
- Tectonic book — V1 CLI reference (`--outfmt`, `--pass`, `-Z`): https://tectonic-typesetting.github.io/book/latest/ref/v1cli.html
- Tectonic book — `-X compile` (options, security/`--untrusted`, `TECTONIC_UNTRUSTED_MODE`, unstable options incl. deterministic/SyncTeX note): https://tectonic-typesetting.github.io/book/latest/v2cli/compile.html
- Tectonic book — V2 CLI overview: https://tectonic-typesetting.github.io/book/latest/ref/v2cli.html ; Tectonic.toml: https://tectonic-typesetting.github.io/book/latest/ref/tectonic-toml.html
- Tectonic docs — default bundle configuration (`_v33`, `https://relay.fullyjustified.net/default_bundle_v33.tar`): https://github.com/tectonic-typesetting/tectonic/blob/release/docs/src/howto/build-tectonic/bundle-default-config.md
- Tectonic 0.16.0 release notes (bundle rework, `tectonic-biber` preference, Tectonic.toml keys): in CHANGELOG above; release: https://github.com/tectonic-typesetting/tectonic/releases/tag/tectonic%400.16.0
- Release assets listing (0.15/0.16/0.17): https://github.com/tectonic-typesetting/tectonic/releases (expanded_assets endpoint queried for `tectonic%400.17.0`, `%400.16.0`, `%400.15.0`).
- SyncTeX: format inspected directly (`SyncTeX Version:1` text v1; `Input:`/`Output:`/`Content:` records); coordinate convention verified against `sync-rule` PDF content stream. Standard reference: <https://github.com/TeX-Live/texlive-source/tree/trunk/texk/web2c/synctexdir> (not fetched here; format described from observed files).

---

*End of research note. For implementation, start with §13.1 invocation, §13.3 parser rules, §10.4 templates, §4.6 cache/Docker, and §8.2 security. Artifacts remain under `.scratch/research-tectonic/` for re-running tests.*
