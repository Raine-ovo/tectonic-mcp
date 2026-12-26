"""Black-box tests for the file tools: read_file, write_file, edit_file, search_project.

No Tectonic binary is needed: fixture projects are written directly under
``tmp_path``. Covers ranges/truncation/encodings, atomic writes, overwrite
protection, unique-match editing, CRLF preservation, dry runs, search
semantics, and path confinement (traversal, symlink escapes, protected
``.git`` / ``.tectonic-mcp`` paths).
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from fastmcp import Client  # noqa: E402

from tectonic_mcp.config import Settings  # noqa: E402
from tectonic_mcp.server import create_server  # noqa: E402


def make_settings(ws: Path, **overrides) -> Settings:
    defaults: dict[str, object] = {"workspace": Path(ws), "transport": "stdio"}
    defaults.update(overrides)
    return Settings(**defaults)


def server_for(ws: Path, **overrides):
    return create_server(make_settings(ws, **overrides))


async def call(client: Client, name: str, args: dict | None = None, *, allow_error: bool = False):
    res = await client.call_tool(name, args or {}, raise_on_error=False)
    if not allow_error and res.is_error:
        text = "\n".join(getattr(c, "text", "") for c in res.content)
        raise AssertionError(f"tool {name!r} returned an error: {text}")
    return res


async def data(client: Client, name: str, args: dict | None = None) -> dict:
    res = await call(client, name, args)
    assert res.structured_content is not None, f"{name}: no structured content"
    return res.structured_content


def text_of(res) -> str:
    return "\n".join(getattr(c, "text", "") for c in res.content if getattr(c, "type", "") == "text")


async def error_of(client: Client, name: str, args: dict | None = None) -> str:
    res = await call(client, name, args, allow_error=True)
    assert res.is_error, f"{name}({args}) unexpectedly succeeded"
    return text_of(res)


MAIN_TEX = "\\documentclass{article}\n\\begin{document}\n\\input{sections/intro}\n\\end{document}\n"
INTRO_TEX = "\\section{Intro}\nHello world.\nTODO: refine this.\nSee \\ref{sec:intro} and alpha.beta.\n"
BIB = "@article{k, author={A}, title={T}, journal={J}, year={2020}}\n"


@pytest.fixture
def ws(tmp_path):
    """Workspace with one project directory ``proj`` and direct file fixtures."""
    root = tmp_path / "ws" / "proj"
    (root / "sections").mkdir(parents=True)
    (root / ".hiddendir").mkdir()
    (root / ".tectonic-mcp" / "build").mkdir(parents=True)
    # Write bytes (not text mode) so fixture line endings are exactly LF on every OS.
    (root / "main.tex").write_bytes(MAIN_TEX.encode("utf-8"))
    (root / "sections" / "intro.tex").write_bytes(INTRO_TEX.encode("utf-8"))
    (root / "references.bib").write_bytes(BIB.encode("utf-8"))
    (root / "notes.md").write_bytes(b"alpha\nbeta\ngamma\n")
    (root / "dup.txt").write_bytes(b"foo\nbar\nfoo\n")
    (root / "long.txt").write_bytes("".join(f"line-{i:02d}\n" for i in range(1, 31)).encode("utf-8"))
    (root / "crlf.txt").write_bytes(b"line one\r\nline two\r\nline three\r\n")
    (root / "bom.txt").write_bytes(b"\xef\xbb\xbfhello\nworld\n")
    (root / "empty.txt").write_bytes(b"")
    (root / "binary.bin").write_bytes(b"\x00\x01\x02binary")
    (root / "binary.txt").write_bytes(b"alpha\x00needle\x00")
    (root / "big.txt").write_bytes(("x" * 2048).encode("utf-8"))
    (root / ".hiddendir" / "secret.txt").write_bytes(b"alpha secret\n")
    (root / ".tectonic-mcp" / "build" / "main.log").write_bytes(b"build log line\n")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_bytes(b"[core]\n\trepositoryformatversion = 0\n")
    # A file outside the workspace that search must never see.
    (tmp_path / "outside.txt").write_bytes(b"alpha outside\n")
    return tmp_path / "ws"


def project_root(ws: Path) -> Path:
    return ws / "proj"


# ---------------------------------------------------------------------------
# read_file
# ---------------------------------------------------------------------------


async def test_read_full_file_and_line_ranges(ws):
    async with Client(server_for(ws)) as client:
        full = await data(client, "read_file", {"project": "proj", "path": "notes.md"})
        assert full["path"] == "notes.md"
        assert full["total_lines"] == 3
        assert full["start_line"] == 1 and full["end_line"] == 3
        assert full["content"] == "alpha\nbeta\ngamma"
        assert full["truncated"] is False
        assert full["bytes"] == len("alpha\nbeta\ngamma\n")
        assert full["sha256"] == hashlib.sha256(b"alpha\nbeta\ngamma\n").hexdigest()
        assert full["note"] is None

        res = await call(client, "read_file", {"project": "proj", "path": "notes.md", "start_line": 2, "end_line": 3})
        ranged = res.structured_content
        assert ranged["start_line"] == 2 and ranged["end_line"] == 3
        assert ranged["total_lines"] == 3
        assert ranged["content"] == "beta\ngamma"
        assert ranged["truncated"] is True
        assert ranged["note"] and "Showing lines 2-3 of 3" in ranged["note"]
        text = text_of(res)
        assert "notes.md (lines 2-3 of 3" in text
        assert "   2 | beta" in text and "   3 | gamma" in text

        # end_line defaults to EOF when only start_line is given.
        tail = await data(client, "read_file", {"project": "proj", "path": "notes.md", "start_line": 3})
        assert tail["start_line"] == 3 and tail["end_line"] == 3
        assert tail["content"] == "gamma"
        assert tail["truncated"] is True

        # start_line past EOF: empty content, still well-formed and no crash.
        past = await data(client, "read_file", {"project": "proj", "path": "notes.md", "start_line": 99})
        assert past["content"] == ""
        assert past["start_line"] == 4  # clamped to total+1
        assert past["total_lines"] == 3
        assert past["truncated"] is True

        # end_line beyond EOF clamps to the last line.
        clamped = await data(client, "read_file", {"project": "proj", "path": "notes.md", "start_line": 1, "end_line": 50})
        assert clamped["start_line"] == 1 and clamped["end_line"] == 3
        assert clamped["content"] == "alpha\nbeta\ngamma"
        assert clamped["truncated"] is False


async def test_read_max_chars_truncation(ws):
    async with Client(server_for(ws)) as client:
        res = await call(client, "read_file", {"project": "proj", "path": "long.txt", "max_chars": 200})
        page = res.structured_content
        assert page["total_lines"] == 30
        assert page["truncated"] is True
        assert 1 <= page["end_line"] < 30
        assert page["start_line"] == 1
        returned = page["content"].splitlines()
        assert returned == [f"line-{i:02d}" for i in range(1, len(returned) + 1)]
        assert sum(len(line) + 1 for line in returned) <= 200 + 8
        assert page["note"] and f"Showing lines 1-{page['end_line']} of 30" in page["note"]
        assert "Read further with start_line" in text_of(res)

        narrow = await data(client, "read_file", {"project": "proj", "path": "long.txt", "start_line": 5, "end_line": 9})
        assert narrow["content"].splitlines() == ["line-05", "line-06", "line-07", "line-08", "line-09"]
        assert narrow["truncated"] is True
        assert narrow["end_line"] == 9


async def test_read_encodings_binary_and_empty(ws):
    async with Client(server_for(ws)) as client:
        crlf = await data(client, "read_file", {"project": "proj", "path": "crlf.txt"})
        assert crlf["total_lines"] == 3
        assert crlf["content"] == "line one\nline two\nline three"
        assert "\r" not in crlf["content"]

        bom = await data(client, "read_file", {"project": "proj", "path": "bom.txt"})
        assert bom["total_lines"] == 2
        assert bom["content"] == "hello\nworld"
        assert "\ufeff" not in bom["content"]
        assert bom["bytes"] == len(b"\xef\xbb\xbfhello\nworld\n")

        empty = await data(client, "read_file", {"project": "proj", "path": "empty.txt"})
        assert empty["total_lines"] == 0
        assert empty["content"] == ""
        assert empty["truncated"] is False

        err = await error_of(client, "read_file", {"project": "proj", "path": "binary.bin"})
        assert "binary" in err.lower() and "NUL" in err

        err = await error_of(client, "read_file", {"project": "proj", "path": "sections"})
        assert "not a file" in err.lower()
        err = await error_of(client, "read_file", {"project": "proj", "path": "missing.tex"})
        assert "does not exist" in err.lower() or "not found" in err.lower()


async def test_read_invalid_arguments_and_size_limit(tmp_path):
    ws = tmp_path / "ws"
    root = ws / "proj"
    root.mkdir(parents=True)
    (root / "main.tex").write_text("\\documentclass{article}\n\\begin{document}\nHi\n\\end{document}\n", encoding="utf-8")
    (root / "big.txt").write_text("x" * 2048, encoding="utf-8")
    (root / "notes.md").write_text("a\nb\n", encoding="utf-8")
    async with Client(server_for(ws, max_file_bytes=1024)) as client:
        err = await error_of(client, "read_file", {"project": "proj", "path": "big.txt"})
        assert "larger than 1,024 bytes" in err, f"unexpected size-limit error: {err!r}"
        err = await error_of(client, "write_file", {"project": "proj", "path": "new.txt", "content": "y" * 2048})
        assert "write limit" in err and "1,024" in err
        assert not (root / "new.txt").exists()

        for args, needle in [
            ({"project": "proj", "path": "notes.md", "start_line": 0}, "start_line must be >= 1"),
            ({"project": "proj", "path": "notes.md", "start_line": 2, "end_line": 1}, "end_line must be >= start_line"),
            ({"project": "proj", "path": "notes.md", "max_chars": 100}, "max_chars must be between 200 and 300000"),
            ({"project": "proj", "path": "notes.md", "max_chars": 400_000}, "max_chars must be between 200 and 300000"),
        ]:
            err = await error_of(client, "read_file", args)
            assert needle in err, f"{args}: {err!r}"


async def test_read_path_confinement_and_logs(ws):
    outside = ws.parent / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    async with Client(server_for(ws)) as client:
        for path in ["../outside.txt", "../../outside.txt", str(outside), "sections/../../outside.txt"]:
            err = await error_of(client, "read_file", {"project": "proj", "path": path})
            assert "outside the allowed directory" in err, f"{path}: {err!r}"

        # Build logs and other generated files are readable (only writes are protected).
        log = await data(client, "read_file", {"project": "proj", "path": ".tectonic-mcp/build/main.log"})
        assert log["content"] == "build log line"
        assert log["path"] == ".tectonic-mcp/build/main.log"

        # Repository metadata is not readable through the file tools.
        err = await error_of(client, "read_file", {"project": "proj", "path": ".git/config"})
        assert "protected" in err.lower() or ".git" in err, f".git read not refused: {err!r}"

        # A symlink inside the project pointing outside must not leak the target.
        link = project_root(ws) / "leak.txt"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError) as exc:  # pragma: no cover - platform dependent
            pytest.skip(f"cannot create file symlinks on this machine: {exc}")
        for tool, args in [
            ("read_file", {"project": "proj", "path": "leak.txt"}),
            ("write_file", {"project": "proj", "path": "leak.txt", "content": "pwned", "overwrite": True}),
            ("edit_file", {"project": "proj", "path": "leak.txt", "old_string": "secret", "new_string": "pwned"}),
        ]:
            err = await error_of(client, tool, args)
            assert "outside the allowed directory" in err, f"{tool} followed symlink out of project: {err!r}"
        assert outside.read_text(encoding="utf-8") == "secret\n"


# ---------------------------------------------------------------------------
# write_file
# ---------------------------------------------------------------------------


async def test_write_create_atomic_and_overwrite_protection(ws):
    root = project_root(ws)
    async with Client(server_for(ws)) as client:
        content = "line one\nline two\n"
        res = await call(client, "write_file", {"project": "proj", "path": "new/dir/note.tex", "content": content})
        created = res.structured_content
        assert created["path"] == "new/dir/note.tex"
        assert created["created"] is True
        assert created["bytes"] == len(content.encode("utf-8"))
        assert created["lines"] == 2
        assert created["sha256"] == hashlib.sha256(content.encode("utf-8")).hexdigest()
        assert (root / "new" / "dir" / "note.tex").read_text(encoding="utf-8") == content
        assert list((root / "new" / "dir").glob(".*.tmp")) == [], "atomic write left a temp file behind"
        assert "Created new/dir/note.tex" in text_of(res)

        # Existing files are protected by default.
        err = await error_of(client, "write_file", {"project": "proj", "path": "new/dir/note.tex", "content": "clobber\n"})
        assert "already exists" in err and "overwrite=True" in err
        assert (root / "new" / "dir" / "note.tex").read_text(encoding="utf-8") == content

        replaced = await data(
            client, "write_file", {"project": "proj", "path": "new/dir/note.tex", "content": "replaced\n", "overwrite": True}
        )
        assert replaced["created"] is False
        assert replaced["bytes"] == len(b"replaced\n")
        assert (root / "new" / "dir" / "note.tex").read_text(encoding="utf-8") == "replaced\n"
        assert not (root / "new" / "dir" / "note.tex").with_suffix(".tex.tmp").exists()

        # A directory target is refused.
        err = await error_of(client, "write_file", {"project": "proj", "path": "sections", "content": "x"})
        assert "is a directory" in err.lower()

        # The project config is explicitly editable.
        cfg = await data(client, "write_file", {"project": "proj", "path": ".tectonic-mcp.toml", "content": 'main = "main.tex"\n'})
        assert cfg["created"] is True
        assert (root / ".tectonic-mcp.toml").is_file()


async def test_write_path_confinement_and_protected_paths(ws):
    root = project_root(ws)
    outside = ws.parent / "escaped.tex"
    async with Client(server_for(ws)) as client:
        for path, needles in [
            ("../escaped.tex", ("outside the allowed directory", "must not contain '..'")),
            ("sections/../../escaped.tex", ("outside the allowed directory", "must not contain '..'")),
            (str(outside), ("outside the allowed directory", "must be relative")),
            (".git/config", ("protected path", "inside .git")),
            (".git/hooks/pre-commit", ("protected path", "inside .git")),
            ("sub/.git/config", ("inside .git", "protected path")),
            (".tectonic-mcp/build/main.log", ("protected path",)),
            (".tectonic-mcp/x.txt", ("protected path",)),
            (".tectonic-mcp", ("protected path",)),
        ]:
            err = await error_of(client, "write_file", {"project": "proj", "path": path, "content": "x", "overwrite": True})
            assert any(n in err.lower() for n in needles), f"{path}: unexpected error {err!r}"
        assert not outside.exists()
        assert (root / ".git" / "config").read_text(encoding="utf-8") == "[core]\n\trepositoryformatversion = 0\n"
        assert (root / ".tectonic-mcp" / "build" / "main.log").read_text(encoding="utf-8") == "build log line\n"

        # A normal .gitignore in the project root is fine.
        ok = await data(client, "write_file", {"project": "proj", "path": ".gitignore", "content": "*.aux\n"})
        assert ok["created"] is True


# ---------------------------------------------------------------------------
# edit_file
# ---------------------------------------------------------------------------


async def test_edit_unique_match_diff_and_comparison(ws):
    root = project_root(ws)
    async with Client(server_for(ws)) as client:
        res = await call(
            client,
            "edit_file",
            {"project": "proj", "path": "notes.md", "old_string": "beta", "new_string": "BETA"},
        )
        edited = res.structured_content
        assert edited["path"] == "notes.md"
        assert edited["replacements"] == 1
        assert edited["written"] is True and edited["dry_run"] is False
        assert edited["lines_before"] == 3 and edited["lines_after"] == 3
        assert edited["changed_start_line"] == 2
        assert edited["bytes"] == len(b"alpha\nBETA\ngamma\n")
        assert edited["sha256"] == hashlib.sha256(b"alpha\nBETA\ngamma\n").hexdigest()
        assert "-beta" in edited["preview"] and "+BETA" in edited["preview"]
        assert "--- before" in edited["preview"] and "+++ after" in edited["preview"]
        assert (root / "notes.md").read_text(encoding="utf-8") == "alpha\nBETA\ngamma\n"
        assert "Replaced 1 occurrence(s) in notes.md" in text_of(res)

        # Multi-line literal replacement including context.
        res2 = await call(
            client,
            "edit_file",
            {"project": "proj", "path": "notes.md", "old_string": "alpha\nBETA", "new_string": "first\nsecond"},
        )
        assert res2.structured_content["replacements"] == 1
        assert (root / "notes.md").read_text(encoding="utf-8") == "first\nsecond\ngamma\n"
        assert res2.structured_content["lines_before"] == 3 and res2.structured_content["lines_after"] == 3


async def test_edit_multiple_match_error_replace_all_and_noops(ws):
    root = project_root(ws)
    original = "foo\nbar\nfoo\n"
    async with Client(server_for(ws)) as client:
        err = await error_of(client, "edit_file", {"project": "proj", "path": "dup.txt", "old_string": "foo", "new_string": "baz"})
        assert "occurs 2 times" in err and "replace_all=True" in err
        assert "line 1" in err
        assert (root / "dup.txt").read_text(encoding="utf-8") == original, "failed edit must not write"

        all_res = await data(
            client, "edit_file", {"project": "proj", "path": "dup.txt", "old_string": "foo", "new_string": "baz", "replace_all": True}
        )
        assert all_res["replacements"] == 2 and all_res["written"] is True
        assert all_res["lines_before"] == 3 and all_res["lines_after"] == 3
        assert (root / "dup.txt").read_text(encoding="utf-8") == "baz\nbar\nbaz\n"

        before = (root / "dup.txt").read_bytes()
        err = await error_of(client, "edit_file", {"project": "proj", "path": "dup.txt", "old_string": "no-such-text", "new_string": "x"})
        assert "was not found" in err and "Read the file again" in err
        assert (root / "dup.txt").read_bytes() == before

        err = await error_of(client, "edit_file", {"project": "proj", "path": "dup.txt", "old_string": "baz", "new_string": "baz"})
        assert "identical" in err
        err = await error_of(client, "edit_file", {"project": "proj", "path": "dup.txt", "old_string": "", "new_string": "x"})
        assert "must not be empty" in err
        err = await error_of(client, "edit_file", {"project": "proj", "path": "missing.txt", "old_string": "a", "new_string": "b"})
        assert "does not exist" in err or "not found" in err.lower()
        assert (root / "dup.txt").read_bytes() == before


async def test_edit_dry_run_and_read_only_mode(ws):
    root = project_root(ws)
    before = (root / "notes.md").read_bytes()
    async with Client(server_for(ws)) as client:
        res = await call(
            client,
            "edit_file",
            {"project": "proj", "path": "notes.md", "old_string": "beta", "new_string": "BETA", "dry_run": True},
        )
        dry = res.structured_content
        assert dry["dry_run"] is True
        assert dry["written"] is False
        assert dry["replacements"] == 1
        assert "+BETA" in dry["preview"]
        assert "Dry run: would replace" in text_of(res)
        assert (root / "notes.md").read_bytes() == before, "dry_run must not modify the file"

    async with Client(server_for(ws, read_only=True)) as client:
        err = await error_of(client, "edit_file", {"project": "proj", "path": "notes.md", "old_string": "beta", "new_string": "BETA"})
        assert "read-only" in err.lower()
        assert (root / "notes.md").read_bytes() == before
        dry = await data(
            client,
            "edit_file",
            {"project": "proj", "path": "notes.md", "old_string": "beta", "new_string": "BETA", "dry_run": True},
        )
        assert dry["dry_run"] is True and dry["written"] is False
        assert (root / "notes.md").read_bytes() == before

        write_err = await error_of(client, "write_file", {"project": "proj", "path": "new.txt", "content": "x"})
        assert "read-only" in write_err.lower()


async def test_edit_preserves_crlf_line_endings(ws):
    root = project_root(ws)
    async with Client(server_for(ws)) as client:
        single = await data(
            client, "edit_file", {"project": "proj", "path": "crlf.txt", "old_string": "line two", "new_string": "LINE TWO"}
        )
        assert single["replacements"] == 1
        raw = (root / "crlf.txt").read_bytes()
        assert raw == b"line one\r\nLINE TWO\r\nline three\r\n"
        assert raw.count(b"\r\n") == 3 and raw.replace(b"\r\n", b"").count(b"\n") == 0

        # Multi-line old/new strings are normalised to LF for matching and rewritten as CRLF.
        multi = await data(
            client,
            "edit_file",
            {"project": "proj", "path": "crlf.txt", "old_string": "line one\nLINE TWO", "new_string": "first\nsecond"},
        )
        assert multi["replacements"] == 1
        raw = (root / "crlf.txt").read_bytes()
        assert raw == b"first\r\nsecond\r\nline three\r\n"
        assert raw.replace(b"\r\n", b"").count(b"\n") == 0

        # An LF-only file stays LF-only after an edit.
        await data(client, "edit_file", {"project": "proj", "path": "notes.md", "old_string": "gamma", "new_string": "GAMMA"})
        assert (root / "notes.md").read_bytes() == b"alpha\nbeta\nGAMMA\n"


async def test_edit_utf8_bom_and_unicode_text(ws):
    root = project_root(ws)
    (root / "unicode.tex").write_text("\\section{Café}\nNaïve résumé — 日本語.\n", encoding="utf-8")
    async with Client(server_for(ws)) as client:
        edited = await data(
            client, "edit_file", {"project": "proj", "path": "unicode.tex", "old_string": "Naïve", "new_string": "Simple"}
        )
        assert edited["replacements"] == 1
        assert (root / "unicode.tex").read_text(encoding="utf-8") == "\\section{Café}\nSimple résumé — 日本語.\n"

        # BOM is stripped when reading; after an edit the text content stays correct UTF-8.
        bom_edit = await data(
            client, "edit_file", {"project": "proj", "path": "bom.txt", "old_string": "world", "new_string": "there"}
        )
        assert bom_edit["replacements"] == 1
        assert (root / "bom.txt").read_text(encoding="utf-8-sig") == "hello\nthere\n"
        assert (root / "bom.txt").read_bytes().startswith(b"hello\n")


async def test_edit_refuses_protected_git_and_state_paths(ws):
    """edit_file must enforce the same protected-path guard as write_file."""
    root = project_root(ws)
    git_config = root / ".git" / "config"
    log = root / ".tectonic-mcp" / "build" / "main.log"
    git_before = git_config.read_bytes()
    log_before = log.read_bytes()
    async with Client(server_for(ws)) as client:
        for path, old, new in [
            (".git/config", "repositoryformatversion = 0", "repositoryformatversion = 1"),
            (".tectonic-mcp/build/main.log", "build log line", "tampered"),
        ]:
            err = await error_of(client, "edit_file", {"project": "proj", "path": path, "old_string": old, "new_string": new})
            assert "protected path" in err.lower() or "inside .git" in err.lower(), f"{path}: unexpected error {err!r}"
            # dry_run must not bypass the guard either.
            err = await error_of(
                client, "edit_file", {"project": "proj", "path": path, "old_string": old, "new_string": new, "dry_run": True}
            )
            assert "protected path" in err.lower() or "inside .git" in err.lower(), f"{path} dry_run: unexpected error {err!r}"
    assert git_config.read_bytes() == git_before, ".git/config was modified through edit_file"
    assert log.read_bytes() == log_before, ".tectonic-mcp/build/main.log was modified through edit_file"


async def test_edit_symlink_to_git_config_is_refused(ws):
    root = project_root(ws)
    link = root / "innocent.txt"
    try:
        os.symlink(root / ".git" / "config", link)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - platform dependent
        pytest.skip(f"cannot create file symlinks on this machine: {exc}")
    before = (root / ".git" / "config").read_bytes()
    async with Client(server_for(ws)) as client:
        res = await call(
            client,
            "edit_file",
            {"project": "proj", "path": "innocent.txt", "old_string": "repositoryformatversion = 0", "new_string": "repositoryformatversion = 1"},
            allow_error=True,
        )
        assert res.is_error, "edit_file followed a symlink into .git"
        assert "protected" in text_of(res).lower() or "inside .git" in text_of(res).lower()
    assert (root / ".git" / "config").read_bytes() == before


# ---------------------------------------------------------------------------
# search_project
# ---------------------------------------------------------------------------


async def test_search_regex_literal_case_and_results(ws):
    async with Client(server_for(ws)) as client:
        res = await call(client, "search_project", {"project": "proj", "query": "alpha"})
        found = res.structured_content
        assert found["query"] == "alpha"
        assert found["regex"] is True and found["case_sensitive"] is False
        assert found["truncated"] is False
        hits = {(m["file"], m["line"]): m for m in found["matches"]}
        assert ("notes.md", 1) in hits, f"missing notes.md hit: {sorted(hits)}"
        assert ("sections/intro.tex", 4) in hits
        assert hits[("notes.md", 1)]["text"] == "alpha"
        assert hits[("notes.md", 1)]["column"] == 1
        assert hits[("sections/intro.tex", 4)]["column"] == INTRO_TEX.splitlines()[3].index("alpha") + 1
        # Hidden files, binary files, and build state are never searched.
        assert all(not m["file"].startswith(".") for m in found["matches"])
        assert all(not m["file"].startswith(".tectonic-mcp") for m in found["matches"])
        assert "binary.txt" not in {m["file"] for m in found["matches"]}
        assert found["files_searched"] >= 4

        # Literal search: "." is not a wildcard.
        lit = await data(client, "search_project", {"project": "proj", "query": "a.pha", "regex": False})
        assert lit["regex"] is False
        assert lit["matches"] == []
        rx = await data(client, "search_project", {"project": "proj", "query": "a.pha"})
        assert {m["file"] for m in rx["matches"]} >= {"notes.md", "sections/intro.tex"}

        # Literal "alpha.beta" matches only the literal text.
        literal_dot = await data(client, "search_project", {"project": "proj", "query": "alpha.beta", "regex": False})
        assert [(m["file"], m["line"]) for m in literal_dot["matches"]] == [("sections/intro.tex", 4)]

        # Case sensitivity.
        upper = await data(client, "search_project", {"project": "proj", "query": "ALPHA"})
        assert upper["matches"], "case-insensitive search should match lowercase text"
        assert upper["case_sensitive"] is False
        exact = await data(client, "search_project", {"project": "proj", "query": "ALPHA", "case_sensitive": True})
        assert exact["matches"] == []
        assert exact["case_sensitive"] is True
        todo = await data(client, "search_project", {"project": "proj", "query": "TODO", "case_sensitive": True})
        assert [(m["file"], m["line"]) for m in todo["matches"]] == [("sections/intro.tex", 3)]

        # No matches is a normal empty result, not an error.
        none = await data(client, "search_project", {"project": "proj", "query": "zzz-not-present"})
        assert none["matches"] == [] and none["truncated"] is False


async def test_search_include_globs_context_and_truncation(ws):
    async with Client(server_for(ws)) as client:
        only_md = await data(client, "search_project", {"project": "proj", "query": "alpha", "include": ["**/*.md"]})
        assert {m["file"] for m in only_md["matches"]} == {"notes.md"}

        only_tex = await data(client, "search_project", {"project": "proj", "query": "TODO", "include": ["**/*.tex"]})
        assert [m["file"] for m in only_tex["matches"]] == ["sections/intro.tex"]

        by_name = await data(client, "search_project", {"project": "proj", "query": "gamma", "include": ["notes.md"]})
        assert [(m["file"], m["line"]) for m in by_name["matches"]] == [("notes.md", 3)]

        # Context lines include the numbered neighbourhood.
        ctx = await data(client, "search_project", {"project": "proj", "query": "TODO", "context_lines": 2})
        match = next(m for m in ctx["matches"] if m["file"] == "sections/intro.tex")
        assert match["context"] == [
            "1: \\section{Intro}",
            "2: Hello world.",
            "3: TODO: refine this.",
            "4: See \\ref{sec:intro} and alpha.beta.",
        ]
        no_ctx = await data(client, "search_project", {"project": "proj", "query": "TODO", "context_lines": 0})
        assert next(m for m in no_ctx["matches"] if m["file"] == "sections/intro.tex")["context"] == []

        # max_results bounds the result and sets truncated + note.
        limited = await data(client, "search_project", {"project": "proj", "query": "line-", "max_results": 3})
        assert limited["truncated"] is True
        assert len(limited["matches"]) == 3
        assert limited["note"] and "limit reached" in limited["note"]
        text = text_of(await call(client, "search_project", {"project": "proj", "query": "line-", "max_results": 3}))
        assert "match(es) in" in text and "limit reached" in text

        # Invalid inputs.
        err = await error_of(client, "search_project", {"project": "proj", "query": ""})
        assert "must not be empty" in err
        err = await error_of(client, "search_project", {"project": "proj", "query": "[unclosed"})
        assert "Invalid regular expression" in err
        err = await error_of(client, "search_project", {"project": "proj", "query": "x", "context_lines": 99})
        assert "context_lines must be between 0 and 10" in err
        err = await error_of(client, "search_project", {"project": "proj", "query": "x", "max_results": 0})
        assert "max_results must be between 1 and 500" in err


async def test_search_skips_custom_output_dir(tmp_path):
    root = tmp_path / "ws" / "proj"
    (root / "out").mkdir(parents=True)
    (root / ".tectonic-mcp.toml").write_text('main = "main.tex"\noutput_dir = "out"\n', encoding="utf-8")
    (root / "main.tex").write_text("\\documentclass{article}\n\\begin{document}\nnothing here\n\\end{document}\n", encoding="utf-8")
    (root / "out" / "notes.txt").write_text("needle in the output dir\n", encoding="utf-8")
    (root / "notes.txt").write_text("needle in the source\n", encoding="utf-8")
    async with Client(server_for(tmp_path / "ws")) as client:
        found = await data(client, "search_project", {"project": "proj", "query": "needle"})
        assert [m["file"] for m in found["matches"]] == ["notes.txt"]
