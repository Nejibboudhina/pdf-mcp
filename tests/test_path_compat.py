"""Tests for pdf_mcp.path_compat module."""

from pdf_mcp.path_compat import (
    looks_windows,
    not_found_hint,
    to_posix,
    to_windows,
    translate_paths,
    visible_filesystem_roots,
)


class TestToPosix:
    def test_backslash_drive(self):
        assert to_posix("C:\\Users\\X\\file.pdf") == "/mnt/c/Users/X/file.pdf"

    def test_forward_slash_drive(self):
        assert to_posix("C:/Users/X/file.pdf") == "/mnt/c/Users/X/file.pdf"

    def test_lowercase_drive(self):
        assert to_posix("d:\\foo\\bar.pdf") == "/mnt/d/foo/bar.pdf"

    def test_long_path_prefix(self):
        assert (
            to_posix("\\\\?\\C:\\Users\\X\\file.pdf")
            == "/mnt/c/Users/X/file.pdf"
        )

    def test_wsl_unc_dollar(self):
        assert (
            to_posix("\\\\wsl$\\sandbox-pdf\\home\\nejib\\f.pdf")
            == "/home/nejib/f.pdf"
        )

    def test_wsl_unc_localhost(self):
        assert (
            to_posix("\\\\wsl.localhost\\sandbox-pdf\\home\\nejib\\f.pdf")
            == "/home/nejib/f.pdf"
        )

    def test_already_posix_passthrough(self):
        assert to_posix("/home/nejib/file.pdf") == "/home/nejib/file.pdf"

    def test_already_mnt_passthrough(self):
        assert to_posix("/mnt/c/Users/X/f.pdf") == "/mnt/c/Users/X/f.pdf"

    def test_empty_string(self):
        assert to_posix("") == ""

    def test_relative_path_unchanged(self):
        assert to_posix("./foo.pdf") == "./foo.pdf"

    def test_non_string_passthrough(self):
        assert to_posix(None) is None  # type: ignore[arg-type]

    def test_idempotent(self):
        once = to_posix("C:\\X\\f.pdf")
        twice = to_posix(once)
        assert once == twice == "/mnt/c/X/f.pdf"

    def test_path_with_spaces(self):
        assert (
            to_posix("C:\\Users\\Nejib.Boudhina\\OneDrive - X\\f.pdf")
            == "/mnt/c/Users/Nejib.Boudhina/OneDrive - X/f.pdf"
        )


class TestToWindows:
    def test_basic(self):
        assert to_windows("/mnt/c/Users/X/f.pdf") == "C:\\Users\\X\\f.pdf"

    def test_uppercase_drive(self):
        assert to_windows("/mnt/d/foo/bar") == "D:\\foo\\bar"

    def test_root_drive_only(self):
        assert to_windows("/mnt/c") == "C:"

    def test_root_drive_trailing_slash(self):
        assert to_windows("/mnt/c/") == "C:\\"

    def test_non_mnt_passthrough(self):
        assert to_windows("/home/nejib/f.pdf") == "/home/nejib/f.pdf"

    def test_already_windows_passthrough(self):
        assert to_windows("C:\\X\\f.pdf") == "C:\\X\\f.pdf"

    def test_empty_string(self):
        assert to_windows("") == ""

    def test_idempotent(self):
        once = to_windows("/mnt/c/X/f.pdf")
        twice = to_windows(once)
        assert once == twice == "C:\\X\\f.pdf"


class TestRoundTrip:
    def test_windows_to_posix_to_windows(self):
        original = "C:\\Users\\X\\f.pdf"
        assert to_windows(to_posix(original)) == original

    def test_posix_to_windows_to_posix(self):
        original = "/mnt/c/Users/X/f.pdf"
        assert to_posix(to_windows(original)) == original


class TestLooksWindows:
    def test_drive_letter(self):
        assert looks_windows("C:\\foo")
        assert looks_windows("c:/foo")

    def test_long_path_prefix(self):
        assert looks_windows("\\\\?\\C:\\foo")

    def test_wsl_unc(self):
        assert looks_windows("\\\\wsl$\\sandbox-pdf\\home\\nejib")

    def test_posix_not_windows(self):
        assert not looks_windows("/home/nejib")
        assert not looks_windows("/mnt/c/foo")

    def test_relative_not_windows(self):
        assert not looks_windows("./foo.pdf")
        assert not looks_windows("foo.pdf")

    def test_non_string(self):
        assert not looks_windows(None)
        assert not looks_windows(123)
        assert not looks_windows(["C:\\foo"])


class TestTranslatePathsDecorator:
    def test_single_path_kwarg_translated(self):
        @translate_paths(inputs=["path"])
        def fn(path):
            return {"resolved": path}

        result = fn(path="C:\\X\\f.pdf")
        assert result == {"resolved": "/mnt/c/X/f.pdf"}

    def test_list_path_kwarg_translated(self):
        @translate_paths(inputs=["paths"])
        def fn(paths):
            return {"resolved": paths}

        result = fn(paths=["C:\\a.pdf", "/home/x/b.pdf"])
        assert result == {"resolved": ["/mnt/c/a.pdf", "/home/x/b.pdf"]}

    def test_output_round_trip_when_input_windows(self):
        @translate_paths(inputs=["src"], outputs=["out"])
        def fn(src):
            return {"out": "/mnt/c/X/result.pdf", "size": 42}

        result = fn(src="C:\\X\\input.pdf")
        assert result == {"out": "C:\\X\\result.pdf", "size": 42}

    def test_no_round_trip_when_input_posix(self):
        @translate_paths(inputs=["src"], outputs=["out"])
        def fn(src):
            return {"out": "/mnt/c/X/result.pdf"}

        result = fn(src="/home/nejib/in.pdf")
        assert result == {"out": "/mnt/c/X/result.pdf"}

    def test_output_list_round_trip(self):
        @translate_paths(inputs=["src"], outputs=["files"])
        def fn(src):
            return {"files": ["/mnt/c/a.pdf", "/mnt/c/b.pdf"]}

        result = fn(src="C:\\X\\in.pdf")
        assert result == {"files": ["C:\\a.pdf", "C:\\b.pdf"]}

    def test_missing_kwarg_does_not_crash(self):
        @translate_paths(inputs=["path", "missing"], outputs=["out"])
        def fn(path):
            return {"out": "/mnt/c/r.pdf"}

        result = fn(path="C:\\f.pdf")
        assert result == {"out": "C:\\r.pdf"}

    def test_none_kwarg_passthrough(self):
        @translate_paths(inputs=["path"], outputs=["out"])
        def fn(path=None):
            return {"out": None}

        result = fn(path=None)
        assert result == {"out": None}

    def test_non_dict_result_passthrough(self):
        @translate_paths(inputs=["path"], outputs=["out"])
        def fn(path):
            return [1, 2, 3]

        result = fn(path="C:\\X\\f.pdf")
        assert result == [1, 2, 3]

    def test_preserves_function_name(self):
        @translate_paths(inputs=["path"])
        def my_tool(path):
            return path

        assert my_tool.__name__ == "my_tool"


class TestVisibleFilesystemRoots:
    def test_returns_list_of_strings(self):
        roots = visible_filesystem_roots()
        assert isinstance(roots, list)
        for r in roots:
            assert isinstance(r, str)

    def test_includes_existing_roots(self):
        # On any Linux system /tmp exists; on WSL /home does too.
        roots = visible_filesystem_roots()
        # At least one of the candidates should be present in any Linux env.
        assert any(r in roots for r in ("/home", "/tmp", "/opt"))

    def test_does_not_include_garbage(self):
        for r in visible_filesystem_roots():
            # All discovered roots must actually exist as directories.
            import os
            assert os.path.isdir(r), f"{r} reported but not a real dir"


class TestNotFoundHint:
    def test_first_line_capitalized(self):
        msg = not_found_hint("/some/path", kind="image")
        assert msg.splitlines()[0] == "Image not found: /some/path"

    def test_pdf_kind(self):
        msg = not_found_hint("X.pdf", kind="PDF")
        assert msg.splitlines()[0].startswith("PDF not found:")

    def test_default_kind_is_file(self):
        msg = not_found_hint("/x")
        assert msg.startswith("File not found:")

    def test_includes_resolved_when_different(self):
        msg = not_found_hint("C:\\X.pdf", resolved="/mnt/c/X.pdf", kind="PDF")
        assert "resolved to: /mnt/c/X.pdf" in msg

    def test_omits_resolved_when_same(self):
        msg = not_found_hint("/home/x.pdf", resolved="/home/x.pdf", kind="PDF")
        assert "resolved to:" not in msg

    def test_lists_visible_roots(self):
        msg = not_found_hint("/x", kind="file")
        assert "Server-visible roots:" in msg

    def test_mentions_three_escape_hatches(self):
        msg = not_found_hint("/x", kind="file")
        assert "Windows path" in msg
        assert "HTTPS URL" in msg
        assert "visible roots" in msg

    def test_compat_with_existing_match_image_not_found(self):
        # tests/test_editor.py uses pytest.raises(..., match="Image not found")
        msg = not_found_hint("/x.png", kind="image")
        import re
        assert re.search("Image not found", msg)

    def test_compat_with_existing_match_parent_directory(self):
        # tests/test_editor.py uses pytest.raises(..., match="Parent directory")
        msg = not_found_hint("/x", kind="parent directory")
        import re
        assert re.search("Parent directory", msg)
